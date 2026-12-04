"""Exercise the accounts stdio tool through the actual settings HTTP handler."""
import json
import subprocess
import sys
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from strata_config_ui import Handler


class AccountsMcpTest(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.app = Mock(token="test-admin")
        self.server.app.accounts.open_service.return_value = {
            "ok": True, "id": "example", "service": "盒马", "mode": "sms", "extra": "internal field"}
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def test_stdio_to_settings(self):
        call = {"name": "account_open", "arguments": {"service": "盒马"}}
        requests = [("initialize", {}), ("tools/list", {}), ("tools/call", call)]
        lines = "".join(json.dumps({"jsonrpc": "2.0", "id": n, "method": method, "params": params}) + "\n"
                        for n, (method, params) in enumerate(requests))
        proc = subprocess.run([sys.executable, str(Path(__file__).with_name("settings_accounts_mcp.py")),
                               "--settings-port", str(self.server.server_port)],
                              input=lines, capture_output=True, encoding="utf-8", check=True, timeout=10)
        replies = {item["id"]: item["result"] for item in map(json.loads, proc.stdout.splitlines())}
        self.assertEqual("lum-accounts", replies[0]["serverInfo"]["name"])
        self.assertEqual(["account_open"], [tool["name"] for tool in replies[1]["tools"]])
        self.assertEqual({"ok": True, "id": "example", "service": "盒马", "mode": "sms"},
                         replies[2]["structuredContent"])
        self.server.app.accounts.open_service.assert_called_once_with({"service": "盒马"})

    def test_native_access_is_limited_to_opening(self):
        for action, headers in (("save", {}), ("open", {"Origin": "https://example.invalid"}),
                                ("open", {"X-Forwarded-For": "192.0.2.10"})):
            with self.subTest(action=action, headers=headers):
                conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
                try:
                    conn.request("POST", "/api/accounts/" + action, body=b"{}",
                                 headers={"Content-Type": "application/json", "X-Lum-Account-Client": "stdio", **headers})
                    self.assertEqual(403, conn.getresponse().status)
                finally:
                    conn.close()
        self.server.app.accounts.open_service.assert_not_called()
        self.server.app.accounts.save.assert_not_called()
