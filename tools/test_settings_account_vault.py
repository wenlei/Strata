"""Exercise local-secrets protocol and ownership without opening a user's vault."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from settings_account_vault import AccountVault, VaultError, HANDSHAKE_TIMEOUT, OPERATION_TIMEOUT


# Match the vault's append-only create operation and its metadata-only reads.
FAKE = """
import json, os, sys, time, uuid
from pathlib import Path

state = Path(os.environ['FAKE_STATE'])
entries = json.loads(state.read_text())
initialized = False
for line in sys.stdin:
    req = json.loads(line)
    method = req['method']
    if method == 'initialize':
        if os.environ.get('FAKE_STALL') == 'handshake':
            time.sleep(5)
        body = {'protocolVersion': '2024-11-05', 'capabilities': {}}
    elif method == 'notifications/initialized':
        initialized = True
        continue
    else:
        assert initialized and method == 'tools/call'
        tool, args = req['params']['name'], req['params']['arguments']
        record = entries.get(args.get('entry_id'))
        if tool == 'secrets_save':
            if args['platform'] == 'fail':
                payload = {'ok': False, 'error': {'code': 'validation_error', 'message': str(args)}}
                print(json.dumps({'jsonrpc':'2.0','id':req['id'],
                                  'result':{'structuredContent': {'result': payload}}}), flush=True)
                continue
            key = uuid.uuid4().hex
            record = entries[key] = dict(args, id=key)
        elif tool == 'secrets_get':
            assert args['include_password'] is False
        elif tool == 'secrets_update' and record is not None:
            record.update(args['updates'])
        elif tool == 'secrets_delete' and record is not None:
            assert args['confirm']
            del entries[record['id']]
        if record is None:
            payload = {'ok': False, 'error': {'code':'entry_not_found', 'message':'private detail'}}
        else:
            payload = {'ok': True, 'credential': {k:v for k,v in record.items() if k != 'password'}}
        state.write_text(json.dumps(entries))
        if os.environ.get('FAKE_STALL') == 'after-save' and tool == 'secrets_save':
            time.sleep(5)
        body = {'structuredContent': {'result': payload}}
    print(json.dumps({'jsonrpc':'2.0','id':req['id'],'result':body}), flush=True)
"""


class VaultTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.vault = AccountVault(self.workspace)
        self.state = self.root / "state.json"
        self.other = {
            "id": "foreign", "platform": "Example", "username": "alice", "password": "untouched",
            "url": "https://example.test", "access_type": "web", "tags": [],
        }
        self.state.write_text(json.dumps({"foreign": self.other}))
        server = self.root / "fake.py"
        server.write_text(FAKE, encoding="utf-8")
        self.config = self.root / "trusted.json"
        self.config.write_text(json.dumps({"mcpServers": {"local-secrets": {
            "command": sys.executable, "args": ["-u", str(server)], "env": {"FAKE_STATE": str(self.state)},
        }}}), encoding="utf-8")
        environment = patch.dict(os.environ, STRATA_SECRETS_MCP_CONFIG=str(self.config))
        environment.start()
        self.addCleanup(environment.stop)

    def records(self):
        return json.loads(self.state.read_text())

    def test_crud_preserves_colliding_credentials_and_omitted_password(self):
        key = self.vault.create("Example", self.other["url"], "alice", "initial")
        self.assertNotEqual(key, "foreign")
        self.assertEqual(self.records()["foreign"], self.other)
        self.assertEqual(self.records()[key]["access_type"], "web")
        reopened = AccountVault(self.workspace)
        reopened.update(key, "new name", self.other["url"], "new user", None)
        self.assertEqual(self.records()[key]["password"], "initial")
        reopened.update(key, "new name", self.other["url"], "new user", "rotated")
        self.assertEqual(self.records()[key]["password"], "rotated")
        reopened.delete(key)
        reopened.delete(key)
        self.assertEqual(self.records(), {"foreign": self.other})

    def test_cannot_modify_unowned_or_other_workspaces_entries(self):
        with self.assertRaises(VaultError):
            self.vault.update("foreign", "change", self.other["url"], "x", "changed")
        with self.assertRaises(VaultError):
            self.vault.delete("foreign")
        key = self.vault.create("owned", "https://example.test", "who", "test")
        with self.assertRaises(VaultError):
            AccountVault(self.root / "other").delete(key)
        self.assertEqual(self.records()["foreign"], self.other)
        self.assertIn(key, self.records())

    def test_link_reads_exact_entry_only_as_metadata(self):
        self.assertEqual(self.vault.linked_username("foreign", "Example"), "alice")
        with self.assertRaises(VaultError):
            self.vault.linked_username("foreign", "Other")
        with self.assertRaises(VaultError):
            self.vault.linked_username("missing", "Example")
        self.assertEqual(self.records(), {"foreign": self.other})

    def test_creation_failure_redacts_mcp_error(self):
        with self.assertRaises(VaultError) as error:
            self.vault.create("fail", "https://example.test", "private-login", "test-only-password")
        self.assertNotIn("test-only-password", str(error.exception))
        self.assertNotIn("private-login", str(error.exception))
        self.assertEqual(self.records(), {"foreign": self.other})

    def test_missing_trusted_config_ignores_workspace_commands(self):
        self.config.replace(self.workspace / "mcp.json")
        with self.assertRaisesRegex(VaultError, "STRATA_SECRETS_MCP_CONFIG"):
            self.vault.create("Example", self.other["url"], "alice", "test")
        self.assertEqual(self.records(), {"foreign": self.other})

    def test_each_request_has_its_own_deadline(self):
        key = self.vault.create("Example", self.other["url"], "alice", "dummy")
        with patch("settings_account_vault.threading.Timer", wraps=threading.Timer) as timers:
            self.vault.update(key, "renamed", self.other["url"], "alice", None)
        self.assertEqual([c.args[0] for c in timers.call_args_list],
                         [HANDSHAKE_TIMEOUT, OPERATION_TIMEOUT, OPERATION_TIMEOUT])

    def test_stalled_handshake_wakes_reader_and_reports_connection_timeout(self):
        with patch.dict(os.environ, FAKE_STALL="handshake"), patch("settings_account_vault.HANDSHAKE_TIMEOUT", 0.2):
            with self.assertRaisesRegex(VaultError, "握手超时"):
                self.vault.create("Example", self.other["url"], "alice", "dummy")
        self.assertEqual(self.records(), {"foreign": self.other})

    def test_timed_out_write_is_not_replayed(self):
        with patch.dict(os.environ, FAKE_STALL="after-save"), patch("settings_account_vault.OPERATION_TIMEOUT", 0.3):
            with self.assertRaisesRegex(VaultError, "操作超时，结果尚未确认"):
                self.vault.create("Example", self.other["url"], "alice", "dummy")
        self.assertEqual(len(self.records()), 2)
