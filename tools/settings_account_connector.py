"""Invoke one configured account-opening tool over MCP Streamable HTTP."""
from __future__ import annotations

import http.client
import json
import re
import socket
import threading
import time
from urllib.parse import urlsplit


_PROTOCOL = "2025-06-18"
_DEADLINE = 25
_MAX_BODY = 1024 * 1024
_INVALID = "服务 MCP 返回了无效响应。"


def validate_connector(endpoint, tool):
    if not isinstance(endpoint, str) or len(endpoint) > 2048 or any(
        char.isspace() or ord(char) < 32 or ord(char) == 127 or char == "\\" for char in endpoint
    ):
        raise ValueError("请填写有效的 MCP 地址。")
    try:
        uri = urlsplit(endpoint)
        port = uri.port
        if not uri.hostname or port == 0 or uri.scheme not in ("http", "https"):
            raise ValueError()
    except ValueError:
        raise ValueError("MCP 地址必须是有效的 HTTP 或 HTTPS 网址。") from None
    if uri.username is not None or uri.password is not None or "?" in endpoint or "#" in endpoint:
        raise ValueError("MCP 地址不能包含凭据、查询参数或片段。")
    if uri.hostname.rstrip(".") in {"localhost", "127.0.0.1", "::1"} and port in {8090, 8095}:
        raise ValueError("请选择目标服务的 MCP 地址，避免回调账号服务或共享网关。")
    if not isinstance(tool, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", tool):
        raise ValueError("请填写有效的 MCP 工具名称。")
    return endpoint, tool


def _matching(data, ident):
    records = data if isinstance(data, list) else [data]
    return next((r for r in records if isinstance(r, dict) and r.get("jsonrpc") == "2.0"
                 and "method" not in r and type(r.get("id")) is int and r["id"] == ident), None)


def _response(response, ident):
    if response.getheader("Content-Type", "").partition(";")[0].strip().lower() == "text/event-stream":
        size, lines = 0, []
        while size < _MAX_BODY:
            raw = response.readline(_MAX_BODY - size + 1)
            size += len(raw)
            if size > _MAX_BODY or not raw:
                break
            line = raw.decode("utf-8").rstrip("\r\n")
            if line.startswith("data:"):
                lines.append(line[5:].lstrip(" "))
            elif not line and lines:
                message = _matching(json.loads("\n".join(lines)), ident)
                if message is not None:
                    return message
                lines.clear()
    else:
        data = response.read(_MAX_BODY + 1)
        if len(data) <= _MAX_BODY:
            return _matching(json.loads(data), ident)
    return None


class _Session:
    def __init__(self, endpoint):
        self.url = urlsplit(endpoint)
        self.session_id = self.protocol = None
        self.ident = 0
        self.deadline = time.monotonic() + _DEADLINE

    def request(self, method, params=None, *, notify=False, close=False):
        wait = self.deadline - time.monotonic()
        if wait <= 0:
            raise TimeoutError()
        uri = self.url
        factory = http.client.HTTPSConnection if uri.scheme == "https" else http.client.HTTPConnection
        conn = factory(uri.hostname, uri.port, timeout=min(wait, 2) if close else wait)
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        if self.protocol:
            headers["MCP-Protocol-Version"] = self.protocol
        payload = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify and not close:
            self.ident += 1
            payload["id"] = self.ident
        timer = None
        try:
            # HTTPConnection does not follow redirects, import proxy cookies or add ambient authorization.
            conn.connect()
            sock = conn.sock

            def interrupt():
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

            timer = threading.Timer(max(0, self.deadline - time.monotonic()), interrupt)
            timer.daemon = True
            timer.start()
            conn.request("DELETE" if close else "POST", uri.path or "/",
                         body=None if close else json.dumps(payload).encode(), headers=headers)
            with conn.getresponse() as response:
                if close:
                    return
                if not 200 <= response.status < 300:
                    raise ValueError(f"服务 MCP 返回 HTTP {response.status}。")
                if notify:
                    return
                if method == "initialize":
                    sid = response.getheader("Mcp-Session-Id")
                    if sid is not None and not re.fullmatch(r"[!-~]{1,512}", sid):
                        raise ValueError(_INVALID)
                    self.session_id = sid
                reply = _response(response, self.ident)
                if not reply or "error" in reply or not isinstance(reply.get("result"), dict):
                    raise ValueError(f"服务 MCP 未确认 {method}。")
                return reply["result"]
        finally:
            if timer is not None:
                timer.cancel()
            conn.close()


def open_connector(endpoint, tool, site_url):
    validate_connector(endpoint, tool)
    session = _Session(endpoint)
    try:
        hello = session.request("initialize", {"protocolVersion": _PROTOCOL, "capabilities": {},
                                "clientInfo": {"name": "strata-account-opener", "version": "1"}})
        info = hello.get("serverInfo")
        if not isinstance(info, dict) or not isinstance(info.get("name"), str):
            raise ValueError(_INVALID)
        if info["name"] in ("lum-accounts", "lum-mcp-gateway"):
            raise ValueError("请选择目标服务的 MCP 连接器，避免调用账号服务本身或共享网关。")
        version = hello.get("protocolVersion")
        if version not in (_PROTOCOL, "2025-03-26", "2025-11-25"):
            raise ValueError("服务 MCP 使用了不兼容的协议版本。")
        session.protocol = version
        session.request("notifications/initialized", notify=True)
        cursor, seen = None, set()
        while True:
            page = session.request("tools/list", {"cursor": cursor} if cursor else {})
            if not isinstance(page.get("tools"), list):
                raise ValueError(_INVALID)
            target = next((t for t in page["tools"] if isinstance(t, dict) and t.get("name") == tool), None)
            if target is not None:
                break
            cursor = page.get("nextCursor")
            if not cursor:
                raise ValueError("服务 MCP 没有公布配置的工具，请核对工具名称。")
            if not isinstance(cursor, str) or cursor in seen or len(seen) >= 100:
                raise ValueError(_INVALID)
            seen.add(cursor)
        schema = target.get("inputSchema")
        if not isinstance(schema, dict) or schema.get("type") != "object":
            raise ValueError("服务 MCP 的工具参数不受支持。")
        required = schema.get("required", [])
        properties = schema.get("properties", {})
        url_arg = properties.get("url") if isinstance(properties, dict) else None
        send_url = bool(site_url and isinstance(url_arg, dict) and url_arg.get("type") == "string")
        if required != [] and (required != ["url"] or not send_url):
            raise ValueError("此工具需要其他必填参数，请选择免参工具或提供服务网址。")
        args = {}
        if send_url:
            if "?" in site_url or "#" in site_url:
                raise ValueError("传给连接器的服务网址不能包含查询参数或片段。")
            args["url"] = site_url
        result = session.request("tools/call", {"name": tool, "arguments": args})
        if result.get("isError") or not isinstance(result.get("content"), list):
            raise ValueError("服务 MCP 未确认打开成功。")
        payload = result.get("structuredContent")
        if isinstance(payload, dict) and set(payload) == {"result"}:
            payload = payload["result"]
        if isinstance(payload, dict) and (payload.get("ok") is False or payload.get("success") is False):
            raise ValueError("服务 MCP 未确认打开成功。")
    except (OSError, http.client.HTTPException, UnicodeError, json.JSONDecodeError):
        raise ValueError("连接服务 MCP 超时或响应无效；请先核对打开结果。") from None
    finally:
        if session.session_id:
            try:
                session.request(None, close=True)
            except (OSError, ValueError, http.client.HTTPException):
                pass
