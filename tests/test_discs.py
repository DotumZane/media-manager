"""Discs: reading a disc with MakeMKV, picking titles, ripping, encoding with HandBrake and handing off."""
import json
import unittest
from pathlib import Path
from unittest import mock

from helpers import FakeClock, configure, load_validator, run_threads_inline

DRIVES = '''MSG:1005,0,1,"MakeMKV v2.0.0 linux(x64-release) started","%1 started","MakeMKV v2.0.0 linux(x64-release)"
DRV:0,2,999,12,"BD-RE HL-DT-ST BD-RE BU40N 1.02 MO8N95A0612","{label}","/dev/sr0"
DRV:1,256,999,0,"","",""
MSG:5010,0,0,"Failed to open disc","Failed to open disc"
'''
NO_DRIVE = '''MSG:5042,0,0,"The program can't find any usable optical drives.","The program can't find any usable optical drives."
DRV:0,256,999,0,"","",""
'''


def tinfo(index, seconds, size_gb, playlist, segments, chapters=16, resolution="1920x1080", name="Movie"):
    clock = f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
    return "\n".join([
        f'TINFO:{index},2,0,"{name}"',
        f'TINFO:{index},8,0,"{chapters}"',
        f'TINFO:{index},9,0,"{clock}"',
        f'TINFO:{index},10,0,"{size_gb} GB"',
        f'TINFO:{index},11,0,"{int(size_gb * 1024 ** 3)}"',
        f'TINFO:{index},16,0,"{playlist}"',
        f'TINFO:{index},26,0,"{segments}"',
        f'TINFO:{index},27,0,"{name}_t{index:02d}.mkv"',
        f'SINFO:{index},0,19,0,"{resolution}"',
    ])


MOVIE_DISC = "\n".join([tinfo(0, 7845, 32.0, "00800.mpls", "1,2,3", name="Klaus"),
                        tinfo(1, 300, 1.0, "00010.mpls", "9", chapters=2, name="Klaus"),
                        tinfo(2, 180, 0.5, "00011.mpls", "8", chapters=1, name="Klaus")])
DECOY_DISC = "\n".join([tinfo(i, 7845, 32.0, f"{i:05d}.mpls", seg, name="John Wick 3") for i, seg in
                        enumerate(["518,512,514", "518,514,512", "504,512,509", "512,518,514"])])
TV_DISC = "\n".join([tinfo(0, 2580 + 2610 + 2550, 15.0, "00001.mpls", "1,2,3", name="Show"),
                     tinfo(1, 2580, 5.0, "00002.mpls", "1", name="Show"),
                     tinfo(2, 2610, 5.1, "00003.mpls", "2", name="Show"),
                     tinfo(3, 2550, 4.9, "00004.mpls", "3", name="Show"),
                     tinfo(4, 600, 1.0, "00005.mpls", "9", name="Show")])


class FakeDocker:
    """MakeMKV and HandBrake containers, answering the exec calls Media Manager makes."""

    def __init__(self, test, mm):
        self.test, self.mm = test, mm
        self.host = mm.TMP / "host"
        self.movies = self.host / "Movies"
        (self.movies / "Raw").mkdir(parents=True)
        self.label = "KLAUS"
        self.titles = MOVIE_DISC
        self.drive_text = None
        self.execs = {}
        self.calls = []
        self.steps = {}      # tag -> {"cmd", "exit", "log"}
        self.rip_fails = False
        self.mounts = {
            "MakeMKV": [("/mnt/appdata/MakeMKV", "/config"), (str(self.movies / "Raw"), "/output"),
                        (str(self.host), "/storage")],
            "HandBrake-for-Nvidia": [(str(self.host), "/storage"), (str(self.movies / "Encoded"), "/output")],
            # Media Manager sees the Movies share at the same path, so the test can use real folders.
            "selfid": [(str(self.movies), str(self.movies))],
        }
        mm.docker_request = self.request
        patcher = mock.patch.object(mm.socket, "gethostname", return_value="selfid")
        patcher.start()
        test.addCleanup(patcher.stop)

    def to_host(self, container, path):
        return self.mm.path_to_host(self.mounts[container], path)

    def request(self, method, path, payload=None, timeout=5, ok_statuses=(), max_bytes=0):
        self.calls.append((method, path))
        if path.startswith("/containers/json"):
            return json.dumps([
                {"Id": "MakeMKV", "Names": ["/MakeMKV"], "Image": "jlesage/makemkv", "Labels": {}, "State": "running"},
                {"Id": "HandBrake-for-Nvidia", "Names": ["/HandBrake-for-Nvidia"], "Image": "zocker160/handbrake-nvenc:latest",
                 "Labels": {}, "State": "running"},
            ]).encode()
        if path.startswith("/containers/") and path.endswith("/json"):
            name = path.split("/")[2]
            return json.dumps({"Config": {"Env": ["USER_ID=99", "GROUP_ID=100"], "Image": name},
                               "Mounts": [{"Source": s, "Destination": d} for s, d in self.mounts[name]]}).encode()
        if path.endswith("/exec"):
            exec_id = f"e{len(self.execs)}"
            self.execs[exec_id] = (path.split("/")[2], payload)
            return json.dumps({"Id": exec_id}).encode()
        if path.startswith("/exec/") and path.endswith("/start"):
            return self.run(*self.execs[path.split("/")[2]], detach=payload["Detach"])
        if path.startswith("/exec/") and path.endswith("/json"):
            return json.dumps({"ExitCode": 0}).encode()
        return b""

    def run(self, container, payload, detach):
        cmd = payload["Cmd"]
        text = " ".join(cmd)
        if detach:
            tag = text.split("/tmp/")[1].split(".log")[0]
            self.steps[tag] = {"container": container, "cmd": cmd, "user": payload.get("User"), "exit": None, "log": ""}
            return b""
        if cmd[:2] == [self.mm.MAKEMKVCON, "-r"] and cmd[-1] == "disc:9999":
            return (self.drive_text or DRIVES.format(label=self.label)).encode()
        if "info disc:" in text:
            return (DRIVES.format(label=self.label) + self.titles + '\nMSG:5011,0,0,"Operation successfully completed"\n').encode()
        if 'echo "EXIT=' in text:
            tag = text.split("/tmp/")[1].split(".exit")[0]
            step = self.steps[tag]
            exit_text = "" if step["exit"] is None else str(step["exit"])
            return f"EXIT={exit_text}\nLOG=yes\n{step['log']}".encode()
        self.calls.append(("exec", text))
        return b""

    def step(self, name):
        return next(s for tag, s in self.steps.items() if tag.endswith("-" + name) and s["exit"] is None)

    def finish_rip(self, progress_only=False):
        step = self.step("rip")
        cmd = step["cmd"][2] if step["cmd"][0] == "sh" else ""
        parts = cmd.replace("'", "").split(" > ")[0].split()
        title, out = int(parts[-2]), parts[-1]
        step["log"] = "PRGV:100,32768,65536\n"
        if progress_only:
            return
        if not self.rip_fails:
            folder = Path(self.to_host("MakeMKV", out))
            folder.mkdir(parents=True, exist_ok=True)
            name = next(line.split('"')[1] for line in self.titles.splitlines() if line.startswith(f"TINFO:{title},27,"))
            (folder / name).write_bytes(b"rip")
            step["exit"] = 0
        else:
            step["log"] = 'MSG:5003,0,0,"Failed to save title 0 to file /output/x.mkv","x"\n'
            step["exit"] = 1

    def finish_encode(self):
        step = self.step("encode")
        args = step["cmd"][2].replace("'", "")
        out = args.split(" -o ")[1].split(" --format")[0]
        Path(self.to_host("HandBrake-for-Nvidia", out)).write_bytes(b"encoded")
        step["log"] = "Encoding: task 1 of 1, 100.00 % (90 fps, avg 88 fps, ETA 00h00m00s)\r"
        step["exit"] = 0


