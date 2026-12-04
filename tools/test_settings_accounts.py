"""Service-account HTTP and profile regressions, isolated from the host's accounts."""
import json
import sqlite3
import sys
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import strata_config_ui as ui
from settings_accounts import ServiceAccounts


class AccountSettings(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.accounts = ServiceAccounts(self.root, self.root / "workspace")
        self.vault = Mock()
        self.accounts.vault = self.vault
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), ui.Handler)
        self.server.app = Mock(token="test-token", accounts=self.accounts)
        self.server.html = b""
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, action="", body=None, **headers):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            conn.request("GET" if body is None else "POST", "/api/accounts" + action,
                         body=json.dumps(body) if body is not None else None,
                         headers={"Content-Type": "application/json", "X-Strata-Token": "test-token", **headers})
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def test_browser_profile_survives_reopen_and_deletes_only_this_profile(self):
        def add(name):
            status, data = self.request("/save", {"name": name, "mode": "browser", "url": "https://example.test/"})
            self.assertEqual(200, status)
            return data["id"]
        first, second = add("测试账号甲"), add("测试账号乙")
        resumed = ServiceAccounts(self.root, self.root / "workspace")
        profile = resumed.binding(first)["profile"]
        other = resumed.binding(second)["profile"]
        self.assertNotEqual(profile, other)
        other.mkdir(parents=True)
        other_file = other / "marker"
        other_file.touch()
        with patch("settings_accounts._browser_executable", return_value="chrome"), \
             patch("settings_accounts.subprocess.Popen") as launch:
            launch.return_value.poll.return_value = None
            for _ in range(2):
                self.assertEqual(200, self.request("/open", {"id": first})[0])
                self.assertIn("--user-data-dir=" + str(profile), launch.call_args.args[0])
            self.assertEqual(400, self.request("/delete", {"id": first})[0])
            launch.return_value.poll.return_value = 0
        self.assertIsNotNone(resumed.list()["accounts"][0]["last_opened_at"])
        self.assertEqual(200, self.request("/delete", {"id": first})[0])
        self.assertFalse(profile.exists())
        self.assertTrue(other_file.is_file())
        self.assertEqual(400, self.request("/open", {"id": first})[0])

    def test_vault_failures_preserve_metadata_and_passwords_are_write_only(self):
        form = {"name": "测试", "mode": "password", "url": "https://example.test/",
                "username": "demo", "password": "test-only-private-value"}
        self.vault.create.side_effect = ValueError("vault unavailable")
        self.assertEqual(400, self.request("/save", form)[0])
        self.assertEqual([], self.accounts.list()["accounts"])
        self.vault.create.side_effect = None
        self.vault.create.return_value = "private-vault-id"
        status, saved = self.request("/save", form)
        self.assertEqual(200, status)
        key = saved["id"]
        self.assertEqual("private-vault-id", self.accounts.binding(key)["entry_id"])
        page = self.request()[1]
        for private in (form["password"], "private-vault-id"):
            self.assertNotIn(private, json.dumps(page))
        self.assertNotIn(form["password"].encode(), (self.accounts.root / "accounts.db").read_bytes())
        del form["password"]
        form.update(id=key, name="新名称")
        self.assertEqual(200, self.request("/save", form)[0])
        self.vault.update.assert_called_once_with("private-vault-id", "新名称", form["url"], "demo", None)
        self.vault.delete.side_effect = ValueError("vault unavailable")
        self.assertEqual(400, self.request("/delete", {"id": key})[0])
        self.assertEqual(key, self.accounts.list()["accounts"][0]["id"])
        self.vault.delete.side_effect = None
        self.assertEqual(200, self.request("/delete", {"id": key})[0])
        self.assertEqual([], self.accounts.list()["accounts"])

    def test_account_form_metadata_and_direct_access(self):
        self.assertEqual(401, self.request(**{"X-Strata-Token": ""})[0])
        self.assertEqual(403, self.request(**{"X-Forwarded-Host": "settings.home"})[0])
        self.assertEqual(403, self.request("/save", {}, **{"X-Forwarded-For": "127.0.0.1"})[0])
        self.assertEqual(["淘宝", "盒马"], [p["name"] for p in self.request()[1]["presets"]])
        form = {"name": "本机", "mode": "browser", "url": "http://localhost:1234/login"}
        status, data = self.request("/save", form)
        self.assertEqual(200, status)
        self.assertEqual(400, self.request("/save", dict(form, id=data["id"], url="https://example.test/"))[0])
        self.assertEqual(400, self.request("/save", dict(form, url="http://example.test/"))[0])
        self.assertEqual(400, self.request("/save", dict(form, mode="password"))[0])

    def test_profile_cleanup_failure_preserves_owned_password_for_retry(self):
        self.vault.create.return_value = "owned-test-entry"
        account_id = self.accounts.save({"name": "测试", "mode": "password", "url": "https://example.test/",
                                         "username": "demo", "password": "test-only"})["id"]
        profile = self.accounts.root / "profiles" / account_id
        profile.mkdir(parents=True)
        with patch("settings_accounts.shutil.rmtree", side_effect=PermissionError("locked")):
            self.assertEqual(400, self.request("/delete", {"id": account_id})[0])
        self.vault.delete.assert_not_called()
        self.assertEqual("owned-test-entry", self.accounts.binding(account_id)["entry_id"])
        self.assertEqual(200, self.request("/delete", {"id": account_id})[0])
        self.vault.delete.assert_called_once_with("owned-test-entry")
        self.assertFalse(profile.exists())
        self.assertEqual([], self.accounts.list()["accounts"])

    def test_sms_and_linked_credentials_open_only_the_site(self):
        target = "https://example.test/login"
        sms = self.accounts.save({"name": "甲", "url": target, "mode": "sms"})["id"]
        self.vault.linked_username.return_value = "sample"
        entry = "a" * 32
        linked = self.accounts.link_existing("乙", target, entry)["id"]
        self.assertEqual(linked, self.accounts.link_existing("乙", target, entry)["id"])
        with self.assertRaisesRegex(ValueError, "其他网址"):
            self.accounts.link_existing("乙", "https://other.test", entry)
        row = next(a for a in self.accounts.list()["accounts"] if a["id"] == linked)
        self.assertTrue(row["external_credential"])
        self.assertNotIn(entry, json.dumps(row))
        form = dict(id=linked, name="乙", url=target, mode="password", username="sample")
        with self.assertRaisesRegex(ValueError, "原凭据库"):
            self.accounts.save(dict(form, password="must-not-write"))
        self.accounts.save(dict(form, name="关联乙"))
        with patch("settings_accounts._browser_executable", return_value="chrome"), \
             patch("settings_accounts.subprocess.Popen") as launch:
            launch.return_value.poll.return_value = 0
            for label, key in (("甲", sms), ("关联乙", linked)):
                opened = self.accounts.open_service({"service": label})
                self.assertEqual(key, opened["id"])
                argv = launch.call_args.args[0]
                self.assertEqual(target, argv[-1])
                self.assertNotIn("sample", argv)
                self.assertNotIn(entry, argv)
                profile = self.accounts.root / "profiles" / key
                self.assertIn("--user-data-dir=" + str(profile), argv)
                self.accounts.delete({"id": key})
                self.assertFalse(profile.exists())
        self.vault.create.assert_not_called()
        self.vault.update.assert_not_called()
        self.vault.delete.assert_not_called()

    def test_migrate_older_accounts_and_report_ambiguous_names(self):
        self.accounts.root.mkdir()
        with sqlite3.connect(self.accounts.root / "accounts.db") as db:
            db.execute("""CREATE TABLE accounts (id TEXT PRIMARY KEY,name TEXT,url TEXT,mode TEXT,
                          username TEXT,credential_ref TEXT,last_opened_at TEXT)""")
            db.execute("INSERT INTO accounts VALUES(?,?,?,?,?,?,?)",
                       ("a" * 32, "旧账号", "https://old.test", "password", "user", "owned", None))
        previous = self.accounts.list()["accounts"][0]
        self.assertFalse(previous["external_credential"])
        self.assertIsNone(previous["mcp_url"])
        self.accounts.save({"name": "旧账号", "url": "https://other.test", "mode": "sms"})
        with self.assertRaisesRegex(ValueError, "多个账号"):
            self.accounts.open_service({"service": "旧账号"})
        with self.assertRaisesRegex(ValueError, "未找到"):
            self.accounts.open_service({"service": "旧"})
        with self.assertRaisesRegex(ValueError, "ID 或"):
            self.accounts.open_service({"id": previous["id"], "service": "旧账号"})
        self.accounts.delete({"id": previous["id"]})
        self.vault.delete.assert_called_once_with("owned")
