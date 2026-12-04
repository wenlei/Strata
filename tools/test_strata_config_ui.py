"""tools/test_strata_config_ui.py - the settings page's config editing and its local-only HTTP surface.

    python -m unittest tools/test_strata_config_ui.py -v

No GPU, no model and no download: the Strata folder is a temporary one with a stand-in setup.py and serve/server.py.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from unittest import mock
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import strata_config_ui as U  # noqa: E402

CFG = {"exe": "engine/strata.exe",
       "args": ["--native", "model.gguf", "--max-context", "32768", "--kv", "int8"],
       "port": 8080, "host": "127.0.0.1", "model_name": "qwen3.8-flash-next-iq3_s",
       "log": "strata-iq3_s.log", "keep_me": {"nested": True}}


class Folder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "setup.py").write_text("", encoding="utf-8")
        (self.root / "serve").mkdir()
        (self.root / "serve" / "server.py").write_text("", encoding="utf-8")
        (self.root / "strata-iq3_s.json").write_text(json.dumps(CFG), encoding="utf-8")
        self.app = U.App(self.root, 8090)

    def tearDown(self):
        self.tmp.cleanup()

    def cfg(self):
        return json.loads((self.root / "strata-iq3_s.json").read_text(encoding="utf-8"))

    def test_local_host_commands_roundtrip(self):
        data_dir = self.root / "agent-data"
        with mock.patch.dict(os.environ, {"STRATA_AGENT_DATA_DIR": str(data_dir)}):
            self.app._save_local_plugins({"host_commands": ["echo hi", "  "]})
            self.assertEqual(self.app._local_plugins()["host_commands"], ["echo hi"])

    def test_local_directory_refs_roundtrip(self):
        data_dir = self.root / "agent-data"
        with mock.patch.dict(os.environ, {"STRATA_AGENT_DATA_DIR": str(data_dir)}):
            self.app._save_local_plugins({"directory_refs": {"FAMILY": r"C:\Temp"}})
            self.assertEqual(
                self.app._local_plugins()["directory_refs"], {"FAMILY": r"C:\Temp"}
            )

    def test_lan_without_a_key_is_refused(self):
        with self.assertRaises(ValueError):
            self.app.save_config({"model": "iq3_s", "host": "0.0.0.0"})
        self.assertEqual(self.cfg(), CFG)

    def test_generate_key_for_the_lan(self):
        out = self.app.save_config({"model": "iq3_s", "host": "0.0.0.0", "generate_key": True})
        self.assertEqual(out["host"], "0.0.0.0")
        self.assertTrue(out["api_key_set"])
        self.assertNotIn("api_key", out)
        cfg = self.cfg()
        self.assertGreaterEqual(len(cfg["api_key"]), 32)
        self.assertEqual(cfg["keep_me"], {"nested": True})
        self.assertEqual(cfg["args"], CFG["args"])
        self.assertTrue((self.root / "strata-iq3_s.json.bak").is_file())
        self.assertEqual(json.loads((self.root / "strata-iq3_s.json.bak").read_text(encoding="utf-8")), CFG)

    def test_the_key_cannot_be_removed_while_the_lan_is_open(self):
        self.app.save_config({"model": "iq3_s", "host": "0.0.0.0", "generate_key": True})
        before = self.cfg()
        with self.assertRaises(ValueError):
            self.app.save_config({"model": "iq3_s", "clear_key": True})
        self.assertEqual(self.cfg(), before)

    def test_keys_can_be_added_and_removed(self):
        first, second = "a" * 20, "b" * 20
        out = self.app.save_config({"model": "iq3_s", "add_api_key": first})
        self.assertEqual(out["api_key_count"], 1)
        out = self.app.save_config({"model": "iq3_s", "add_api_key": second})
        self.assertEqual(out["api_key_count"], 2)
        self.assertEqual(self.cfg()["api_key"], [first, second])
        out = self.app.save_config({"model": "iq3_s", "remove_api_key": 0})
        self.assertEqual(out["api_key_count"], 1)
        self.assertEqual(self.cfg()["api_key"], second)

    def test_a_short_or_duplicate_added_key_is_refused(self):
        self.app.save_config({"model": "iq3_s", "add_api_key": "a" * 20})
        changed = self.cfg()
        with self.assertRaises(ValueError):
            self.app.save_config({"model": "iq3_s", "add_api_key": "short"})
        with self.assertRaises(ValueError):
            self.app.save_config({"model": "iq3_s", "add_api_key": "a" * 20})
        self.assertEqual(self.cfg(), changed)

    def test_the_last_key_cannot_be_removed_while_the_lan_is_open(self):
        self.app.save_config({"model": "iq3_s", "host": "0.0.0.0", "add_api_key": "a" * 20})
        before = self.cfg()
        with self.assertRaises(ValueError):
            self.app.save_config({"model": "iq3_s", "remove_api_key": 0})
        self.assertEqual(self.cfg(), before)

    def test_the_copy_endpoint_returns_the_full_key(self):
        key = "a" * 20
        self.app.save_config({"model": "iq3_s", "add_api_key": key})
        self.assertEqual(self.app.key("iq3_s", 0), {"key": key})
        with self.assertRaises(ValueError):
            self.app.key("iq3_s", 1)

    def test_config_never_returns_key_values(self):
        key = "a" * 20
        self.app.save_config({"model": "iq3_s", "add_api_key": key})
        out = self.app.config("iq3_s")
        self.assertEqual(out["api_key_count"], 1)
        self.assertEqual(out["api_keys"][0]["label"], "Key 1")
        self.assertEqual(out["api_keys"][0]["masked"], key[:4] + "…" + key[-4:])
        self.assertNotIn(key, json.dumps(out))
        self.assertNotIn("api_key", out)

    def test_a_short_key_is_refused(self):
        with self.assertRaises(ValueError):
            self.app.save_config({"model": "iq3_s", "api_key": "short"})

    def test_a_bad_port_changes_nothing(self):
        before = self.cfg()
        for value in (0, 70000, "eighty"):
            with self.assertRaises(ValueError):
                self.app.save_config({"model": "iq3_s", "port": value})
            self.assertEqual(self.cfg(), before)

    def test_only_the_named_keys_change(self):
        out = self.app.save_config({"model": "iq3_s", "port": 8081, "host": "127.0.0.1"})
        self.assertEqual(out["port"], 8081)
        cfg = self.cfg()
        for k in ("exe", "args", "model_name", "log", "keep_me"):
            self.assertEqual(cfg[k], CFG[k], k)
        self.assertNotIn("api_key", cfg)

    def test_image_models_lists_qwen_files(self):
        model = self.root / "models" / "qwen-image-2.1-uc"
        for folder in ("diffusion_models", "text_encoders", "vae"):
            (model / folder).mkdir(parents=True)
        (model / "diffusion_models" / "qwen-image-2.1-UC-Q4_K_M.gguf").write_bytes(b"q4")
        (model / "diffusion_models" / "qwen-image-2.1-UC-Q8_0.gguf").write_bytes(b"q8")
        (model / "text_encoders" / "qwen3vl_8b_int8_convrot.safetensors").write_bytes(b"te")
        (model / "vae" / "qwen_image_2.1_vae_bf16.safetensors").write_bytes(b"vae")
        with mock.patch.dict("os.environ", {"STRATA_IMAGE_MODELS_DIR": str(self.root / "models")}):
            out = self.app.image_models(probe=False)
        self.assertEqual(len(out["models"]), 1)
        entry = out["models"][0]
        self.assertEqual(entry["name"], "Qwen-Image-2.1")
        self.assertTrue(entry["ready"])
        self.assertEqual([v["label"] for v in entry["variants"]], ["Q4_K_M", "Q8_0"])
        self.assertTrue(entry["variants"][0]["default"])
        self.assertEqual({v["role"] for v in entry["shared"]}, {"Text encoder", "VAE"})

    def test_an_unknown_model_is_refused(self):
        with self.assertRaises(Exception):
            self.app.save_config({"model": "not-installed", "port": 8081})

    def mtp_config(self):
        (self.root / "mtp" / "rt").mkdir(parents=True)
        cfg = dict(CFG)
        cfg["args"] = CFG["args"] + ["--mtp", str(self.root / "mtp" / "rt"), "--spec", "4",
                                     "--spec-min-p", "0.5"]
        (self.root / "strata-iq3_s.json").write_text(json.dumps(cfg), encoding="utf-8")
        return cfg

    def test_model_config_reads_engine_and_editable_keys(self):
        self.mtp_config()
        mc = self.app.model_config("iq3_s")
        self.assertTrue(mc["engine"]["mtp"])
        self.assertEqual(mc["engine"]["context"], 32768)
        self.assertEqual(mc["engine"]["kv"], "int8")
        self.assertEqual(mc["engine"]["spec"], 4)
        self.assertIn("sampling.temperature", [k["key"] for k in mc["editable"]["keys"]])
        self.assertIn("editable", mc)
        self.assertIn('"exe"', mc["raw"])

    def test_mtp_can_be_turned_off_and_on(self):
        self.mtp_config()
        self.app.save_model_config({"model": "iq3_s", "engine": {"mtp": False}})
        cfg = self.cfg()
        self.assertNotIn("--mtp", cfg["args"])
        self.assertNotIn("--spec", cfg["args"])
        self.assertNotIn("--spec-min-p", cfg["args"])
        self.app.save_model_config({"model": "iq3_s", "engine": {"mtp": True, "spec": 3, "spec_min_p": 0.4}})
        cfg = self.cfg()
        self.assertIn("--mtp", cfg["args"])
        self.assertEqual(cfg["args"][cfg["args"].index("--spec") + 1], "3")
        self.assertEqual(cfg["args"][cfg["args"].index("--spec-min-p") + 1], "0.4")

    def test_context_is_checked(self):
        with self.assertRaises(ValueError):
            self.app.save_model_config({"model": "iq3_s", "engine": {"context": 1024}})
        with self.assertRaises(ValueError):
            self.app.save_model_config({"model": "iq3_s", "engine": {"context": 999999}})

    def test_documented_keys_can_be_saved(self):
        self.app.save_model_config({"model": "iq3_s", "values": {"sampling.temperature": 0.6,
                                                                  "aliases": "one,two"}})
        cfg = self.cfg()
        self.assertEqual(cfg["sampling"]["temperature"], 0.6)
        self.assertEqual(cfg["aliases"], ["one", "two"])

    def test_raw_json_keeps_the_key(self):
        self.app.save_config({"model": "iq3_s", "host": "0.0.0.0", "generate_key": True})
        key = self.cfg()["api_key"]
        mc = self.app.model_config("iq3_s")
        raw = json.loads(mc["raw"])
        self.assertEqual(raw["api_key"], "__KEEP__")
        raw["port"] = 8081
        self.app.save_model_config({"model": "iq3_s", "raw": json.dumps(raw)})
        cfg = self.cfg()
        self.assertEqual(cfg["port"], 8081)
        self.assertEqual(cfg["api_key"], key)


    def test_engine_info_shows_the_active_engine_not_the_source_build(self):
        source = self.root / "engine"
        source.mkdir()
        (source / "BUILD.json").write_text(
            json.dumps({"version": "0.1.55", "source": "old", "backend": "cuda"}),
            encoding="utf-8",
        )
        (source / "strata.exe").write_bytes(b"old")
        active = self.root / "components" / "engine" / "0.1.56-windows-x86_64-cuda-cuda13"
        active.mkdir(parents=True)
        (active / "BUILD.json").write_text(
            json.dumps({"version": "0.1.56", "source": "new", "backend": "cuda"}),
            encoding="utf-8",
        )
        (active / "strata.exe").write_bytes(b"new")
        cfg = self.cfg()
        cfg["exe"] = str(active / "strata.exe")
        (self.root / "strata-iq3_s.json").write_text(json.dumps(cfg), encoding="utf-8")
        info = self.app.strata.engine_info()
        self.assertEqual(info["version"], "0.1.56")
        self.assertEqual(info["folder"], active.name)
        self.assertEqual(info["source"], "new")

    def test_agent_target_prefers_a_running_external_agent(self):
        with mock.patch.object(self.app, "_running_target", return_value=(8080, "key")), \
                mock.patch.object(self.app, "_external_agent_port", return_value=61187):
            self.assertEqual(self.app._agent_target(), (61187, "key"))

    def test_api_key_for_uses_the_first_usable_key_of_a_list(self):
        cfg = self.cfg()
        cfg["api_key"] = ["none", "first-real", "second"]
        (self.root / "strata-iq3_s.json").write_text(json.dumps(cfg), encoding="utf-8")
        self.assertEqual(self.app.strata.api_key_for(8080), "first-real")

    def test_source_engine_is_detected_and_can_be_activated(self):
        engine = self.root / "engine"
        engine.mkdir()
        (engine / "BUILD.json").write_text(
            json.dumps({"version": "0.1.55", "source": "test", "backend": "cuda"}),
            encoding="utf-8",
        )
        (engine / "strata.exe").write_bytes(b"engine")
        with mock.patch.dict(os.environ, {"STRATA_COMPONENTS_DIR": str(self.root / "components")}), \
                mock.patch.object(self.app, "store_dir", self.root / "config-ui"), \
                mock.patch.object(self.app.tools, "strata_status",
                                  return_value={"running": []}):
            engines = self.app.engines()["engines"]
            self.assertEqual(len(engines), 1)
            self.assertEqual(engines[0]["id"], "source")
            self.assertTrue(engines[0]["active"])
            result = self.app.activate_engine({"id": "source"})
        self.assertEqual(result["activated"], "source")
        self.assertTrue(self.cfg()["exe"].endswith("engine\\strata.exe"))

    def _update_engine_folder(self):
        engine = self.root / "engine"
        engine.mkdir()
        (engine / "BUILD.json").write_text(
            json.dumps({"version": "0.1.55", "source": "test", "backend": "cuda"}),
            encoding="utf-8",
        )
        (engine / "strata.exe").write_bytes(b"engine")
        components = self.root / "components"
        installed = components / "engine" / "0.1.56-windows-x86_64-cuda-cuda13"
        installed.mkdir(parents=True)
        (installed / "engine-component.json").write_text(
            json.dumps({"version": "0.1.56", "platform": "windows-x86_64", "backend": "cuda"}),
            encoding="utf-8",
        )
        (installed / "strata.exe").write_bytes(b"new engine")
        check = {
            "ok": True,
            "engine": {
                "status": "available",
                "installed": {"version": "0.1.55", "folder": "0.1.55-windows-x86_64-cuda-cuda13"},
                "offered": {"version": "0.1.56"},
            },
            "control": {"status": "available", "installed": "0.1.55", "offered": "0.1.56"},
        }
        update = {
            "ok": True,
            "results": [
                {
                    "component": "engine", "status": "updated", "changed": True,
                    "installed_before": {"version": "0.1.55",
                                         "folder": "0.1.55-windows-x86_64-cuda-cuda13"},
                    "installed_after": {"version": "0.1.56", "folder": installed.name},
                },
                {
                    "component": "control", "status": "updated", "changed": True,
                    "installed_before": "0.1.55", "installed_after": "0.1.56",
                },
            ],
        }
        return components, installed, check, update

    def test_engine_update_installs_switches_and_reports_control(self):
        components, installed, check, update = self._update_engine_folder()
        with mock.patch.dict(os.environ, {"STRATA_COMPONENTS_DIR": str(components)}), \
                mock.patch.object(self.app, "store_dir", self.root / "config-ui"), \
                mock.patch.object(self.app.tools, "strata_status", return_value={"running": []}), \
                mock.patch.object(self.app, "_update_json", side_effect=[check, update]) as run:
            out = self.app.update_engine()
        self.assertEqual(out["status"], "updated")
        self.assertEqual(out["before"], "0.1.55")
        self.assertEqual(out["after"], "0.1.56")
        self.assertEqual(out["control"]["status"], "updated")
        self.assertEqual(out["configs_switched"], ["strata-iq3_s.json"])
        self.assertEqual(self.cfg()["exe"], str(installed / "strata.exe"))
        self.assertEqual(run.call_count, 2)

    def test_engine_update_stops_and_restarts_a_running_model(self):
        components, installed, check, update = self._update_engine_folder()
        server = {"port": 8080, "model": "qwen3.8", "engine_version": "0.1.55"}
        with mock.patch.dict(os.environ, {"STRATA_COMPONENTS_DIR": str(components)}), \
                mock.patch.object(self.app, "store_dir", self.root / "config-ui"), \
                mock.patch.object(self.app.tools, "strata_status", return_value={"running": [server]}), \
                mock.patch.object(self.app, "_update_json", side_effect=[check, update]), \
                mock.patch.object(self.app, "_stop_servers",
                                  return_value=[{"port": 8080, "model": "qwen3.8"}]) as stop, \
                mock.patch.object(self.app, "_restart_servers",
                                  return_value=[{"model": "iq3_s", "port": 8080,
                                                 "summary": "starting"}]) as restart:
            out = self.app.update_engine()
        stop.assert_called_once_with([server])
        restart.assert_called_once()
        self.assertEqual(out["restarted"][0]["port"], 8080)
        self.assertEqual(self.cfg()["exe"], str(installed / "strata.exe"))

    def test_engine_update_does_not_stop_when_up_to_date(self):
        check = {
            "ok": True,
            "engine": {"status": "current", "installed": {"version": "0.1.56"}, "offered": {"version": "0.1.56"}},
            "control": {"status": "current", "installed": "0.1.56", "offered": "0.1.56"},
        }
        with mock.patch.object(self.app, "_update_json", return_value=check), \
                mock.patch.object(self.app.tools, "strata_status",
                                  return_value={"running": [{"port": 8080}]}), \
                mock.patch.object(self.app, "_stop_servers") as stop:
            out = self.app.update_engine()
        stop.assert_not_called()
        self.assertEqual(out["status"], "current")

    def test_engine_update_restarts_the_model_when_the_update_fails(self):
        components, installed, check, update = self._update_engine_folder()
        with mock.patch.dict(os.environ, {"STRATA_COMPONENTS_DIR": str(components)}), \
                mock.patch.object(self.app, "store_dir", self.root / "config-ui"), \
                mock.patch.object(self.app.tools, "strata_status",
                                  return_value={"running": [{"port": 8080, "model": "qwen3.8"}]}), \
                mock.patch.object(self.app, "_update_json",
                                  side_effect=[check, ValueError("download failed")]), \
                mock.patch.object(self.app, "_stop_servers",
                                  return_value=[{"port": 8080, "model": "qwen3.8"}]), \
                mock.patch.object(self.app, "_restart_servers", return_value=[]) as restart:
            with self.assertRaises(ValueError) as caught:
                self.app.update_engine()
        self.assertIn("download failed", str(caught.exception))
        restart.assert_called_once()

    def test_restart_model_stops_and_starts_the_running_model(self):
        running = {"running": [{"port": 8080, "model": CFG["model_name"]}]}
        with mock.patch.object(self.app.tools, "strata_status", return_value=running), \
                mock.patch.object(self.app, "stop", return_value={"summary": "stopped"}) as stop, \
                mock.patch.object(self.app.tools, "strata_start",
                                  return_value={"summary": "loading"}) as start:
            out = self.app.restart_model({"port": 8080})
        stop.assert_called_once_with({"port": 8080, "force": True})
        start.assert_called_once_with(model="iq3_s", port=8080, wait_seconds=3)
        self.assertEqual(out["model"], "iq3_s")
        self.assertEqual(out["port"], 8080)

    def test_restart_model_without_a_running_model(self):
        with mock.patch.object(self.app.tools, "strata_status", return_value={"running": []}):
            with self.assertRaises(ValueError):
                self.app.restart_model({"port": 8080})

    def test_stop_force_stops_a_server_started_outside(self):
        with mock.patch.object(self.app.tools, "strata_stop",
                               return_value={"port": 8080, "summary": "only unloaded"}), \
                mock.patch.object(self.app.tools, "strata_status",
                                  return_value={"running": [{"port": 8080}]}), \
                mock.patch.object(self.app, "_force_stop_port", return_value=1234) as force:
            out = self.app.stop({"port": 8080})
        force.assert_called_once_with(8080)
        self.assertEqual(out["pid"], 1234)
        self.assertIn("Stopped", out["summary"])

    def test_stop_reports_a_server_that_does_not_stop(self):
        with mock.patch.object(self.app.tools, "strata_stop",
                               return_value={"port": 8080, "summary": "only unloaded"}), \
                mock.patch.object(self.app.tools, "strata_status",
                                  return_value={"running": [{"port": 8080}]}), \
                mock.patch.object(self.app, "_force_stop_port", return_value=None):
            with self.assertRaises(U.mcp.ToolError):
                self.app.stop({"port": 8080})


    def test_engine_delete_refuses_the_engine_in_use(self):
        engine = self.root / "engine"
        engine.mkdir()
        (engine / "BUILD.json").write_text(
            json.dumps({"version": "0.1.55", "source": "test", "backend": "cuda"}),
            encoding="utf-8",
        )
        (engine / "strata.exe").write_bytes(b"engine")
        with mock.patch.dict(os.environ, {"STRATA_COMPONENTS_DIR": str(self.root / "components")}), \
                mock.patch.object(self.app, "store_dir", self.root / "config-ui"), \
                mock.patch.object(self.app.tools, "strata_status", return_value={"running": []}):
            with self.assertRaises(ValueError) as caught:
                self.app.delete_engine({"id": "source"})
        self.assertIn("in use", str(caught.exception))
        self.assertTrue(engine.exists())

    def test_engine_delete_removes_an_old_component(self):
        engine = self.root / "engine"
        engine.mkdir()
        (engine / "BUILD.json").write_text(
            json.dumps({"version": "0.1.55", "source": "test", "backend": "cuda"}),
            encoding="utf-8",
        )
        (engine / "strata.exe").write_bytes(b"engine")
        components = self.root / "components"
        old = components / "engine" / "0.1.55-windows-x86_64-cuda-cuda13"
        old.mkdir(parents=True)
        (old / "engine-component.json").write_text(
            json.dumps({"version": "0.1.55", "platform": "windows-x86_64", "backend": "cuda"}),
            encoding="utf-8",
        )
        (old / "strata.exe").write_bytes(b"old")
        with mock.patch.dict(os.environ, {"STRATA_COMPONENTS_DIR": str(components)}), \
                mock.patch.object(self.app, "store_dir", self.root / "config-ui"), \
                mock.patch.object(self.app.tools, "strata_status", return_value={"running": []}):
            out = self.app.delete_engine({"id": f"component:{old.name}"})
        self.assertTrue(out["files"])
        self.assertFalse(old.exists())

    def test_engine_delete_removes_a_backup(self):
        backup = self.root / "engine-0.1.45-backup"
        backup.mkdir()
        (backup / "BUILD.json").write_text(json.dumps({"version": "0.1.45"}), encoding="utf-8")
        (backup / "strata.exe").write_bytes(b"backup")
        with mock.patch.dict(os.environ, {"STRATA_COMPONENTS_DIR": str(self.root / "components")}), \
                mock.patch.object(self.app, "store_dir", self.root / "config-ui"), \
                mock.patch.object(self.app.tools, "strata_status", return_value={"running": []}):
            out = self.app.delete_engine({"id": f"backup:{backup.name}"})
        self.assertTrue(out["files"])
        self.assertFalse(backup.exists())

    def test_engine_delete_removes_a_custom_path_from_the_list_only(self):
        custom = self.root / "custom-engine"
        custom.mkdir()
        (custom / "BUILD.json").write_text(json.dumps({"version": "0.1.54"}), encoding="utf-8")
        (custom / "strata.exe").write_bytes(b"custom")
        (self.root / "config-ui").mkdir()
        with mock.patch.dict(os.environ, {"STRATA_COMPONENTS_DIR": str(self.root / "components")}), \
                mock.patch.object(self.app, "store_dir", self.root / "config-ui"), \
                mock.patch.object(self.app.tools, "strata_status", return_value={"running": []}):
            self.app.add_engine_path({"path": str(custom)})
            entry = next(item for item in self.app.engines()["engines"] if item["kind"] == "custom")
            out = self.app.delete_engine({"id": entry["id"]})
            remaining = [item for item in self.app.engines()["engines"] if item["kind"] == "custom"]
        self.assertFalse(out["files"])
        self.assertTrue(custom.exists())
        self.assertEqual(remaining, [])

    def test_engine_delete_refuses_an_engine_a_server_uses(self):
        engine = self.root / "engine"
        engine.mkdir()
        (engine / "BUILD.json").write_text(
            json.dumps({"version": "0.1.55", "source": "test", "backend": "cuda"}),
            encoding="utf-8",
        )
        (engine / "strata.exe").write_bytes(b"engine")
        components = self.root / "components"
        active = components / "engine" / "0.1.56-windows-x86_64-cuda-cuda13"
        active.mkdir(parents=True)
        (active / "engine-component.json").write_text(
            json.dumps({"version": "0.1.56", "platform": "windows-x86_64", "backend": "cuda"}),
            encoding="utf-8",
        )
        (active / "strata.exe").write_bytes(b"active")
        cfg = self.cfg()
        cfg["exe"] = str(active / "strata.exe")
        (self.root / "strata-iq3_s.json").write_text(json.dumps(cfg), encoding="utf-8")
        running = {"running": [{"port": 8080, "engine_version": "0.1.55", "loaded": False}]}
        with mock.patch.dict(os.environ, {"STRATA_COMPONENTS_DIR": str(components)}), \
                mock.patch.object(self.app, "store_dir", self.root / "config-ui"), \
                mock.patch.object(self.app.tools, "strata_status", return_value=running):
            with self.assertRaises(ValueError) as caught:
                self.app.delete_engine({"id": "source"})
        self.assertIn("still using", str(caught.exception))


class Dreaming(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "setup.py").write_text("", encoding="utf-8")
        (self.root / "serve").mkdir()
        (self.root / "serve" / "server.py").write_text("", encoding="utf-8")
        (self.root / "strata-iq3_s.json").write_text(json.dumps(CFG), encoding="utf-8")
        self.app = U.App(self.root, 8090)
        self.memories = [
            {"id": "one", "key": "language", "value": "Please use Chinese for every answer.",
             "scope": "global", "term": "long"},
            {"id": "two", "key": "paths", "value": "Use the folder C:\\Work\\Strata.",
             "scope": "global", "term": "long"},
            {"id": "session-one", "key": "reply style",
             "value": "The user wants short answers in this task.",
             "scope": "session:s1", "term": "short", "session_id": "s1"},
        ]

    def tearDown(self):
        self.tmp.cleanup()

    def dream(self, operations, memories=None):
        answer = json.dumps({"summary": "organized", "operations": operations})
        with mock.patch.object(self.app, "agent_memories",
                               return_value={"memories": memories or self.memories}), \
             mock.patch.object(self.app, "_dream_completion", return_value=answer) as completion:
            result = self.app.dream_agent_memory()
        return result, completion

    def test_dreaming_promotes_a_repeated_session_memory(self):
        result, completion = self.dream([
            {"op": "update", "id": "session-one", "term": "long",
             "reason": "The same preference appears in several sessions."},
        ])
        self.assertEqual(result["scanned"], 3)
        self.assertEqual(len(result["changes"]), 1)
        change = result["changes"][0]
        self.assertEqual(change["op"], "update")
        self.assertEqual(change["id"], "session-one")
        self.assertEqual(change["term"], "long")
        self.assertEqual(change["scope"], "global")
        self.assertEqual(result["promoted"], 1)
        self.assertIn('"session-one"', completion.call_args.args[0])

    def test_dreaming_merges_splits_and_removes(self):
        memories = self.memories + [
            {"id": "dup", "key": "language", "value": "Answer in Chinese.",
             "scope": "global", "term": "long"},
        ]
        result, _ = self.dream([
            {"op": "update", "id": "one", "value": "Use Chinese for every answer.",
             "reason": "Merge the duplicate."},
            {"op": "delete", "id": "dup", "reason": "Merged into one."},
            {"op": "update", "id": "session-one", "value": "Short answers in this task.",
             "reason": "Keep the session part."},
            {"op": "create", "key": "reply-style", "value": "Short answers by default.",
             "term": "long", "reason": "Split the durable part out."},
        ], memories=memories)
        self.assertEqual(result["counts"], {"create": 1, "update": 2, "delete": 1})
        self.assertEqual(len(result["changes"]), 4)
        self.assertEqual({change["op"] for change in result["changes"]},
                         {"create", "update", "delete"})

    def test_dreaming_classifies_entries(self):
        result, _ = self.dream([
            {"op": "update", "id": "one", "category": "profile",
             "reason": "This is a personal preference."},
            {"op": "create", "key": "child", "value": "The user has one child.",
             "term": "long", "category": "profile", "reason": "A personal fact."},
        ])
        self.assertEqual(len(result["changes"]), 2)
        self.assertTrue(all(change["category"] == "profile"
                            for change in result["changes"]))

    def test_classify_assigns_categories_and_builds_an_index(self):
        answer = json.dumps({"operations": [
            {"op": "update", "id": "one", "category": "profile"},
            {"op": "update", "id": "two", "category": "environment"},
            {"op": "update", "id": "session-one", "category": "preference"},
        ]})
        with mock.patch.object(self.app, "agent_memories",
                               return_value={"memories": self.memories}), \
             mock.patch.object(self.app, "_dream_completion", return_value=answer):
            result = self.app.classify_agent_memory()
        self.assertEqual(result["classified"], 3)
        self.assertEqual(result["counts"], {"create": 1, "update": 3, "delete": 0})
        categories = {change["id"]: change["category"] for change in result["changes"]
                      if change["op"] == "update"}
        self.assertEqual(categories["one"], "profile")
        self.assertEqual(categories["two"], "environment")
        index = [change for change in result["changes"] if change["op"] == "create"]
        self.assertEqual(len(index), 1)
        self.assertEqual(index[0]["key"], "index:memory-categories")
        self.assertEqual(index[0]["category"], "reference")

    def test_merge_keeps_one_entry_and_deletes_the_old_ones(self):
        answer = json.dumps({"operations": [{
            "op": "merge", "ids": ["one", "two"],
            "key": "language-and-paths",
            "value": "Use Chinese. Use the folder C:\\Work\\Strata.",
            "category": "preference", "reason": "same setup",
        }]})
        with mock.patch.object(self.app, "agent_memories",
                               return_value={"memories": self.memories}), \
             mock.patch.object(self.app, "_dream_completion", return_value=answer):
            result = self.app.merge_agent_memory()
        self.assertEqual(result["merged"], 1)
        self.assertEqual(result["counts"], {"create": 0, "update": 1, "delete": 1})
        deleted = [change for change in result["changes"] if change["op"] == "delete"]
        self.assertEqual([change["id"] for change in deleted], ["two"])
        kept = [change for change in result["changes"] if change["op"] == "update"]
        self.assertEqual(kept[0]["id"], "one")
        self.assertEqual(kept[0]["key"], "language-and-paths")

    def test_condense_splits_a_long_memory(self):
        first = "原始第一段 " * 50 + "；"
        second = "第二项：" + "请保留空格与金额 2.99。 " * 20
        long_memory = {
            "id": "long", "key": "big", "value": first + second,
            "scope": "global", "term": "long", "category": "project", "session_id": "origin",
        }
        answer = json.dumps({"operations": [{"id": "long", "cuts": [{"start": "第二项：", "key": "金额"}]}]})
        with mock.patch.object(self.app, "agent_memories",
                               return_value={"memories": [long_memory], "next_cursor": None}), \
             mock.patch.object(self.app, "_dream_completion", return_value=answer):
            result = self.app.concise_agent_memory()
        self.assertEqual(result["scanned"], 1)
        self.assertEqual(result["counts"], {"create": 1, "update": 1, "delete": 0})
        self.assertEqual(result["changes"][0]["id"], "long")
        self.assertEqual(result["changes"][0]["expected"]["value"], first + second)
        child = result["changes"][1]
        self.assertEqual((child["key"], child["session_id"], child["if_absent"]), ("big · 金额", "origin", True))
        self.assertEqual([row["value"] for row in result["changes"]], [first, second])

    def test_condense_reviews_short_chinese_facts_and_numbered_lists_one_page_at_a_time(self):
        values = ["番茄隔天浇水；账单按月导出。", "1、周三测量。2、邮件用中文。", "偏爱茶", "采购新设备"]
        rows = [{**self.memories[0], "id": str(i), "value": value} for i, value in enumerate(values)]
        reply = {"operations": [
            {"id": "0", "cuts": [{"start": "账单", "key": "账单"}]},
            {"id": "1", "cuts": [{"start": "2、", "key": "邮件"}]},
        ]}
        with mock.patch.object(self.app, "agent_memories", return_value={
            "memories": rows, "next_cursor": "12:25",
        }) as listing, mock.patch.object(self.app, "_dream_completion_retry", return_value=reply) as completion:
            result = self.app.concise_agent_memory("3:25")
        listing.assert_called_once_with(scope="global", limit=U.CONDENSE_PAGE_SIZE,
                                        page_size=U.CONDENSE_PAGE_SIZE, cursor="3:25")
        self.assertEqual([item["value"] for item in json.loads(completion.call_args.args[0].split("\n\n")[1])], values)
        self.assertEqual(result["next_cursor"], "12:25")
        self.assertEqual([row["value"] for row in result["changes"]],
                         ["番茄隔天浇水；", "账单按月导出。", "1、周三测量。", "2、邮件用中文。"])

    def test_condense_pages_legacy_memories_across_insert_and_delete(self):
        def memory(memory_id, day, **fields):
            return {**self.memories[0], "id": memory_id, "created_at": f"2026-11-{day:02d}T12:00:00Z", **fields}

        rows = [
            memory("session", 5, scope="session:s1"), memory("temporary", 5, term="short"),
            memory("e", 4), memory("d", 4), memory("f", 4),
            memory("c", 3), memory("b", 2), memory("a", 1),
        ]

        def legacy_list(*, scope, limit, **ignored_paging):
            self.assertEqual(scope, "global")
            selected = [row for row in rows if row["scope"] == scope]
            return {"memories": selected if limit == -1 else selected[:limit], "categories": []}

        def reviewed_ids():
            reviewed = json.loads(completion.call_args.args[0].split("\n\n", 1)[1])
            return [row["id"] for row in reviewed]

        with mock.patch.object(U, "CONDENSE_PAGE_SIZE", 2), \
             mock.patch.object(self.app, "agent_memories", side_effect=legacy_list) as listing, \
             mock.patch.object(self.app, "_dream_completion_retry", return_value={"operations": []}) as completion:
            first = self.app.concise_agent_memory()
            self.assertEqual(reviewed_ids(), ["f", "e"])
            self.assertEqual((first["scanned"], first["changes"]), (2, []))
            self.assertTrue(first["next_cursor"])

            # Remove one visited and one unvisited entry. A newly split child belongs to the next walk.
            rows[:] = [row for row in rows if row["id"] not in ("f", "c")]
            rows.insert(0, memory("new-child", 6))
            next(row for row in rows if row["id"] == "b")["value"] = "Revised between pages."
            second = self.app.concise_agent_memory(first["next_cursor"])
            self.assertEqual(reviewed_ids(), ["d", "b"])
            self.assertIn("Revised between pages.", completion.call_args.args[0])
            self.assertTrue(second["next_cursor"])
            third = self.app.concise_agent_memory(second["next_cursor"])
            self.assertEqual(reviewed_ids(), ["a"])
            self.assertEqual(third["scanned"], 1)
            self.assertIsNone(third["next_cursor"])
            listing.assert_any_call(scope="global", limit=-1)

    def test_condense_legacy_first_page_ends_at_or_below_page_size(self):
        rows = [{**self.memories[0], "id": str(i), "created_at": "2026-11-26T12:00:00Z"} for i in range(2)]
        for count in (0, 1, 2):
            legacy_page = {"memories": rows[:count], "categories": []}
            with self.subTest(count=count), mock.patch.object(U, "CONDENSE_PAGE_SIZE", 2), \
                 mock.patch.object(self.app, "agent_memories", return_value=legacy_page), \
                 mock.patch.object(self.app, "_dream_completion_retry", return_value={"operations": []}):
                result = self.app.concise_agent_memory()
                self.assertEqual(result["scanned"], count)
                self.assertEqual(result["changes"], [])
                self.assertIsNone(result["next_cursor"])

    def test_condense_rejects_missing_ambiguous_or_unverifiable_splits(self):
        row = {**self.memories[0], "value": "前文记载。" * 82 + "预算可调整；日期不可调整；价格可调整。"}
        plans = [
            {"op": "update", "value": "预算可调整。"},
            {"cuts": [{"start": "不存在", "key": "另项"}]},
            {"cuts": [{"start": "可调整", "key": "歧义"}]},
            {"cuts": [{"start": "价格", "key": "后项"}, {"start": "日期", "key": "前项"}]},
        ]
        with mock.patch.object(self.app, "agent_memories", return_value={"memories": [row], "next_cursor": None}):
            for plan in plans:
                with self.subTest(plan=plan), mock.patch.object(self.app, "_dream_completion_retry", return_value={
                    "operations": [{"id": row["id"], **plan}],
                }):
                    result = self.app.concise_agent_memory()
                    self.assertEqual((result["changes"], result["retained"]), ([], 1))

    def test_condense_assigns_each_mixed_fact_its_own_optional_category(self):
        value = "答复用中文；项目下周交付；设备使用有线网；备份周五执行。"
        row = {**self.memories[0], "category": "reference", "value": value}
        plan = {"id": row["id"], "category": "preference", "cuts": [
            {"start": "项目", "key": "交付日", "category": "project"},
            {"start": "设备", "key": "网络", "category": "environment"},
            {"start": "备份", "key": "备份时间", "category": "unsupported"},
        ]}
        with mock.patch.object(self.app, "agent_memories", return_value={"memories": [row], "next_cursor": None}), \
                mock.patch.object(self.app, "_dream_completion_retry", return_value={"operations": [plan]}):
            changes = self.app.concise_agent_memory()["changes"]
        self.assertEqual([change["category"] for change in changes],
                         ["preference", "project", "environment", "reference"])
        self.assertEqual(changes[0]["before_category"], "reference")
        self.assertEqual("".join(change["value"] for change in changes), value)

    def test_identical_merge_guards_survivor_and_only_deletes_duplicate(self):
        original = {**self.memories[0], "session_id": "origin", "updated_at": "earlier"}
        duplicate = {**original, "id": "duplicate"}
        answer = json.dumps({"operations": [{
            "op": "merge", "ids": ["one", "duplicate"], "value": original["value"]
        }]})
        with mock.patch.object(self.app, "agent_memories",
                               return_value={"memories": [original, duplicate]}), \
             mock.patch.object(self.app, "_dream_completion", return_value=answer):
            preview = self.app.merge_agent_memory()
        self.assertEqual(preview["counts"], {"update": 0, "create": 0, "delete": 1})
        self.assertEqual(preview["changes"][0]["id"], "duplicate")
        guard, = preview["guards"]
        self.assertEqual(guard["id"], "one")
        self.assertEqual(guard["expected"]["session_id"], "origin")
        self.assertEqual(guard["expected"]["updated_at"], "earlier")
        with mock.patch.object(self.app, "_agent_target", return_value=(8080, "")), \
             mock.patch.object(U.mcp, "http_json", return_value=(409, {})) as http, \
             self.assertRaisesRegex(ValueError, "changed since preview"):
            self.app.apply_agent_memory_dream(preview)
        self.assertEqual(http.call_args.kwargs["body"]["guards"], [guard])

    def test_unchanged_merge_cannot_drop_a_distinct_fact(self):
        answer = json.dumps({"operations": [{
            "op": "merge", "ids": ["one", "two"], "value": self.memories[0]["value"]
        }]})
        with mock.patch.object(self.app, "agent_memories", return_value={"memories": self.memories}), \
             mock.patch.object(self.app, "_dream_completion", return_value=answer):
            self.assertEqual(self.app.merge_agent_memory()["changes"], [])

    def test_classify_keeps_the_full_value(self):
        long_value = "x" * 3200 + " — 保留结尾和换行\n"
        memory = {"id": "long", "key": "big", "value": long_value,
                  "scope": "global", "term": "long", "category": "general"}
        answer = json.dumps({"operations": [
            {"op": "update", "id": "long", "category": "project"},
        ]})
        with mock.patch.object(self.app, "agent_memories",
                               return_value={"memories": [memory]}), \
             mock.patch.object(self.app, "_dream_completion", return_value=answer):
            result = self.app.classify_agent_memory()
        change = next(item for item in result["changes"]
                      if item.get("id") == "long")
        self.assertEqual(change["value"], long_value)
        self.assertEqual(change["expected"]["value"], long_value)
        with self.assertRaisesRegex(ValueError, "too long"):
            self.app._dream_changes([{"op": "update", "id": "long", "value": long_value + "extra"}],
                                    {"long": memory})

    def test_apply_refreshes_the_index_when_asked(self):
        preview, _ = self.dream([{"op": "update", "id": "one", "value": "Use Chinese."}])
        with mock.patch.object(self.app, "_agent_target", return_value=(8080, "")), \
             mock.patch.object(U.mcp, "http_json", return_value=(200, {"updated": 1})), \
             mock.patch.object(self.app, "refresh_memory_index",
                               return_value={"total": 3, "counts": {}}) as refresh:
            result = self.app.apply_agent_memory_dream({**preview, "refresh_index": True})
        refresh.assert_called_once()
        self.assertEqual(result["index"]["total"], 3)

    def test_user_indexes_are_preserved_by_refresh_and_classification(self):
        personal = {**self.memories[0], "key": "index:reading", "value": "Book list"}
        session = {**self.memories[2], "key": "index:memory-categories"}
        existing = {**self.memories[1], "key": "index:memory-categories"}
        for index in (None, existing):
            rows = [personal, session] + ([index] if index else [])
            with self.subTest(existing=bool(index)), \
                 mock.patch.object(self.app, "agent_memories", return_value={"memories": rows}), \
                 mock.patch.object(self.app, "_dream_completion",
                                   return_value='{"operations": []}'), \
                 mock.patch.object(self.app, "_agent_target", return_value=(8080, "")), \
                 mock.patch.object(U.mcp, "http_json", return_value=(200, {})) as http:
                preview = self.app.classify_agent_memory()
                refreshed = self.app.refresh_memory_index()
                self.assertEqual(refreshed["total"], 2)
                change, = preview["changes"]
                applied, = http.call_args.kwargs["body"]["changes"]
                self.assertEqual(change["value"], applied["value"])
                self.assertEqual(change["key"], "index:memory-categories")
                self.assertEqual(change["op"], "update" if index else "create")
                if index:
                    self.assertEqual(applied["id"], existing["id"])
                    self.assertEqual(applied["expected"]["value"], existing["value"])
                else:
                    self.assertTrue(applied["if_absent"])

    def test_stale_delete_uses_preview_snapshot(self):
        row = {**self.memories[0], "updated_at": "2026-01-01T00:00:00+00:00"}
        preview, _ = self.dream([{"op": "delete", "id": row["id"]}], [row])
        row["value"] = "newer content"
        def compare(url, **kwargs):
            operation, = kwargs["body"]["changes"]
            expected = operation["expected"]
            self.assertEqual(expected["value"], self.memories[0]["value"])
            self.assertEqual(expected["updated_at"], row["updated_at"])
            return (409, {}) if expected["value"] != row["value"] else (200, {"deleted": 1})
        with mock.patch.object(self.app, "_agent_target", return_value=(8080, "")), \
             mock.patch.object(U.mcp, "http_json", side_effect=compare), \
             self.assertRaisesRegex(ValueError, "changed since preview"):
            self.app.apply_agent_memory_dream(preview)
        self.assertEqual(row["value"], "newer content")

    def test_old_preview_cannot_delete_without_its_snapshot(self):
        with mock.patch.object(U.mcp, "http_json") as http, \
             self.assertRaisesRegex(ValueError, "generate a new"):
            self.app.apply_agent_memory_dream({
                "request_id": "old-preview",
                "changes": [{"op": "delete", "id": "one", "before": "old"}],
            })
        http.assert_not_called()

    def test_same_preview_replays_batch_after_index_failure(self):
        preview, _ = self.dream([{"op": "create", "key": "keep", "value": "new"},
                                 {"op": "delete", "id": "two"}])
        preview["refresh_index"] = True
        counts = {"updated": 0, "deleted": 1, "created": 1}
        with mock.patch.object(self.app, "_agent_target", return_value=(8080, "")), \
             mock.patch.object(U.mcp, "http_json", side_effect=[(200, counts.copy()),
                                                                (200, counts.copy())]) as http, \
             mock.patch.object(self.app, "refresh_memory_index",
                               side_effect=[ValueError("offline"), {"total": 2}]):
            with self.assertRaisesRegex(ValueError, "were applied; retry this preview"):
                self.app.apply_agent_memory_dream(preview)
            self.assertEqual(self.app.apply_agent_memory_dream(preview),
                             {**counts, "index": {"total": 2}})
        first, retry = http.call_args_list
        self.assertEqual(first, retry)

    def test_dreaming_skips_an_unchanged_memory(self):
        result, _ = self.dream([{"op": "update", "id": "one"}])
        self.assertEqual(result["changes"], [])
        self.assertEqual(result["counts"], {"create": 0, "update": 0, "delete": 0})

    def test_dreaming_rejects_unknown_memory_ids(self):
        with self.assertRaisesRegex(ValueError, "memory not found"):
            self.dream([{"op": "update", "id": "missing", "value": "short"}])

    def test_dreaming_rejects_invalid_model_json(self):
        with mock.patch.object(self.app, "agent_memories",
                               return_value={"memories": self.memories}), \
             mock.patch.object(self.app, "_dream_completion", return_value="not json"), \
             self.assertRaises(ValueError):
            self.app.dream_agent_memory()

    def test_apply_dream_creates_updates_and_deletes(self):
        preview, _ = self.dream([
            {"op": "create", "key": "workspace", "value": "Strata workspace", "term": "long"},
            {"op": "update", "id": "session-one", "value": "Short answers.", "term": "long"},
            {"op": "delete", "id": "two"},
        ])
        counts = {"created": 1, "updated": 1, "deleted": 1}
        with mock.patch.object(self.app, "_agent_target", return_value=(8080, "secret")), \
             mock.patch.object(U.mcp, "http_json", return_value=(200, counts)) as http:
            result = self.app.apply_agent_memory_dream(preview)
        self.assertEqual(result, counts)
        http.assert_called_once()
        self.assertTrue(http.call_args.args[0].endswith("/v1/agent/memories/batch"))
        payload = http.call_args.kwargs["body"]
        self.assertEqual(payload["request_id"], preview["request_id"])
        create, update, delete = payload["changes"]
        self.assertEqual(create["op"], "create")
        self.assertEqual(update["expected"]["term"], "short")
        self.assertEqual(update["expected"]["session_id"], "s1")
        self.assertEqual(delete["expected"]["value"], self.memories[1]["value"])

    def test_preview_rejects_an_update_and_delete_of_one_memory(self):
        with self.assertRaisesRegex(ValueError, "updated and deleted"):
            self.dream([
                {"op": "update", "id": "one", "term": "long"},
                {"op": "delete", "id": "one"},
            ])


class MemoryDefaults(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "setup.py").write_text("", encoding="utf-8")
        (self.root / "serve").mkdir()
        (self.root / "serve" / "server.py").write_text("", encoding="utf-8")
        (self.root / "strata-iq3_s.json").write_text(json.dumps(CFG), encoding="utf-8")
        self.app = U.App(self.root, 8090)

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_defaults_to_session_memory(self):
        with mock.patch.object(self.app, "_agent_target", return_value=(1, "key")), \
             mock.patch.object(U.mcp, "http_json",
                               return_value=(200, {"memory": {}})) as http:
            self.app.create_agent_memory(
                {"key": "reply-style", "value": "Short answers.", "session_id": "s1"}
            )
        payload = http.call_args.kwargs["body"]
        self.assertEqual(payload["term"], "short")
        self.assertEqual(payload["scope"], "session:s1")
        self.assertEqual(payload["session_id"], "s1")

    def test_session_memory_needs_a_session(self):
        with mock.patch.object(self.app, "_agent_target", return_value=(1, "key")), \
             self.assertRaises(ValueError):
            self.app.create_agent_memory({"key": "reply-style", "value": "Short."})

    def test_promoting_a_memory_makes_it_global(self):
        with mock.patch.object(self.app, "_agent_target", return_value=(1, "key")), \
             mock.patch.object(U.mcp, "http_json",
                               return_value=(200, {"memory": {}})) as http:
            self.app.update_agent_memory({"id": "m1", "term": "long"})
        payload = http.call_args.kwargs["body"]
        self.assertEqual(payload["term"], "long")
        self.assertEqual(payload["scope"], "global")


class Http(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "setup.py").write_text("", encoding="utf-8")
        (self.root / "serve").mkdir()
        (self.root / "serve" / "server.py").write_text("", encoding="utf-8")
        (self.root / "strata-iq3_s.json").write_text(json.dumps({**CFG, "api_key": "a" * 20}),
                                                     encoding="utf-8")
        self.app = U.App(self.root, 0)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), U.Handler)
        self.port = self.server.server_address[1]
        self.server.app = self.app
        self.server.html = b"<script>const TOKEN = \"" + self.app.token.encode() + b"\";</script>"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def get(self, path, headers=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_the_page_and_healthz_need_no_token(self):
        self.assertEqual(self.get("/")[0], 200)
        self.assertEqual(self.get("/healthz")[0], 200)

    def test_update_status_is_pollable_and_health_only_exposes_the_watchdog_flag(self):
        self.app.engine_update.begin(self.root / "update-progress.json")
        self.assertTrue(json.loads(self.get("/healthz")[1])["engine_update_running"])
        path = "/api/engines/update/progress"
        self.assertEqual(401, self.get(path)[0])
        status, body = self.get(path, {"X-Strata-Token": self.app.token})
        self.assertEqual((200, "checking"), (status, json.loads(body)["stage"]))
        self.app.engine_update.finish("done")
        self.assertFalse(json.loads(self.get("/healthz")[1])["engine_update_running"])

    def test_the_api_needs_the_page_token(self):
        self.assertEqual(self.get("/api/state")[0], 401)
        self.assertEqual(self.get("/api/state", {"X-Strata-Token": "wrong"})[0], 401)

    def test_a_foreign_host_is_refused(self):
        self.assertEqual(self.get("/", {"Host": "evil.example"})[0], 403)

    def test_a_private_name_is_refused_while_bound_to_loopback(self):
        self.assertEqual(self.get("/", {"Host": f"agent.home:{self.port}"})[0], 403)

    def test_lan_bind_accepts_private_names_and_refuses_foreign_origins(self):
        server = ThreadingHTTPServer(("0.0.0.0", 0), U.Handler)
        port = server.server_address[1]
        server.app = self.app
        server.html = self.server.html
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def request(path, headers, data=None, method="GET"):
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data,
                                         method=method, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=5) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                return e.code

        try:
            self.assertEqual(request("/", {"Host": f"agent.home:{port}"}), 200)
            self.assertEqual(request("/", {"Host": f"evil.example:{port}"}), 403)
            auth = {"X-Strata-Token": self.app.token, "Content-Type": "application/json"}
            self.assertEqual(request("/api/does-not-exist", {**auth, "Origin": "http://agent.home"},
                                     data=b"{}", method="POST"), 404)
            self.assertEqual(request("/api/does-not-exist", {**auth, "Origin": "http://evil.example"},
                                     data=b"{}", method="POST"), 403)
        finally:
            server.shutdown()
            server.server_close()

    def test_the_copy_endpoint_needs_the_page_token(self):
        self.assertEqual(self.get("/api/key?model=iq3_s&index=0")[0], 401)
        status, body = self.get("/api/key?model=iq3_s&index=0", {"X-Strata-Token": self.app.token})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"key": "a" * 20})

    def test_a_post_needs_json_and_the_token(self):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/config", data=b"{}", method="POST",
                                     headers={"X-Strata-Token": self.app.token})
        try:
            urllib.request.urlopen(req, timeout=5)
            self.fail("a POST without a JSON content type was accepted")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 415)


if __name__ == "__main__":
    unittest.main()
