from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import todo_server  # noqa: E402

NO_PAYLOAD = object()


class ServerFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tmp.name) / "todo.db"
        cls.store = todo_server.TodoStore(cls.db_path)
        cls.store.init()
        cls.server = todo_server.TodoServer(("127.0.0.1", 0), cls.store, quiet=True)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.tmp.cleanup()

    def setUp(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM tasks")
            conn.commit()

    def request(
        self,
        method: str,
        path: str,
        payload: object = NO_PAYLOAD,
        *,
        headers: dict[str, str] | None = None,
        raw: bool = False,
    ):
        body = None
        request_headers = dict(headers or {})
        if payload is not NO_PAYLOAD:
            if isinstance(payload, (bytes, bytearray)):
                body = bytes(payload)
            elif isinstance(payload, str):
                body = payload.encode("utf-8")
            else:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")

        request = Request(
            self.base + path,
            data=body,
            method=method,
            headers=request_headers,
        )
        try:
            with urlopen(request, timeout=5) as response:
                response_body = response.read()
                status = response.status
                response_headers = response.headers
        except HTTPError as exc:
            response_body = exc.read()
            status = exc.code
            response_headers = exc.headers

        if raw:
            return status, response_body, response_headers
        if not response_body:
            return status, None, response_headers
        try:
            data = json.loads(response_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            data = response_body
        return status, data, response_headers

    def create_task(self, **fields):
        payload = {"title": "Test task"}
        payload.update(fields)
        status, data, _ = self.request("POST", "/api/tasks", payload)
        self.assertEqual(status, 201, data)
        return data["task"]

class WebTestCase(ServerFixture):
    def test_page_and_assets(self) -> None:
        status, body, headers = self.request("GET", "/", raw=True)
        self.assertEqual(status, 200)
        self.assertIn("今日待办".encode("utf-8"), body)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertIn("script-src 'self'", headers.get("Content-Security-Policy", ""))

        status, body, _ = self.request("GET", "/app.css", raw=True)
        self.assertEqual(status, 200)
        self.assertIn(b"--accent", body)

        status, body, _ = self.request("GET", "/app.js", raw=True)
        self.assertEqual(status, 200)
        self.assertIn(b"toggleTask", body)

        status, body, _ = self.request("GET", "/favicon.svg", raw=True)
        self.assertEqual(status, 200)
        self.assertIn(b"<svg", body)

        status, _, _ = self.request("GET", "/todo_server.py", raw=True)
        self.assertEqual(status, 404)

    def test_task_lifecycle(self) -> None:
        status, data, _ = self.request(
            "POST",
            "/api/tasks",
            {
                "title": "  买牛奶  ",
                "notes": "两瓶，低脂",
                "due": "2026-12-05",
                "priority": 1,
            },
        )
        self.assertEqual(status, 201)
        task = data["task"]
        self.assertTrue(task["id"].startswith("t_"))
        self.assertEqual(task["title"], "买牛奶")
        self.assertEqual(task["status"], "open")
        self.assertEqual(task["priority"], 1)
        self.assertEqual(task["due"], "2026-12-05")
        self.assertIsNone(task["completed_at"])
        self.assertEqual(data["stats"]["open"], 1)

        status, data, _ = self.request("GET", "/api/tasks?status=all")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["tasks"]), 1)
        self.assertEqual(data["stats"]["total"], 1)

        status, data, _ = self.request("GET", f"/api/tasks/{task['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(data["task"]["id"], task["id"])

        status, data, _ = self.request(
            "PATCH",
            f"/api/tasks/{task['id']}",
            {"title": "买燕麦奶", "notes": "", "due": None, "priority": 3},
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["task"]["title"], "买燕麦奶")
        self.assertIsNone(data["task"]["due"])
        self.assertEqual(data["task"]["priority"], 3)

        status, data, _ = self.request(
            "POST", f"/api/tasks/{task['id']}/toggle", {"done": True}
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["task"]["status"], "done")
        self.assertIsNotNone(data["task"]["completed_at"])
        self.assertEqual(data["stats"]["done"], 1)

        status, data, _ = self.request("POST", f"/api/tasks/{task['id']}/toggle")
        self.assertEqual(status, 200)
        self.assertEqual(data["task"]["status"], "open")
        self.assertIsNone(data["task"]["completed_at"])

        status, data, _ = self.request("DELETE", f"/api/tasks/{task['id']}")
        self.assertEqual(status, 200)
        self.assertTrue(data["deleted"])

        status, data, _ = self.request("GET", f"/api/tasks/{task['id']}")
        self.assertEqual(status, 404)

    def test_filters_and_clear_completed(self) -> None:
        first = self.create_task(title="A due soon", due="2026-12-05")
        self.create_task(title="B no date")
        third = self.create_task(title="C done")
        self.request("PATCH", f"/api/tasks/{third['id']}", {"status": "done"})

        status, data, _ = self.request("GET", "/api/tasks?status=open")
        self.assertEqual(status, 200)
        self.assertEqual([task["title"] for task in data["tasks"]], ["A due soon", "B no date"])

        status, data, _ = self.request("GET", "/api/tasks?status=done")
        self.assertEqual(len(data["tasks"]), 1)
        self.assertEqual(data["tasks"][0]["id"], third["id"])

        status, data, _ = self.request("GET", "/api/tasks?status=all&q=no+date")
        self.assertEqual(len(data["tasks"]), 1)
        self.assertEqual(data["tasks"][0]["title"], "B no date")

        status, data, _ = self.request(
            "POST", "/api/clear-completed", {}
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["deleted"], 1)
        self.assertEqual(data["stats"]["done"], 0)
        self.assertEqual(data["stats"]["open"], 2)

        self.assertIsNotNone(self.store.get_task(first["id"]))

    def test_search_escapes_like_wildcards(self) -> None:
        self.create_task(title="100% done")
        self.create_task(title="a_b")
        self.create_task(title="axb")

        status, data, _ = self.request("GET", "/api/tasks?status=all&q=100%25")
        self.assertEqual(status, 200)
        self.assertEqual([task["title"] for task in data["tasks"]], ["100% done"])

        status, data, _ = self.request("GET", "/api/tasks?status=all&q=a_b")
        self.assertEqual([task["title"] for task in data["tasks"]], ["a_b"])

        status, data, _ = self.request("GET", "/api/tasks?status=all&q=a%25b")
        self.assertEqual(data["tasks"], [])

    def test_validation_and_errors(self) -> None:
        bad_payloads = [
            {"title": "   "},
            {"title": "x", "due": "2026-02-30"},
            {"title": "x", "due": "12/05/2026"},
            {"title": "x", "priority": 4},
            {"title": "x", "priority": True},
            {"title": "x", "surprise": 1},
        ]
        for payload in bad_payloads:
            status, data, _ = self.request("POST", "/api/tasks", payload)
            self.assertEqual(status, 400, (payload, data))

        status, _, _ = self.request("GET", "/api/tasks?status=nope")
        self.assertEqual(status, 400)

        status, _, _ = self.request("GET", "/api/tasks/t_missing")
        self.assertEqual(status, 404)

        status, _, _ = self.request("PATCH", "/api/tasks/t_missing", {"title": "x"})
        self.assertEqual(status, 404)

        status, _, _ = self.request(
            "POST",
            "/api/tasks",
            '{"title":"x"}',
            headers={"Content-Type": "text/plain"},
        )
        self.assertEqual(status, 415)

        status, _, _ = self.request(
            "POST",
            "/api/tasks",
            {"title": "x"},
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(status, 403)

        status, data, _ = self.request(
            "POST",
            "/api/tasks",
            {"title": "same origin"},
            headers={"Origin": self.base},
        )
        self.assertEqual(status, 201, data)

        status, _, _ = self.request(
            "GET",
            "/api/tasks",
            headers={"Host": "evil.example"},
        )
        self.assertEqual(status, 403)


class McpHttpTestCase(ServerFixture):
    def rpc(self, payload, *, headers=None):
        return self.request("POST", "/mcp", payload, headers=headers)

    def initialize(self):
        response = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "unittest", "version": "1.0"},
            },
        }
        status, data, headers = self.rpc(response)
        self.assertEqual(status, 200, data)
        return data, headers.get("Mcp-Session-Id")

    def test_mcp_initialize_tools_and_resources(self) -> None:
        data, session = self.initialize()
        self.assertTrue(session)
        self.assertEqual(data["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(data["result"]["serverInfo"]["name"], "todo-service")
        self.assertIn("tools", data["result"]["capabilities"])

        status, data, _ = self.rpc(
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            headers={"Mcp-Session-Id": session},
        )
        self.assertEqual(status, 202)
        self.assertIsNone(data)

        status, data, _ = self.rpc(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            headers={"Mcp-Session-Id": session},
        )
        self.assertEqual(status, 200)
        names = {tool["name"] for tool in data["result"]["tools"]}
        self.assertEqual(
            names,
            {
                "list_tasks",
                "get_task",
                "add_task",
                "update_task",
                "complete_task",
                "delete_task",
                "clear_completed",
            },
        )
        add_tool = next(tool for tool in data["result"]["tools"] if tool["name"] == "add_task")
        self.assertEqual(add_tool["inputSchema"]["required"], ["title"])
        self.assertFalse(add_tool["annotations"]["readOnlyHint"])

        status, data, _ = self.rpc(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "add_task",
                    "arguments": {
                        "title": "MCP 任务",
                        "notes": "created over HTTP",
                        "due": "2026-12-06",
                        "priority": 1,
                    },
                },
            }
        )
        self.assertEqual(status, 200)
        result = data["result"]
        self.assertNotIn("isError", result)
        task = result["structuredContent"]["task"]
        self.assertEqual(task["title"], "MCP 任务")
        self.assertIn("Added task", result["content"][0]["text"])

        status, data, _ = self.rpc(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "list_tasks", "arguments": {"status": "all"}},
            }
        )
        self.assertEqual(status, 200)
        listed = data["result"]["structuredContent"]
        self.assertEqual(len(listed["tasks"]), 1)
        self.assertEqual(listed["stats"]["open"], 1)
        self.assertIn("MCP 任务", data["result"]["content"][0]["text"])

        status, data, _ = self.rpc(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {
                    "name": "complete_task",
                    "arguments": {"task_id": task["id"]},
                },
            }
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["result"]["structuredContent"]["task"]["status"], "done")

        status, data, _ = self.rpc(
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "resources/read",
                "params": {"uri": "todo://tasks/all"},
            }
        )
        self.assertEqual(status, 200)
        contents = data["result"]["contents"]
        self.assertEqual(contents[0]["mimeType"], "application/json")
        payload = json.loads(contents[0]["text"])
        self.assertEqual(len(payload["tasks"]), 1)
        self.assertEqual(payload["stats"]["done"], 1)

        status, data, _ = self.rpc(
            {"jsonrpc": "2.0", "id": 7, "method": "resources/list"}
        )
        self.assertEqual(status, 200)
        self.assertGreaterEqual(len(data["result"]["resources"]), 4)

        status, data, _ = self.rpc({"jsonrpc": "2.0", "id": 8, "method": "ping"})
        self.assertEqual(data, {"jsonrpc": "2.0", "id": 8, "result": {}})

    def test_mcp_tool_errors(self) -> None:
        status, data, _ = self.rpc(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "nope", "arguments": {}},
            }
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["error"]["code"], -32602)

        status, data, _ = self.rpc(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "add_task", "arguments": {"notes": "no title"}},
            }
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["error"]["code"], -32602)

        status, data, _ = self.rpc(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "delete_task", "arguments": {"task_id": "t_missing"}},
            }
        )
        self.assertEqual(status, 200)
        self.assertTrue(data["result"]["isError"])
        self.assertIn("No task", data["result"]["content"][0]["text"])

        status, data, headers = self.rpc(
            {"jsonrpc": "2.0", "id": 4, "method": "initialize", "params": {}}
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["result"]["protocolVersion"], "2025-11-25")
        self.assertTrue(headers.get("Mcp-Session-Id"))

    def test_mcp_http_errors_and_batch(self) -> None:
        status, data, _ = self.request("POST", "/mcp", b"{", raw=False)
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], -32700)

        status, _, _ = self.request(
            "POST",
            "/mcp",
            {"jsonrpc": "2.0", "id": 1, "method": "ping"},
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(status, 403)

        status, _, _ = self.request(
            "POST",
            "/mcp",
            '{"jsonrpc":"2.0","id":1,"method":"ping"}',
            headers={"Content-Type": "text/plain"},
        )
        self.assertEqual(status, 415)

        status, _, headers = self.request("GET", "/mcp")
        self.assertEqual(status, 405)
        self.assertIn("POST", headers.get("Allow", ""))

        batch = [
            {"jsonrpc": "2.0", "id": 1, "method": "ping"},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        ]
        status, data, _ = self.request("POST", "/mcp", batch)
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in data], [1, 2])


class McpStdioTestCase(unittest.TestCase):
    def test_stdio_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "stdio.db"
            messages = [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {"name": "unittest", "version": "1.0"},
                    },
                },
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "add_task",
                        "arguments": {"title": "来自 stdio", "priority": 2},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "list_tasks", "arguments": {"status": "all"}},
                },
            ]
            proc = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "todo_server.py"),
                    "--stdio",
                    "--db",
                    str(db),
                    "--quiet",
                ],
                input="\n".join(json.dumps(item, ensure_ascii=False) for item in messages) + "\n",
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=20,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            responses = [
                json.loads(line) for line in proc.stdout.splitlines() if line.strip()
            ]
            self.assertEqual(len(responses), 3, proc.stdout)
            self.assertEqual(responses[0]["result"]["protocolVersion"], "2025-06-18")
            self.assertEqual(responses[2]["result"]["structuredContent"]["tasks"][0]["title"], "来自 stdio")
            self.assertEqual(len(responses[2]["result"]["structuredContent"]["tasks"]), 1)


if __name__ == "__main__":
    unittest.main()
