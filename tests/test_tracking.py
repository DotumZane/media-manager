"""Download history, the background tracker, Plex and stage notifications."""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from helpers import configure, load_validator, run_threads_inline
from test_downloads import HASH, NOW, FakeArrQueue, FakeQbit, serve, sonarr_record, torrent


class FakePlex:
    def __init__(self, test, token="plex-token"):
        self.shows = {}      # title -> {(season, episode), ...}
        self.movies = []     # [(title, year)]
        self.searches = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.headers.get("X-Plex-Token") != token:
                    return self.reply(401, {})
                url = urlsplit(self.path)
                if url.path == "/library/sections":
                    return self.reply(200, {"MediaContainer": {"Directory": [{"title": "Movies"}, {"title": "TV Shows"}]}})
                if url.path == "/hubs/search":
                    outer.searches += 1
                    query = parse_qs(url.query)["query"][0].lower()
                    metadata = [{"type": "movie", "title": t, "year": y} for t, y in outer.movies if query in t.lower()]
                    metadata += [{"type": "show", "title": t, "ratingKey": str(i)}
                                 for i, t in enumerate(outer.shows) if query.replace("!", "") in t.lower().replace("!", "")]
                    return self.reply(200, {"MediaContainer": {"Hub": [{"Metadata": metadata}]}})
                if url.path.startswith("/library/metadata/") and url.path.endswith("/allLeaves"):
                    index = int(url.path.split("/")[3])
                    episodes = list(outer.shows.values())[index]
                    return self.reply(200, {"MediaContainer": {"Metadata": [
                        {"parentIndex": s, "index": e} for s, e in sorted(episodes)]}})
                self.reply(404, {})

        self.url = serve(test, Handler)


class TrackerTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        run_threads_inline(self.mm)
        self.sent = []
        self.mm.send_unraid_notification = lambda s, d, i="normal": self.sent.append((s, d, i))
        self.qbit = FakeQbit(self)
        self.sonarr = FakeArrQueue(self)
        self.plex = FakePlex(self)
        configure(self.mm, qbittorrent_url=self.qbit.url, qbittorrent_username="admin", qbittorrent_password="secret",
                  sonarr_url=self.sonarr.url, sonarr_api_key="key", notify_enabled=True)
        self.qbit.torrents = [torrent()]
        self.sonarr.records = [sonarr_record()]

    def settings(self):
        return dict(self.mm.CONFIG)

    def track(self, now):
        self.mm.track_downloads(self.settings(), now=now)

    def history(self):
        return self.mm.load_history()[HASH]

    def approve_and_import(self, imported_at):
        name = "The.Simpsons.S38E09.1080p.WEB"
        self.mm.remember("sig", f"TV/{name}", "APPROVED")
        self.mm.queue_import("sig", "TV", f"TV/{name}", self.mm.QUARANTINE / "Pending" / "TV" / name)
        self.mm.db.execute("UPDATE imports SET state='IMPORTED', imported_at=?", (imported_at,))
        self.mm.db.execute("UPDATE jobs SET result='IMPORTED'")
        self.mm.db.commit()

    def test_records_when_each_stage_happened(self):
        self.track(NOW)
        entry = self.history()
        self.assertEqual(entry["grabbed_at"], NOW - 600, "uses qBittorrent's added time")
        self.assertIsNone(entry["downloaded_at"])
        self.assertEqual(entry["match_info"], {"kind": "episodes", "show": "The Simpsons", "episodes": [[38, 9]]})
        self.qbit.torrents = [torrent(progress=1, state="stalledUP", completion_on=NOW + 300)]
        self.track(NOW + 360)
        self.assertEqual(self.history()["downloaded_at"], NOW + 300)
        self.approve_and_import(NOW + 500)
        self.track(NOW + 600)
        entry = self.history()
        self.assertTrue(entry["checked_at"])
        self.assertEqual(entry["imported_at"], NOW + 500)
        item = self.mm.build_downloads(self.settings(), now=NOW + 700)["items"][0]
        self.assertEqual(item["timeline"]["grabbed"], NOW - 600)
        self.assertEqual(item["timeline"]["imported"], NOW + 500)

    def test_history_keeps_downloads_after_they_leave_every_service(self):
        self.qbit.torrents = [torrent(progress=1, state="stalledUP", completion_on=NOW)]
        self.approve_and_import(NOW + 60)
        self.track(NOW + 120)
        self.qbit.torrents, self.sonarr.records = [], []
        item = self.mm.build_downloads(self.settings(), now=NOW + 300)["items"][0]
        self.assertFalse(item["live"])
        self.assertEqual((item["title"], item["episodes"]), ("The Simpsons", ["S38E09"]))
        self.assertEqual(item["status"], "Imported into your library")
        self.assertEqual(self.mm.build_downloads(self.settings(), now=NOW + 3 * 86400)["items"], [],
                         "drops off the default view after two days")

    def test_untracked_torrents_are_not_kept(self):
        self.qbit.torrents = [torrent(hash="b" * 40, name="linux.iso", progress=1, state="uploading")]
        self.sonarr.records = []
        self.track(NOW)
        self.assertEqual(self.mm.load_history(), {})

    def test_stalled_download_becomes_a_problem_and_clears(self):
        self.qbit.torrents = [torrent(state="stalledDL", dlspeed=0)]
        self.track(NOW)
        problem = self.mm.PROBLEMS[f"download:{HASH}"]
        self.assertEqual(problem["title"], "Download stalled: The Simpsons")
        self.assertIn("62% downloaded", problem["detail"])
        self.qbit.torrents = [torrent()]
        self.track(NOW + 60)
        self.assertNotIn(f"download:{HASH}", self.mm.PROBLEMS)

    def test_ready_to_watch_when_episode_appears_in_plex(self):
        configure(self.mm, **dict(self.settings(), plex_url=self.plex.url, plex_token="plex-token"))
        self.qbit.torrents = [torrent(progress=1, state="stalledUP", completion_on=NOW)]
        self.approve_and_import(NOW + 60)
        self.track(NOW + 120)
        self.assertIsNone(self.history()["plex_at"])
        item = self.mm.build_downloads(self.settings(), now=NOW + 180)["items"][0]
        self.assertEqual((item["stages"]["plex"], item["status"]), ("current", "Imported, waiting for Plex to add it"))
        searches = self.plex.searches
        self.track(NOW + 180)
        self.assertEqual(self.plex.searches, searches, "doesn't ask Plex again within 5 minutes")
        self.plex.shows = {"The Simpsons": {(38, 8), (38, 9)}}
        self.track(NOW + 120 + 301)
        self.assertEqual(self.history()["plex_at"], NOW + 421)
        self.assertEqual(self.sent[-1], ("Ready to watch", "The Simpsons (S38E09) is now in Plex.", "normal"))
        item = self.mm.build_downloads(self.settings(), now=NOW + 500)["items"][0]
        self.assertEqual((item["stages"]["plex"], item["status"]), ("done", "Ready to watch in Plex"))

    def test_ready_notification_can_be_turned_off(self):
        configure(self.mm, **dict(self.settings(), plex_url=self.plex.url, plex_token="plex-token", notify_ready=False))
        self.plex.shows = {"The Simpsons": {(38, 9)}}
        self.qbit.torrents = [torrent(progress=1, state="stalledUP", completion_on=NOW)]
        self.approve_and_import(NOW + 60)
        self.track(NOW + 120)
        self.assertTrue(self.history()["plex_at"])
        self.assertEqual(self.sent, [])

    def test_not_in_plex_after_30_minutes_is_a_warning(self):
        configure(self.mm, **dict(self.settings(), plex_url=self.plex.url, plex_token="plex-token"))
        self.qbit.torrents = [torrent(progress=1, state="stalledUP", completion_on=NOW)]
        self.approve_and_import(NOW)
        self.track(NOW + 60)
        item = self.mm.build_downloads(self.settings(), now=NOW + 31 * 60)["items"][0]
        self.assertEqual((item["level"], item["stages"]["plex"]), ("warning", "warning"))
        self.assertIn("Settings → Connect", item["status"])

    def test_no_plex_means_four_stages(self):
        item = self.mm.build_downloads(self.settings(), now=NOW)["items"][0]
        self.assertNotIn("plex", item["stages"])


class PlexTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        self.plex = FakePlex(self)
        self.settings = {"plex_url": self.plex.url, "plex_token": "plex-token"}

    def test_connection(self):
        self.assertEqual(self.mm.test_plex_connection(self.settings),
                         {"ok": True, "message": "Connected to Plex (2 libraries)."})
        self.assertEqual(self.mm.test_plex_connection(dict(self.settings, plex_token="bad"))["message"],
                         "Plex rejected the token.")
        self.assertIs(self.mm.test_plex_connection({"plex_url": "", "plex_token": ""})["configured"], False)

    def test_movie_matches_title_and_year(self):
        self.plex.movies = [("Dune: Part Three", 2026), ("Dune", 2021)]
        self.assertTrue(self.mm.plex_has(self.settings, {"kind": "movie", "title": "Dune: Part Three", "year": 2026}))
        self.assertFalse(self.mm.plex_has(self.settings, {"kind": "movie", "title": "Dune", "year": 1984}))

    def test_all_episodes_must_be_there(self):
        self.plex.shows = {"American Dad!": {(18, 1), (18, 2)}}
        match = {"kind": "episodes", "show": "American Dad!", "episodes": [[18, 1], [18, 2]]}
        self.assertTrue(self.mm.plex_has(self.settings, match))
        match["episodes"].append([18, 3])
        self.assertFalse(self.mm.plex_has(self.settings, match))

    def test_titles_compare_loosely(self):
        self.assertEqual(self.mm.simple_title("The Simpsons"), self.mm.simple_title("Simpsons"))
        self.assertEqual(self.mm.simple_title("American Dad!"), "american dad")

    def test_token_is_private(self):
        configure(self.mm, plex_url="http://plex:32400", plex_token="secret-token")
        public = self.mm.public_settings()
        self.assertNotIn("plex_token", public)
        self.assertTrue(public["plex_token_set"])


if __name__ == "__main__":
    unittest.main()
