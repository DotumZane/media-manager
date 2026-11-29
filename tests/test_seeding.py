"""Seeding: ratio, upload and seeding time for finished torrents, and the dashboard summary."""
import unittest

from helpers import configure, load_validator
from test_downloads import HASH, NOW, FakeQbit, torrent


def seeding_torrent(**overrides):
    return torrent(**dict({"progress": 1, "state": "uploading", "completion_on": NOW - 3600, "ratio": 0.4213,
                           "uploaded": 425_000_000, "upspeed": 153_600, "seeding_time": 3 * 3600}, **overrides))


class SeedingTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        self.qbit = FakeQbit(self)
        configure(self.mm, qbittorrent_url=self.qbit.url, qbittorrent_username="admin", qbittorrent_password="secret")

    def downloads(self):
        return self.mm.build_downloads(dict(self.mm.CONFIG), now=NOW)

    def test_seeding_torrent_shows_its_numbers(self):
        self.qbit.torrents = [seeding_torrent()]
        data = self.downloads()
        self.assertEqual(data["items"][0]["seeding"], {
            "ratio": 0.4213, "uploaded": 425_000_000, "upload_speed": 153_600, "seconds": 10800,
            "active": True, "client": "qBittorrent"})
        self.assertEqual(data["seeding"], {"count": 1, "upload_speed": 153_600, "uploaded": 425_000_000})

    def test_stopped_torrent_is_not_seeding(self):
        self.qbit.torrents = [seeding_torrent(state="stoppedUP", upspeed=0)]
        data = self.downloads()
        self.assertFalse(data["items"][0]["seeding"]["active"])
        self.assertEqual(data["seeding"]["count"], 0)

    def test_still_downloading_has_no_seeding(self):
        self.qbit.torrents = [torrent()]
        self.assertIsNone(self.downloads()["items"][0]["seeding"])

    def test_old_torrents_still_count_in_the_summary(self):
        old = seeding_torrent(hash="b" * 40, name="Old.Movie.2020", completion_on=NOW - 30 * 86400,
                              added_on=NOW - 31 * 86400)
        self.qbit.torrents = [seeding_torrent(), old]
        data = self.downloads()
        self.assertEqual(data["seeding"]["count"], 2)
        self.assertEqual(data["seeding"]["upload_speed"], 2 * 153_600)

    def test_missing_or_odd_numbers_are_zero(self):
        self.qbit.torrents = [seeding_torrent(ratio=-1, uploaded=None, upspeed="x")]
        seeding = self.downloads()["items"][0]["seeding"]
        self.assertEqual((seeding["ratio"], seeding["uploaded"], seeding["upload_speed"]), (0, 0, 0))

    def test_usenet_downloads_never_show_seeding(self):
        self.assertIsNone(self.mm.seeding_info(dict(self.mm.new_download(HASH), progress=1, client_state="uploading")))


if __name__ == "__main__":
    unittest.main()
