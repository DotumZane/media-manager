"""Transmission, Deluge, SABnzbd, NZBGet, Jellyfin/Emby and Overseerr/Jellyseerr."""
import base64
import json
import unittest
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit

from helpers import configure, load_validator
from test_dashboard import iso
from test_downloads import HASH, NOW, serve, sonarr_record


class FakeHTTP:
    """Calls `respond(method, path, query, headers, body)` for every request.
    It returns (status, body) or (status, body, extra_headers)."""

    def __init__(self, test, respond):
        self.calls = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def handle_any(self, method):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length).decode() if length else ""
                url = urlsplit(self.path)
                query = {k: v[0] for k, v in parse_qs(url.query).items()}
                try:
                    body = json.loads(raw) if raw else None
                except ValueError:
                    body = raw
                outer.calls.append((method, url.path, query, body))
                status, payload, *extra = respond(method, url.path, query, self.headers, body)
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                for name, value in (extra[0] if extra else {}).items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self.handle_any("GET")

            def do_POST(self):
                self.handle_any("POST")

        self.url = serve(test, Handler)

    def bodies(self, method_name):
        return [body for _, _, _, body in self.calls if isinstance(body, dict) and body.get("method") == method_name]


def basic(user, password):
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


class ClientTestCase(unittest.TestCase):
    """A Sonarr queue with one download, plus whichever client a test sets up."""

    def setUp(self):
        self.mm = load_validator(self)
        self.queue = [sonarr_record(id=11)]
        self.sonarr = FakeHTTP(self, lambda m, p, q, h, b: (200, {"records": self.queue}) if p == "/api/v3/queue"
                               else (200, []))
        configure(self.mm, sonarr_url=self.sonarr.url, sonarr_api_key="key")

    def use(self, **settings):
        configure(self.mm, **dict(self.mm.CONFIG, **settings))

    def settings(self):
        return dict(self.mm.CONFIG)

    def only_item(self):
        items = self.mm.build_downloads(self.settings(), now=NOW)["items"]
        self.assertEqual(len(items), 1, items)
        return items[0]


class TransmissionTests(ClientTestCase):
    def setUp(self):
        super().setUp()
        self.torrents = [{"hashString": HASH, "name": "The.Simpsons.S38E09.1080p.WEB", "totalSize": 1_000_000_000,
                          "percentDone": 0.5, "rateDownload": 2_000_000, "eta": 250, "status": 4,
                          "addedDate": NOW - 600, "doneDate": 0, "error": 0, "isStalled": False}]

        def respond(method, path, query, headers, body):
            if headers.get("Authorization") != basic("admin", "pw"):
                return 401, b"Unauthorized"
            if headers.get("X-Transmission-Session-Id") != "abc":
                return 409, b"", {"X-Transmission-Session-Id": "abc"}
            if body["method"] == "torrent-get":
                return 200, {"result": "success", "arguments": {"torrents": self.torrents}}
            if body["method"] == "session-get":
                return 200, {"result": "success", "arguments": {"version": "4.0.6"}}
            return 200, {"result": "success", "arguments": {}}

        self.fake = FakeHTTP(self, respond)
        self.use(transmission_url=self.fake.url, transmission_username="admin", transmission_password="pw")

    def test_connection(self):
        self.assertEqual(self.mm.test_transmission_connection(self.settings()),
                         {"ok": True, "message": "Connected to Transmission 4.0.6."})
        bad = dict(self.settings(), transmission_password="nope")
        self.assertIn("rejected the username or password", self.mm.test_transmission_connection(bad)["message"])

    def test_whitelist_refusal_is_explained(self):
        blocked = FakeHTTP(self, lambda m, p, q, h, b: (403, b"<h1>403: Forbidden</h1>Unauthorized IP Address."))
        result = self.mm.test_transmission_connection({"transmission_url": blocked.url})
        self.assertIn("rpc-whitelist", result["message"])

    def test_progress_and_pause(self):
        item = self.only_item()
        self.assertEqual((item["progress"], item["speed"], item["eta"], item["status"]), (0.5, 2_000_000, 250, "Downloading"))
        self.assertEqual(item["actions"][0], "pause")
        self.assertEqual(self.mm.run_action(self.settings(), "pause", HASH), "Paused The Simpsons in Transmission.")
        self.assertEqual(self.fake.bodies("torrent-stop")[0]["arguments"], {"ids": [HASH]})

    def test_states(self):
        for torrent, state in (({"status": 0, "percentDone": 0.3}, "stoppedDL"), ({"status": 4, "isStalled": True}, "stalledDL"),
                               ({"status": 6, "percentDone": 1}, "uploading"), ({"status": 4, "error": 3}, "error")):
            with self.subTest(torrent=torrent):
                self.assertEqual(self.mm.transmission_state(torrent), state)


