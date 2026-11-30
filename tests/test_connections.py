"""Radarr/Sonarr connection check behind the Test buttons and sidebar dots."""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from helpers import closed_port, load_validator


class FakeArr(BaseHTTPRequestHandler):
    api_key = "good-key"

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path != "/api/v3/system/status":
            self.send_response(404)
            self.end_headers()
            return
        if self.headers.get("X-Api-Key") != self.api_key:
            self.send_response(401)
            self.end_headers()
            return
        body = json.dumps({"appName": "Radarr"}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class ArrConnectionTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        server = ThreadingHTTPServer(("127.0.0.1", 0), FakeArr)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_address[1]}"

    def check(self, url, key):
        return self.mm.test_arr_connection("Radarr", {"radarr_url": url, "radarr_api_key": key})

    def test_connected(self):
        self.assertEqual(self.check(self.url, "good-key"), {"ok": True, "message": "Connected to Radarr."})

    def test_not_set_up_is_reported_separately(self):
        for url, key in (("", "good-key"), (self.url, ""), ("", "")):
            with self.subTest(url=url, key=key):
                result = self.check(url, key)
                self.assertFalse(result["ok"])
                self.assertIs(result["configured"], False)

    def test_wrong_key_is_not_connected(self):
        result = self.check(self.url, "wrong-key")
        self.assertFalse(result["ok"])
        self.assertNotIn("configured", result, "set up, just not connected")
        self.assertIn("rejected the API key", result["message"])

    def test_unreachable_is_not_connected(self):
        result = self.check(f"http://127.0.0.1:{closed_port()}", "good-key")
        self.assertFalse(result["ok"])
        self.assertNotIn("configured", result)
        self.assertIn("Could not reach Radarr", result["message"])

    def test_saved_settings_are_used_when_nothing_is_sent(self):
        # The sidebar dots post {} so the check uses what's saved.
        self.mm.apply_settings(self.mm.normalize_settings({"radarr_url": self.url, "radarr_api_key": "good-key"}))
        candidate = self.mm.request_settings({})
        self.assertTrue(self.mm.test_arr_connection("Radarr", candidate)["ok"])


class FolderCheckTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)

    def check(self):
        return self.mm.test_paths(self.mm.request_settings({}))

    def test_all_present(self):
        result = self.check()
        self.assertTrue(result["ok"])
        self.assertTrue(all(item["ok"] for item in result["details"]))

    def test_missing_tv_folder_is_a_warning_not_a_failure(self):
        (self.mm.INPUT / "TV").rmdir()
        result = self.check()
        self.assertTrue(result["ok"])
        missing = [item for item in result["details"] if not item["ok"]]
        self.assertEqual(len(missing), 1)
        self.assertTrue(missing[0]["optional"])
        self.assertIn("No TV folder", missing[0]["message"])

    def test_unreadable_downloads_folder_fails(self):
        self.mm.apply_settings(self.mm.normalize_settings({"input_path": str(self.mm.TMP / "missing")}))
        self.assertFalse(self.check()["ok"])


if __name__ == "__main__":
    unittest.main()
