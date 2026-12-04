"""Poll an actual Settings update while its CLI subprocess installs signed test packages."""
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from tests.terminal.test_updater import PLATFORM, WINDOWS, UpdaterCase
from tests.terminal import update_fixture as fx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import strata_config_ui as ui


class SettingsUpdateHttp(UpdaterCase):
    def test_refresh_resumes_a_signed_update_and_a_bad_archive_stays_failed(self):
        from feed_tool import build_feed, pack_control, pack_engine

        # Isolate machine state and delay the fixture's reads so independent HTTP requests can observe the work.
        # The signed feed, download, SHA-256, file/manifest verification and component activation use the production code.
        cli_root = self.root / "settings"
        cli_root.mkdir()
        (cli_root / "strata.py").write_text(
            "import sys, time\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "from strata_cli.cli import main\n"
            "from strata_control import transfer, updater\n"
            f"updater.detect_hardware = lambda: {self.hardware!r}\n"
            "updater.default_test_start = lambda *args: (time.sleep(.35) or {'ok': True, 'mode': 'smoke'})\n"
            "copy, checksum = transfer._copy, transfer.sha256_file\n"
            "class SlowSource:\n"
            "    def __init__(self, stream): self.stream = stream\n"
            "    def read(self, n):\n"
            "        time.sleep(.12)\n"
            "        return self.stream.read(n)\n"
            "transfer._copy = lambda source, *args: copy(SlowSource(source), *args)\n"
            "transfer.sha256_file = lambda path: (time.sleep(.35) or checksum(path))\n"
            "sys.exit(main())\n", encoding="utf-8",
        )
        dirs = {"LOCALAPPDATA": "local", "XDG_STATE_HOME": "state", "XDG_DATA_HOME": "data",
                "STRATA_AGENT_DATA_DIR": "agent", "STRATA_AGENT_WORKSPACE": "workspace"}
        environment = {key: str(self.root / value) for key, value in dirs.items()}
        environment.update(STRATA_UPDATE_FEED=self.server.url + "/strata-feed.json", PYTHONDONTWRITEBYTECODE="1")
        with mock.patch.dict(os.environ, environment):
            handler = type("QuietSettings", (ui.Handler,), {"log_message": lambda *args: None})
            with ui.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
                app = ui.App(cli_root, server.server_port)
                app.tools.strata_status = lambda **kwargs: {"running": []}  # never probe the host model port
                server.app = app
                server.html = (ui.TOOLS / "config_ui.html").read_text(encoding="utf-8").replace(
                    "__CONFIG_TOKEN__", app.token).encode()
                base = f"http://127.0.0.1:{server.server_port}"
                listener = threading.Thread(target=server.serve_forever, daemon=True)
                listener.start()
                try:
                    engine_dir, control_dir = self.release / "engine", self.release / "control"
                    engine_dir.mkdir()
                    control_dir.mkdir()
                    tree = fx.build_package(self.root / "signed-engine", "1.0.0", key=self.key, padding=3_000_000)
                    engine = pack_engine(tree, engine_dir)
                    bundle = self.root / "control-stub"
                    bundle.mkdir()
                    (bundle / "strata.py").write_text("import time; time.sleep(.35); print('1.0.0')\n")
                    (bundle / "padding.bin").write_bytes(os.urandom(1_500_000))
                    control = pack_control(bundle, control_dir, version="1.0.0", platform=PLATFORM,
                                           fmt="zip" if WINDOWS else "tar.gz")
                    build_feed(self.release, key=self.key, sequence=1, engine_dir=engine_dir, control_dir=control_dir)
                    code, result, snapshots = self.poll_update(base)
                    self.assertEqual(code, 200, result)
                    self.assertEqual(result["after"], "1.0.0")
                    self.assertEqual(result["control"]["after"], "1.0.0")
                    self.assertEqual(snapshots[-1]["state"], "done")
                    self.assertEqual(snapshots[-1]["result"], result)
                    for component, size in (("engine", engine["size"]), ("control", control["size"])):
                        rows = [r for r in snapshots if r["component"] == component]
                        self.assertEqual(list(dict.fromkeys(r["stage"] for r in rows)),
                                         ["downloading", "verifying", "installing"])
                        self.assertEqual({r["bytes_total"] for r in rows}, {size})
                        self.assertTrue(any(0 < r["bytes_done"] < size for r in rows))
                        self.assertTrue(all(r["bytes_done"] == size for r in rows if r["stage"] != "downloading"))

                    broken = fx.build_package(self.root / "broken-engine", "1.0.1", key=self.key, padding=2_000_000)
                    entry = pack_engine(broken, engine_dir)
                    build_feed(self.release, key=self.key, sequence=2, engine_dir=engine_dir, control_dir=control_dir)
                    with (self.release / entry["url"]).open("r+b") as archive:
                        archive.write(b"bad")
                    code, result, snapshots = self.poll_update(base)
                    self.assertGreaterEqual(code, 400)
                    self.assertEqual(snapshots[-1]["state"], "error")
                    self.assertEqual(snapshots[-1]["message"], result["error"]["message"])
                    self.assertIn("SHA-256", snapshots[-1]["message"])
                    self.assertFalse(any(s["stage"] == "installing" and s["component"] == "engine" for s in snapshots))
                finally:
                    server.shutdown()
                    listener.join()

    def poll_update(self, base):
        progress = "/api/engines/update/progress"
        local = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def refresh():
            with local.open(base + "/", timeout=3) as response:
                token = re.search(rb'const TOKEN = "([^"]+)"', response.read()).group(1).decode()
            return token

        def request(path, token, post=False):
            req = urllib.request.Request(base + path, data=b"{}" if post else None,
                                         headers={"X-Strata-Token": token, "Content-Type": "application/json"})
            try:
                response = local.open(req, timeout=30)
            except urllib.error.HTTPError as error:
                response = error
            with response:
                return response.status, json.load(response)

        token = refresh()
        refreshed = False
        rows = []
        with ThreadPoolExecutor(max_workers=1) as executor:
            post = executor.submit(request, "/api/engines/update", token, True)
            while not post.done():
                code, row = request(progress, token)
                self.assertEqual(code, 200)
                rows.append(row)
                if not refreshed and row["stage"] == "downloading" and row["bytes_done"]:
                    token = refresh()
                    restored = request(progress, token)[1]
                    self.assertEqual(restored["state"], "running")
                    self.assertEqual(restored["component"], row["component"])
                    self.assertGreaterEqual(restored["bytes_done"], row["bytes_done"])
                    refreshed = True
                time.sleep(.025)
        self.assertTrue(refreshed)
        rows.append(request(progress, refresh())[1])
        code, result = post.result()
        return code, result, rows