class DelugeTests(ClientTestCase):
    def setUp(self):
        super().setUp()
        self.connected = False

        def respond(method, path, query, headers, body):
            name, params = body["method"], body["params"]
            if name == "auth.login":
                ok = params == ["deluge"]
                return 200, {"result": ok, "error": None, "id": 1}, ({"Set-Cookie": "_session_id=s1; Path=/json"} if ok else {})
            if "_session_id=s1" not in (headers.get("Cookie") or ""):
                return 200, {"result": None, "error": {"message": "Not authenticated", "code": 1}, "id": 1}
            results = {
                "web.connected": self.connected,
                "web.get_hosts": [["host1", "127.0.0.1", 58846, "Online"]],
                "daemon.info": "2.1.1",
                "core.get_torrents_status": {HASH: {"name": "The.Simpsons.S38E09.1080p.WEB", "total_size": 1_000_000_000,
                                                    "progress": 25.0, "download_payload_rate": 0, "eta": 0,
                                                    "state": "Downloading", "time_added": NOW - 600}},
            }
            if name == "web.connect":
                self.connected = True
                return 200, {"result": None, "error": None, "id": 1}
            return 200, {"result": results.get(name), "error": None, "id": 1}

        self.fake = FakeHTTP(self, respond)
        self.use(deluge_url=self.fake.url, deluge_password="deluge")

    def test_connects_to_the_daemon_and_reports_version(self):
        self.assertEqual(self.mm.test_deluge_connection(self.settings()),
                         {"ok": True, "message": "Connected to Deluge 2.1.1."})
        self.assertTrue(self.connected, "picked the first daemon in the Connection Manager")
        self.assertIn("rejected the password", self.mm.test_deluge_connection(dict(self.settings(), deluge_password="x"))["message"])

    def test_no_speed_is_stalled_and_pause_works(self):
        item = self.only_item()
        self.assertEqual((item["progress"], item["level"]), (0.25, "warning"))
        self.mm.run_action(self.settings(), "pause", HASH)
        self.assertEqual(self.fake.bodies("core.pause_torrents")[0]["params"], [[HASH]])


