"""Radarr/Sonarr imports: retries, readable errors, quiet logging."""
import sqlite3
import unittest
from urllib.error import HTTPError, URLError

from helpers import FakeClock, lines, load_validator, run_threads_inline


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        self.clock = FakeClock(2_000_000.0).install(self.mm)
        run_threads_inline(self.mm)
        self.requests = []
        self.behaviour = {"Sonarr": "noroute", "Radarr": "ok"}
        self.mm.trigger_arr_import = self.fake_trigger
        for i in range(5):
            self.add_job(f"tv{i}", "TV", f"Show{i}")
        for i in range(2):
            self.add_job(f"mv{i}", "Movies", f"Movie{i}")

    def add_job(self, signature, category, name):
        folder = self.mm.QUARANTINE / "Pending" / category / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "f.mkv").write_text("x")
        self.mm.remember(signature, f"{category}/{name}", "APPROVED")
        self.mm.queue_import(signature, category, f"{category}/{name}", folder)

    def fake_trigger(self, category, destination):
        app = "Radarr" if category == "Movies" else "Sonarr"
        self.requests.append(app)
        mode = self.behaviour[app]
        if mode == "noroute":
            raise URLError(OSError(113, "No route to host"))
        if mode == "timeout":
            raise TimeoutError("timed out")
        if mode == "401":
            raise HTTPError("http://x", 401, "Unauthorized", {}, None)

    def round(self, minutes=5):
        self.clock.now += minutes * 60
        self.mm.process_pending_imports()

    def errors(self):
        return dict(self.mm.db.execute("SELECT signature, last_error FROM imports").fetchall())

    def retry_lines(self):
        return lines(self.mm, "IMPORT RETRY")

    def test_unreachable_app_is_asked_once_per_round(self):
        self.mm.process_pending_imports()
        self.assertEqual(self.requests.count("Sonarr"), 1)
        self.assertEqual(self.requests.count("Radarr"), 2, "other apps still get their imports")

    def test_each_stuck_download_shows_the_reason(self):
        self.mm.process_pending_imports()
        errors = self.errors()
        for i in range(5):
            self.assertEqual(errors[f"tv{i}"], "Sonarr: could not connect (no route to host)")
        self.assertIsNone(errors["mv0"])
        item = next(i for i in self.mm.get_media_history(50, 0, "")["items"] if i["job"] == "TV/Show0")
        self.assertEqual(item["import_error"], "Sonarr: could not connect (no route to host)")

    def test_one_log_line_per_round_then_hourly(self):
        self.mm.process_pending_imports()
        self.assertEqual(self.retry_lines(), [
            "IMPORT RETRY: 5 downloads waiting. Sonarr: could not connect (no route to host). "
            "Trying again every 5 minutes."
        ])
        for _ in range(6):
            self.round()
        self.assertEqual(len(self.retry_lines()), 1)
        self.round(60)
        self.assertEqual(len(self.retry_lines()), 2)

    def test_new_reason_is_logged_immediately(self):
        self.mm.process_pending_imports()
        self.behaviour["Sonarr"] = "timeout"
        self.round()
        self.assertTrue(self.retry_lines()[-1].endswith("Sonarr: no answer within 20 seconds. Trying again every 5 minutes."))

    def test_recovery_is_logged_and_rows_queue(self):
        self.mm.process_pending_imports()
        self.behaviour["Sonarr"] = "ok"
        self.round()
        self.assertEqual(self.mm.LOGGED[-1], "IMPORT RESUMED: Sonarr is accepting imports again.")
        states = dict(self.mm.db.execute("SELECT signature, state FROM imports").fetchall())
        self.assertTrue(all(states[f"tv{i}"] == "QUEUED" for i in range(5)))

    def test_rejected_api_key_is_readable(self):
        self.behaviour["Sonarr"] = "401"
        self.mm.process_pending_imports()
        self.assertIn("Sonarr: the API key was rejected", self.retry_lines()[0])

    def test_import_complete_when_pending_folder_empties(self):
        self.behaviour["Sonarr"] = "ok"
        self.mm.process_pending_imports()
        for i in range(5):
            (self.mm.QUARANTINE / "Pending" / "TV" / f"Show{i}" / "f.mkv").unlink()
        self.round()
        states = dict(self.mm.db.execute("SELECT signature, state FROM imports").fetchall())
        self.assertTrue(all(states[f"tv{i}"] == "IMPORTED" for i in range(5)))
        self.assertEqual(len(lines(self.mm, "IMPORT COMPLETE")), 5)

    def test_older_database_gets_last_error_column(self):
        db_path = self.mm.TMP / "old.db"
        old = sqlite3.connect(db_path)
        old.execute("CREATE TABLE imports (signature TEXT PRIMARY KEY, category TEXT NOT NULL, job TEXT NOT NULL,"
                    " destination TEXT NOT NULL, state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,"
                    " last_attempt REAL NOT NULL DEFAULT 0)")
        old.commit()
        old.close()
        (self.mm.STATE / "validator.db").unlink()
        (db_path).rename(self.mm.STATE / "validator.db")
        upgraded = load_validator(self, STATE_DIR=str(self.mm.STATE))
        columns = {row[1] for row in upgraded.db.execute("PRAGMA table_info(imports)")}
        self.assertIn("last_error", columns)


if __name__ == "__main__":
    unittest.main()
