"""Controls: pause/resume, remove, search now, retry import, scan Plex."""
import json
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit

from helpers import configure, load_validator
from test_dashboard import iso
from test_downloads import HASH, NOW, serve, sonarr_record, torrent


class Recorder:
    """A fake service that records every call; replies come from `routes`."""

    def __init__(self, test, routes=None, qbit=False):
        self.calls = []
        self.routes = routes or {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, body):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                if qbit and self.path.endswith("/auth/login"):
                    self.send_header("Set-Cookie", "SID=s1; path=/")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def handle_any(self, method):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length).decode() if length else ""
                path = urlsplit(self.path).path
                outer.calls.append((method, self.path, body))
                if qbit and path == "/api/v2/auth/login":
                    return self.reply(200, b"Ok.")
                if qbit and "SID=s1" not in (self.headers.get("Cookie") or ""):
                    return self.reply(403, b"Forbidden")
                answer = outer.routes.get((method, path), outer.routes.get(path))
                if callable(answer):
                    answer = answer()
                if answer is None:
                    return self.reply(404, {})
                status, payload = answer if isinstance(answer, tuple) else (200, answer)
                self.reply(status, payload)

            def do_GET(self):
                self.handle_any("GET")

            def do_POST(self):
                self.handle_any("POST")

            def do_DELETE(self):
                self.handle_any("DELETE")

        self.url = serve(test, Handler)

    def find(self, method, path_start):
        return [call for call in self.calls if call[0] == method and call[1].startswith(path_start)]


class ActionTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        self.logged = []
        original_log = self.mm.log
        self.mm.log = lambda message: (self.logged.append(message), original_log(message))
        self.torrents = [torrent()]
        self.qbit = Recorder(self, {"/api/v2/torrents/info": lambda: self.torrents,
                                    ("POST", "/api/v2/torrents/stop"): b"",
                                    ("POST", "/api/v2/torrents/start"): b""}, qbit=True)
        self.queue = [sonarr_record(id=11), sonarr_record(id=12, episode={"seasonNumber": 38, "episodeNumber": 10})]
        self.calendar = []
        self.sonarr = Recorder(self, {
            "/api/v3/queue": lambda: {"records": self.queue},
            "/api/v3/calendar": lambda: self.calendar,
            ("DELETE", "/api/v3/queue/11"): b"",
            ("DELETE", "/api/v3/queue/12"): (404, {}),  # gone with the rest of the pack
            ("POST", "/api/v3/command"): {"id": 1},
        })
        configure(self.mm, qbittorrent_url=self.qbit.url, qbittorrent_username="admin", qbittorrent_password="pw",
                  sonarr_url=self.sonarr.url, sonarr_api_key="key")

    def settings(self):
        return dict(self.mm.CONFIG)

    def items(self):
        return self.mm.build_downloads(self.settings(), now=NOW, with_requests=True)

    def act(self, action, key=HASH):
        return self.mm.run_action(self.settings(), action, key)

    def test_downloading_torrent_offers_pause_and_remove(self):
        item = self.items()["items"][0]
        self.assertEqual(item["actions"], ["pause", "remove_retry", "remove"])

    def test_pause_and_resume(self):
        self.items()
        self.assertEqual(self.act("pause"), "Paused The Simpsons in qBittorrent.")
        self.assertEqual(parse_qs(self.qbit.find("POST", "/api/v2/torrents/stop")[0][2]), {"hashes": [HASH]})
        self.torrents = [torrent(state="stoppedDL")]
        self.assertEqual(self.items()["items"][0]["actions"][0], "resume")
        self.act("resume")
        self.assertEqual(len(self.qbit.find("POST", "/api/v2/torrents/start")), 1)
        self.assertIn("ACTION: Resumed The Simpsons in qBittorrent.", self.logged)

    def test_older_qbittorrent_uses_pause(self):
        del self.qbit.routes[("POST", "/api/v2/torrents/stop")]
        self.qbit.routes[("POST", "/api/v2/torrents/pause")] = b""
        self.items()
        self.act("pause")
        self.assertEqual(len(self.qbit.find("POST", "/api/v2/torrents/pause")), 1)

    def test_remove_and_find_another_blocklists_and_searches(self):
        self.items()
        message = self.act("remove_retry")
        self.assertIn("Sonarr is searching for another one", message)
        deletes = self.sonarr.find("DELETE", "/api/v3/queue/")
        self.assertEqual([urlsplit(call[1]).path for call in deletes], ["/api/v3/queue/11", "/api/v3/queue/12"])
        self.assertEqual(parse_qs(urlsplit(deletes[0][1]).query),
                         {"removeFromClient": ["true"], "blocklist": ["true"], "skipRedownload": ["false"]})

    def test_remove_does_not_search(self):
        self.items()
        self.act("remove")
        query = parse_qs(urlsplit(self.sonarr.find("DELETE", "/api/v3/queue/11")[0][1]).query)
        self.assertEqual(query["skipRedownload"], ["true"])

    def test_remove_when_already_gone(self):
        self.items()
        self.sonarr.routes[("DELETE", "/api/v3/queue/11")] = (404, {})
        with self.assertRaises(ValueError):
            self.act("remove")

    def test_search_now_for_aired_episodes(self):
        self.queue, self.torrents = [], []
        self.calendar = [{"id": 501, "seasonNumber": 38, "episodeNumber": 11, "airDateUtc": iso(NOW - 3600),
                          "hasFile": False, "monitored": True, "series": {"title": "The Simpsons"}}]
        request = self.items()["requests"][0]
        self.assertEqual(request["actions"], ["search"])
        self.assertNotIn("search_ids", request, "ids stay on the server")
        self.assertEqual(self.act("search", request["key"]), "Asked Sonarr to search for The Simpsons now.")
        body = json.loads(self.sonarr.find("POST", "/api/v3/command")[0][2])
        self.assertEqual(body, {"name": "EpisodeSearch", "episodeIds": [501]})

    def test_retry_import_resets_the_wait(self):
        name = "The.Simpsons.S38E09.1080p.WEB"
        self.torrents = [torrent(progress=1, state="stalledUP")]
        self.mm.remember("sig", f"TV/{name}", "APPROVED")
        self.mm.queue_import("sig", "TV", f"TV/{name}", self.mm.QUARANTINE / "Pending" / "TV" / name)
        self.mm.db.execute("UPDATE imports SET state='BLOCKED', last_attempt=?", (NOW,))
        self.mm.db.commit()
        self.assertIn("retry_import", self.items()["items"][0]["actions"])
        self.act("retry_import")
        self.assertEqual(self.mm.db.execute("SELECT last_attempt FROM imports").fetchone()[0], 0)

    def test_scan_plex_refreshes_tv_libraries(self):
        plex = Recorder(self, {
            "/library/sections": {"MediaContainer": {"Directory": [
                {"key": "1", "type": "movie", "title": "Movies"}, {"key": "2", "type": "show", "title": "TV"}]}},
            "/library/sections/2/refresh": b"",
            "/hubs/search": {"MediaContainer": {"Hub": []}},
        })
        configure(self.mm, **dict(self.settings(), plex_url=plex.url, plex_token="t"))
        name = "The.Simpsons.S38E09.1080p.WEB"
        self.torrents = [torrent(progress=1, state="stalledUP", completion_on=NOW - 600)]
        self.queue = [sonarr_record(id=11)]
        self.mm.remember("sig", f"TV/{name}", "APPROVED")
        self.mm.queue_import("sig", "TV", f"TV/{name}", self.mm.QUARANTINE / "Pending" / "TV" / name)
        self.mm.db.execute("UPDATE imports SET state='IMPORTED', imported_at=?", (NOW - 300,))
        self.mm.db.execute("UPDATE jobs SET result='IMPORTED'")
        self.mm.db.commit()
        self.mm.track_downloads(self.settings(), now=NOW)
        item = self.items()["items"][0]
        self.assertEqual(item["actions"], ["plex_scan"], "imported: no pause or remove")
        self.assertEqual(self.act("plex_scan"), "Asked Plex to scan for The Simpsons.")
        self.assertEqual(len(plex.find("GET", "/library/sections/2/refresh")), 1)
        self.assertFalse(plex.find("GET", "/library/sections/1/refresh"))

    def test_unknown_or_unavailable_actions_are_refused(self):
        self.items()
        with self.assertRaises(ValueError):
            self.act("resume")  # it's downloading, not paused
        with self.assertRaises(ValueError):
            self.act("pause", "not-a-download")
        with self.assertRaises(ValueError):
            self.act("delete_everything")
        self.assertFalse(self.qbit.find("POST", "/api/v2/torrents/"))


class ActionRouteTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        server = self.mm.ThreadingHTTPServer(("127.0.0.1", 0), self.mm.SetupHandler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_address[1]}"

    def post(self, path, body, cookie=""):
        request = urllib.request.Request(self.base + path, data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json", "Cookie": cookie})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, dict(response.headers), json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, dict(error.headers), json.loads(error.read() or b"{}")

    def test_needs_sign_in(self):
        status, _, _ = self.post("/api/action", {"action": "pause", "key": HASH})
        self.assertEqual(status, 401)

    def test_unknown_item_is_a_clear_error(self):
        _, headers, _ = self.post("/api/login", {"username": "admin", "password": "test-password"})
        cookie = headers["Set-Cookie"].split(";")[0]
        status, _, body = self.post("/api/action", {"action": "pause", "key": "missing"}, cookie)
        self.assertEqual(status, 400)
        self.assertIn("isn't listed any more", body["message"])


if __name__ == "__main__":
    unittest.main()
