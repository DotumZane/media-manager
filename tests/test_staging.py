"""One download, one entry; Pending folders never collide."""
import os
import time
import unittest

from helpers import FakeClamd, add_download, configure, load_validator


class StagingTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        self.clamd = FakeClamd(self, "ok")
        configure(self.mm, clamav_host="127.0.0.1", clamav_port=self.clamd.port, settle_seconds=0)
        self.mm.ffprobe_video = lambda path: (True, "valid video stream")

    def process(self, category, name):
        self.mm.process_job(category, self.mm.INPUT / category / name)

    def counts(self):
        jobs = self.mm.db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        imports = self.mm.db.execute("SELECT COUNT(*) FROM imports").fetchone()[0]
        return jobs, imports

    def touch(self, folder):
        later = time.time() - 60
        for path in folder.iterdir():
            os.utime(path, (later, later))

    def test_approved_download_is_not_queued_again_when_files_change(self):
        folder = add_download(self.mm, "TV", "American.Dad.S18.COMPLETE", files=("e1.mkv", "e2.mkv"))
        self.process("TV", "American.Dad.S18.COMPLETE")
        self.touch(folder)  # e.g. qBittorrent re-checked the files
        self.process("TV", "American.Dad.S18.COMPLETE")
        self.touch(folder)
        self.process("TV", "American.Dad.S18.COMPLETE")
        self.assertEqual(self.counts(), (1, 1))

    def test_rejected_download_is_checked_again_after_a_fix(self):
        folder = add_download(self.mm, "Movies", "Packed.Movie", files=("movie.mkv", "movie.rar"))
        self.process("Movies", "Packed.Movie")
        (folder / "movie.rar").unlink()
        self.touch(folder)
        self.process("Movies", "Packed.Movie")
        results = [r[0] for r in self.mm.db.execute("SELECT result FROM jobs ORDER BY timestamp")]
        self.assertEqual(results, ["REJECTED", "APPROVED"])

    def test_names_that_clean_up_the_same_get_their_own_folders(self):
        add_download(self.mm, "TV", "Show [TGx]", files=("a.mkv",))
        add_download(self.mm, "TV", "Show (TGx)", files=("b.mkv",))
        self.process("TV", "Show [TGx]")
        self.process("TV", "Show (TGx)")
        pending = self.mm.QUARANTINE / "Pending" / "TV"
        self.assertTrue((pending / "Show _TGx_" / "a.mkv").exists(), "first download kept")
        self.assertTrue((pending / "Show _TGx_-2" / "b.mkv").exists(), "second gets its own folder")
        destinations = {r[0] for r in self.mm.db.execute("SELECT destination FROM imports")}
        self.assertEqual(len(destinations), 2)

    def test_untracked_leftover_folder_is_replaced(self):
        leftover = self.mm.QUARANTINE / "Pending" / "Movies" / "Old.Movie"
        leftover.mkdir(parents=True)
        (leftover / "stale.mkv").write_text("x")
        add_download(self.mm, "Movies", "Old.Movie", files=("new.mkv",))
        self.process("Movies", "Old.Movie")
        self.assertEqual(sorted(p.name for p in leftover.iterdir()), ["new.mkv"])

    def test_existing_duplicates_are_merged_keeping_the_imported_one(self):
        db = self.mm.db
        for sig, ts, state in (("a", "2026-11-27T09:00", "QUEUED"), ("b", "2026-11-27T10:00", "IMPORTED"),
                               ("c", "2026-11-27T11:00", "QUEUED")):
            db.execute("INSERT INTO jobs VALUES (?,?,?,?)", (sig, "TV/American.Dad.S18", "APPROVED", ts))
            db.execute("INSERT INTO imports (signature, category, job, destination, state) VALUES (?,?,?,?,?)",
                       (sig, "TV", "TV/American.Dad.S18", "/q/Pending/TV/American.Dad.S18", state))
        db.execute("INSERT INTO jobs VALUES ('r', 'TV/Other', 'REJECTED', '2026-11-27T09:00')")
        db.commit()
        self.assertEqual(self.mm.dedupe_jobs(), 2)
        self.assertEqual([r[0] for r in db.execute("SELECT signature FROM jobs WHERE job='TV/American.Dad.S18'")], ["b"])
        self.assertEqual(db.execute("SELECT COUNT(*) FROM imports").fetchone()[0], 1)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM jobs WHERE job='TV/Other'").fetchone()[0], 1)
        self.assertEqual(self.mm.dedupe_jobs(), 0)


if __name__ == "__main__":
    unittest.main()
