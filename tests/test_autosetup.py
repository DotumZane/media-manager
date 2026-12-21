"""Automatic setup: find the apps in Docker, work out folders, set the apps up."""
import json
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from helpers import configure, load_validator
from test_downloads import serve


class FakeArr:
    """Radarr, Sonarr or Prowlarr: just the API calls automatic setup makes."""

    def __init__(self, test, kind, key="arr-key"):
        self.kind = kind
        self.clients = []
        self.cdh = {"id": 1, "enableCompletedDownloadHandling": True, "autoRedownloadFailed": True}
        self.roots = []
        self.applications = []
        self.calls = []
        outer = self
        version = "v1" if kind == "prowlarr" else "v3"

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def handle_any(self, method):
                path = urlsplit(self.path).path
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                outer.calls.append((method, path, body))
                if self.headers.get("X-Api-Key") != key:
                    return self.reply(401, {"message": "Unauthorized"})
                api = f"/api/{version}"
                routes = {
                    ("GET", f"{api}/system/status"): lambda: (200, {"version": "5.0"}),
                    ("GET", f"{api}/downloadclient"): lambda: (200, outer.clients),
                    ("GET", f"{api}/downloadclient/schema"): lambda: (200, [
                        {"implementation": "Transmission", "fields": []},
                        {"implementation": "QBittorrent", "name": "", "enable": False, "fields": [
                            {"name": "host", "value": "localhost"}, {"name": "port", "value": 8080},
                            {"name": "useSsl", "value": False}, {"name": "username"}, {"name": "password"},
                            {"name": "movieCategory" if kind == "radarr" else "tvCategory",
                             "value": "radarr" if kind == "radarr" else "tv-sonarr"}]}]),
                    ("POST", f"{api}/downloadclient"): lambda: (outer.clients.append(body), (201, body))[1],
                    ("GET", f"{api}/config/downloadclient"): lambda: (200, outer.cdh),
                    ("PUT", f"{api}/config/downloadclient/1"): lambda: (outer.cdh.update(body), (202, body))[1],
                    ("GET", f"{api}/rootfolder"): lambda: (200, outer.roots),
                    ("POST", f"{api}/rootfolder"): lambda: (outer.roots.append(body), (201, body))[1],
                    ("GET", f"{api}/applications"): lambda: (200, outer.applications),
                    ("GET", f"{api}/applications/schema"): lambda: (200, [
                        {"implementation": "Radarr", "fields": [{"name": "prowlarrUrl"}, {"name": "baseUrl"},
                                                                {"name": "apiKey"}]},
                        {"implementation": "Sonarr", "fields": [{"name": "prowlarrUrl"}, {"name": "baseUrl"},
                                                                {"name": "apiKey"}]}]),
                    ("POST", f"{api}/applications"): lambda: (outer.applications.append(body), (201, body))[1],
                }
                handler = routes.get((method, path))
                if handler is None:
                    return self.reply(404, {"message": "Not found"})
                self.reply(*handler())

            def do_GET(self):
                self.handle_any("GET")

            def do_POST(self):
                self.handle_any("POST")

            def do_PUT(self):
                self.handle_any("PUT")

        self.url = serve(test, Handler)
        self.port = int(self.url.rsplit(":", 1)[1])
        self.key = key


class FakeQbit:
    def __init__(self, test, password="secret"):
        self.categories = {}
        self.prefs = {"auto_tmm_enabled": False}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send(self, status, body=b"", cookie=False):
                self.send_response(status)
                if cookie:
                    self.send_header("Set-Cookie", "SID=s1; path=/")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def signed_in(self):
                return "SID=s1" in (self.headers.get("Cookie") or "")

            def do_GET(self):
                if not self.signed_in():
                    return self.send(403, b"Forbidden")
                path = urlsplit(self.path).path
                if path == "/api/v2/app/version":
                    return self.send(200, b"v5.0.1")
                if path == "/api/v2/torrents/categories":
                    return self.send(200, json.dumps(outer.categories).encode())
                if path == "/api/v2/app/preferences":
                    return self.send(200, json.dumps(outer.prefs).encode())
                self.send(404)

            def do_POST(self):
                form = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()).items()}
                path = urlsplit(self.path).path
                if path == "/api/v2/auth/login":
                    return self.send(200, b"Ok.", cookie=True) if form.get("password") == password else self.send(200, b"Fails.")
                if not self.signed_in():
                    return self.send(403, b"Forbidden")
                if path in ("/api/v2/torrents/createCategory", "/api/v2/torrents/editCategory"):
                    outer.categories[form["category"]] = {"name": form["category"], "savePath": form["savePath"]}
                    return self.send(200)
                if path == "/api/v2/app/setPreferences":
                    outer.prefs.update(json.loads(form["json"]))
                    return self.send(200)
                self.send(404)

        self.url = serve(test, Handler)
        self.port = int(self.url.rsplit(":", 1)[1])


