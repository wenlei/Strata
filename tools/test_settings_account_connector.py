import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from settings_account_connector import validate_connector
from settings_accounts import ServiceAccounts


class ConnectorHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_DELETE(self):
        self.server.ended += 1
        self.send_response(204)
        self.end_headers()

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        method = req["method"]
        service = self.server
        service.messages.append((method, req["params"], dict(self.headers)))
        if self.path == "/redirect":
            self.send_response(307)
            self.send_header("Location", "/tools")
            self.end_headers()
            return
        sse = False
        if method == "initialize":
            result = {"protocolVersion": "2025-06-18", "serverInfo": {"name": service.name}}
        elif method == "notifications/initialized":
            self.send_response(202)
            self.end_headers()
            return
        elif method == "tools/list":
            if req["params"].get("cursor") == "page2":
                result = {"tools": [{"name": "account_open", "inputSchema": service.schema}]}
            else:
                result = {"tools": [], "nextCursor": "page2"}
            sse = True
        elif method == "tools/call":
            result = {"isError": service.error, "content": [{"type": "text", "text": "private response"}]}
        else:
            raise AssertionError(method)
        self.send_response(200)
        if method == "initialize":
            self.send_header("Mcp-Session-Id", "session-1")
        self.send_header("Content-Type", "text/event-stream" if sse else "application/json")
        self.end_headers()
        msg = json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": result})
        answer = ": keepalive\n\ndata: " + msg + "\n\n" if sse else msg
        self.wfile.write(answer.encode())


class ConnectorTests(unittest.TestCase):
    def setUp(self):
        server = self.server = ThreadingHTTPServer(("127.0.0.1", 0), ConnectorHandler)
        self.base = f"http://127.0.0.1:{server.server_port}"
        server.name = "store"
        server.ended = 0
        server.error = False
        server.schema = {"type": "object", "properties": {}}
        server.messages = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.accounts = ServiceAccounts(Path(temp.name), Path(temp.name))

    def config(self, path="/tools", site=""):
        return self.accounts.save({"name": "盒马", "mode": "mcp", "url": site,
                                   "mcp_url": self.base + path, "mcp_tool": "account_open"})

    def test_stateless_and_url_argument_session(self):
        for site, required in (("", []), ("https://example.test/", ["url"]), ("https://other.test/", [])):
            args = {}
            if site:
                self.server.schema = {"type": "object", "properties": {"url": {"type": "string"}}, "required": required}
                args = {"url": site}
            account = self.config(site=site)
            out = self.accounts.open_service(account)
            self.assertEqual({"id": account["id"], "mode": "mcp", "ok": True, "service": "盒马"}, out)
            messages = self.server.messages
            self.assertEqual(["initialize", "notifications/initialized", "tools/list", "tools/list", "tools/call"],
                             [m[0] for m in messages])
            self.assertEqual({"name": "account_open", "arguments": args}, messages[-1][1])
            for _, _, headers in messages[1:]:
                self.assertEqual("session-1", headers["Mcp-Session-Id"])
                self.assertEqual("2025-06-18", headers["MCP-Protocol-Version"])
                self.assertNotIn("Cookie", headers)
                self.assertNotIn("Authorization", headers)
            self.server.messages.clear()
            self.assertIsNotNone(self.accounts.list()["accounts"][0]["last_opened_at"])
            self.accounts.delete(account)
        self.assertEqual(3, self.server.ended)

    def test_call_error_no_retry_no_remote_text_in_result(self):
        self.server.error = True
        with self.assertRaisesRegex(ValueError, "未确认打开成功"):
            self.accounts.open_service(self.config())
        self.assertEqual(1, sum(m[0] == "tools/call" for m in self.server.messages))
        self.assertIsNone(self.accounts.list()["accounts"][0]["last_opened_at"])

    def test_redirect_recursive_server_and_unknown_args_are_not_called(self):
        with self.assertRaisesRegex(ValueError, "HTTP 307"):
            self.accounts.open_service(self.config("/redirect"))
        self.server.name = "lum-accounts"
        with self.assertRaisesRegex(ValueError, "连接器"):
            self.accounts.open_service(self.config())
        self.server.name = "lum-mcp-gateway"
        with self.assertRaisesRegex(ValueError, "共享网关"):
            self.accounts.open_service(self.config())
        self.server.name = "store"
        self.server.schema["required"] = ["password"]
        with self.assertRaisesRegex(ValueError, "必填参数"):
            self.accounts.open_service(self.config())
        self.assertNotIn("tools/call", [m[0] for m in self.server.messages])
        for url in ("https://name:pass@example.test/mcp", "https://example.test/?token=test",
                    "http://localhost:8095/mcp", "file:///example", "https://example.test:0/"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_connector(url, "open")
