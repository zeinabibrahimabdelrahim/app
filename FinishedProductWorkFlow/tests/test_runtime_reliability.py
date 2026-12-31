import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import db
import main


class RuntimeReliabilityTests(unittest.TestCase):
    def test_wait_for_port_accepts_pyinstaller_child_pid(self):
        class LauncherProcess:
            pid = 1234

            def poll(self):
                return None

        with tempfile.TemporaryDirectory() as temp_dir:
            port_file = os.path.join(temp_dir, "runtime.port")
            with open(port_file, "w", encoding="utf-8") as file:
                json.dump({"pid": 5678, "port": 43210}, file)
            self.assertEqual(main._wait_for_port(port_file, LauncherProcess(), temp_dir), 43210)

    def test_concurrent_sessions_commit_all_database_writes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = os.path.join(temp_dir, "test.db")
            conn = db.new_conn(db_path)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("CREATE TABLE writes(value INTEGER NOT NULL)")
            conn.close()

            start = threading.Barrier(4)
            errors = []

            def write_batch(offset):
                conn = db.new_conn(db_path)
                try:
                    start.wait(timeout=5)
                    for value in range(offset, offset + 20):
                        with db.tx(conn):
                            conn.execute("INSERT INTO writes(value) VALUES(?)", (value,))
                except Exception as ex:
                    errors.append(ex)
                finally:
                    conn.close()

            workers = [
                threading.Thread(target=write_batch, args=(batch * 20,))
                for batch in range(4)
            ]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join(timeout=20)

            self.assertFalse(any(worker.is_alive() for worker in workers))
            self.assertFalse(errors)
            conn = db.new_conn(db_path)
            try:
                count = conn.execute("SELECT COUNT(*) FROM writes").fetchone()[0]
                self.assertEqual(count, 80)
            finally:
                conn.close()

    def test_wal_keeper_connection_can_be_used_by_its_worker_thread(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = os.path.join(temp_dir, "test.db")
            errors = []

            def exercise_keeper(path, conn, stop_event, *args, **kwargs):
                try:
                    conn.execute("COMMIT")
                    conn.execute("BEGIN")
                    conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
                except Exception as ex:
                    errors.append(ex)
                finally:
                    stop_event.set()

            with mock.patch.object(db, "_wal_keeper_loop", side_effect=exercise_keeper):
                conn, stop_event = db.start_wal_keeper(db_path)

            try:
                stop_event.wait(2)
                self.assertFalse(errors)
            finally:
                stop_event.set()
                conn.close()
                db._KEEPERS.pop(os.path.normcase(os.path.abspath(db_path)), None)

    def test_multiple_windows_get_distinct_browser_profile_locks(self):
        with tempfile.TemporaryDirectory() as data_dir:
            script = (
                "import sys,time; "
                f"sys.path.insert(0, {os.path.join(ROOT, 'src')!r}); "
                "import main; "
                "path, lock = main._lock_ui_profile(sys.argv[1]); "
                "print(path, flush=True); time.sleep(20); lock.close()"
            )
            first = subprocess.Popen(
                [sys.executable, "-c", script, data_dir],
                cwd=ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            second_lock = None
            try:
                first_path = first.stdout.readline().strip()
                self.assertTrue(first_path, first.stderr.read() if first.poll() is not None else "")
                second_path, second_lock = main._lock_ui_profile(data_dir)
                self.assertNotEqual(first_path, second_path)
                self.assertIsNotNone(second_lock)
            finally:
                if second_lock is not None:
                    second_lock.close()
                first.terminate()
                first.communicate(timeout=5)


if __name__ == "__main__":
    unittest.main()