def container(cid, name, image, mounts, network="eth3", ip="127.0.0.1", running=True):
    return {
        "record": {"Id": cid, "Names": [f"/{name}"], "Image": image, "State": "running" if running else "exited",
                   "Status": "Up", "HostConfig": {"NetworkMode": network}, "Labels": {}},
        "info": {"Id": cid, "Config": {"Env": [], "Image": image},
                 "HostConfig": {"NetworkMode": network},
                 "NetworkSettings": {"Networks": {network: {"IPAddress": ip}}, "Ports": {}},
                 "Mounts": [{"Source": s, "Destination": d} for s, d in mounts]},
    }


class AutoSetupTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        self.share = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.share, ignore_errors=True))
        # Media Manager sees the share at self.share (standing in for /data); Unraid calls it /mnt/user/media.
        self.radarr = FakeArr(self, "radarr")
        self.sonarr = FakeArr(self, "sonarr", key="sonarr-key")
        self.prowlarr = FakeArr(self, "prowlarr", key="prowlarr-key")
        self.qbit = FakeQbit(self)
        self.mm.AUTO_APPS = (
            ("qbittorrent", "qBittorrent", ("qbittorrent",), self.qbit.port),
            ("radarr", "Radarr", ("radarr",), self.radarr.port),
            ("sonarr", "Sonarr", ("sonarr",), self.sonarr.port),
            ("prowlarr", "Prowlarr", ("prowlarr",), self.prowlarr.port),
            ("clamav", "ClamAV", ("clamav",), 3310),
            ("pulsarr", "Pulsarr", ("pulsarr",), 3003),
            ("plex", "Plex", ("plex",), 32400),
        )
        share_host = "/mnt/user/media"
        self.containers = {
            "mm": container("mm", "Media-Manager", "ghcr.io/dotumzane/media-manager:latest",
                            [(share_host, str(self.share)), ("/mnt/user/appdata/mm", "/state")]),
            "q": container("q", "qbittorrent", "lscr.io/linuxserver/qbittorrent:latest",
                           [(share_host + "/Downloads/", "/data"), ("/mnt/user/appdata/qb", "/config")]),
            "r": container("r", "radarr", "lscr.io/linuxserver/radarr", [(share_host, "/data")]),
            "s": container("s", "sonarr", "lscr.io/linuxserver/sonarr", [(share_host, "/data")]),
            "p": container("p", "prowlarr", "lscr.io/linuxserver/prowlarr", []),
            "c": container("c", "ClamAV", "clamav/clamav", [(share_host + "/Downloads/Complete", "/scan")]),
        }
        self.keys = {"r": self.radarr.key, "s": self.sonarr.key, "p": self.prowlarr.key}
        self.mm.socket.gethostname = lambda: "mm"
        self.mm.docker_request = self.docker
        self.mm.read_container_file = lambda cid, path: (
            f"<Config><ApiKey>{self.keys[cid]}</ApiKey></Config>" if cid in self.keys else "")
        self.mm.port_open = lambda host, port, timeout=3: True
        self.mm.persist_settings = lambda updates: configure(self.mm, **dict(self.mm.CONFIG, **updates))
        configure(self.mm, input_path=str(self.share / "Downloads" / "Complete"),
                  quarantine_path=str(self.share / "Quarantine"))

    def docker(self, method, path, payload=None, timeout=5, ok_statuses=(), max_bytes=None):
        if path.startswith("/containers/json"):
            return json.dumps([c["record"] for c in self.containers.values()]).encode()
        cid = path.split("/")[2]
        return json.dumps(self.containers[cid]["info"]).encode()

    def scan(self, **extra):
        return self.mm.autosetup_scan(extra or None)

    def items(self, result):
        return {item["id"]: item for item in result["items"]}

    def apply_all(self, **extra):
        plan = self.scan(**extra)
        chosen = [item["id"] for item in plan["items"] if item["state"] == "change"]
        return self.mm.autosetup_apply(extra, chosen)

    def test_finds_the_apps_and_reads_their_keys(self):
        items = self.items(self.scan(qbittorrent_username="admin", qbittorrent_password="secret"))
        self.assertEqual(items["find:radarr"]["state"], "ok")
        self.assertIn(f"radarr at http://127.0.0.1:{self.radarr.port}", items["find:radarr"]["detail"])
        self.assertEqual(items["find:pulsarr"]["state"], "skip", "optional and not installed")
        self.assertEqual(items["connect:radarr"]["state"], "change")
        self.assertNotIn("arr-key", json.dumps(items), "keys never go to the page")

    def test_works_out_each_apps_view_of_the_folders(self):
        items = self.items(self.scan(qbittorrent_username="admin", qbittorrent_password="secret"))
        self.assertIn("/scan", items["connect:clamav"]["detail"])
        self.assertIn("/data/Quarantine/Pending/Movies", items["radarr:import"]["detail"])
        self.assertIn("saving to /data/Complete/Movies", items["qbit:radarr"]["detail"],
                      "qBittorrent maps only the Downloads folder")
        self.assertIn("saving to /data/Complete/TV", items["qbit:sonarr"]["detail"])

    def test_scan_changes_nothing(self):
        self.scan(qbittorrent_username="admin", qbittorrent_password="secret")
        self.assertEqual(self.radarr.clients, [])
        self.assertTrue(self.radarr.cdh["enableCompletedDownloadHandling"])
        self.assertEqual(self.qbit.categories, {})
        self.assertFalse((self.share / "Quarantine").exists())
        self.assertEqual(self.mm.CONFIG["radarr_url"], "")

    def test_apply_sets_everything_up(self):
        result = self.apply_all(qbittorrent_username="admin", qbittorrent_password="secret")
        self.assertTrue(all(r["ok"] for r in result["results"]), result["results"])
        config = self.mm.CONFIG
        self.assertEqual(config["radarr_url"], f"http://127.0.0.1:{self.radarr.port}")
        self.assertEqual(config["radarr_api_key"], "arr-key")
        self.assertEqual(config["sonarr_import_root"], "/data/Quarantine/Pending/TV")
        self.assertEqual((config["clamav_host"], config["clamav_scan_root"]), ("127.0.0.1", "/scan"))
        self.assertEqual(config["qbittorrent_password"], "secret")
        self.assertTrue((self.share / "Downloads" / "Complete" / "Movies").is_dir())
        self.assertTrue((self.share / "Quarantine" / "Pending" / "TV").is_dir())
        client = self.radarr.clients[0]
        fields = {f["name"]: f.get("value") for f in client["fields"]}
        self.assertEqual((fields["host"], fields["port"], fields["password"], fields["movieCategory"]),
                         ("127.0.0.1", self.qbit.port, "secret", "radarr"))
        self.assertFalse(self.radarr.cdh["enableCompletedDownloadHandling"])
        self.assertTrue(self.radarr.cdh["autoRedownloadFailed"], "other download settings are kept")
        self.assertEqual(self.radarr.roots, [{"path": "/data/Movies"}])
        self.assertTrue((self.share / "Movies").is_dir())
        self.assertEqual(self.qbit.categories["radarr"]["savePath"], "/data/Complete/Movies")
        self.assertEqual(self.qbit.categories["tv-sonarr"]["savePath"], "/data/Complete/TV")
        self.assertTrue(self.qbit.prefs["auto_tmm_enabled"])
        linked = {a["implementation"]: {f["name"]: f.get("value") for f in a["fields"]}
                  for a in self.prowlarr.applications}
        self.assertEqual(linked["Radarr"]["baseUrl"], f"http://127.0.0.1:{self.radarr.port}")
        self.assertEqual(linked["Sonarr"]["apiKey"], "sonarr-key")
        after = {item["id"]: item["state"] for item in result["items"]}
        self.assertNotIn("change", after.values(), after)

    def test_apply_only_does_what_was_ticked(self):
        self.mm.autosetup_apply({"qbittorrent_username": "admin", "qbittorrent_password": "secret"}, ["radarr:cdh"])
        self.assertFalse(self.radarr.cdh["enableCompletedDownloadHandling"])
        self.assertTrue(self.sonarr.cdh["enableCompletedDownloadHandling"])
        self.assertEqual(self.radarr.clients, [])

    def test_existing_setup_is_left_alone(self):
        self.radarr.clients = [{"implementation": "QBittorrent", "fields": [{"name": "movieCategory", "value": "movies"}]}]
        self.radarr.roots = [{"path": "/data/Films"}]
        self.qbit.categories = {"movies": {"name": "movies", "savePath": "/data/Complete/Movies"}}
        items = self.items(self.scan(qbittorrent_username="admin", qbittorrent_password="secret"))
        self.assertEqual(items["radarr:client"]["state"], "ok")
        self.assertIn('"movies"', items["radarr:client"]["detail"])
        self.assertEqual(items["radarr:root"]["state"], "ok")
        self.assertEqual(items["qbit:radarr"]["state"], "ok", "uses Radarr's own category name")

    def test_wrong_category_folder_is_fixed(self):
        self.qbit.categories = {"radarr": {"name": "radarr", "savePath": "/downloads/movies"}}
        items = self.items(self.scan(qbittorrent_username="admin", qbittorrent_password="secret"))
        self.assertIn("from /downloads/movies to /data/Complete/Movies", items["qbit:radarr"]["detail"])

    def test_without_qbittorrent_sign_in_it_asks(self):
        items = self.items(self.scan())
        self.assertEqual(items["connect:qbittorrent"]["state"], "manual")
        self.assertIn("username and password", items["connect:qbittorrent"]["detail"])
        self.assertEqual(items["radarr:client"]["state"], "manual")
        self.assertEqual(items["radarr:cdh"]["state"], "change", "the rest still works")

    def test_app_that_cant_see_the_share_gets_instructions(self):
        self.containers["r"]["info"]["Mounts"] = [{"Source": "/mnt/user/other", "Destination": "/movies"}]
        items = self.items(self.scan(qbittorrent_username="admin", qbittorrent_password="secret"))
        self.assertEqual(items["radarr:import"]["state"], "manual")
        self.assertIn("map /mnt/user/media to /data", items["radarr:import"]["detail"])
        self.assertEqual(items["radarr:root"]["state"], "manual")

    def test_clamav_must_see_the_complete_folder(self):
        self.containers["c"]["info"]["Mounts"] = []
        items = self.items(self.scan())
        self.assertEqual(items["connect:clamav"]["state"], "manual")
        self.assertIn("/mnt/user/media/Downloads/Complete to /scan", items["connect:clamav"]["detail"])

    def test_missing_and_stopped_apps(self):
        del self.containers["q"]
        self.containers["s"]["record"]["State"] = "exited"
        items = self.items(self.scan())
        self.assertEqual(items["find:qbittorrent"]["state"], "manual")
        self.assertIn("Install qBittorrent", items["find:qbittorrent"]["detail"])
        self.assertIn("isn't running", items["find:sonarr"]["detail"])
        self.assertNotIn("sonarr:cdh", items)

    def test_refused_change_is_reported(self):
        def broken(*args, **kwargs):
            raise self.mm.HTTPError("http://x", 400, "Bad", {}, None)
        plan = self.mm.plan_setup(dict(self.mm.CONFIG), {})
        item = next(i for i in plan["items"] if i["id"] == "radarr:cdh")
        self.mm.api_call = broken
        self.mm.plan_setup = lambda settings, extra=None: plan
        self.mm.autosetup_scan = lambda extra=None: {"ok": True, "items": []}
        result = self.mm.autosetup_apply({}, [item["id"]])
        self.assertFalse(result["results"][0]["ok"])
        self.assertIn("Completed Download Handling", result["results"][0]["message"])

    def test_without_docker_it_explains(self):
        def no_socket(*args, **kwargs):
            raise FileNotFoundError("no socket")
        self.mm.docker_request = no_socket
        result = self.scan()
        self.assertFalse(result["ok"])
        self.assertIn("Docker socket", result["message"])

    def test_paths(self):
        mounts = [("/mnt/user/media", "/data"), ("/mnt/user/media/Downloads", "/downloads")]
        self.assertEqual(self.mm.path_inside(mounts, "/mnt/user/media/Downloads/Complete"), "/downloads/Complete")
        self.assertEqual(self.mm.path_inside(mounts, "/mnt/user/media2/x"), "")
        self.assertEqual(self.mm.path_on_host(mounts, "/data/Quarantine"), "/mnt/user/media/Quarantine")


class SetupModeTests(unittest.TestCase):
    def test_new_installs_are_automatic_and_old_ones_stay_manual(self):
        mm = load_validator(self)
        self.assertEqual(mm.normalize_settings({})["setup_mode"], "auto")
        mm.CONFIG_FILE.write_text(json.dumps({"radarr_url": ""}))
        self.assertEqual(mm.load_settings()["setup_mode"], "manual")
        with self.assertRaises(ValueError):
            mm.normalize_settings({"setup_mode": "magic"})


if __name__ == "__main__":
    unittest.main()
