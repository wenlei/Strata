"""Local service accounts for the settings page and trusted host-side tools."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from settings_account_connector import open_connector, validate_connector
from settings_account_vault import AccountVault


PRESETS = (
    {"name": "淘宝", "url": "https://www.taobao.com/"},
    {"name": "盒马", "url": "https://www.freshippo.com/"},
)


def agent_data_dir():
    explicit = os.environ.get("STRATA_AGENT_DATA_DIR", "").strip()
    if explicit:
        return Path(explicit).expanduser()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData/Local")
    else:
        base = os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local/share")
    return Path(base) / "lite-strata-agent"


def account_workspace():
    return Path(os.environ.get("STRATA_AGENT_WORKSPACE") or Path.home() / "lumWorkspace").expanduser()


def _field(body, name, limit):
    value = body.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"请检查字段 {name}（最多 {limit} 个字符）。")
    return value.strip()


def _website(value):
    if "\\" in value or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("服务网址含有无效字符。")
    parsed = urlsplit(value)
    local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
    if not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise ValueError("请填写不含用户名和密码的服务网址。")
    if parsed.scheme != "https" and not (local and parsed.scheme == "http"):
        raise ValueError("服务网址需要使用 HTTPS，本机服务也可使用 HTTP。")
    if parsed.port == 0:  # Accessing .port also validates its syntax and range.
        raise ValueError("服务网址端口无效。")
    return value


def _browser_executable():
    if sys.platform == "win32":
        for prefix in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
            base = os.environ.get(prefix)
            if base:
                for exe in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
                    path = Path(base) / exe
                    if path.is_file():
                        return str(path)
    elif sys.platform == "darwin":
        for name in ("Google Chrome", "Microsoft Edge", "Chromium"):
            path = Path("/Applications") / (name + ".app") / "Contents/MacOS" / name
            if path.is_file():
                return str(path)
    for browser in ("msedge", "google-chrome", "chromium", "chromium-browser", "chrome"):
        exe = shutil.which(browser)
        if exe:
            return exe
    raise ValueError("没有找到可用于独立账号会话的 Edge、Chrome 或 Chromium 浏览器。")


class ServiceAccounts:
    def __init__(self, data_dir: Path, workspace: Path):
        self.root = data_dir / "service-accounts"
        self.vault = AccountVault(workspace)
        self._browsers = {}

    @contextmanager
    def _db(self, write=False):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.root / "accounts.db", timeout=30)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("""CREATE TABLE IF NOT EXISTS accounts (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL, mode TEXT NOT NULL,
                username TEXT, credential_ref TEXT, last_opened_at TEXT
            )""")
            additions = {"mcp_url": "TEXT", "mcp_tool": "TEXT", "external_credential": "INTEGER NOT NULL DEFAULT 0"}
            columns = {r["name"] for r in db.execute("PRAGMA table_info(accounts)")}
            if write or not additions.keys() <= columns:
                db.execute("BEGIN IMMEDIATE")
                if not additions.keys() <= columns:
                    # Another settings process may have finished the migration before we acquired the lock.
                    columns = {r["name"] for r in db.execute("PRAGMA table_info(accounts)")}
                    for column, declaration in additions.items():
                        if column not in columns:
                            db.execute(f"ALTER TABLE accounts ADD COLUMN {column} {declaration}")
            yield db

    @staticmethod
    def _get(db, account_id):
        if not isinstance(account_id, str) or not re.fullmatch(r"[a-f0-9]{32}", account_id):
            raise ValueError("账号标识无效。")
        row = db.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if row is None:
            raise ValueError("该账号已不存在，请刷新。")
        return row

    def list(self):
        with self._db() as db:
            rows = db.execute("""SELECT id,name,url,mode,username,last_opened_at,mcp_url,mcp_tool,external_credential
                                 FROM accounts ORDER BY rowid""")
            return {"accounts": [dict(row, external_credential=bool(row["external_credential"])) for row in rows],
                    "presets": PRESETS}

    def save(self, body):
        name = _field(body, "name", 120)
        mode = body.get("mode")
        if mode not in ("browser", "password", "sms", "mcp"):
            raise ValueError("请选择登录方式。")
        url = "" if mode == "mcp" and body.get("url") in ("", None) else _website(_field(body, "url", 2048))
        endpoint = tool = None
        if mode == "mcp":
            endpoint, tool = validate_connector(_field(body, "mcp_url", 2048), _field(body, "mcp_tool", 128))
        username = _field(body, "username", 320) if mode == "password" else None
        password = body.get("password", "")
        if not isinstance(password, str) or len(password) > 8192 or (password and mode != "password"):
            raise ValueError("密码字段无效。")
        with self._db(write=True) as db:
            if "id" in body:
                row = self._get(db, body["id"])
                if url != row["url"] or mode != row["mode"]:
                    raise ValueError("如需更换服务网址或登录方式，请新增账号。")
                if row["external_credential"] and (password or username != row["username"]):
                    raise ValueError("请在原凭据库中修改关联账号的用户名和密码。")
                db.execute("UPDATE accounts SET name=?,username=?,mcp_url=?,mcp_tool=? WHERE id=?",
                           (name, username, endpoint, tool, row["id"]))
                if mode == "password" and not row["external_credential"]:
                    self.vault.update(row["credential_ref"], name, url, username, password or None)
                return {"id": row["id"]}
            account_id = uuid.uuid4().hex
            db.execute("INSERT INTO accounts(id,name,url,mode,username,mcp_url,mcp_tool) VALUES(?,?,?,?,?,?,?)",
                       (account_id, name, url, mode, username, endpoint, tool))
            if mode == "password":
                if not password:
                    raise ValueError("请填写密码。")
                ref = self.vault.create(name, url, username, password)
                try:
                    db.execute("UPDATE accounts SET credential_ref=? WHERE id=?", (ref, account_id))
                    db.commit()
                except sqlite3.Error:
                    self.vault.delete(ref)
                    raise
        return {"id": account_id}

    def link_existing(self, name, url, entry_id):
        """Bind a user-selected vault entry locally. Ownership stays with the original creator."""
        name = _field({"name": name}, "name", 120)
        url = _website(_field({"url": url}, "url", 2048))
        if not isinstance(entry_id, str) or not re.fullmatch(r"[a-f0-9]{32}", entry_id):
            raise ValueError("凭据条目标识无效。")
        username = self.vault.linked_username(entry_id, name)
        with self._db(write=True) as db:
            existing = db.execute("SELECT id,url FROM accounts WHERE credential_ref=?", (entry_id,)).fetchone()
            if existing is not None:
                if existing["url"] != url:
                    raise ValueError("此条目已关联到其他网址。")
                return {"id": existing["id"]}
            account_id = uuid.uuid4().hex
            db.execute("""INSERT INTO accounts(id,name,url,mode,username,credential_ref,external_credential)
                          VALUES(?,?,?,'password',?,?,1)""", (account_id, name, url, username, entry_id))
        return {"id": account_id}

    def _profile_dir(self, account_id):
        parent = self.root / "profiles"
        path = parent / account_id
        if parent.resolve() != self.root.resolve() / "profiles" or path.resolve() != parent.resolve() / account_id:
            raise ValueError("浏览器资料目录无效。")
        return path

    def binding(self, account_id):
        """Resolve an account for a trusted host adapter. Never sent by the HTTP API."""
        with self._db() as db:
            row = self._get(db, account_id)
            if row["mode"] in ("browser", "sms"):
                return {"mode": row["mode"], "url": row["url"], "profile": self._profile_dir(row["id"])}
            if row["mode"] == "mcp":
                return {k: row[k] for k in ("mode", "url", "mcp_url", "mcp_tool")}
            return {"mode": "password", "url": row["url"], "entry_id": row["credential_ref"]}

    def _in_use(self, account_id, profile):
        children = self._browsers.get(account_id, [])
        if any(proc.poll() is None for proc in children):
            return True
        lock = profile / "SingletonLock"
        if lock.is_symlink():
            host, _, pid = os.readlink(lock).rpartition("-")
            if os.name == "posix" and host == socket.gethostname() and pid.isdecimal() and int(pid) > 0:
                try:
                    os.kill(int(pid), 0)
                except ProcessLookupError:
                    return False
                except PermissionError:
                    pass
            return True
        return os.path.lexists(lock) or (profile / "lockfile").exists()

    def _launch_profile(self, row):
        browser = _browser_executable()
        profile = self._profile_dir(row["id"])
        profile.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            proc = subprocess.Popen([browser, "--user-data-dir=" + str(profile), "--no-first-run",
                                     "--no-default-browser-check", "--disable-background-mode", _website(row["url"])],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            raise ValueError("无法启动账号浏览器。") from None
        children = self._browsers.get(row["id"], [])
        self._browsers[row["id"]] = [p for p in children if p.poll() is None] + [proc]

    def open_service(self, body):
        if not isinstance(body, dict) or set(body) not in ({"id"}, {"service"}):
            raise ValueError("请提供账号 ID 或完整服务名称。")
        with self._db(write=True) as db:
            if "id" in body:
                row = self._get(db, body["id"])
            else:
                service = _field(body, "service", 120)
                rows = db.execute("SELECT * FROM accounts WHERE name=? LIMIT 2", (service,)).fetchall()
                if not rows:
                    raise ValueError("未找到此服务，请先在账号页配置。")
                if len(rows) != 1:
                    raise ValueError("此名称对应多个账号，请指定账号 ID。")
                row = rows[0]
            if row["mode"] != "mcp":
                self._launch_profile(row)
                db.execute("UPDATE accounts SET last_opened_at=? WHERE id=?",
                           (datetime.now(timezone.utc).isoformat(timespec="seconds"), row["id"]))
        if row["mode"] == "mcp":
            open_connector(row["mcp_url"], row["mcp_tool"], row["url"])
            with self._db(write=True) as db:
                db.execute("UPDATE accounts SET last_opened_at=? WHERE id=? AND mcp_url=? AND mcp_tool=?",
                           (datetime.now(timezone.utc).isoformat(timespec="seconds"), row["id"], row["mcp_url"], row["mcp_tool"]))
        return {"ok": True, "id": row["id"], "service": row["name"], "mode": row["mode"]}

    def open_browser(self, body):
        return self.open_service(body)

    def delete(self, body):
        with self._db(write=True) as db:
            row = self._get(db, body.get("id"))
            db.execute("DELETE FROM accounts WHERE id=?", (row["id"],))
            profile = self._profile_dir(row["id"])
            if profile.is_dir() and self._in_use(row["id"], profile):
                raise ValueError("请先关闭此账号的浏览器，再删除账号。")
            if profile.is_dir():
                try:
                    shutil.rmtree(profile)
                except OSError:
                    raise ValueError("浏览器资料未能清除，请关闭此账号的浏览器后重试。") from None
            # A locked profile rolls back the local row; keep its password available for the retry.
            if row["mode"] == "password" and not row["external_credential"]:
                self.vault.delete(row["credential_ref"])
            self._browsers.pop(row["id"], None)
        return {"ok": True}


def main():
    parser = argparse.ArgumentParser(description="Resolve a service account for a trusted local tool.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--list", action="store_true", help="list configured accounts")
    group.add_argument("--binding", metavar="ID", help="show the account's browser profile or Secrets MCP entry ID")
    args = parser.parse_args()
    accounts = ServiceAccounts(agent_data_dir(), account_workspace())
    try:
        value = accounts.list()["accounts"] if args.list else accounts.binding(args.binding)
    except ValueError as error:
        parser.exit(2, str(error) + "\n")
    print(json.dumps(value, default=str))


if __name__ == "__main__":
    main()
