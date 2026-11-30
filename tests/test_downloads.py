"""Download tracking: qBittorrent + Radarr/Sonarr queues + Media Manager."""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from helpers import load_validator

HASH = "a" * 40
NOW = 1_800_000_000


def serve(test, handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    test.addCleanup(server.server_close)
    test.addCleanup(server.shutdown)
    return f"http://127.0.0.1:{server.server_address[1]}"


class FakeQbit:
    def __init__(self, test, password="secret", cookie_name="SID", login_status=200, accept_session=True):
        self.torrents = []
        self.logins = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send(self, status, body=b"", cookie=None):
                self.send_response(status)
                if cookie:
                    self.send_header("Set-Cookie", f"{cookie_name}={cookie}; HttpOnly; path=/")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                outer.logins += 1
                if login_status != 200:
                    return self.send(login_status, b"Unauthorized")
                if form.get("password", [""])[0] == password:
                    self.send(200, b"Ok.", cookie="sid123")
                else:
                    self.send(200, b"Fails.")

            def do_GET(self):
                if not accept_session or f"{cookie_name}=sid123" not in (self.headers.get("Cookie") or ""):
                    return self.send(403, b"Forbidden")
                path = urlsplit(self.path).path
                if path == "/api/v2/app/version":
                    return self.send(200, b"v5.0.1")
                if path == "/api/v2/torrents/info":
                    return self.send(200, json.dumps(outer.torrents).encode())
                self.send(404)

        self.url = serve(test, Handler)


class FakeArrQueue:
    def __init__(self, test):
        self.records = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                body = json.dumps({"records": outer.records}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.url = serve(test, Handler)


def torrent(**overrides):
    data = {"hash": HASH, "name": "The.Simpsons.S38E09.1080p.WEB", "size": 1_000_000_000,
            "progress": 0.62, "dlspeed": 4_000_000, "eta": 180, "state": "downloading",
            "added_on": NOW - 600, "completion_on": -1}
    data.update(overrides)
    return data


def sonarr_record(**overrides):
    data = {"id": 1, "downloadId": HASH.upper(), "title": "The.Simpsons.S38E09.1080p.WEB",
            "series": {"title": "The Simpsons"}, "episode": {"seasonNumber": 38, "episodeNumber": 9},
            "quality": {"quality": {"name": "WEBDL-1080p"}}, "indexer": "IndexerX",
            "size": 1_000_000_000, "sizeleft": 380_000_000, "downloadClient": "qBittorrent",
            "trackedDownloadStatus": "ok", "statusMessages": []}
    data.update(overrides)
    return data


class QbitConnectionTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        self.qbit = FakeQbit(self)

    def settings(self, password="secret", url=None):
        return {"qbittorrent_url": self.qbit.url if url is None else url,
                "qbittorrent_username": "admin", "qbittorrent_password": password}

    def test_connects_and_reports_version(self):
        self.assertEqual(self.mm.test_qbittorrent_connection(self.settings()),
                         {"ok": True, "message": "Connected to qBittorrent v5.0.1."})

    def test_wrong_password(self):
        result = self.mm.test_qbittorrent_connection(self.settings("nope"))
        self.assertFalse(result["ok"])
        self.assertIn("rejected the username or password", result["message"])

    def test_not_set_up(self):
        result = self.mm.test_qbittorrent_connection(self.settings(url=""))
        self.assertIs(result["configured"], False)

    def test_newer_cookie_name_works(self):
        self.qbit = FakeQbit(self, cookie_name="QBT_SID_8080")
        self.assertTrue(self.mm.test_qbittorrent_connection(self.settings())["ok"])

    def test_refused_session_is_explained(self):
        self.qbit = FakeQbit(self, accept_session=False)
        message = self.mm.test_qbittorrent_connection(self.settings())["message"]
        self.assertIn("accepted the password but then refused the session", message)
        self.assertNotIn("API key", message)

    def test_host_header_rejection_is_explained(self):
        self.qbit = FakeQbit(self, login_status=401)
        message = self.mm.test_qbittorrent_connection(self.settings())["message"]
        self.assertIn("Host header validation", message)

    def test_failed_sign_in_is_not_repeated_in_the_background(self):
        # The Downloads page polls every 5 seconds; retrying each time would get
        # Media Manager banned by qBittorrent after 5 failures.
        wrong = self.settings("nope")
        for _ in range(10):
            with self.assertRaises(RuntimeError) as caught:
                self.mm.qbit_torrents(wrong)
        self.assertEqual(self.qbit.logins, 1)
        self.assertIn("click Test", str(caught.exception))
        self.mm.test_qbittorrent_connection(wrong)
        self.assertEqual(self.qbit.logins, 2, "the Test button always tries")
        self.mm.qbit_torrents(self.settings())
        self.assertEqual(self.qbit.logins, 3, "new settings try straight away")
        with self.assertRaises(RuntimeError):  # the success cleared the earlier failure
            self.mm.qbit_torrents(wrong)
        self.assertEqual(self.qbit.logins, 4)

    def test_session_is_reused(self):
        for _ in range(3):
            self.mm.qbit_torrents(self.settings())
        self.assertEqual(self.qbit.logins, 1)


class BuildDownloadsTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        self.qbit = FakeQbit(self)
        self.sonarr = FakeArrQueue(self)
        self.settings = {
            "qbittorrent_url": self.qbit.url, "qbittorrent_username": "admin", "qbittorrent_password": "secret",
            "sonarr_url": self.sonarr.url, "sonarr_api_key": "key", "radarr_url": "", "radarr_api_key": "",
        }

    def build(self, include_all=False):
        return self.mm.build_downloads(self.settings, include_all, now=NOW)

    def only(self):
        items = self.build()["items"]
        self.assertEqual(len(items), 1, items)
        return items[0]

    def approve(self, name="The.Simpsons.S38E09.1080p.WEB", state="PENDING", note=None):
        self.mm.remember("sig", f"TV/{name}", "APPROVED")
        self.mm.queue_import("sig", "TV", f"TV/{name}", self.mm.QUARANTINE / "Pending" / "TV" / name)
        self.mm.db.execute("UPDATE imports SET state=?, note=?", (state, note))
        self.mm.db.commit()

    def test_joins_sonarr_and_qbittorrent_by_hash(self):
        self.qbit.torrents = [torrent()]
        self.sonarr.records = [sonarr_record()]
        item = self.only()
        self.assertEqual(item["title"], "The Simpsons")
        self.assertEqual(item["episodes"], ["S38E09"])
        self.assertEqual((item["quality"], item["indexer"], item["app"]), ("WEBDL-1080p", "IndexerX", "Sonarr"))
        self.assertEqual(item["progress"], 0.62)
        self.assertEqual(item["speed"], 4_000_000)
        self.assertEqual(item["eta"], 180)
        self.assertEqual(item["stages"], {"grabbed": "done", "downloading": "current", "checked": "todo", "imported": "todo"})
        self.assertEqual((item["level"], item["status"]), ("working", "Downloading"))

    def test_season_pack_is_one_item(self):
        self.qbit.torrents = [torrent(name="Show.S01.COMPLETE")]
        self.sonarr.records = [sonarr_record(id=i, episode={"seasonNumber": 1, "episodeNumber": i}) for i in range(1, 9)]
        item = self.only()
        self.assertEqual(item["episode_count"], 8)

    def test_stalled_torrent_is_a_warning(self):
        self.qbit.torrents = [torrent(state="stalledDL", dlspeed=0)]
        self.sonarr.records = [sonarr_record()]
        item = self.only()
        self.assertEqual(item["level"], "warning")
        self.assertIn("Stalled", item["status"])
        self.assertEqual(item["stages"]["downloading"], "warning")

    def test_sonarr_warning_messages_show(self):
        self.qbit.torrents = [torrent(progress=1, state="stalledUP")]
        self.sonarr.records = [sonarr_record(trackedDownloadStatus="warning", statusMessages=[
            {"title": "x", "messages": ["No files found are eligible for import"]}])]
        item = self.only()
        self.assertEqual(item["level"], "warning")
        self.assertIn("Sonarr: No files found are eligible for import", item["messages"])

    def test_downloaded_waits_for_media_manager(self):
        self.qbit.torrents = [torrent(progress=1, state="stalledUP", completion_on=NOW - 60)]
        self.sonarr.records = [sonarr_record()]
        item = self.only()
        self.assertEqual(item["stages"]["checked"], "current")
        self.assertEqual(item["status"], "Downloaded, waiting to be checked")

    def test_approved_waiting_for_sonarr(self):
        self.qbit.torrents = [torrent(progress=1, state="stalledUP")]
        self.approve()
        item = self.only()
        self.assertEqual(item["stages"], {"grabbed": "done", "downloading": "done", "checked": "done", "imported": "current"})
        self.assertIn("waiting for Sonarr", item["status"])

    def test_blocked_import_shows_sonarr_reason(self):
        self.qbit.torrents = [torrent(progress=1, state="stalledUP")]
        self.approve(state="BLOCKED", note="Sonarr won't import 1 file: Not an upgrade for existing episode file(s)")
        item = self.only()
        self.assertEqual((item["level"], item["stages"]["imported"]), ("error", "error"))
        self.assertIn("Not an upgrade", item["status"])

    def test_imported_is_done_and_drops_off_after_two_days(self):
        self.qbit.torrents = [torrent(progress=1, state="stalledUP", completion_on=NOW - 3 * 86400)]
        self.approve(state="IMPORTED")
        self.mm.db.execute("UPDATE jobs SET timestamp='2020-01-01T00:00:00'")
        self.mm.db.commit()
        self.assertEqual(self.build()["items"], [])
        item = self.build(include_all=True)["items"][0]
        self.assertEqual((item["level"], item["stages"]["imported"]), ("done", "done"))

    def test_rejected_download(self):
        self.qbit.torrents = [torrent(progress=1, state="stalledUP")]
        self.mm.remember("sig", "TV/The.Simpsons.S38E09.1080p.WEB", "REJECTED")
        item = self.build(include_all=True)["items"][0]
        self.assertEqual((item["level"], item["stages"]["checked"]), ("error", "error"))

    def test_old_seeding_torrent_not_from_arr_is_hidden(self):
        self.qbit.torrents = [torrent(hash="b" * 40, name="linux.iso", progress=1, state="uploading",
                                      completion_on=NOW - 5 * 86400)]
        self.assertEqual(self.build()["items"], [])
        item = self.build(include_all=True)["items"][0]
        self.assertEqual(item["stages"]["checked"], "skip")

    def test_problems_sort_first(self):
        self.qbit.torrents = [torrent(), torrent(hash="c" * 40, name="Other", state="error")]
        items = self.build()["items"]
        self.assertEqual(items[0]["level"], "error")

    def test_sources_report_setup_and_errors(self):
        self.settings["qbittorrent_password"] = "wrong"
        sources = self.build()["sources"]
        self.assertEqual(sources["Radarr"]["configured"], False)
        self.assertTrue(sources["Sonarr"]["ok"])
        self.assertFalse(sources["qBittorrent"]["ok"])
        self.assertIn("rejected the username or password", sources["qBittorrent"]["message"])

    def test_works_without_qbittorrent_using_arr_progress(self):
        self.settings["qbittorrent_url"] = ""
        self.sonarr.records = [sonarr_record()]
        item = self.only()
        self.assertAlmostEqual(item["progress"], 0.62)
        self.assertIn("Downloading in qBittorrent", item["status"])


class SettingsTests(unittest.TestCase):
    def test_password_is_private(self):
        mm = load_validator(self)
        mm.apply_settings(mm.normalize_settings({"qbittorrent_url": "http://qbit:8080/",
                                                 "qbittorrent_password": "secret"}))
        public = mm.public_settings()
        self.assertNotIn("qbittorrent_password", public)
        self.assertTrue(public["qbittorrent_password_set"])
        self.assertEqual(public["qbittorrent_url"], "http://qbit:8080")
        kept = mm.request_settings({"qbittorrent_password": ""})
        self.assertEqual(kept["qbittorrent_password"], "secret")
        cleared = mm.request_settings({"qbittorrent_password": "", "clear_qbittorrent_password": True}, allow_clear=True)
        self.assertEqual(cleared["qbittorrent_password"], "")


if __name__ == "__main__":
    unittest.main()
