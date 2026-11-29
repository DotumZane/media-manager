"""Scanning: ClamAV outcomes, retries, and the Test ClamAV button."""
import unittest

from helpers import FakeClamd, add_download, closed_port, configure, lines, load_validator


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)

    def use_clamd(self, port, **extra):
        configure(self.mm, clamav_host="127.0.0.1", clamav_port=port, settle_seconds=0, **extra)

    def jobs(self):
        return dict(self.mm.db.execute("SELECT job, result FROM jobs").fetchall())

    def test_clamav_down_retries_instead_of_rejecting(self):
        self.use_clamd(closed_port())
        add_download(self.mm, "Movies", "Some.Movie")
        for _ in range(3):
            self.mm.process_job("Movies", self.mm.INPUT / "Movies" / "Some.Movie")
        self.assertEqual(self.jobs(), {}, "a ClamAV outage must not record a verdict")
        self.assertEqual(len(lines(self.mm, "SCAN RETRY")), 1, "retries are logged once, not every cycle")
        self.assertEqual(len(lines(self.mm, "Checking")), 1)
        self.assertEqual(lines(self.mm, "REJECTED"), [])
        self.assertIn("clamav", self.mm.PROBLEMS)

    def test_clamav_error_reply_retries(self):
        clamd = FakeClamd(self, "error")
        self.use_clamd(clamd.port)
        add_download(self.mm, "TV", "Show.S01E01")
        self.mm.process_job("TV", self.mm.INPUT / "TV" / "Show.S01E01")
        self.assertEqual(self.jobs(), {})
        self.assertEqual(len(lines(self.mm, "SCAN RETRY")), 1)

    def test_timeout_retries(self):
        clamd = FakeClamd(self, "hang")
        self.use_clamd(clamd.port)
        self.mm.CLAMAV_TIMEOUT = 1  # below the settings minimum, to keep the test fast
        add_download(self.mm, "Movies", "Slow.Movie")
        self.mm.process_job("Movies", self.mm.INPUT / "Movies" / "Slow.Movie")
        self.assertEqual(self.jobs(), {})
        self.assertIn("did not finish within 1 seconds", lines(self.mm, "SCAN RETRY")[0])

    def test_infected_file_is_rejected_with_report(self):
        clamd = FakeClamd(self, "infected")
        self.use_clamd(clamd.port)
        add_download(self.mm, "Movies", "Bad.Movie")
        self.mm.process_job("Movies", self.mm.INPUT / "Movies" / "Bad.Movie")
        self.assertEqual(self.jobs(), {"Movies/Bad.Movie": "REJECTED"})
        self.assertIn("MALWARE DETECTED", lines(self.mm, "REJECTED")[0])
        self.assertTrue(list((self.mm.QUARANTINE / "Rejected").glob("*.txt")))

    def test_scan_limits_rejection_explains_itself(self):
        clamd = FakeClamd(self, "limits")
        self.use_clamd(clamd.port)
        add_download(self.mm, "Movies", "Huge.Movie")
        self.mm.process_job("Movies", self.mm.INPUT / "Movies" / "Huge.Movie")
        self.assertEqual(self.jobs(), {"Movies/Huge.Movie": "REJECTED"})
        self.assertIn("raise MaxFileSize and MaxScanSize", lines(self.mm, "REJECTED")[0])

    def test_scan_path_sent_to_clamav(self):
        clamd = FakeClamd(self, "ok")
        self.use_clamd(clamd.port, clamav_scan_root="/scan")
        add_download(self.mm, "TV", "Show.S01E02", files=("ep.mkv",))
        self.mm.ffprobe_video = lambda path: (True, "valid video stream")
        self.mm.process_job("TV", self.mm.INPUT / "TV" / "Show.S01E02")
        self.assertEqual(clamd.scanned, ["/scan/TV/Show.S01E02/ep.mkv"])

    def test_clean_download_is_staged_and_queued(self):
        clamd = FakeClamd(self, "ok")
        self.use_clamd(clamd.port)
        add_download(self.mm, "Movies", "Good.Movie", files=("movie.mkv", "sample.mkv"))
        self.mm.ffprobe_video = lambda path: (True, "valid video stream")
        self.mm.process_job("Movies", self.mm.INPUT / "Movies" / "Good.Movie")
        self.assertEqual(self.jobs(), {"Movies/Good.Movie": "APPROVED"})
        staged = self.mm.QUARANTINE / "Pending" / "Movies" / "Good.Movie" / "movie.mkv"
        self.assertTrue(staged.exists())
        self.assertEqual(staged.stat().st_ino, (self.mm.INPUT / "Movies/Good.Movie/movie.mkv").stat().st_ino,
                         "approved files are hardlinked, not copied")
        state = self.mm.db.execute("SELECT state FROM imports").fetchone()[0]
        self.assertEqual(state, "PENDING")
        self.assertNotIn("clamav", self.mm.PROBLEMS)

    def test_risky_files_are_rejected(self):
        clamd = FakeClamd(self, "ok")
        self.use_clamd(clamd.port)
        add_download(self.mm, "Movies", "Packed.Movie", files=("movie.mkv", "movie.rar"))
        self.mm.process_job("Movies", self.mm.INPUT / "Movies" / "Packed.Movie")
        self.assertEqual(self.jobs(), {"Movies/Packed.Movie": "REJECTED"})
        self.assertIn("Risky extra file(s)", lines(self.mm, "REJECTED")[0])

    def test_already_processed_download_is_skipped(self):
        clamd = FakeClamd(self, "infected")
        self.use_clamd(clamd.port)
        add_download(self.mm, "Movies", "Once.Movie")
        for _ in range(2):
            self.mm.process_job("Movies", self.mm.INPUT / "Movies" / "Once.Movie")
        self.assertEqual(len(clamd.scanned), 1)


class TestClamAVButton(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)

    def test_working_server_responds(self):
        clamd = FakeClamd(self)
        result = self.mm.test_clamav_connection({"clamav_host": "127.0.0.1", "clamav_port": clamd.port})
        self.assertEqual(result, {"ok": True, "message": "ClamAV is responding."})

    def test_nothing_listening(self):
        result = self.mm.test_clamav_connection({"clamav_host": "127.0.0.1", "clamav_port": closed_port()})
        self.assertFalse(result["ok"])
        self.assertIn("Could not reach ClamAV", result["message"])


if __name__ == "__main__":
    unittest.main()