class SabnzbdTests(ClientTestCase):
    NZO = "SABnzbd_nzo_AbC123"

    def setUp(self):
        super().setUp()
        self.queue = [sonarr_record(id=11, downloadId=self.NZO)]
        self.slots = [{"nzo_id": self.NZO, "filename": "The.Simpsons.S38E09.1080p.WEB", "mb": "1000", "mbleft": "250",
                       "status": "Downloading", "timeleft": "0:04:10"}]
        self.history = []

        def respond(method, path, query, headers, body):
            if query.get("mode") == "version":
                return 200, {"version": "4.3.2"}
            if query.get("apikey") != "sabkey":
                return 200, {"status": False, "error": "API Key Incorrect"}
            if query.get("mode") == "queue" and query.get("name"):
                return 200, {"status": True}
            if query.get("mode") == "queue":
                return 200, {"queue": {"kbpersec": "2048", "slots": self.slots}}
            return 200, {"history": {"slots": self.history}}

        self.fake = FakeHTTP(self, respond)
        self.use(sabnzbd_url=self.fake.url, sabnzbd_api_key="sabkey")

    def test_connection(self):
        self.assertEqual(self.mm.test_sabnzbd_connection(self.settings()),
                         {"ok": True, "message": "Connected to SABnzbd 4.3.2."})
        bad = dict(self.settings(), sabnzbd_api_key="nope")
        self.assertIn("rejected the API key", self.mm.test_sabnzbd_connection(bad)["message"])

    def test_queue_item_joins_sonarr_and_pauses_with_its_own_id(self):
        item = self.only_item()
        self.assertEqual((item["title"], item["progress"], item["speed"], item["eta"]), ("The Simpsons", 0.75, 2048 * 1024, 250))
        self.mm.run_action(self.settings(), "pause", self.NZO.lower())
        pauses = [q for _, _, q, _ in self.fake.calls if q.get("name") == "pause"]
        self.assertEqual(pauses[0]["value"], self.NZO, "SABnzbd ids are case-sensitive")

    def test_unpacking_shows_as_working(self):
        self.slots = []
        self.history = [{"nzo_id": self.NZO, "name": "The.Simpsons.S38E09.1080p.WEB", "bytes": 1_000_000_000,
                         "status": "Extracting", "completed": 0}]
        item = self.only_item()
        self.assertEqual(item["status"], "Unpacking and checking in the download client")
        self.history[0].update(status="Completed", completed=NOW - 60)
        item = self.only_item()
        self.assertEqual(item["stages"]["downloading"], "done")


class NzbgetTests(ClientTestCase):
    def setUp(self):
        super().setUp()
        self.queue = [sonarr_record(id=11, downloadId="42")]

        def respond(method, path, query, headers, body):
            if headers.get("Authorization") != basic("nzbget", "tegbzn"):
                return 401, b"Unauthorized"
            results = {
                "version": "24.3",
                "status": {"DownloadRate": 1_000_000},
                "listgroups": [{"NZBID": 42, "NZBName": "The.Simpsons.S38E09.1080p.WEB", "FileSizeMB": 1000,
                                "RemainingSizeMB": 400, "Status": "DOWNLOADING"}],
                "history": [],
                "editqueue": True,
            }
            return 200, {"result": results[body["method"]], "id": 1}

        self.fake = FakeHTTP(self, respond)
        self.use(nzbget_url=self.fake.url, nzbget_username="nzbget", nzbget_password="tegbzn")

    def test_connection(self):
        self.assertEqual(self.mm.test_nzbget_connection(self.settings()),
                         {"ok": True, "message": "Connected to NZBGet 24.3."})
        bad = dict(self.settings(), nzbget_password="nope")
        self.assertIn("rejected the username or password", self.mm.test_nzbget_connection(bad)["message"])

    def test_progress_eta_and_pause(self):
        item = self.only_item()
        self.assertEqual((item["progress"], item["speed"]), (0.6, 1_000_000))
        self.assertEqual(item["eta"], int(400 * 1024 * 1024 / 1_000_000))
        self.mm.run_action(self.settings(), "pause", "42")
        self.assertEqual(self.fake.bodies("editqueue")[0]["params"], ["GroupPause", "", [42]])


class NoClientTests(ClientTestCase):
    def test_reports_that_no_download_client_is_connected(self):
        sources = self.mm.build_downloads(self.settings(), now=NOW)["sources"]
        self.assertIs(sources["Download client"]["configured"], False)
        self.assertNotIn("qBittorrent", sources, "clients that aren't set up aren't listed one by one")


