"""Asking Sonarr/Radarr why staged files weren't imported."""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from helpers import FakeClock, configure, lines, load_validator, run_threads_inline


class FakeSonarr:
    def __init__(self, test):
        self.commands = []
        self.folders_asked = []
        self.rejections = {}      # file name -> [reasons]
        self.manualimport_ok = True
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

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                outer.commands.append(json.loads(self.rfile.read(length)))
                self.reply(201, {"id": len(outer.commands)})

            def do_GET(self):
                url = urlsplit(self.path)
                if url.path != "/api/v3/manualimport":
                    return self.reply(404, {})
                if not outer.manualimport_ok:
                    return self.reply(500, {})
                outer.folders_asked.append(parse_qs(url.query)["folder"][0])
                items = [{"path": f"/data/Quarantine/Pending/TV/Show/{name}",
                          "rejections": [{"reason": r, "type": "permanent"} for r in reasons]}
                         for name, reasons in outer.rejections.items()]
                self.reply(200, items)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        test.addCleanup(server.server_close)
        test.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_address[1]}"


class ImportResultTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        self.clock = FakeClock(5_000_000.0).install(self.mm)
        run_threads_inline(self.mm)
        self.sonarr = FakeSonarr(self)
        configure(self.mm, sonarr_url=self.sonarr.url, sonarr_api_key="key")
        folder = self.mm.QUARANTINE / "Pending" / "TV" / "Show"
        folder.mkdir(parents=True)
        (folder / "S01E01.mkv").write_text("x")
        (folder / "S01E02.mkv").write_text("x")
        self.mm.remember("s1", "TV/Show", "APPROVED")
        self.mm.queue_import("s1", "TV", "TV/Show", folder)

    def row(self):
        return self.mm.db.execute("SELECT state, attempts, note FROM imports WHERE signature='s1'").fetchone()

    def round(self, seconds=0):
        self.clock.now += seconds
        self.mm.process_pending_imports()

    def test_rejected_files_mark_needs_attention_and_stop_resending(self):
        self.round()                       # first request accepted
        self.assertEqual(len(self.sonarr.commands), 1)
        self.sonarr.rejections = {"S01E01.mkv": ["Not an upgrade for existing episode file(s)"],
                                  "S01E02.mkv": ["Not an upgrade for existing episode file(s)"]}
        self.round(300)
        state, _, note = self.row()
        self.assertEqual(state, "BLOCKED")
        self.assertEqual(note, "Sonarr won't import 2 files: Not an upgrade for existing episode file(s)")
        self.assertEqual(len(self.sonarr.commands), 1, "no point sending it again")
        self.assertEqual(self.sonarr.folders_asked, ["/data/Quarantine/Pending/TV/Show"])
        self.assertEqual(len(lines(self.mm, "IMPORT BLOCKED")), 1)
        self.assertIn("imports:blocked", self.mm.PROBLEMS)
        item = self.mm.get_media_history(10, 0, "")["items"][0]
        self.assertEqual((item["import_state"], item["import_note"]), ("BLOCKED", note))

    def test_blocked_rechecks_hourly_and_resumes_when_fixed(self):
        self.round()
        self.sonarr.rejections = {"S01E01.mkv": ["Unknown Series"], "S01E02.mkv": ["Unknown Series"]}
        self.round(300)
        asked = len(self.sonarr.folders_asked)
        for _ in range(11):
            self.round(300)
        self.assertEqual(len(self.sonarr.folders_asked), asked, "not asked again within the hour")
        self.sonarr.rejections = {"S01E01.mkv": [], "S01E02.mkv": []}  # series added in Sonarr
        self.round(300)
        self.assertEqual(self.row()[0], "QUEUED")
        self.assertEqual(len(self.sonarr.commands), 2)
        self.assertEqual(len(lines(self.mm, "IMPORT UNBLOCKED")), 1)
        self.assertNotIn("imports:blocked", self.mm.PROBLEMS)

    def test_some_files_importable_keeps_trying(self):
        self.round()
        self.sonarr.rejections = {"S01E01.mkv": ["Sample"], "S01E02.mkv": []}
        self.round(300)
        self.assertEqual(self.row()[0], "QUEUED")
        self.assertEqual(len(self.sonarr.commands), 2)

    def test_accepted_but_unfinished_backs_off_to_hourly(self):
        sent_at = []
        for _ in range(40):
            before = len(self.sonarr.commands)
            self.round(300)
            if len(self.sonarr.commands) > before:
                sent_at.append(self.clock.now)
        gaps = [round((b - a) / 60) for a, b in zip(sent_at, sent_at[1:])]
        self.assertEqual(gaps[:4], [5, 10, 20, 40])
        self.assertTrue(all(g == 60 for g in gaps[4:]), gaps)
        self.assertIn("accepted the import but hasn't moved the files", self.row()[2])

    def test_if_sonarr_cant_say_why_it_just_retries(self):
        self.round()
        self.sonarr.manualimport_ok = False
        self.round(300)
        self.assertEqual(self.row()[0], "QUEUED")
        self.assertEqual(len(self.sonarr.commands), 2)

    def test_empty_folder_still_means_imported(self):
        self.round()
        for path in (self.mm.QUARANTINE / "Pending" / "TV" / "Show").iterdir():
            path.unlink()
        self.round(300)
        self.assertEqual(self.mm.db.execute("SELECT state FROM imports").fetchone()[0], "IMPORTED")


if __name__ == "__main__":
    unittest.main()
