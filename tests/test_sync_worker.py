import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import sync_worker


class WorkerCoalescingTests(unittest.TestCase):
    def test_local_write_causes_only_one_bounded_follow_up(self):
        with patch.object(sync_worker, "run_sync", return_value=True) as run_sync, patch.object(
            sync_worker, "read_fingerprint", side_effect=["after-first", "after-follow-up"]
        ):
            ok, fingerprint = sync_worker.run_coalesced("test-trigger", "before")

        self.assertTrue(ok)
        self.assertEqual(fingerprint, "after-follow-up")
        self.assertEqual(run_sync.call_count, 2)
        self.assertEqual(run_sync.call_args_list[1].args, ("single coalesced follow-up",))

    def test_no_local_db_change_does_not_run_follow_up(self):
        with patch.object(sync_worker, "run_sync", return_value=True) as run_sync, patch.object(
            sync_worker, "read_fingerprint", return_value="unchanged"
        ):
            ok, fingerprint = sync_worker.run_coalesced("test-trigger", "unchanged")

        self.assertTrue(ok)
        self.assertEqual(fingerprint, "unchanged")
        run_sync.assert_called_once_with("test-trigger")

    def test_failed_first_run_does_not_run_follow_up(self):
        with patch.object(sync_worker, "run_sync", return_value=False) as run_sync, patch.object(
            sync_worker, "read_fingerprint"
        ) as read_fingerprint:
            ok, fingerprint = sync_worker.run_coalesced("test-trigger", "before")

        self.assertFalse(ok)
        self.assertEqual(fingerprint, "before")
        run_sync.assert_called_once_with("test-trigger")
        read_fingerprint.assert_not_called()


class ReadOnlyDatabaseTests(unittest.TestCase):
    def test_fingerprint_opens_database_read_only(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = os.path.join(directory, "db.sqlite3")
            connection = sqlite3.connect(db_path)
            connection.execute(
                "CREATE TABLE ciphers (uuid TEXT PRIMARY KEY, updated_at TEXT, deleted_at TEXT)"
            )
            connection.execute(
                "INSERT INTO ciphers (uuid, updated_at, deleted_at) VALUES (?, ?, ?)",
                ("cipher-1", "2026-12-07T00:00:00Z", None),
            )
            connection.commit()
            connection.close()

            with patch.object(sync_worker, "DB_PATH", db_path):
                fingerprint = sync_worker.read_fingerprint()

            self.assertEqual(len(fingerprint), 64)
            readonly = sqlite3.connect("file:" + db_path + "?mode=ro", uri=True)
            try:
                with self.assertRaises(sqlite3.OperationalError):
                    readonly.execute("UPDATE ciphers SET updated_at='changed'")
            finally:
                readonly.close()


if __name__ == "__main__":
    unittest.main()
