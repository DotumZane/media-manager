"""Downloads the client is still working on aren't checked, even if their files stopped changing."""
import os
import time
import unittest

from helpers import FakeClamd, add_download, closed_port, configure, load_validator
from test_downloads import FakeQbit, torrent

NAME = "Klaus (2019) [WEBRip] [1080p]"


class StillDownloadingTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        self.clamd = FakeClamd(self, "ok")
        self.qbit = FakeQbit(self)
        configure(self.mm, clamav_host="127.0.0.1", clamav_port=self.clamd.port, settle_seconds=0,
                  qbittorrent_url=self.qbit.url, qbittorrent_username="admin", qbittorrent_password="secret")
        self.mm.ffprobe_video = lambda path: (True, "valid video stream")

    def jobs(self):
        return dict(self.mm.db.execute("SELECT job, result FROM jobs").fetchall())

    def scan(self):
        busy = self.mm.downloads_in_progress(dict(self.mm.CONFIG))
        self.mm.scan_category("Movies", busy)
        return busy

    def test_stalled_torrent_is_not_checked_until_it_finishes(self):
        add_download(self.mm, "Movies", NAME)  # files unchanged for an hour
        self.qbit.torrents = [torrent(name=NAME, progress=0.035, state="stalledDL")]
        self.assertEqual(self.scan(), ({NAME.lower()}, True))
        self.assertEqual(self.jobs(), {})
        self.assertEqual(self.clamd.scanned, [])
        self.qbit.torrents = [torrent(name=NAME, progress=1, state="stalledUP")]
        self.scan()
        self.assertEqual(self.jobs(), {f"Movies/{NAME}": "APPROVED"})

    def test_finished_but_still_being_moved_or_unpacked_waits(self):
        add_download(self.mm, "Movies", NAME)
        self.qbit.torrents = [torrent(name=NAME, progress=1, state="moving")]
        self.scan()
        self.assertEqual(self.jobs(), {})

    def test_single_file_torrent_matches_by_file_name(self):
        path = self.mm.INPUT / "Movies" / "Some.Movie.2026.1080p.mkv"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * 16)
        os.utime(path, (time.time() - 3600,) * 2)
        self.qbit.torrents = [torrent(name="Some.Movie.2026.1080p.mkv", progress=0.5)]
        self.scan()
        self.assertEqual(self.jobs(), {})

    def test_incomplete_file_extension_waits_without_a_client(self):
        configure(self.mm, **dict(self.mm.CONFIG, qbittorrent_url=""))
        add_download(self.mm, "Movies", NAME, files=("movie.mkv.!qB",))
        self.scan()
        self.assertEqual(self.jobs(), {})

    def test_unreachable_client_waits_longer(self):
        configure(self.mm, **dict(self.mm.CONFIG, qbittorrent_url=f"http://127.0.0.1:{closed_port()}"))
        add_download(self.mm, "Movies", "Recent.Movie", age_seconds=600)
        add_download(self.mm, "Movies", "Old.Movie", age_seconds=3600)
        names, answered = self.scan()
        self.assertFalse(answered)
        self.assertEqual(self.jobs(), {"Movies/Old.Movie": "APPROVED"})

    def test_other_downloads_still_go_through(self):
        add_download(self.mm, "Movies", "Done.Movie")
        add_download(self.mm, "Movies", NAME)
        self.qbit.torrents = [torrent(name=NAME, progress=0.2), torrent(hash="b" * 40, name="Done.Movie", progress=1)]
        self.scan()
        self.assertEqual(self.jobs(), {"Movies/Done.Movie": "APPROVED"})


if __name__ == "__main__":
    unittest.main()