def fake_jellyfin(test, product="Jellyfin Server", episodes=((38, 8), (38, 9))):
    def respond(method, path, query, headers, body):
        if path == "/System/Info/Public":
            return 200, {"ServerName": "beast", "Version": "10.10.3", **({"ProductName": product} if product else {})}
        if headers.get("X-Emby-Token") != "jfkey":
            return 401, b""
        if path == "/System/Info":
            return 200, {"ServerName": "beast", "Version": "10.10.3"}
        if path == "/Items":
            if query["IncludeItemTypes"] == "Movie":
                return 200, {"Items": [{"Name": "Dune: Part Three", "ProductionYear": 2026}]}
            return 200, {"Items": [{"Name": "The Simpsons", "Id": "s1"}]}
        if path == "/Shows/s1/Episodes":
            return 200, {"Items": [{"ParentIndexNumber": s, "IndexNumber": e} for s, e in episodes]}
        if path == "/Library/Refresh" and method == "POST":
            return 204, b""
        return 404, {}
    return FakeHTTP(test, respond)


class JellyfinTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)

    def settings(self, fake, key="jfkey"):
        return {"jellyfin_url": fake.url, "jellyfin_api_key": key}

    def test_connection_names_jellyfin_or_emby(self):
        fake = fake_jellyfin(self)
        self.assertEqual(self.mm.test_jellyfin_connection(self.settings(fake)),
                         {"ok": True, "message": "Connected to Jellyfin 10.10.3 (beast)."})
        emby = fake_jellyfin(self, product="")
        self.assertTrue(self.mm.test_jellyfin_connection(self.settings(emby))["message"].startswith("Connected to Emby"))
        self.assertEqual(self.mm.test_jellyfin_connection(self.settings(fake, "bad"))["message"],
                         "Jellyfin/Emby rejected the API key.")

    def test_finds_movies_and_episodes(self):
        settings = self.settings(fake_jellyfin(self))
        self.assertTrue(self.mm.jellyfin_has(settings, {"kind": "movie", "title": "Dune: Part Three", "year": 2026}))
        self.assertFalse(self.mm.jellyfin_has(settings, {"kind": "movie", "title": "Dune: Part Three", "year": 1990}))
        self.assertTrue(self.mm.jellyfin_has(settings, {"kind": "episodes", "show": "The Simpsons", "episodes": [[38, 9]]}))
        self.assertFalse(self.mm.jellyfin_has(settings, {"kind": "episodes", "show": "The Simpsons", "episodes": [[38, 10]]}))

    def test_last_step_and_notification_name_jellyfin(self):
        self.mm.send_unraid_notification = lambda *a: None
        sent = []
        self.mm.notify = lambda subject, detail, importance="normal": sent.append(detail)
        fake = fake_jellyfin(self)
        configure(self.mm, **self.settings(fake), notify_enabled=True)
        self.assertEqual(self.mm.media_name(dict(self.mm.CONFIG)), "Jellyfin")
        history = {"key": "k", "title": "The Simpsons", "episodes": ["S38E09"], "imported_at": NOW - 60,
                   "match_info": {"kind": "episodes", "show": "The Simpsons", "episodes": [[38, 9]]}}
        self.mm.check_plex_for_imports(dict(self.mm.CONFIG), {"k": history}, NOW)
        self.assertEqual(history["status"], "Ready to watch in Jellyfin")
        self.assertEqual(sent, ["The Simpsons (S38E09) is now in Jellyfin."])

    def test_scan(self):
        fake = fake_jellyfin(self)
        configure(self.mm, **self.settings(fake))
        self.assertEqual(self.mm.media_scan(dict(self.mm.CONFIG), "Sonarr"), ["Jellyfin"])
        self.assertIn(("POST", "/Library/Refresh"), [(m, p) for m, p, _, _ in fake.calls])

    def test_key_is_private(self):
        configure(self.mm, jellyfin_url="http://jf:8096", jellyfin_api_key="secret", overseerr_url="http://o:5055",
                  overseerr_api_key="secret2", sabnzbd_url="http://s:8080", sabnzbd_api_key="secret3",
                  transmission_url="http://t:9091", transmission_password="secret4",
                  deluge_url="http://d:8112", deluge_password="secret5", nzbget_url="http://n:6789", nzbget_password="secret6")
        public = json.dumps(self.mm.public_settings())
        for n in range(1, 7):
            self.assertNotIn(f"secret{n if n > 1 else ''}\"", public)
        self.assertTrue(self.mm.public_settings()["jellyfin_api_key_set"])


class OverseerrTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        self.requests = [
            {"id": 1, "status": 2, "type": "movie", "createdAt": iso(NOW - 3600),
             "media": {"mediaType": "movie", "tmdbId": 693134, "status": 3},
             "requestedBy": {"displayName": "sam@example.com", "username": None, "plexUsername": "SamPlex"}},
            {"id": 2, "status": 1, "type": "tv", "createdAt": iso(NOW - 600),
             "media": {"mediaType": "tv", "tmdbId": 95396, "status": 2},
             "requestedBy": {"displayName": "alex@example.com"}},
            {"id": 3, "status": 3, "type": "movie", "createdAt": iso(NOW - 600),
             "media": {"mediaType": "movie", "tmdbId": 111, "status": 1}, "requestedBy": {"username": "jo"}},
            {"id": 4, "status": 2, "type": "tv", "createdAt": iso(NOW - 900),
             "media": {"mediaType": "tv", "tmdbId": 456, "status": 5}, "requestedBy": {"username": "jo"}},
        ]
        titles = {"/api/v1/movie/693134": {"title": "Dune: Part Two"}, "/api/v1/tv/95396": {"name": "Severance"},
                  "/api/v1/movie/111": {"title": "Declined Film"}, "/api/v1/tv/456": {"name": "The Bear"}}

        def respond(method, path, query, headers, body):
            if path == "/api/v1/status":
                return 200, {"version": "1.33.2"}
            if headers.get("X-Api-Key") != "okey":
                return 403, {"message": "Forbidden"}
            if path == "/api/v1/request":
                return 200, {"pageInfo": {"results": len(self.requests)}, "results": self.requests}
            return (200, titles[path]) if path in titles else (404, {})

        self.fake = FakeHTTP(self, respond)
        configure(self.mm, overseerr_url=self.fake.url, overseerr_api_key="okey")

    def settings(self):
        return dict(self.mm.CONFIG)

    def test_connection(self):
        self.assertEqual(self.mm.test_overseerr_connection(self.settings()),
                         {"ok": True, "message": "Connected (version 1.33.2), 4 requests."})
        bad = dict(self.settings(), overseerr_api_key="nope")
        self.assertEqual(self.mm.test_overseerr_connection(bad)["message"], "Overseerr/Jellyseerr rejected the API key.")

    def test_requests_are_read_without_email_addresses(self):
        found = {r["title"]: r for r in self.mm.overseerr_recent(self.settings())}
        self.assertEqual(set(found), {"Dune: Part Two", "Severance", "The Bear"}, "declined requests are left out")
        self.assertEqual((found["Dune: Part Two"]["user"], found["Dune: Part Two"]["status"]), ("SamPlex", "requested"))
        self.assertEqual((found["Severance"]["user"], found["Severance"]["status"]), ("", "pending_approval"))
        self.assertEqual(found["The Bear"]["status"], "notified")
        self.assertNotIn("@", json.dumps(list(found.values())))

    def test_titles_are_looked_up_once(self):
        self.mm.overseerr_recent(self.settings())
        self.mm.overseerr_recent(self.settings())
        lookups = [p for _, p, _, _ in self.fake.calls if p.startswith(("/api/v1/movie/", "/api/v1/tv/"))]
        self.assertEqual(len(lookups), 3, "declined request skipped; others cached after the first time")

    def test_pending_request_shows_on_dashboard(self):
        data = self.mm.build_dashboard(self.settings(), now=NOW)
        requests = {r["title"]: r for r in data["requests"]}
        self.assertEqual(requests["Severance"]["headline"], "Awaiting approval")
        self.assertTrue(data["sources"]["Overseerr/Jellyseerr"]["ok"])


if __name__ == "__main__":
    unittest.main()
