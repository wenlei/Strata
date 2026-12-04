"""The native Chat and its /mcp page share complete refreshes of a changing HTTP catalogue."""
import threading
import time
import unittest
from unittest.mock import patch

from serve import mcp, mcp_fake_server as fake


class HttpCatalog(unittest.TestCase):
    def setUp(self):
        self.names = ["old"]
        self.fail_page = None
        self.failed = threading.Event()
        self.requests = 0
        original = fake.handle

        def handle(msg):
            if msg.get("method") != "tools/list":
                return original(msg)
            offset = int(msg["params"].get("cursor", 0))
            self.requests += 1
            response = {"jsonrpc": "2.0", "id": msg["id"]}
            if self.fail_page == offset:
                self.failed.set()
                return {**response, "error": {"code": -32000, "message": "temporary catalogue failure"}}
            names = self.names
            page = {"tools": [{"name": n, "description": n} for n in names[offset:offset + 1]]}
            if offset + 1 < len(names):
                page["nextCursor"] = str(offset + 1)
            return {**response, "result": page}

        server_mock = patch.object(fake, "handle", handle)
        server_mock.start()
        self.addCleanup(server_mock.stop)
        interval = patch.object(mcp, "HTTP_CATALOG_REFRESH_S", .08)
        interval.start()
        self.addCleanup(interval.stop)
        http = fake.http_server()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        self.hub = mcp.McpHub({"web": {"url": f"http://127.0.0.1:{http.server_port}/mcp"}})
        self.addCleanup(self.hub.close)

    def wait_for(self, predicate):
        until = time.monotonic() + 3
        while time.monotonic() < until:
            if predicate():
                return
            time.sleep(.01)
        self.fail("timed out waiting for an updated MCP catalogue")

    def models_tools(self):
        return [t["name"] for t in self.hub.template_tools()]

    def test_later_page_failure_preserves_old_catalog_then_replaces_it_for_page_and_model(self):
        self.hub.start(wait=True)
        self.assertEqual(self.models_tools(), ["web__old"])
        before = self.requests
        for _ in range(25):
            self.hub.routes()
            self.hub.status()
            self.hub.template_tools()
        self.assertEqual(self.requests, before)
        self.fail_page = 1
        self.names = ["first", "second"]
        self.assertTrue(self.failed.wait(2))
        self.wait_for(lambda: self.hub.servers["web"].error)
        self.assertEqual(self.models_tools(), ["web__old"])
        self.assertEqual(self.hub.status()["tools"], 1)
        self.fail_page = None
        self.wait_for(lambda: self.models_tools() == ["web__first", "web__second"])
        status = self.hub.status()["servers"][0]
        self.assertIsNone(status["error"])
        self.assertEqual([t["name"] for t in status["tools"]], self.models_tools())
        self.assertNotIn("web__old", self.hub.routes())
        self.assertFalse(self.hub.call("web__old", {})["ok"])
        self.names = []
        self.wait_for(lambda: not self.models_tools())
        self.assertEqual(self.hub.status()["tools"], 0)

    def test_initially_unavailable_http_catalog_recovers(self):
        self.fail_page = 0
        self.hub.start(wait=True)
        self.assertEqual(self.models_tools(), [])
        self.fail_page = None
        self.wait_for(lambda: self.models_tools() == ["web__old"])
        self.assertEqual(self.hub.status()["servers"][0]["status"], "ready")