class DiscTestCase(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        self.mm.DISCS_FEATURE = True       # as with ENABLE_DISCS=true
        run_threads_inline(self.mm)
        self.docker = FakeDocker(self, self.mm)
        self.notes = []
        self.mm.notify = lambda title, message, level="normal": self.notes.append(title)
        self.arr = []
        self.library = []
        self.mm.arr_request = self.arr_request
        self.mm.discdb_get = lambda url: "[]"   # TheDiscDB knows nothing unless a test says so
        configure(self.mm, discs_enabled=True, radarr_url="http://radarr", radarr_api_key="k",
                  sonarr_url="http://sonarr", sonarr_api_key="k")

    def arr_request(self, settings, app, method, path, body=None):
        self.arr.append((app, method, path, body))
        if "lookup" in path:
            if app == "Radarr":
                return json.dumps([{"title": "Klaus", "year": 2019, "tmdbId": 508965},
                                   {"title": "John Wick: Chapter 3 - Parabellum", "year": 2019, "tmdbId": 458156}]).encode()
            return json.dumps([{"title": "The Office", "year": 2005, "tvdbId": 73244, "id": 4}]).encode()
        if path in ("/api/v3/movie", "/api/v3/series") and method == "GET":
            return json.dumps(self.library).encode()
        if path.endswith("qualityprofile"):
            return json.dumps([{"id": 1}, {"id": 6}]).encode()
        if path.endswith("rootfolder"):
            return json.dumps([{"path": "/movies"}]).encode()
        if method == "POST":
            return json.dumps(dict(body, id=99)).encode()
        return b"[]"

    def settings(self):
        return dict(self.mm.CONFIG)

    def read(self):
        self.mm.watch_drive(self.settings())
        return self.mm.DISC

    def tick(self, times=1):
        for _ in range(times):
            self.mm.advance_disc_jobs(self.settings())

    def job(self):
        return self.mm.DISC_JOBS[-1]


class HiddenFeatureTests(unittest.TestCase):
    def test_discs_are_hidden_and_idle_unless_the_container_turns_them_on(self):
        mm = load_validator(self)
        configure(mm, discs_enabled=True)
        self.assertFalse(mm.DISCS_FEATURE)
        self.assertFalse(mm.discs_on(mm.CONFIG), "a saved 'on' setting doesn't wake it")
        self.assertFalse(mm.public_settings()["discs_feature"], "the page hides Discs and Disc ripping")
        mm.DISC_JOBS.append({"id": "x", "state": "ripping", "kind": "movie", "title": "Klaus", "updated": 0,
                             "created": 0, "files": [], "progress": 5, "eta": 0})
        self.assertEqual(mm.dashboard_discs(mm.CONFIG, now=0), [])

    def test_container_setting_turns_them_back_on(self):
        mm = load_validator(self, ENABLE_DISCS="true")
        configure(mm, discs_enabled=True)
        self.assertTrue(mm.discs_on(mm.CONFIG))
        self.assertTrue(mm.public_settings()["discs_feature"])


class ReadingTests(DiscTestCase):
    def test_reads_disc_picks_main_feature_and_suggests_movie(self):
        disc = self.read()
        self.assertEqual((disc["state"], disc["label"], disc["kind"], disc["pick"]), ("ready", "KLAUS", "movie", [0]))
        self.assertEqual(disc["suggestions"][0]["title"], "Klaus")
        self.assertNotIn("record", json.dumps(self.mm.public_disc_state()), "Radarr records stay on the server")
        self.assertIn(("Radarr", "GET", "/api/v3/movie/lookup?term=klaus", None), self.arr)
        user = next(p.get("User") for c, p in self.docker.execs.values() if "info disc:0" in " ".join(p["Cmd"]))
        self.assertEqual(user, "app", "runs as the container's app user so it can use the drive and the key")

    def test_same_disc_is_not_read_twice(self):
        self.read()
        calls = len(self.docker.execs)
        self.read()
        self.assertEqual(len(self.docker.execs), calls + 1, "only the quick drive check")

    def test_no_drive_and_empty_drive(self):
        self.docker.drive_text = NO_DRIVE
        self.assertEqual(self.read()["state"], "no-drive")
        self.docker.drive_text = DRIVES.replace("DRV:0,2,", "DRV:0,0,").format(label="")
        self.assertEqual(self.read()["state"], "empty")

    def test_tv_disc_picks_episodes_not_play_all(self):
        self.docker.titles, self.docker.label = TV_DISC, "THE_OFFICE_S1_D1"
        disc = self.read()
        self.assertEqual((disc["kind"], disc["pick"]), ("tv", [1, 2, 3]))
        self.assertIn(("Sonarr", "GET", "/api/v3/series/lookup?term=the%20office", None), self.arr,
                      "the season and disc number are left out of the search")

    def test_label_cleanup(self):
        self.assertEqual(self.mm.label_search_term("JOHN_WICK_3_PARABELLUM"), "john wick 3 parabellum")
        self.assertEqual(self.mm.label_search_term("STAR_WARS_DISC2_BLURAY"), "star wars")


class LookAlikeTests(DiscTestCase):
    def setUp(self):
        super().setUp()
        self.docker.titles, self.docker.label = DECOY_DISC, "JOHN_WICK_3_PARABELLUM"
        self.discdb = []
        self.mm.discdb_get = self.discdb_get

    def discdb_get(self, url):
        self.discdb.append(url)
        if url.endswith("Parabellum%20%282019%29"):
            return json.dumps([{"name": "2019-4k", "type": "dir"}, {"name": "cover.jpg", "type": "file"}])
        if url.endswith("2019-4k"):
            return json.dumps([{"name": "disc02-summary.txt"}, {"name": "disc02.json"}])
        return ("Name: John Wick: Chapter 3 - Parabellum\nSource file name: 00444.mpls\nDuration: 2:10:45\n"
                "Segment Map: 504,512,509\nType: MainMovie\n\nName: Excommunicado\nSegment Map: 2800\nType: Extra\n")

    def search_for_wick(self):
        self.mm.disc_lookup = lambda settings, term, kind: [{"key": "k1", "kind": "movie", "title": "John Wick", "year": 2019}]
        self.mm.DISC_MATCHES["k1"] = {"kind": "movie", "record": {"title": "John Wick: Chapter 3 - Parabellum", "year": 2019}}

    def test_thediscdb_finds_the_real_movie(self):
        self.search_for_wick()
        disc = self.read()
        self.assertEqual(disc["look_alikes"], 4)
        self.assertEqual(disc["pick"], [2])
        self.assertIn("TheDiscDB knows this disc", disc["discdb"])
        self.assertTrue(self.discdb[0].startswith("https://api.github.com/repos/TheDiscDb/data/contents/data/movie/"))

    def test_unknown_edition_asks_you_to_choose(self):
        self.docker.titles = DECOY_DISC.replace("504,512,509", "518,509,512")
        self.search_for_wick()
        disc = self.read()
        self.assertEqual(disc["pick"], [])
        self.assertIn("doesn't list this edition", disc["discdb"])

    def test_thediscdb_can_be_turned_off(self):
        configure(self.mm, **dict(self.mm.CONFIG, disc_use_discdb=False))
        self.search_for_wick()
        self.assertEqual(self.read()["pick"], [])
        self.assertEqual(self.discdb, [])

    def test_movie_rip_needs_exactly_one_title(self):
        self.search_for_wick()
        self.read()
        with self.assertRaises(ValueError):
            self.mm.start_disc_rip(self.settings(), {"match": "k1", "titles": [0, 1]})


# Like Breaking Bad's season 1 disc 2: the episodes aren't in title order, and title 4
# is a bonus the same length as an episode.
TV_DISC_SHUFFLED = "\n".join([tinfo(0, 60, 0.1, "00002.mpls", "260", name="Show"),
                              tinfo(1, 2891, 11.8, "00767.mpls", "262", name="Show"),
                              tinfo(2, 2884, 11.9, "00763.mpls", "274", name="Show"),
                              tinfo(3, 2862, 11.7, "00764.mpls", "275", name="Show"),
                              tinfo(4, 2870, 11.7, "00790.mpls", "290", name="Show")])
SHUFFLED_SUMMARY = """Name: Crazy Handful of Nothin'
Source file name: 00763.mpls
Duration: 0:48:04
Segment Map: 274
Season: 1
Episode: 6
Type: Episode

Name: Gray Matter
Source file name: 00767.mpls
Duration: 0:48:11
Segment Map: 262
Season: 1
Episode: 5
Type: Episode

Name: A No Rough Stuff Type Deal
Source file name: 00764.mpls
Duration: 0:47:42
Segment Map: 275
Season: 1
Episode: 7
Type: Episode

Name: Making of
Source file name: 00790.mpls
Duration: 0:47:50
Segment Map: 290
Type: Extra
"""


class TvDiscDbTests(DiscTestCase):
    def setUp(self):
        super().setUp()
        configure(self.mm, **dict(self.mm.CONFIG, disc_auto="media_manager"))
        self.docker.titles, self.docker.label = TV_DISC_SHUFFLED, "BREAKING_BAD_S1_D2"
        self.summaries = {"disc02-summary.txt": SHUFFLED_SUMMARY}
        self.fetched = []
        self.mm.discdb_get = self.discdb_get
        original = self.arr_request

        def arr_request(settings, app, method, path, body=None):
            if app == "Sonarr" and "lookup" in path:
                return json.dumps([{"title": "Breaking Bad", "year": 2008, "tvdbId": 81189, "id": 7}]).encode()
            return original(settings, app, method, path, body)
        self.mm.arr_request = arr_request

    def discdb_get(self, url):
        self.fetched.append(url)
        if url.endswith("/series/Breaking%20Bad%20%282008%29"):
            return json.dumps([{"name": "the-complete-series-blu-ray", "type": "dir"},
                               {"name": "cover.jpg", "type": "file"}])
        if url.endswith("the-complete-series-blu-ray"):
            return json.dumps([{"name": name} for name in self.summaries] + [{"name": "disc02.json"}])
        return self.summaries[url.rsplit("/", 1)[1]]

    def names(self):
        return [f["name"] for f in self.job()["files"]]

    def test_episodes_numbered_from_thediscdb_and_ripped(self):
        disc = self.read()
        self.assertEqual(disc["pick"], [1, 2, 3], "the same-length bonus is left out")
        self.assertIn("TheDiscDB knows this disc: season 1, episodes 5 to 7", disc["discdb"])
        self.assertEqual((disc["season"], disc["first_episode"]), (1, 5), "no disc 1 needed")
        self.assertEqual(self.names(), ["Breaking Bad - S01E05 Bluray-1080p", "Breaking Bad - S01E06 Bluray-1080p",
                                        "Breaking Bad - S01E07 Bluray-1080p"])
        self.assertEqual([f["title"] for f in self.job()["files"]], [1, 2, 3])
        self.assertTrue(self.fetched[0].startswith("https://api.github.com/repos/TheDiscDb/data/contents/data/series/"))

    def test_shuffled_titles_keep_their_own_episode_numbers(self):
        self.summaries["disc02-summary.txt"] = SHUFFLED_SUMMARY.replace("Episode: 6", "Episode: 9")
        self.read()
        self.assertEqual(self.names(), ["Breaking Bad - S01E05 Bluray-1080p", "Breaking Bad - S01E09 Bluray-1080p",
                                        "Breaking Bad - S01E07 Bluray-1080p"])

    def test_another_edition_falls_back_to_title_order(self):
        self.summaries["disc02-summary.txt"] = SHUFFLED_SUMMARY.replace("Segment Map: 274", "Segment Map: 999")
        disc = self.read()
        self.assertIn("doesn't list this disc", disc["discdb"])
        self.assertEqual(self.mm.DISC_JOBS, [], "disc 2 without disc 1 still waits")
        self.assertEqual(disc["discdb_episodes"], {})

    def test_two_discs_that_disagree_are_not_trusted(self):
        self.summaries["disc05-summary.txt"] = SHUFFLED_SUMMARY.replace("Season: 1", "Season: 3")
        self.assertIn("doesn't list this disc", self.read()["discdb"])

    def test_show_missing_from_thediscdb(self):
        import urllib.error

        def missing(url):
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        self.mm.discdb_get = missing
        self.assertIn("doesn't list this disc", self.read()["discdb"])

    def test_manual_rip_uses_thediscdb_unless_you_change_the_numbers(self):
        configure(self.mm, **dict(self.mm.CONFIG, disc_auto="off"))
        disc = self.read()
        key = disc["suggestions"][0]["key"]
        self.mm.start_disc_rip(self.settings(), {"match": key, "titles": [1, 2, 3], "season": 1, "episode": 5})
        self.assertIn("Breaking Bad - S01E06 Bluray-1080p", self.names())
        self.job()["state"] = "done"
        self.mm.start_disc_rip(self.settings(), {"match": key, "titles": [1, 2, 3], "season": 2, "episode": 1})
        self.assertEqual(self.names()[0], "Breaking Bad - S02E01 Bluray-1080p", "your numbers win")

    def test_sonarr_country_is_left_out_of_the_folder_name(self):
        self.mm.discdb_get = lambda url: self.fetched.append(url) or "[]"
        self.mm.discdb_series_discs("The Office (US)", 2005)
        self.assertTrue(self.fetched[0].endswith("/series/The%20Office%20%282005%29"))


class RipEncodeTests(DiscTestCase):
    def start(self, titles=(0,), match=0, **extra):
        self.read()
        key = self.mm.DISC["suggestions"][match]["key"]
        return self.mm.start_disc_rip(self.settings(), dict({"match": key, "titles": list(titles)}, **extra))

    def test_whole_movie_flow(self):
        self.assertIn("Ripping Klaus", self.start())
        added = next(c for c in self.arr if c[1] == "POST")
        self.assertEqual((added[2], added[3]["qualityProfileId"], added[3]["addOptions"]),
                         ("/api/v3/movie", 1, {"searchForMovie": False}), "added to Radarr without searching")
        self.tick()
        rip = self.docker.step("rip")
        self.assertIn("mkv disc:0 0 /output/mm-", rip["cmd"][2].replace("'", ""))
        self.assertEqual(rip["user"], "app")
        self.docker.finish_rip(progress_only=True)
        self.tick()
        self.assertEqual((self.job()["state"], self.job()["progress"]), ("ripping", 50.0))
        self.docker.finish_rip()
        self.tick()
        self.assertEqual(self.job()["state"], "ripped")
        self.assertIn(("exec", "eject /dev/sr0"), self.docker.calls)
        self.tick()
        encode = self.docker.step("encode")
        args = encode["cmd"][2].replace("'", "")
        self.assertIn(f"-i /storage/Movies/Raw/mm-{self.job()['id']}/Klaus_t00.mkv", args)
        self.assertIn("-e nvenc_h265 -q 22", args)
        self.assertIn("--all-audio --aencoder copy", args)
        self.assertIn("Klaus (2019) Bluray-1080p.mkv.part", args)
        self.docker.finish_encode()
        self.tick(2)
        self.assertEqual(self.job()["state"], "done")
        final = self.mm.INPUT / "Movies" / "Klaus (2019)" / "Klaus (2019) Bluray-1080p.mkv"
        self.assertEqual(final.read_bytes(), b"encoded")
        self.assertFalse((self.docker.movies / "Raw" / f"mm-{self.job()['id']}").exists(), "raw rip removed")
        self.assertEqual(self.notes, ["Disc ready"])

    def test_already_in_library_is_not_added_again(self):
        self.read()
        self.mm.DISC_MATCHES["lib"] = {"kind": "movie", "record": {"title": "Klaus", "year": 2019, "id": 12}}
        self.mm.start_disc_rip(self.settings(), {"match": "lib", "titles": [0]})
        self.assertFalse([c for c in self.arr if c[1] == "POST"])

    def test_4k_uses_10_bit(self):
        self.docker.titles = MOVIE_DISC.replace("1920x1080", "3840x2160")
        self.start()
        self.tick()
        self.docker.finish_rip()
        self.tick(2)
        args = self.docker.step("encode")["cmd"][2]
        self.assertIn("nvenc_h265_10bit", args)
        self.assertIn("Bluray-2160p", args)

    def test_without_encoding_the_rip_goes_straight_on(self):
        configure(self.mm, **dict(self.mm.CONFIG, disc_encode=False))
        self.start()
        self.tick()
        self.docker.finish_rip()
        self.tick(2)
        self.assertEqual(self.job()["state"], "done")
        self.assertEqual((self.mm.INPUT / "Movies" / "Klaus (2019)" / "Klaus (2019) Bluray-1080p.mkv").read_bytes(), b"rip")

    def test_failed_rip_is_reported(self):
        self.start()
        self.tick()
        self.docker.rip_fails = True
        self.docker.finish_rip()
        self.tick()
        self.assertEqual(self.job()["state"], "failed")
        self.assertIn("Failed to save title", self.job()["message"])
        self.assertEqual(self.notes, ["Disc rip failed"])

    def test_tv_episodes_are_numbered(self):
        self.docker.titles, self.docker.label = TV_DISC, "THE_OFFICE_S1_D1"
        self.start(titles=(1, 2, 3), season=2, episode=7)
        for _ in range(3):
            self.tick()
            self.docker.finish_rip()
        self.tick(2)
        for _ in range(3):
            self.docker.finish_encode()
            self.tick()
        self.tick()
        folder = self.mm.INPUT / "TV" / "The Office - S02 Disc"
        self.assertEqual(sorted(p.name for p in folder.iterdir()),
                         [f"The Office - S02E{n:02d} Bluray-1080p.mkv" for n in (7, 8, 9)])
        self.assertFalse([c for c in self.arr if c[1] == "POST"], "series already in Sonarr")

    def test_cancel_stops_the_step(self):
        self.start()
        self.tick()
        message = self.mm.cancel_disc_job(self.job()["id"])
        self.assertEqual((message, self.job()["state"]), ("Cancelled Klaus.", "cancelled"))
        self.assertTrue(any(c[0] == "exec" and "kill" in c[1] for c in self.docker.calls))
        self.assertEqual(self.mm.cancel_disc_job(self.job()["id"]), "Removed Klaus from the list.")
        self.assertEqual(self.mm.DISC_JOBS, [])

    def test_jobs_survive_a_restart(self):
        self.start()
        self.tick()
        fresh = load_validator(self, STATE_DIR=str(self.mm.STATE))
        self.assertEqual(fresh.DISC_JOBS[0]["state"], "ripping")
        self.assertIn("tag", fresh.DISC_JOBS[0]["step"])

    def test_after_a_restart_the_page_shows_the_rip_not_starting(self):
        self.start()
        self.tick()
        self.mm.DISC.update(state="off", label="")
        calls = len(self.docker.execs)
        self.mm.watch_drive(self.settings())
        self.assertEqual((self.mm.DISC["state"], self.mm.DISC["label"]), ("ripping", "KLAUS"))
        self.assertEqual(len(self.docker.execs), calls, "the drive is left alone during the rip")

    def test_rip_time_left_is_estimated(self):
        clock = FakeClock().install(self.mm)
        job = {"files": [1]}
        self.assertEqual(self.mm.rip_eta(job, 0.0), 0, "nothing yet while MakeMKV opens the disc")
        self.assertEqual(self.mm.rip_eta(job, 10.0), 0)
        clock.now += 60
        self.assertEqual(self.mm.rip_eta(job, 20.0), 480, "10% a minute, 80% to go")

    def test_dashboard_shows_running_and_failed_rips(self):
        self.start()
        self.tick()
        shown = self.mm.dashboard_discs(self.settings(), now=self.job()["updated"])
        self.assertEqual([(j["title"], j["state"]) for j in shown], [("Klaus", "ripping")])
        self.mm.cancel_disc_job(self.job()["id"])
        self.assertEqual(self.mm.dashboard_discs(self.settings(), now=self.job()["updated"]), [], "cancelled isn't shown")
        self.assertEqual(self.mm.dashboard_discs(dict(self.settings(), discs_enabled=False), now=0), [])

    def test_one_rip_at_a_time(self):
        self.start()
        with self.assertRaises(ValueError):
            self.start()


class AutoRipTests(DiscTestCase):
    def setUp(self):
        super().setUp()
        configure(self.mm, **dict(self.mm.CONFIG, disc_auto="media_manager"))

    def test_sure_disc_rips_by_itself(self):
        self.read()
        self.assertEqual(len(self.mm.DISC_JOBS), 1)
        self.assertEqual((self.job()["title"], [f["title"] for f in self.job()["files"]]), ("Klaus", [0]))
        self.assertIn("DISCS: Ripping KLAUS automatically.", self.mm.LOGGED)

    def test_look_alike_disc_waits_and_tells_you(self):
        self.docker.titles, self.docker.label = DECOY_DISC, "JOHN_WICK_3_PARABELLUM"
        self.mm.discdb_get = lambda url: "[]"
        self.read()
        self.assertEqual(self.mm.DISC_JOBS, [])
        self.assertEqual(self.notes, ["Disc needs you"])
        self.assertIn("look-alike", self.mm.DISC["message"])

    def test_tv_and_unclear_names_wait(self):
        disc = {"kind": "tv", "pick": [1], "look_alikes": 0, "suggestions": [], "search": "x", "label": "X"}
        self.assertIsNone(self.mm.sure_about(disc)[0])
        movie = dict(disc, kind="movie", search="dune", suggestions=[
            {"key": "a", "kind": "movie", "title": "Dune", "year": 1984},
            {"key": "b", "kind": "movie", "title": "Dune", "year": 2021}])
        key, reason = self.mm.sure_about(movie)
        self.assertIsNone(key)
        self.assertIn("choose the right year", reason)
        self.assertEqual(self.mm.sure_about(dict(movie, suggestions=movie["suggestions"][1:]))[0], "b")
        self.assertIsNone(self.mm.sure_about(dict(movie, search="dune part two", suggestions=movie["suggestions"][1:]))[0])

    def test_abbreviated_series_name_is_looked_up_and_ripped(self):
        self.docker.label = "FB_THE_SECRETS_OF_DUMBLEDORE"
        original = self.arr_request

        def arr_request(settings, app, method, path, body=None):
            if "lookup?term=fb" in path:
                return b"[]"
            if "lookup?term=the%20secrets%20of%20dumbledore" in path:
                self.arr.append((app, method, path, body))
                return json.dumps([{"title": "Fantastic Beasts: The Secrets of Dumbledore", "year": 2022,
                                    "tmdbId": 338953}]).encode()
            return original(settings, app, method, path, body)
        self.mm.arr_request = arr_request
        disc = self.read()
        self.assertEqual(disc["suggestions"][0]["title"], "Fantastic Beasts: The Secrets of Dumbledore")
        self.assertEqual(disc["search"], "fb the secrets of dumbledore", "the search box keeps the disc's name")
        self.assertEqual(self.job()["title"], "Fantastic Beasts: The Secrets of Dumbledore")
        self.assertIn("DISCS: Ripping FB_THE_SECRETS_OF_DUMBLEDORE automatically.", self.mm.LOGGED)

    def tv_disc(self, label):
        self.docker.titles, self.docker.label = TV_DISC, label
        return self.read()

    def episodes(self, job):
        return [f["name"].split(" - ")[1].split(" ")[0] for f in job["files"]]

    def test_tv_label_parts(self):
        parts = self.mm.tv_label
        self.assertEqual(parts("THE_OFFICE_S1_D2"), ("the office", 1, 2))
        self.assertEqual(parts("THE_OFFICE_S01D3"), ("the office", 1, 3))
        self.assertEqual(parts("BREAKING_BAD_SEASON_2_DISC_1"), ("breaking bad", 2, 1))
        self.assertEqual(parts("LOST_SEASON3_DISK2"), ("lost", 3, 2))
        self.assertEqual(parts("FRIENDS_S4"), ("friends", 4, None))
        self.assertEqual(parts("FRIENDS"), ("friends", None, None))

    def test_tv_disc_one_rips_from_episode_one(self):
        disc = self.tv_disc("THE_OFFICE_S1_D1")
        self.assertEqual((disc["season"], disc["first_episode"]), (1, 1))
        self.assertEqual(self.episodes(self.job()), ["S01E01", "S01E02", "S01E03"])
        self.assertIn("DISCS: Ripping THE_OFFICE_S1_D1 automatically.", self.mm.LOGGED)

    def test_tv_disc_two_carries_on_after_disc_one(self):
        self.tv_disc("THE_OFFICE_S1_D1")
        self.job()["state"] = "done"
        disc = self.tv_disc("THE_OFFICE_S1_D2")
        self.assertEqual(disc["first_episode"], 4)
        self.assertEqual(len(self.mm.DISC_JOBS), 2)
        self.assertEqual(self.episodes(self.job()), ["S01E04", "S01E05", "S01E06"])
        self.assertEqual(self.mm.public_disc_state()["disc"]["first_episode"], 4, "the page shows it too")

    def test_tv_disc_two_waits_without_disc_one(self):
        disc = self.tv_disc("THE_OFFICE_S1_D2")
        self.assertEqual(self.mm.DISC_JOBS, [])
        self.assertEqual((disc["season"], disc["first_episode"]), (1, None))
        self.assertIn("Rip disc 1 first", disc["message"])
        self.assertEqual(self.notes, ["Disc needs you"])

    def test_tv_disc_without_season_waits(self):
        disc = self.tv_disc("THE_OFFICE")
        self.assertEqual(self.mm.DISC_JOBS, [])
        self.assertIn("doesn't say which season", disc["message"])

    def test_tv_disc_past_the_end_of_the_season_waits(self):
        original = self.arr_request

        def arr_request(settings, app, method, path, body=None):
            if app == "Sonarr" and "lookup" in path:
                return json.dumps([{"title": "The Office", "year": 2005, "tvdbId": 73244, "id": 4, "seasons": [
                    {"seasonNumber": 1, "statistics": {"totalEpisodeCount": 2}}]}]).encode()
            return original(settings, app, method, path, body)
        self.mm.arr_request = arr_request
        disc = self.tv_disc("THE_OFFICE_S1_D1")
        self.assertEqual(self.mm.DISC_JOBS, [])
        self.assertIn("Season 1 has 2 episodes", disc["message"])

    def test_tv_show_name_must_match(self):
        disc = self.tv_disc("THE_OFFICE_US_S1_D1")
        self.assertEqual(self.mm.DISC_JOBS, [])
        self.assertIn("doesn't clearly match a show", disc["message"], "the UK show isn't the US one")
        original = self.arr_request

        def arr_request(settings, app, method, path, body=None):
            if app == "Sonarr" and "lookup" in path:
                self.assertIn("term=the%20office%20us", path)
                return json.dumps([{"title": "The Office (US)", "year": 2005, "tvdbId": 73244, "id": 4},
                                   {"title": "The Office", "year": 2001, "tvdbId": 78107}]).encode()
            return original(settings, app, method, path, body)
        self.mm.arr_request = arr_request
        self.mm.DISC["label"] = ""   # read the disc again
        self.tv_disc("THE_OFFICE_US_S1_D1")
        self.assertEqual(self.job()["title"], "The Office (US)")

    def test_abbreviation_must_be_the_titles_initials(self):
        expands = self.mm.expands_abbreviation
        self.assertTrue(expands("fb the secrets of dumbledore", "Fantastic Beasts: The Secrets of Dumbledore"))
        self.assertTrue(expands("hp deathly hallows part 2", "Harry Potter and the Deathly Hallows: Part 2"))
        self.assertTrue(expands("lotr return of the king", "The Lord of the Rings: The Return of the King"))
        self.assertFalse(expands("fb the secrets of dumbledore", "The Secrets of Dumbledore"), "nothing was shortened")
        self.assertFalse(expands("xy the secrets of dumbledore", "Fantastic Beasts: The Secrets of Dumbledore"))
        self.assertFalse(expands("fb secrets", "Fantastic Beasts: The Secrets"), "too few words to be sure")
        self.assertEqual(self.mm.abbreviation_tail("klaus"), "")
        movie = {"kind": "movie", "pick": [2], "look_alikes": 0, "search": "fb the secrets of dumbledore",
                 "label": "FB", "suggestions": [
                     {"key": "a", "kind": "movie", "title": "Fantastic Beasts: The Secrets of Dumbledore", "year": 2022},
                     {"key": "b", "kind": "movie", "title": "Secrets of Dumbledore", "year": 2023}]}
        self.assertEqual(self.mm.sure_about(movie)[0], "a")


def frames(lines):
    data = b""
    for line in lines:
        body = (line + "\n").encode()
        data += bytes([1, 0, 0, 0]) + len(body).to_bytes(4, "big") + body
    return data


class WatchToolsTests(DiscTestCase):
    def setUp(self):
        super().setUp()
        configure(self.mm, **dict(self.mm.CONFIG, disc_auto="makemkv"))
        self.mm.WATCH_STARTED = 0
        self.logs = {"MakeMKV": [], "HandBrake-for-Nvidia": []}
        original = self.docker.request

        def request(method, path, *args, **kwargs):
            if "/logs?" in path:
                name = path.split("/")[2]
                return frames(self.logs[name])
            return original(method, path, *args, **kwargs)
        self.mm.docker_request = request
        self.t = 0

    def say(self, name, *lines):
        for line in lines:
            self.t += 1
            self.logs[name].append(f"2026-11-30T14:00:{self.t:02d}.5Z {line}")

    def watched(self):
        return self.mm.public_disc_state()["jobs"]

    def test_makemkv_rip_progress_and_success(self):
        self.say("MakeMKV", "[autodiscripper] Disc detected in drive 0 (/dev/sr0): KLAUS.",
                 "[autodiscripper] Starting disc rip...",
                 "[autodiscripper] [makemkvcon] Current operation: Saving to MKV file",
                 "[autodiscripper] [makemkvcon] Current progress - 80%, Total progress - 41%")
        self.mm.watch_tools(self.settings())
        job = self.watched()[0]
        self.assertEqual((job["title"], job["state"], job["progress"], job["message"]),
                         ("KLAUS", "ripping", 41.0, "Saving to MKV file"))
        self.assertEqual(self.mm.DISC["state"], "watching")
        self.say("MakeMKV", "[autodiscripper] Disc rip terminated successfully.", "[autodiscripper] Disc ejected.")
        self.mm.watch_tools(self.settings())
        self.assertEqual(self.watched()[0]["state"], "done")
        self.assertEqual(len(self.watched()), 1, "old lines aren't read twice")
        self.assertEqual(self.notes, ["MakeMKV rip finished"])

    def test_makemkv_failure_shows_its_message(self):
        self.say("MakeMKV", "Disc detected in drive 0 (/dev/sr0): KLAUS.", "Starting disc rip...",
                 "[makemkvcon] Failed to save title 0 to file /output/KLAUS/title_t00.mkv",
                 "Disc rip terminated with failure.")
        self.mm.watch_tools(self.settings())
        job = self.watched()[0]
        self.assertEqual(job["state"], "failed")
        self.assertIn("Failed to save title 0", job["message"])
        self.assertEqual(self.notes, ["MakeMKV rip failed"])

    def test_first_run_skip_is_explained(self):
        self.say("MakeMKV", "Disc detected in drive 0 (/dev/sr0): KLAUS.",
                 "Not backing up disc: Service first run. Eject and re-insert the disc to rip it.")
        self.mm.watch_tools(self.settings())
        self.assertEqual(self.watched()[0]["state"], "skipped")
        self.assertIn("Eject it and put it back in", self.watched()[0]["message"])

    def test_real_container_log(self):
        """Lines as jlesage's MakeMKV container really writes them (service names padded)."""
        self.say("MakeMKV", "[supervisor    ] starting service 'autodiscripper'...",
                 "[autodiscripper] Disc detected in drive 0 (/dev/sr0): JOHN_WICK_3_PARABELLUM.",
                 "[autodiscripper] Not backing up disc: Service first run. Eject and re-insert the disc to rip it.",
                 "[autodiscripper] Ready.",
                 "[autodiscripper  ] Disc detected in drive 0 (/dev/sr0): KLAUS.",
                 "[autodiscripper  ] Starting disc rip...",
                 "[autodiscripper  ] [makemkvcon] Current progress - 10%, Total progress - 7%")
        self.mm.watch_tools(self.settings())
        jobs = self.watched()
        self.assertEqual([(j["title"], j["state"]) for j in jobs], [("KLAUS", "ripping"), ("JOHN_WICK_3_PARABELLUM", "skipped")])
        self.assertEqual(jobs[0]["progress"], 7.0)

    def test_handbrake_conversion(self):
        self.say("HandBrake-for-Nvidia",
                 "[autovideoconverter] Starting conversion of '/watch/KLAUS/title_t00.mkv' (4f2a) using preset 'Hardware/H.265 NVENC 1080p'...",
                 "[autovideoconverter] Encoding /watch/KLAUS/title_t00.mkv: Encoding: task 1 of 1, 37.50 % (120.1 fps, avg 118.0 fps, ETA 00h12m30s)")
        self.mm.watch_tools(self.settings())
        job = self.watched()[0]
        self.assertEqual((job["title"], job["state"], job["progress"], job["eta"]), ("title_t00.mkv", "encoding", 37.5, 750))
        self.say("HandBrake-for-Nvidia", "[autovideoconverter] ERROR: Destination file '/output/title_t00.mkv' already exists.",
                 "[autovideoconverter] Conversion failed.")
        self.mm.watch_tools(self.settings())
        self.assertEqual(self.watched()[0]["state"], "failed")
        self.assertIn("already exists", self.watched()[0]["message"])

    def test_media_manager_does_not_rip_or_read_while_makemkv_is_in_charge(self):
        self.mm.DISC_MATCHES["k"] = {"kind": "movie", "record": {"title": "Klaus", "year": 2019}}
        with self.assertRaises(ValueError):
            self.mm.start_disc_rip(self.settings(), {"match": "k", "titles": [0]})
        self.mm.watch_tools(self.settings())
        self.assertFalse(any("info disc:" in " ".join(p["Cmd"]) for _, p in self.docker.execs.values()))

    def test_old_events_are_not_notified_after_a_restart(self):
        self.mm.WATCH_STARTED = 10 ** 10
        self.say("MakeMKV", "Starting disc rip...", "Disc rip terminated successfully.")
        self.mm.watch_tools(self.settings())
        self.assertEqual(self.notes, [])
        self.assertEqual(self.watched()[0]["state"], "done")


class SettingsAndPathsTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)

    def test_defaults_and_validation(self):
        self.assertEqual((self.mm.CONFIG["discs_enabled"], self.mm.CONFIG["disc_encoder"], self.mm.CONFIG["disc_quality"]),
                         (False, "nvenc_h265", 22))
        for bad in ({"disc_encoder": "magic"}, {"disc_quality": 60}, {"makemkv_container": "bad name"},
                    {"disc_encode": "yes"}, {"disc_auto": "always"}):
            with self.assertRaises(ValueError):
                self.mm.normalize_settings(dict(self.mm.CONFIG, **bad))

    def test_path_translation(self):
        mounts = [("/mnt/user", "/storage"), ("/mnt/user/Movies/Raw", "/output")]
        self.assertEqual(self.mm.path_to_host(mounts, "/output/mm-1/a.mkv"), "/mnt/user/Movies/Raw/mm-1/a.mkv")
        self.assertEqual(self.mm.path_in_container(mounts, "/mnt/user/Movies/Raw/x"), "/output/x")
        self.assertEqual(self.mm.path_in_container([("/mnt/user", "/storage")], "/mnt/user/Movies/Raw/x"),
                         "/storage/Movies/Raw/x")
        self.assertIsNone(self.mm.path_in_container([("/mnt/user/TV", "/tv")], "/mnt/user/Movies"))


if __name__ == "__main__":
    unittest.main()
