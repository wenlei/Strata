"""Regression tests for the Windows settings engine/stop buttons. No live model is modified."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import strata_config_ui as ui


class EngineButtons(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.app = object.__new__(ui.App)
        self.app.engine_update = ui.EngineUpdateProgress()
        self.app.root = self.root
        self.app.tools = mock.Mock()
        self.app.tools.defs.return_value = ui.mcp.tool_defs({}, {}, [])
        self.app.strata = mock.Mock()
        self.app.strata.configs.return_value = []

    def test_port_pid_reads_localized_output_and_skips_zero_pid(self):
        run = subprocess.run
        listing = ("活动连接\r\n" +
                   "  TCP  127.0.0.1:8080  127.0.0.1:0  LISTENING  0\r\n" +
                   "  TCP  0.0.0.0:8080  0.0.0.0:0  LISTENING  9342\r\n").encode("gbk")

        def netstat(cmd, **kwargs):
            self.assertEqual(cmd, ["netstat", "-ano"])
            # Simulate the UTF-8 settings process reading the localized native program.
            kwargs["encoding"] = "utf-8"
            return run([sys.executable, "-c", f"import sys; sys.stdout.buffer.write({listing!r})"], **kwargs)

        with mock.patch.object(subprocess, "run", side_effect=netstat):
            self.assertEqual(self.app._port_pid(8080), 9342)
            self.assertIsNone(self.app._port_pid(1337))

    def test_explicit_stop_leaves_a_tracked_model_on_another_port_running(self):
        strata = self.app.strata
        strata.lock = threading.Lock()
        strata.tracked_server.return_value = {"port": 8080, "pid": 1, "ident": "tracked"}
        strata.ports.return_value = [8082]
        strata.probe.return_value = {"model": "another model"}
        tools = ui.mcp.Tools(strata)
        with mock.patch.object(ui.mcp, "http_json", return_value=(200, {"status": "unloaded"})) as http, \
                mock.patch.object(ui.mcp, "proc_terminate") as terminate, \
                mock.patch.object(ui.mcp, "wait_gone", return_value=True):
            self.assertEqual(8082, tools.strata_stop(port=8082)["port"])
            self.assertEqual("http://127.0.0.1:8082/unload", http.call_args.args[0])
            terminate.assert_not_called()
            strata.save_state.assert_not_called()
            http.return_value = (503, {})
            with self.assertRaisesRegex(ui.mcp.ToolError, "503"):
                tools.strata_stop(port=8082)

    @unittest.skipUnless(os.name == "nt", "Windows process discovery")
    def test_stop_only_terminates_identified_model_processes(self):
        self.app.tools.strata_stop.return_value = {"port": 8080, "summary": "unloaded"}
        self.app.tools.strata_status.return_value = {"running": [{"port": 8080}]}
        with mock.patch.object(ui.App, "_port_pid", return_value=None), \
                mock.patch.object(ui.App, "_server_pids", return_value=[51, 52]), \
                mock.patch.object(ui.App, "_wait_port_free", return_value=True), \
                mock.patch.object(ui.subprocess, "run") as taskkill:
            result = self.app.stop({"port": 8080})
            self.assertEqual(result["pid"], 51)
            self.assertEqual([call.args[0] for call in taskkill.call_args_list], [
                ["taskkill", "/PID", "51", "/F"], ["taskkill", "/PID", "52", "/F"],
            ])
            with mock.patch.object(ui.App, "_port_pid", return_value=900):
                with self.assertRaisesRegex(ui.mcp.ToolError, "still running"):
                    self.app.stop({"port": 8080})
            self.assertEqual(taskkill.call_count, 2)

    def test_check_reads_utf8_json_and_uses_the_updaters_decision(self):
        report = {"ok": True, "engine": {"status": "skipped", "installed": {"version": "1"},
                  "offered": {"version": "2"}, "note": "最近已回滚"}, "control": {"status": "current"}}
        (self.root / "strata.py").write_text(
            f"import json\nprint(json.dumps({report!r}, ensure_ascii=False))", encoding="utf-8",
        )
        result = self.app.check_engine_update()
        self.assertFalse(result["update_available"])
        self.assertEqual(result["engine_note"], "最近已回滚")
        self.app.tools.strata_status.assert_not_called()

    def test_check_failure_keeps_the_updaters_reason(self):
        report = {"ok": False, "error": {"code": 2, "message": "feed unavailable"}}
        done = subprocess.CompletedProcess([], 2, json.dumps(report), "")
        with mock.patch.object(ui.subprocess, "run", return_value=done):
            with self.assertRaisesRegex(ValueError, "^feed unavailable$"):
                self.app.check_engine_update()
        with mock.patch.object(ui.subprocess, "run", side_effect=subprocess.TimeoutExpired("check", 90)):
            with self.assertRaisesRegex(ValueError, "timed out after 90 seconds"):
                self.app.check_engine_update()

    def test_update_restarts_the_model_if_switching_its_config_fails(self):
        server = {"port": 8080, "model": "test"}
        self.app.tools.strata_status.return_value = {"running": [server], "loading": server}
        check = {"engine": {"status": "available"}}
        with mock.patch.object(self.app, "_update_json", side_effect=[check, {"ok": True}]), \
                mock.patch.object(self.app, "_stop_servers", return_value=[server]) as stop, \
                mock.patch.object(self.app, "_apply_engine_update", side_effect=OSError("disk full")), \
                mock.patch.object(self.app, "_restart_servers") as restart:
            with self.assertRaisesRegex(OSError, "disk full"):
                self.app.update_engine()
            stop.assert_called_once_with([server])
            restart.assert_called_once_with([server], [])
            progress = self.app.engine_update.snapshot()
            self.assertEqual((progress["state"], progress["message"]), ("error", "disk full"))

    def test_update_reports_child_bytes_and_excludes_duplicate_submissions(self):
        ready = threading.Event()
        resume = threading.Event()
        def updater(args, timeout=None, progress_file=None):
            if "--check" in args:
                self.assertEqual("checking", self.app.engine_update.snapshot()["stage"])
                return {"engine": {"status": "available"}}
            progress_file.write_text(json.dumps({
                "stage": "downloading", "component": "engine", "bytes_done": 512, "bytes_total": 2048,
            }), encoding="utf-8")
            ready.set()
            if not resume.wait(5):
                raise RuntimeError("test did not resume the download")
            return {"ok": True, "results": []}

        self.app.tools.strata_status.return_value = {"running": []}
        self.assertEqual("idle", self.app.engine_update.snapshot()["state"])
        with mock.patch.object(self.app, "_update_json", side_effect=updater):
            worker = threading.Thread(target=self.app.update_engine)
            worker.start()
            try:
                self.assertTrue(ready.wait(5))
                snap = self.app.engine_update.snapshot()
                self.assertEqual(("running", "downloading", "engine", 512, 2048),
                                 tuple(snap[k] for k in ("state", "stage", "component", "bytes_done", "bytes_total")))
                with self.assertRaisesRegex(ValueError, "already in progress"):
                    self.app.update_engine()
            finally:
                resume.set()
                worker.join(5)
            self.assertFalse(worker.is_alive())
        last = self.app.engine_update.snapshot()
        self.assertEqual("done", last["state"])
        self.assertTrue(last["result"]["ok"])
        self.assertIsNone(last["bytes_done"])

    def test_update_respects_busy_refusal_and_restores_already_stopped_servers(self):
        first, busy = {"port": 8080, "model": "A"}, {"port": 8082, "model": "B"}
        self.app.tools.strata_status.return_value = {"running": [first, busy]}
        with mock.patch.object(self.app, "_update_json", return_value={"engine": {"status": "available"}}) as run, \
                mock.patch.object(self.app, "stop", side_effect=[{"summary": "stopped"}, ui.mcp.ToolError("busy")]), \
                mock.patch.object(self.app, "_restart_servers") as restart:
            with self.assertRaisesRegex(ui.mcp.ToolError, "busy"):
                self.app.update_engine()
            run.assert_called_once_with(["--check"], timeout=90)
            restart.assert_called_once_with([{**first, "summary": "stopped"}], [])


if __name__ == "__main__":
    unittest.main()
