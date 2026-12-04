"""Local Settings adapter for the existing local-secrets stdio MCP server."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
from contextlib import contextmanager
from pathlib import Path


HANDSHAKE_TIMEOUT = 60
OPERATION_TIMEOUT = 20


class VaultError(ValueError):
    """Safe to display in Settings. Do not include MCP payloads or stderr."""


def _transport() -> tuple[list[str], dict[str, str]]:
    override = os.environ.get("STRATA_SECRETS_MCP_CONFIG")
    path = Path(override).expanduser() if override else Path(__file__).resolve().parents[2] / "Secrets" / ".mcp.json"
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig"))
        server = config["mcpServers"]["local-secrets"]
        command = server["command"]
        args = server.get("args", [])
        env = server.get("env", {})
        if (
            not isinstance(command, str) or not command.strip()
            or not isinstance(args, list) or not all(isinstance(arg, str) for arg in args)
            or not isinstance(env, dict) or not all(isinstance(value, str) for value in env.values())
        ):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise VaultError("请通过 STRATA_SECRETS_MCP_CONFIG 指定含 local-secrets 的可信 MCP 配置。") from None
    return [command, *args], {**os.environ, **env}


class _Session:
    def __init__(self, process: subprocess.Popen):
        self.process = process
        self.request_id = 0

    def _write(self, message: dict) -> None:
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    @contextmanager
    def _deadline(self, seconds: float, error: str):
        expired = threading.Event()

        def interrupt():
            expired.set()
            if self.process.poll() is None:
                self.process.kill()

        timer = threading.Timer(seconds, interrupt)
        timer.daemon = True
        timer.start()
        try:
            yield
        finally:
            timer.cancel()
            timer.join()
            if expired.is_set():
                raise VaultError(error) from None

    def _request(self, method: str, params: dict) -> dict:
        self.request_id += 1
        self._write({"id": self.request_id, "method": method, "params": params})
        while True:
            line = self.process.stdout.readline(1_048_576)
            if not line or not line.endswith("\n"):
                raise VaultError("Secrets MCP 未返回完整响应，请检查保险库连接。")
            message = json.loads(line)
            if message.get("id") != self.request_id:
                continue
            if not isinstance(message.get("result"), dict) or "error" in message:
                raise VaultError("Secrets MCP 拒绝了请求，请检查保险库配置和权限。")
            return message["result"]

    def request(self, method: str, params: dict) -> dict:
        with self._deadline(OPERATION_TIMEOUT, "保险库操作超时，结果尚未确认，请先核对账号状态。"):
            return self._request(method, params)

    def initialize(self) -> None:
        with self._deadline(HANDSHAKE_TIMEOUT, "连接保险库握手超时，请检查 SSH 会话和远端 Secrets MCP。"):
            self._request("initialize", {
                "protocolVersion": "2024-11-05", "capabilities": {},
                "clientInfo": {"name": "strata-settings-accounts", "version": "1"},
            })
            self._write({"method": "notifications/initialized"})

    def call(self, tool: str, arguments: dict) -> dict:
        result = self.request("tools/call", {"name": tool, "arguments": arguments})
        if result.get("isError"):
            raise VaultError("Secrets MCP 未能完成账号操作。")
        payload = result.get("structuredContent")
        if not isinstance(payload, dict):
            content = result.get("content") or []
            payload = json.loads(next((part["text"] for part in content if part.get("type") == "text"), "{}"))
        if isinstance(payload, dict) and set(payload) == {"result"}:
            payload = payload["result"]
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            code = (payload.get("error") or {}).get("code") if isinstance(payload, dict) else None
            if code == "entry_not_found":
                raise _MissingEntry("保险库中的账号条目不存在。")
            raise VaultError("Secrets MCP 未能完成账号操作，请检查保险库是否已解锁。")
        return payload


class _MissingEntry(VaultError):
    pass


@contextmanager
def _connect():
    command, env = _transport()
    try:
        with subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=env, text=True, encoding="utf-8",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as process:
            try:
                session = _Session(process)
                session.initialize()
                yield session
            finally:
                if process.poll() is None:
                    process.kill()
    except VaultError:
        raise
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError):
        raise VaultError("无法连接或解析 Secrets MCP，请检查保险库连接。") from None


class AccountVault:
    def __init__(self, workspace: Path):
        identity = os.path.normcase(str(Path(workspace).resolve()))
        self.owner = "lum-settings-accounts:" + hashlib.sha256(os.fsencode(identity)).hexdigest()

    def _owned(self, session: _Session, entry_id: str) -> None:
        entry = session.call("secrets_get", {"entry_id": entry_id, "include_password": False}).get("credential")
        if not isinstance(entry, dict) or entry.get("id") != entry_id or self.owner not in (entry.get("tags") or []):
            raise VaultError("此账号条目不属于当前工作区的设置页。")

    def linked_username(self, entry_id: str, platform: str) -> str:
        with _connect() as session:
            entry = session.call("secrets_get", {"entry_id": entry_id, "include_password": False}).get("credential")
        if not isinstance(entry, dict) or entry.get("id") != entry_id or entry.get("platform") != platform:
            raise VaultError("凭据条目与所选服务不匹配。")
        username = entry.get("username")
        if not isinstance(username, str) or not username.strip() or len(username) > 320:
            raise VaultError("凭据条目缺少有效用户名。")
        return username

    def create(self, name: str, url: str, username: str, password: str) -> str:
        if not isinstance(password, str) or not password:
            raise VaultError("请输入账号密码。")
        with _connect() as session:
            # Local Secrets assigns a fresh ID on save, including for duplicate logins.
            entry = session.call("secrets_save", {
                "platform": name, "url": url, "username": username, "password": password,
                "access_type": "web", "tags": [self.owner],
            }).get("credential")
            if (
                not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or not entry["id"]
                or self.owner not in (entry.get("tags") or [])
            ):
                raise VaultError("Secrets MCP 未确认新账号条目。")
            return entry["id"]

    def update(self, entry_id: str, name: str, url: str, username: str, password: str | None) -> None:
        updates = {"platform": name, "url": url, "username": username}
        if password is not None:
            if not isinstance(password, str) or not password:
                raise VaultError("新密码不能为空。")
            updates["password"] = password
        with _connect() as session:
            self._owned(session, entry_id)
            session.call("secrets_update", {"entry_id": entry_id, "updates": updates})

    def delete(self, entry_id: str) -> None:
        with _connect() as session:
            try:
                self._owned(session, entry_id)
                session.call("secrets_delete", {"entry_id": entry_id, "confirm": True})
            except _MissingEntry:
                return
