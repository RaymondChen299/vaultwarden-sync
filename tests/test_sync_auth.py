import json
import os
import stat
import tempfile
import unittest
from unittest.mock import patch

# Isolate import-time state/lock files from the developer or CI environment.
_TEST_STATE = tempfile.TemporaryDirectory()
os.environ["VAULTWARDEN_SYNC_STATE_DIR"] = _TEST_STATE.name
os.environ.update({
    "CLOUD_SERVER": "https://vault.bitwarden.com",
    "CLOUD_ACCOUNT": "cloud@example.test",
    "CLOUD_CLIENT_ID": "cloud-client",
    "CLOUD_CLIENT_SECRET": "cloud-secret",
    "CLOUD_PASSWORD": "cloud-master-password",
    "LOCAL_SERVER": "https://vaultwarden.example.test",
    "LOCAL_ACCOUNT": "local@example.test",
    "LOCAL_CLIENT_ID": "local-client",
    "LOCAL_CLIENT_SECRET": "local-secret",
    "LOCAL_PASSWORD": "local-master-password",
})

import sync


def fake_bw_call(args, env, stdin=None, check=True):
    command = args[1]
    profile = env["BITWARDENCLI_APPDATA_DIR"]
    os.makedirs(profile, mode=0o700, exist_ok=True)
    state_path = os.path.join(profile, "fake-cli-state.json")
    if os.path.exists(state_path):
        with open(state_path, encoding="utf-8") as source:
            state = json.load(source)
    else:
        state = {
            "serverUrl": "",
            "userEmail": None,
            "status": "unauthenticated",
            "login_calls": 0,
            "unlock_calls": 0,
            "sync_calls": 0,
            "lock_calls": 0,
        }

    def save():
        with open(state_path, "w", encoding="utf-8") as target:
            json.dump(state, target)
        os.chmod(state_path, 0o600)

    def record_secret_exposure():
        state.setdefault("master_password_commands", [])
        if "BW_PASSWORD" in env:
            state["master_password_commands"].append(command)
        state.setdefault("other_account_secret_commands", [])
        other_prefix = "LOCAL_" if profile.endswith("/cloud") else "CLOUD_"
        if any(key.startswith(other_prefix) and ("PASSWORD" in key or "CLIENT_SECRET" in key) for key in env):
            state["other_account_secret_commands"].append(command)

    record_secret_exposure()
    if command == "status":
        result = dict(state)
        result["status"] = "unlocked" if env.get("BW_SESSION") else state["status"]
        return json.dumps(result)
    if command == "config":
        state["serverUrl"] = args[3]
        save()
        return ""
    if command == "login":
        state["login_calls"] += 1
        state["userEmail"] = args[2]
        state["status"] = "locked"
        save()
        return "opaque-access-token"
    if command == "unlock":
        state["unlock_calls"] += 1
        state["unlock_received_master_password"] = env.get("BW_PASSWORD") == "cloud-master-password"
        save()
        return "process-only-session-key"
    if command == "sync":
        state["sync_calls"] += 1
        state["sync_received_master_password"] = "BW_PASSWORD" in env or "CLOUD_PASSWORD" in env or "LOCAL_PASSWORD" in env
        save()
        return ""
    if command == "lock":
        state["lock_calls"] += 1
        state["status"] = "locked"
        save()
        return ""
    raise AssertionError("Unexpected Bitwarden CLI command: " + command)


class PersistentProfileTests(unittest.TestCase):
    def setUp(self):
        self.state_dir = tempfile.TemporaryDirectory()
        self.state_dir_patcher = patch.object(sync, "D", self.state_dir.name)
        self.state_dir_patcher.start()
        self.addCleanup(self.state_dir_patcher.stop)
        self.addCleanup(self.state_dir.cleanup)

    def test_login_device_profile_is_reused_but_unlock_is_per_run(self):
        profile = os.path.join(self.state_dir.name, "cli-profiles", "cloud")
        with patch.object(sync, "call", side_effect=fake_bw_call):
            first_run = sync.Side("cloud", "SOURCE")
            first_run.login()
            first_session = first_run.s
            first_run.lock()

            second_run = sync.Side("cloud", "SOURCE")
            second_run.login()
            second_session = second_run.s
            second_run.lock()

        with open(os.path.join(profile, "fake-cli-state.json"), encoding="utf-8") as source:
            state = json.load(source)

        self.assertEqual(state["login_calls"], 1)
        self.assertEqual(state["unlock_calls"], 2)
        self.assertEqual(state["sync_calls"], 2)
        self.assertEqual(state["lock_calls"], 2)
        self.assertEqual(state["master_password_commands"], ["unlock", "unlock"])
        self.assertEqual(state["other_account_secret_commands"], [])
        self.assertTrue(state["unlock_received_master_password"])
        self.assertFalse(state["sync_received_master_password"])
        self.assertNotEqual(first_session, "")
        self.assertNotEqual(second_session, "")
        self.assertEqual(stat.S_IMODE(os.stat(profile).st_mode), 0o700)

    def test_profile_identity_mismatch_fails_closed(self):
        profile = os.path.join(self.state_dir.name, "cli-profiles", "cloud")
        with patch.object(sync, "call", side_effect=fake_bw_call):
            first_run = sync.Side("cloud", "SOURCE")
            first_run.login()
            first_run.lock()

            state_path = os.path.join(profile, "fake-cli-state.json")
            with open(state_path, encoding="utf-8") as source:
                state = json.load(source)
            state["userEmail"] = "unexpected@example.test"
            with open(state_path, "w", encoding="utf-8") as target:
                json.dump(state, target)

            next_run = sync.Side("cloud", "SOURCE")
            with self.assertRaisesRegex(RuntimeError, "account identity mismatch"):
                next_run.login()

            with open(state_path, encoding="utf-8") as source:
                after = json.load(source)
            self.assertEqual(after["login_calls"], 1)
            self.assertEqual(after["unlock_calls"], 1)


if __name__ == "__main__":
    unittest.main()
