"""Low disk space, Coming soon, Pulsarr approvals and settings backup/restore."""
import json
import threading
import unittest
import urllib.request
from collections import namedtuple

from helpers import configure, load_validator
from test_actions import Recorder
from test_dashboard import FakeService, iso
from test_downloads import NOW, FakeQbit

Usage = namedtuple("Usage", "total used free")
GB = 1024 ** 3


class DiskSpaceTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        self.free = 500 * GB
        self.mm.shutil.disk_usage = lambda path: Usage(2000 * GB, 2000 * GB - self.free, self.free)

    def test_same_disk_is_listed_once(self):
        disks = self.mm.disk_space()
        self.assertEqual(disks, [{"label": "Downloads and Quarantine", "free": 500 * GB, "total": 2000 * GB}])

    def test_low_space_is_a_problem_until_it_recovers(self):
        configure(self.mm, **dict(self.mm.CONFIG, min_free_gb=600))
        self.mm.check_disk_space()
        problem = self.mm.PROBLEMS["disk:Downloads and Quarantine"]
        self.assertEqual(problem["title"], "Low disk space: Downloads and Quarantine")
        self.assertIn("Only 500 GB free (warning below 600 GB)", problem["detail"])
        self.free = 700 * GB
        self.mm.check_disk_space()
        self.assertEqual(self.mm.PROBLEMS, {})

    def test_zero_turns_it_off(self):
        configure(self.mm, **dict(self.mm.CONFIG, min_free_gb=0))
        self.free = 1
        self.mm.check_disk_space()
        self.assertEqual(self.mm.PROBLEMS, {})

    def test_default_limit_is_50_gb(self):
        self.assertEqual(self.mm.CONFIG["min_free_gb"], 50)


class ComingSoonAndApprovalTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        self.radarr = FakeService(self)
        self.radarr.routes["/api/v3/queue"] = {"records": []}
        self.radarr.routes["/api/v3/movie"] = []
        self.approvals = []
        self.pulsarr = Recorder(self, {
            "/v1/stats/recent-requests": {"items": []},
            "/v1/approval/requests": lambda: {"success": True, "approvalRequests": self.approvals,
                                              "total": len(self.approvals)},
            ("POST", "/v1/approval/requests/7/approve"): {"success": True, "message": "ok"},
            ("POST", "/v1/approval/requests/7/reject"): {"success": True, "message": "ok"},
        })
        self.qbit = FakeQbit(self)
        configure(self.mm, radarr_url=self.radarr.url, radarr_api_key="key",
                  qbittorrent_url=self.qbit.url, qbittorrent_username="admin", qbittorrent_password="secret",
                  pulsarr_url=self.pulsarr.url, pulsarr_api_key="key")

    def requests(self, now=NOW):
        return {r["title"]: r for r in self.mm.build_dashboard(dict(self.mm.CONFIG), now=now)["requests"]}

    def approval(self, **extra):
        return dict({"id": 7, "userId": 2, "userName": "Sam", "contentType": "movie", "contentTitle": "Dune: Part Three",
                     "status": "pending", "triggeredBy": "quota_exceeded", "approvalReason": "Over the weekly quota",
                     "createdAt": iso(NOW - 600)}, **extra)

    def test_unreleased_movies_are_coming_soon(self):
        movie = {"title": "The Hunger Games", "year": 2026, "monitored": True, "hasFile": False,
                 "isAvailable": False, "added": iso(NOW - 3600)}
        self.radarr.routes["/api/v3/movie"] = [movie, dict(movie, title="Out Now", isAvailable=True)]
        requests = self.requests()
        self.assertTrue(requests["The Hunger Games (2026)"]["coming_soon"])
        self.assertFalse(requests["Out Now (2026)"]["coming_soon"])

    def test_pending_approval_can_be_approved(self):
        self.approvals = [self.approval()]
        request = self.requests()["Dune: Part Three"]
        self.assertEqual((request["headline"], request["level"], request["requested_by"]),
                         ("Awaiting approval", "warning", "Sam"))
        self.assertEqual(request["status"], "Waiting for your approval in Pulsarr: Over the weekly quota")
        self.assertEqual(request["actions"], ["approve", "reject"])
        self.assertNotIn("approval_id", request, "ids stay on the server")
        message = self.mm.run_action(dict(self.mm.CONFIG), "approve", request["key"])
        self.assertEqual(message, "Approved Dune: Part Three in Pulsarr. It's being sent to Radarr.")
        call = self.pulsarr.find("POST", "/v1/approval/requests/7/approve")[0]
        self.assertEqual(json.loads(call[2]), {"notes": "Approved in Media Manager"})

    def test_reject(self):
        self.approvals = [self.approval()]
        request = self.requests()["Dune: Part Three"]
        self.assertEqual(self.mm.run_action(dict(self.mm.CONFIG), "reject", request["key"]),
                         "Rejected Dune: Part Three in Pulsarr.")
        self.assertEqual(len(self.pulsarr.find("POST", "/v1/approval/requests/7/reject")), 1)

    def test_api_key_not_allowed_to_approve_is_explained(self):
        self.pulsarr.routes[("POST", "/v1/approval/requests/7/approve")] = (401, {"message": "User not authenticated"})
        self.approvals = [self.approval()]
        request = self.requests()["Dune: Part Three"]
        with self.assertRaises(ValueError) as caught:
            self.mm.run_action(dict(self.mm.CONFIG), "approve", request["key"])
        self.assertIn("Approve it in Pulsarr instead", str(caught.exception))

    def test_approval_merges_with_radarr_entry(self):
        self.radarr.routes["/api/v3/movie"] = [{"title": "Dune: Part Three", "year": 2026, "monitored": True,
                                                "hasFile": False, "isAvailable": True, "added": iso(NOW - 3600)}]
        self.approvals = [self.approval()]
        requests = self.requests()
        self.assertEqual(list(requests), ["Dune: Part Three (2026)"])
        self.assertEqual(requests["Dune: Part Three (2026)"]["actions"], ["approve", "reject"])

    def test_older_pulsarr_without_approvals_is_fine(self):
        del self.pulsarr.routes["/v1/approval/requests"]
        self.assertEqual(self.requests(), {})


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        configure(self.mm, **dict(self.mm.CONFIG, radarr_url="http://radarr:7878", radarr_api_key="secret-key",
                                  min_free_gb=75))
        server = self.mm.ThreadingHTTPServer(("127.0.0.1", 0), self.mm.SetupHandler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_address[1]}"
        self.cookie = self.call("/api/login", {"username": "admin", "password": "test-password"})[1]["Set-Cookie"].split(";")[0]

    def call(self, path, body=None, cookie=""):
        request = urllib.request.Request(self.base + path, data=json.dumps(body).encode() if body is not None else None,
                                         headers={"Content-Type": "application/json", "Cookie": cookie})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, dict(response.headers), json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, dict(error.headers), json.loads(error.read() or b"{}")

    def test_backup_needs_sign_in(self):
        self.assertEqual(self.call("/api/backup")[0], 401)

    def test_backup_and_restore(self):
        status, headers, backup = self.call("/api/backup", cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertEqual(backup["settings"]["radarr_api_key"], "secret-key")
        configure(self.mm, **dict(self.mm.CONFIG, radarr_url="", radarr_api_key="", min_free_gb=10))
        status, _, result = self.call("/api/restore", backup, self.cookie)
        self.assertEqual(status, 200)
        self.assertEqual((self.mm.CONFIG["radarr_url"], self.mm.CONFIG["radarr_api_key"], self.mm.CONFIG["min_free_gb"]),
                         ("http://radarr:7878", "secret-key", 75))
        self.assertNotIn("radarr_api_key", result["settings"], "secrets aren't sent back")
        self.assertTrue((self.mm.STATE / "config.json").exists())

    def test_backup_without_secrets_keeps_current_ones(self):
        _, _, backup = self.call("/api/backup?secrets=0", cookie=self.cookie)
        self.assertEqual(backup["settings"]["radarr_api_key"], "")
        self.assertFalse(backup["includes_secrets"])
        self.call("/api/restore", backup, self.cookie)
        self.assertEqual(self.mm.CONFIG["radarr_api_key"], "secret-key")

    def test_restore_rejects_other_files(self):
        status, _, result = self.call("/api/restore", {"radarr_url": "http://evil"}, self.cookie)
        self.assertEqual(status, 400)
        self.assertIn("isn't a Media Manager settings backup", result["message"])
        self.assertEqual(self.mm.CONFIG["radarr_url"], "http://radarr:7878")

    def test_restore_validates_settings(self):
        _, _, backup = self.call("/api/backup", cookie=self.cookie)
        backup["settings"]["min_free_gb"] = "lots"
        status, _, _ = self.call("/api/restore", backup, self.cookie)
        self.assertEqual(status, 400)
        self.assertEqual(self.mm.CONFIG["min_free_gb"], 75)


if __name__ == "__main__":
    unittest.main()
