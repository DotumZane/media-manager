"""The setup page's server: sign-in, lockout, health and settings."""
import json
import threading
import unittest
import urllib.error
import urllib.request

from helpers import configure, load_validator


class WebTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        server = self.mm.ThreadingHTTPServer(("127.0.0.1", 0), self.mm.SetupHandler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_address[1]}"
        self.cookie = ""

    def request(self, path, body=None):
        headers = {"Content-Type": "application/json"}
        if self.cookie:
            headers["Cookie"] = self.cookie
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.base + path, data=data, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, dict(response.headers), json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as error:
            return error.code, dict(error.headers), json.loads(error.read() or b"{}")

    def sign_in(self, password="test-password"):
        status, headers, body = self.request("/api/login", {"username": "admin", "password": password})
        if status == 200:
            self.cookie = headers["Set-Cookie"].split(";")[0]
        return status, headers, body

    def test_settings_need_sign_in(self):
        status, _, _ = self.request("/api/config")
        self.assertEqual(status, 401)

    def test_sign_in_works_and_hides_api_keys(self):
        configure(self.mm, radarr_url="http://radarr:7878", radarr_api_key="secret-key")
        self.assertEqual(self.sign_in()[0], 200)
        status, _, body = self.request("/api/config")
        self.assertEqual(status, 200)
        self.assertNotIn("radarr_api_key", body["settings"])
        self.assertTrue(body["settings"]["radarr_api_key_set"])
        self.assertNotIn("secret-key", json.dumps(body))

    def test_lockout_after_five_failed_sign_ins(self):
        for _ in range(5):
            self.assertEqual(self.sign_in("wrong")[0], 401)
        status, headers, body = self.sign_in("wrong")
        self.assertEqual(status, 429)
        self.assertIn("Too many failed sign-ins", body["message"])
        self.assertTrue(int(headers["Retry-After"]) > 0)
        self.assertEqual(self.sign_in()[0], 429, "even the right password waits during a lockout")
        self.assertEqual(len([l for l in self.mm.LOGGED if l.startswith("LOGIN LOCKED")]), 1)

    def test_healthz_is_public_and_reports_lasting_problems(self):
        status, _, body = self.request("/api/healthz")
        self.assertEqual((status, body), (200, {"ok": True}))
        self.mm.problem_set("clamav", "ClamAV is not scanning", "details")
        self.assertEqual(self.request("/api/healthz")[0], 200, "new problems don't flip health yet")
        self.mm.PROBLEMS["clamav"]["since"] -= 16 * 60
        status, _, body = self.request("/api/healthz")
        self.assertEqual((status, body), (503, {"ok": False}), "no details are exposed")

    def test_stalled_downloads_dont_make_the_container_unhealthy(self):
        self.mm.problem_set("download:abc", "Download stalled: Outback Opal Hunters", "Stalled")
        self.mm.PROBLEMS["download:abc"]["since"] -= 3 * 86400
        self.assertEqual(self.request("/api/healthz")[0], 200)

    def test_health_details_need_sign_in(self):
        self.mm.problem_set("imports:Sonarr", "Sonarr imports are failing", "no route to host")
        self.assertEqual(self.request("/api/health")[0], 401)
        self.sign_in()
        status, _, body = self.request("/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(body["problems"][0]["title"], "Sonarr imports are failing")

    def test_saving_rejects_auto_restart_that_cannot_work(self):
        self.sign_in()
        status, _, body = self.request("/api/config", {
            "vpn_enabled": True, "vpn_check_container": "qbittorrent",
            "vpn_shutdown_containers": ["qbittorrent"], "vpn_auto_restart": True,
        })
        self.assertEqual(status, 400)
        self.assertIn("needs qbittorrent to keep running", body["message"])

    def test_saving_and_reloading_settings(self):
        self.sign_in()
        status, _, body = self.request("/api/config", {"clamav_host": "10.0.0.5", "notify_enabled": True,
                                                        "notify_after_minutes": 30})
        self.assertEqual(status, 200)
        self.assertEqual(body["settings"]["clamav_host"], "10.0.0.5")
        saved = json.loads(self.mm.CONFIG_FILE.read_text())
        self.assertEqual((saved["notify_enabled"], saved["notify_after_minutes"]), (True, 30))
        self.assertEqual(self.mm.CONFIG_FILE.stat().st_mode & 0o777, 0o600)

    def test_notify_test_without_docker_explains(self):
        self.sign_in()
        status, _, body = self.request("/api/notify/test", {})
        self.assertEqual(status, 200)
        self.assertFalse(body["ok"])
        self.assertIn("Could not send", body["message"])

    def test_static_pages_are_served(self):
        for path in ("/", "/login.css", "/login.js", "/icon.svg"):
            with self.subTest(path=path):
                with urllib.request.urlopen(self.base + path, timeout=5) as response:
                    self.assertEqual(response.status, 200)


if __name__ == "__main__":
    unittest.main()
