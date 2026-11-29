"""Prowlarr indexer health, Pulsarr requests, the "wanted" lists and the dashboard."""
import json
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlsplit

from helpers import configure, load_validator
from test_downloads import NOW, FakeQbit, serve, sonarr_record, torrent


def iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeService:
    """Answers JSON for exact paths (query ignored) when the key header matches."""

    def __init__(self, test, header="X-Api-Key", key="key", prefix=""):
        self.routes = {}
        self.calls = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                url = urlsplit(self.path)
                outer.calls.append(self.path)
                if self.headers.get(header) != key:
                    return self.reply(401, {"message": "Unauthorized"})
                path = url.path[len(prefix):] if url.path.startswith(prefix) else None
                body = outer.routes.get(path)
                if body is None:
                    return self.reply(404, {"message": "Not found"})
                self.reply(200, body() if callable(body) else body)

            def reply(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.url = serve(test, Handler)


def fake_prowlarr(test, failing=()):
    prowlarr = FakeService(test)
    prowlarr.routes["/api/v1/system/status"] = {"version": "1.30.2"}
    prowlarr.routes["/api/v1/indexer"] = [
        {"id": 1, "name": "IndexerX", "enable": True},
        {"id": 2, "name": "IndexerY", "enable": True},
        {"id": 3, "name": "OldOne", "enable": False},
    ]
    prowlarr.routes["/api/v1/indexerstatus"] = [
        {"indexerId": i, "disabledTill": iso(NOW + 3600), "initialFailure": iso(NOW - 600)} for i in failing
    ]
    return prowlarr


def pulsarr_item(title, status="requested", kind="movie", user="Zane", requested=NOW - 3600):
    return {"id": 1, "source": "watchlist", "title": title, "key": "k", "contentType": kind, "guids": [],
            "thumb": None, "status": status, "userId": 1, "userName": user, "createdAt": iso(requested),
            "statusTimes": {"requested": iso(requested), "grabbed": None, "notified": None},
            "primaryInstance": None, "allInstances": []}


class ProwlarrTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        self.sent = []
        self.mm.send_unraid_notification = lambda s, d, i="normal": self.sent.append((s, d, i))

    def settings(self, prowlarr, key="key"):
        return dict(self.mm.CONFIG, prowlarr_url=prowlarr.url, prowlarr_api_key=key)

    def test_connection_reports_indexers(self):
        prowlarr = fake_prowlarr(self, failing=[2])
        self.assertEqual(self.mm.test_prowlarr_connection(self.settings(prowlarr)),
                         {"ok": True, "message": "Connected to Prowlarr v1.30.2 (2 indexers on, 1 failing)."})
        self.assertEqual(self.mm.test_prowlarr_connection(self.settings(prowlarr, "bad"))["message"],
                         "Prowlarr rejected the API key.")
        self.assertIs(self.mm.test_prowlarr_connection(dict(self.mm.CONFIG))["configured"], False)

    def test_failing_indexer_is_a_problem_until_it_recovers(self):
        prowlarr = fake_prowlarr(self, failing=[2])
        self.mm.track_prowlarr(self.settings(prowlarr), now=NOW)
        problem = self.mm.PROBLEMS["prowlarr:indexers"]
        self.assertEqual(problem["title"], "Indexer failing: IndexerY")
        prowlarr.routes["/api/v1/indexerstatus"] = []
        self.mm.track_prowlarr(self.settings(prowlarr), now=NOW + 60)
        self.assertIn("prowlarr:indexers", self.mm.PROBLEMS, "waits 5 minutes between checks")
        self.mm.track_prowlarr(self.settings(prowlarr), now=NOW + 301)
        self.assertNotIn("prowlarr:indexers", self.mm.PROBLEMS)

    def test_all_failing_says_so(self):
        prowlarr = fake_prowlarr(self, failing=[1, 2])
        self.mm.track_prowlarr(self.settings(prowlarr), now=NOW)
        self.assertEqual(self.mm.PROBLEMS["prowlarr:indexers"]["title"], "All indexers are failing")

    def test_disabled_indexers_and_expired_pauses_are_ignored(self):
        prowlarr = fake_prowlarr(self)
        prowlarr.routes["/api/v1/indexerstatus"] = [
            {"indexerId": 3, "disabledTill": iso(NOW + 3600)},
            {"indexerId": 1, "disabledTill": iso(NOW - 60)},
        ]
        self.assertEqual(self.mm.prowlarr_indexer_health(self.settings(prowlarr), now=NOW)["failing"], [])

    def test_api_key_is_private(self):
        configure(self.mm, prowlarr_url="http://prowlarr:9696", prowlarr_api_key="secret",
                  pulsarr_url="http://pulsarr:3003", pulsarr_api_key="secret2")
        public = self.mm.public_settings()
        for name in ("prowlarr_api_key", "pulsarr_api_key"):
            self.assertNotIn(name, public)
            self.assertTrue(public[name + "_set"])


class PulsarrTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)

    def test_connection_finds_the_api_prefix(self):
        for prefix in ("", "/api"):
            with self.subTest(prefix=prefix):
                pulsarr = FakeService(self, header="X-API-Key", prefix=prefix)
                pulsarr.routes["/v1/stats/recent-requests"] = {"success": True, "items": [pulsarr_item("Dune")]}
                settings = {"pulsarr_url": pulsarr.url, "pulsarr_api_key": "key"}
                self.assertEqual(self.mm.test_pulsarr_connection(settings),
                                 {"ok": True, "message": "Connected to Pulsarr (1 recent request)."})

    def test_wrong_key(self):
        pulsarr = FakeService(self, header="X-API-Key")
        pulsarr.routes["/v1/stats/recent-requests"] = {"items": []}
        result = self.mm.test_pulsarr_connection({"pulsarr_url": pulsarr.url, "pulsarr_api_key": "nope"})
        self.assertEqual(result["message"], "Pulsarr rejected the API key.")

    def test_reads_requests(self):
        pulsarr = FakeService(self, header="X-API-Key")
        pulsarr.routes["/v1/stats/recent-requests"] = {"items": [pulsarr_item("Dune (2021)", user="Sam")]}
        request = self.mm.pulsarr_recent({"pulsarr_url": pulsarr.url, "pulsarr_api_key": "key"})[0]
        self.assertEqual((request["title"], request["kind"], request["user"], request["status"]),
                         ("Dune", "movie", "Sam", "requested"))
        self.assertEqual(request["requested_at"], NOW - 3600)


class DashboardTests(unittest.TestCase):
    """Requests that aren't downloading yet, from Radarr, Sonarr and Pulsarr."""

    def setUp(self):
        self.mm = load_validator(self)
        self.radarr = FakeService(self)
        self.radarr.routes["/api/v3/queue"] = {"records": []}
        self.radarr.routes["/api/v3/movie"] = []
        self.sonarr = FakeService(self)
        self.sonarr.routes["/api/v3/queue"] = {"records": []}
        self.sonarr.routes["/api/v3/calendar"] = []
        self.pulsarr = FakeService(self, header="X-API-Key")
        self.pulsarr.routes["/v1/stats/recent-requests"] = {"items": []}
        self.qbit = FakeQbit(self)
        configure(self.mm, radarr_url=self.radarr.url, radarr_api_key="key",
                  sonarr_url=self.sonarr.url, sonarr_api_key="key",
                  qbittorrent_url=self.qbit.url, qbittorrent_username="admin", qbittorrent_password="secret",
                  pulsarr_url=self.pulsarr.url, pulsarr_api_key="key")

    def dashboard(self, now=NOW):
        return self.mm.build_dashboard(dict(self.mm.CONFIG), now=now)

    def movie(self, title, added, **extra):
        return dict({"title": title, "year": 2026, "monitored": True, "hasFile": False,
                     "isAvailable": True, "added": iso(added)}, **extra)

    def test_new_movie_is_searching_then_warns(self):
        self.radarr.routes["/api/v3/movie"] = [
            self.movie("Dune: Part Three", NOW - 3600),
            self.movie("Old Request", NOW - 3 * 86400),
            self.movie("In Cinemas", NOW - 600, isAvailable=False),
            self.movie("Have It", NOW - 600, hasFile=True),
            self.movie("Ancient", NOW - 30 * 86400),
        ]
        requests = {r["title"]: r for r in self.dashboard()["requests"]}
        self.assertEqual(set(requests), {"Dune: Part Three (2026)", "Old Request (2026)", "In Cinemas (2026)"})
        self.assertEqual(requests["Dune: Part Three (2026)"]["status"], "Searching for a release")
        self.assertEqual(requests["Old Request (2026)"]["level"], "warning")
        self.assertIn("3 days with no release found", requests["Old Request (2026)"]["status"])
        self.assertIn("Not released yet", requests["In Cinemas (2026)"]["status"])
        self.assertEqual(requests["In Cinemas (2026)"]["headline"], "Not released yet")

    def test_aired_episodes_grouped_per_show_and_skip_downloading_ones(self):
        def episode(number, aired, has_file=False):
            return {"seasonNumber": 38, "episodeNumber": number, "airDateUtc": iso(aired), "hasFile": has_file,
                    "monitored": True, "series": {"title": "The Simpsons"}}
        self.sonarr.routes["/api/v3/calendar"] = [
            episode(8, NOW - 2 * 86400), episode(9, NOW - 7200), episode(10, NOW - 3600, has_file=True),
            episode(11, NOW + 86400),
        ]
        self.sonarr.routes["/api/v3/queue"] = {"records": [sonarr_record()]}  # S38E09 is downloading
        self.qbit.torrents = [torrent()]
        data = self.dashboard()
        request = data["requests"][0]
        self.assertEqual(len(data["requests"]), 1)
        self.assertEqual((request["title"], request["episodes"]), ("The Simpsons", ["S38E08"]))
        self.assertEqual(request["level"], "warning")
        self.assertIn("Aired 2 days ago", request["status"])
        self.assertTrue(any("start=" in call for call in self.sonarr.calls))

    def test_pulsarr_adds_who_asked_and_pending_requests(self):
        self.radarr.routes["/api/v3/movie"] = [self.movie("Dune: Part Three", NOW - 3600)]
        self.pulsarr.routes["/v1/stats/recent-requests"] = {"items": [
            pulsarr_item("Dune: Part Three", user="Sam"),
            pulsarr_item("Severance", kind="show", status="pending_approval", user="Alex"),
            pulsarr_item("The Bear", kind="show", status="grabbed"),
        ]}
        requests = {r["title"]: r for r in self.dashboard()["requests"]}
        self.assertEqual(set(requests), {"Dune: Part Three (2026)", "Severance"})
        self.assertEqual(requests["Dune: Part Three (2026)"]["requested_by"], "Sam")
        self.assertEqual(requests["Severance"]["status"], "Waiting for approval in Pulsarr")
        self.assertEqual(requests["Severance"]["requested_by"], "Alex")
        self.assertEqual(requests["Severance"]["headline"], "Awaiting approval")

    def test_downloads_show_who_requested_them(self):
        self.sonarr.routes["/api/v3/queue"] = {"records": [sonarr_record()]}
        self.qbit.torrents = [torrent()]
        self.pulsarr.routes["/v1/stats/recent-requests"] = {"items": [
            pulsarr_item("The Simpsons", kind="show", status="grabbed", user="Sam", requested=NOW - 7200)]}
        item = self.dashboard()["items"][0]
        self.assertEqual(item["requested_by"], "Sam")
        self.assertEqual(item["timeline"]["requested"], NOW - 7200)
        self.assertEqual(self.dashboard()["requests"], [], "already downloading, so not a request")

    def test_finished_downloads_are_not_waiting_again(self):
        """Once a download finishes it leaves the queue, but Pulsarr and the
        cached wanted list can still say it's missing for a while."""
        self.sonarr.routes["/api/v3/queue"] = {"records": [sonarr_record()]}
        self.qbit.torrents = [torrent(progress=1, state="stalledUP", completion_on=NOW - 600)]
        self.mm.track_downloads(dict(self.mm.CONFIG), now=NOW)
        self.sonarr.routes["/api/v3/queue"] = {"records": []}
        self.qbit.torrents = []
        self.sonarr.routes["/api/v3/calendar"] = [
            {"seasonNumber": 38, "episodeNumber": 9, "airDateUtc": iso(NOW - 7200), "hasFile": False,
             "monitored": True, "series": {"title": "The Simpsons"}}]
        self.pulsarr.routes["/v1/stats/recent-requests"] = {"items": [
            pulsarr_item("The Simpsons", kind="show", user="Sam", requested=NOW - 7200)]}
        data = self.dashboard(NOW + 60)
        self.assertEqual(data["requests"], [])
        self.assertEqual(data["items"][0]["requested_by"], "Sam")

    def test_pulsarr_problem_shows_as_a_source(self):
        configure(self.mm, **dict(self.mm.CONFIG, pulsarr_api_key="wrong"))
        sources = self.dashboard()["sources"]
        self.assertFalse(sources["Pulsarr"]["ok"])
        self.assertIn("Pulsarr", sources["Pulsarr"]["message"])

    def test_wanted_lists_are_cached(self):
        self.dashboard()
        self.dashboard(NOW + 60)
        self.assertEqual(sum("/api/v3/movie" in call for call in self.radarr.calls), 1)
        self.dashboard(NOW + 301)
        self.assertEqual(sum("/api/v3/movie" in call for call in self.radarr.calls), 2)

    def test_dashboard_includes_indexers_and_problems(self):
        prowlarr = fake_prowlarr(self, failing=[1])
        configure(self.mm, **dict(self.mm.CONFIG, prowlarr_url=prowlarr.url, prowlarr_api_key="key"))
        data = self.dashboard()
        self.assertEqual(data["indexers"]["total"], 2)
        self.assertEqual([f["name"] for f in data["indexers"]["failing"]], ["IndexerX"])
        self.assertIn("Indexer failing: IndexerX", [p["title"] for p in data["problems"]])
        self.assertTrue(data["requests_on"])


if __name__ == "__main__":
    unittest.main()
