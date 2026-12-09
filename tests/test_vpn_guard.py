"""VPN Guard: stopping apps, auto-restart, home IP lookup, self-check."""
import json
import unittest
from unittest import mock

from helpers import HOME_IP, VPN_IP, FakeClock, configure, load_validator, run_threads_inline


class FakeDocker:
    """Containers plus the start/stop calls VPN Guard makes."""

    def __init__(self, mm, names=("gluetun", "qbittorrent", "sonarr")):
        self.running = {name: True for name in names}
        self.stopped, self.started = [], []
        self.vpn_up = True
        mm.docker_container_records = self.records
        mm.stop_container = self.stop
        mm.start_container = self.start
        mm.home_ip = lambda: HOME_IP
        mm.container_public_ip = self.container_ip
        mm.self_public_ip = lambda: VPN_IP if self.vpn_up else HOME_IP

    def records(self):
        return [{"id": "id-" + n, "name": n, "running": r, "state": "", "status": ""}
                for n, r in self.running.items()]

    def stop(self, container_id, grace_seconds=10):
        self.running[container_id[3:]] = False
        self.stopped.append(container_id[3:])

    def start(self, container_id):
        self.running[container_id[3:]] = True
        self.started.append(container_id[3:])

    def container_ip(self, container_id):
        if not self.vpn_up:
            raise RuntimeError("curl failed")
        return VPN_IP


BASE = dict(vpn_enabled=True, vpn_check_container="gluetun",
            vpn_shutdown_containers=["qbittorrent", "sonarr"], vpn_failure_threshold=3,
            vpn_auto_restart=True, vpn_restart_after_minutes=10)


class StopAndRestartTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        self.clock = FakeClock().install(self.mm)
        run_threads_inline(self.mm)
        self.docker = FakeDocker(self.mm)
        configure(self.mm, **BASE)

    def status(self):
        return self.mm.read_vpn_status()

    def trip(self):
        self.docker.vpn_up = False
        for _ in range(3):
            self.mm.run_vpn_check(trigger=True)

    def test_vpn_up_is_protected(self):
        self.mm.run_vpn_check(trigger=True)
        self.assertEqual(self.status()["state"], "protected")
        self.assertEqual(self.docker.stopped, [])

    def test_stops_only_after_threshold(self):
        self.docker.vpn_up = False
        for _ in range(2):
            self.mm.run_vpn_check(trigger=True)
        self.assertEqual(self.docker.stopped, [])
        self.mm.run_vpn_check(trigger=True)
        self.assertTrue(self.status()["tripped"])
        self.assertEqual(sorted(self.docker.stopped), ["qbittorrent", "sonarr"])

    def test_waits_while_vpn_still_down(self):
        self.trip()
        self.mm.run_vpn_recovery_check()
        self.assertTrue(self.status()["tripped"])
        self.assertEqual(self.docker.started, [])

    def test_restarts_after_stable_window_and_resets_on_failure(self):
        self.trip()
        self.docker.vpn_up = True
        self.mm.run_vpn_recovery_check()
        self.assertTrue(self.status()["restart_at"])
        self.clock.now += 6 * 60
        self.docker.vpn_up = False
        self.mm.run_vpn_recovery_check()
        self.assertEqual(self.status()["recovery_started"], 0, "a failed check resets the countdown")
        self.docker.vpn_up = True
        self.mm.run_vpn_recovery_check()
        self.clock.now += 9 * 60 + 59
        self.mm.run_vpn_recovery_check()
        self.assertEqual(self.docker.started, [])
        self.clock.now += 1
        self.mm.run_vpn_recovery_check()
        self.assertEqual(sorted(self.docker.started), ["qbittorrent", "sonarr"])
        self.assertFalse(self.status()["tripped"])
        self.assertEqual(self.status()["state"], "protected")

    def test_auto_restart_off_keeps_apps_stopped(self):
        configure(self.mm, **dict(BASE, vpn_auto_restart=False))
        self.trip()
        self.docker.vpn_up = True
        for _ in range(5):
            self.clock.now += 600
            self.mm.run_vpn_recovery_check()
        self.assertTrue(self.status()["tripped"])
        self.assertEqual(self.docker.started, [])

    def test_only_restarts_what_it_stopped(self):
        self.docker.running["sonarr"] = False  # stopped by the user beforehand
        self.trip()
        self.docker.vpn_up = True
        self.mm.run_vpn_recovery_check()
        self.clock.now += 600
        self.mm.run_vpn_recovery_check()
        self.assertEqual(self.docker.started, ["qbittorrent"])
        self.assertFalse(self.docker.running["sonarr"])

    def restart_window(self):
        self.trip()
        self.docker.vpn_up = True
        self.mm.run_vpn_recovery_check()
        self.clock.now += 600

    def test_app_that_exits_right_away_is_tried_again(self):
        self.restart_window()
        real_start = self.docker.start
        self.docker.start = lambda cid: None if cid == "id-sonarr" else real_start(cid)
        self.mm.start_container = self.docker.start
        self.mm.run_vpn_recovery_check()
        status = self.status()
        self.assertTrue(status["tripped"], "still waiting on sonarr")
        self.assertEqual(status["stopped_containers"], ["sonarr"])
        self.assertIn("Could not start: sonarr", status["last_message"])
        self.assertTrue(self.docker.running["qbittorrent"])
        self.mm.run_vpn_recovery_check()
        self.assertEqual(self.status()["restart_attempts"], 1, "waits before trying again")
        self.mm.start_container = real_start
        self.clock.now += 30
        self.mm.run_vpn_recovery_check()
        self.assertTrue(self.docker.running["sonarr"])
        self.assertFalse(self.status()["tripped"])
        self.assertIn("Took 2 tries", self.status()["last_message"])

    def test_start_error_keeps_retrying_and_notifies_once(self):
        self.restart_window()
        notes = []
        self.mm.notify = lambda title, message, level="normal": notes.append(title)
        def broken(cid):
            raise RuntimeError("Docker returned 500: Address already in use")
        self.mm.start_container = broken
        for _ in range(5):
            self.mm.run_vpn_recovery_check()
            self.clock.now += 900
        status = self.status()
        self.assertTrue(status["tripped"])
        self.assertEqual(status["restart_attempts"], 5)
        self.assertIn("Address already in use", status["last_message"])
        self.assertEqual(notes, ["VPN Guard couldn't restart apps"])

    def test_app_started_by_hand_counts(self):
        self.restart_window()
        self.mm.start_container = lambda cid: None
        self.mm.run_vpn_recovery_check()
        self.docker.running.update(qbittorrent=True, sonarr=True)
        self.clock.now += 30
        self.mm.run_vpn_recovery_check()
        self.assertFalse(self.status()["tripped"])

    def test_stop_that_times_out_but_works_is_still_restarted(self):
        real_stop = self.docker.stop
        def slow_stop(cid, grace_seconds=10):
            real_stop(cid, grace_seconds)
            if cid == "id-qbittorrent":
                raise TimeoutError("timed out")
        self.mm.stop_container = slow_stop
        self.trip()
        status = self.status()
        self.assertEqual(sorted(status["stopped_containers"]), ["qbittorrent", "sonarr"])
        self.assertNotIn("Stop errors", status["last_message"])
        self.docker.vpn_up = True
        self.mm.run_vpn_recovery_check()
        self.clock.now += 600
        self.mm.run_vpn_recovery_check()
        self.assertEqual(sorted(self.docker.started), ["qbittorrent", "sonarr"])

    def test_stop_that_really_fails_is_reported(self):
        def broken(cid, grace_seconds=10):
            if cid == "id-sonarr":
                raise RuntimeError("Docker returned 500")
            self.docker.running[cid[3:]] = False
        self.mm.stop_container = broken
        self.trip()
        self.assertEqual(self.status()["stopped_containers"], ["qbittorrent"])
        self.assertIn("Stop errors: sonarr: Docker returned 500", self.status()["last_message"])

    def test_trip_with_nothing_running_rearms_when_stable(self):
        self.docker.running.update(qbittorrent=False, sonarr=False)
        self.trip()
        self.assertTrue(self.status()["tripped"])
        self.docker.vpn_up = True
        self.mm.run_vpn_recovery_check()
        self.assertTrue(self.status()["restart_at"], "shows as restart pending, not stuck")
        self.clock.now += 600
        self.mm.run_vpn_recovery_check()
        self.assertFalse(self.status()["tripped"])
        self.assertEqual(self.docker.started, [])

    def test_retry_shows_as_restart_pending(self):
        self.restart_window()
        self.mm.start_container = lambda cid: None
        self.mm.run_vpn_recovery_check()
        self.assertTrue(self.status()["restart_at"])

    def test_auto_restart_needs_check_container_running(self):
        with self.assertRaises(ValueError) as caught:
            self.mm.normalize_settings(dict(BASE, vpn_shutdown_containers=["gluetun", "qbittorrent"]))
        self.assertIn("keep running", str(caught.exception))
        self.mm.normalize_settings(dict(BASE, vpn_auto_restart=False, vpn_shutdown_containers=["gluetun"]))


class RestartMemoryTests(unittest.TestCase):
    """A VPN Guard stop survives Media Manager restarting."""

    def setUp(self):
        self.mm = load_validator(self)
        self.clock = FakeClock().install(self.mm)
        run_threads_inline(self.mm)
        self.docker = FakeDocker(self.mm)
        configure(self.mm, **BASE)

    def restart(self):
        restarted = load_validator(self, STATE_DIR=str(self.mm.STATE))
        self.clock.install(restarted)
        run_threads_inline(restarted)
        docker = FakeDocker(restarted)
        docker.running.update(self.docker.running)
        configure(restarted, **BASE)
        return restarted, docker

    def test_stop_is_remembered_and_auto_restart_still_happens(self):
        self.docker.vpn_up = False
        for _ in range(3):
            self.mm.run_vpn_check(trigger=True)
        restarted, docker = self.restart()
        status = restarted.read_vpn_status()
        self.assertTrue(status["tripped"])
        self.assertEqual(sorted(status["stopped_containers"]), ["qbittorrent", "sonarr"])
        self.assertIn("Remembered after Media Manager restarted", status["last_message"])
        self.assertEqual(restarted.health_problems()[0]["title"], "VPN Guard stopped apps")
        docker.vpn_up = True
        restarted.run_vpn_recovery_check()
        self.clock.now += 600
        restarted.run_vpn_recovery_check()
        self.assertEqual(sorted(docker.started), ["qbittorrent", "sonarr"])
        self.assertFalse(restarted.read_vpn_status()["tripped"])

    def test_rearm_or_recovery_clears_the_memory(self):
        self.docker.vpn_up = False
        for _ in range(3):
            self.mm.run_vpn_check(trigger=True)
        self.mm.set_vpn_status(tripped=False, stopped_containers=[])
        restarted, _ = self.restart()
        self.assertFalse(restarted.read_vpn_status()["tripped"])

    def test_no_file_means_normal_start(self):
        self.assertFalse(self.mm.read_vpn_status()["tripped"])


class SelfCheckTests(unittest.TestCase):
    """Checking Media Manager's own connection (shared VPN-routed network)."""

    def setUp(self):
        self.mm = load_validator(self)
        self.clock = FakeClock().install(self.mm)
        run_threads_inline(self.mm)
        self.docker = FakeDocker(self.mm, names=("qbittorrent", "prowlarr", "radarr", "sonarr"))
        self.mm.container_public_ip = lambda cid: self.fail("must not exec into a container")
        self.apps = ["qbittorrent", "prowlarr", "radarr", "sonarr"]
        configure(self.mm, vpn_enabled=True, vpn_check_container=self.mm.SELF_CHECK,
                  vpn_shutdown_containers=self.apps, vpn_failure_threshold=3,
                  vpn_auto_restart=True, vpn_restart_after_minutes=10)

    def test_protected_trip_and_restart(self):
        self.mm.run_vpn_check(trigger=True)
        status = self.mm.read_vpn_status()
        self.assertEqual(status["state"], "protected")
        self.assertIn("Media Manager", status["last_message"])
        self.docker.vpn_up = False
        for _ in range(3):
            self.mm.run_vpn_check(trigger=True)
        self.assertEqual(sorted(self.docker.stopped), sorted(self.apps))
        self.docker.vpn_up = True
        self.mm.run_vpn_recovery_check()
        self.clock.now += 600
        self.mm.run_vpn_recovery_check()
        self.assertEqual(sorted(self.docker.started), sorted(self.apps))


class HomeIPTests(unittest.TestCase):
    """The home IP is looked up from the host network by a helper container."""

    def setUp(self):
        self.mm = load_validator(self)
        self.clock = FakeClock().install(self.mm)
        self.created, self.deleted = [], []
        self.helper_ok = True
        patcher = mock.patch.object(self.mm.socket, "gethostname", return_value="selfid")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.mm.docker_request = self.docker

    def docker(self, method, path, payload=None, timeout=5, ok_statuses=()):
        if path == "/containers/selfid/json":
            return json.dumps({"Config": {"Image": "ghcr.io/dotumzane/media-manager:v9"}}).encode()
        if path.startswith("/containers/create"):
            self.created.append(payload)
            return json.dumps({"Id": "h1"}).encode()
        if path == "/containers/h1/wait":
            return json.dumps({"StatusCode": 0 if self.helper_ok else 1}).encode()
        if path.startswith("/containers/h1/logs"):
            text = (HOME_IP + "\n").encode() if self.helper_ok else b""
            return bytes([1, 0, 0, 0]) + len(text).to_bytes(4, "big") + text
        if method == "DELETE":
            self.deleted.append(path)
        return b""

    def test_helper_runs_on_host_network_and_is_removed(self):
        self.assertEqual(self.mm.home_ip(), HOME_IP)
        helper = self.created[0]
        self.assertEqual(helper["HostConfig"]["NetworkMode"], "host")
        self.assertEqual(helper["Image"], "ghcr.io/dotumzane/media-manager:v9")
        self.assertEqual(self.deleted, ["/containers/h1?force=1"])

    def test_cached_for_five_minutes(self):
        for _ in range(5):
            self.mm.home_ip()
            self.clock.now += 30
        self.assertEqual(len(self.created), 1)
        self.clock.now += 300
        self.mm.home_ip()
        self.assertEqual(len(self.created), 2)

    def test_failed_refresh_uses_recent_value(self):
        self.mm.home_ip()
        self.helper_ok = False
        self.clock.now += 301
        self.assertEqual(self.mm.home_ip(), HOME_IP)

    def test_no_value_and_failure_raises(self):
        self.helper_ok = False
        with self.assertRaises(Exception):
            self.mm.home_ip()

    def test_helpers_hidden_from_container_list(self):
        self.mm.docker_request = lambda *a, **k: json.dumps([
            {"Id": "1", "Names": ["/qbittorrent"], "Image": "q", "Labels": {}, "State": "running", "Status": ""},
            {"Id": "2", "Names": ["/media-manager-ipcheck-ab"], "Image": "x",
             "Labels": {"net.mediamanager.helper": "ipcheck"}, "State": "running", "Status": ""},
            {"Id": "3", "Names": ["/media-manager-notify-cd"], "Image": "x",
             "Labels": {"net.mediamanager.helper": "notify"}, "State": "running", "Status": ""},
        ]).encode()
        self.assertEqual([c["name"] for c in self.mm.docker_container_records()], ["qbittorrent"])

    def test_leak_to_home_ip_trips(self):
        mm = self.mm
        run_threads_inline(mm)
        docker = FakeDocker(mm, names=("qbittorrent",))
        mm.container_public_ip = lambda cid: HOME_IP
        configure(mm, vpn_enabled=True, vpn_check_container="qbittorrent",
                  vpn_shutdown_containers=["qbittorrent"], vpn_failure_threshold=3)
        for _ in range(3):
            mm.run_vpn_check(trigger=True)
        self.assertTrue(mm.read_vpn_status()["tripped"])
        self.assertIn("home internet IP", mm.read_vpn_status()["last_message"])
        self.assertEqual(docker.stopped, ["qbittorrent"])


class LeftoverHelperTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        self.clock = FakeClock().install(self.mm)
        self.calls = []
        self.helpers = [
            {"Id": "old", "Names": ["/media-manager-ipcheck-1b77f669"], "Created": self.clock.now - 8 * 3600},
            {"Id": "new", "Names": ["/media-manager-ipcheck-aaaa0000"], "Created": self.clock.now - 5},
        ]

        def docker(method, path, payload=None, timeout=5, ok_statuses=()):
            self.calls.append((method, path))
            if method == "GET":
                self.assertIn("net.mediamanager.helper", path)
                return json.dumps(self.helpers).encode()
            return b""
        self.mm.docker_request = docker

    def test_old_helpers_are_removed_and_new_ones_left(self):
        self.assertEqual(self.mm.remove_leftover_helpers(), ["media-manager-ipcheck-1b77f669"])
        self.assertIn(("DELETE", "/containers/old?force=1"), self.calls)
        self.assertNotIn(("DELETE", "/containers/new?force=1"), self.calls)

    def test_sweeps_at_most_every_ten_minutes(self):
        self.mm.remove_leftover_helpers()
        self.calls.clear()
        self.clock.now += 60
        self.assertEqual(self.mm.remove_leftover_helpers(), [])
        self.assertEqual(self.calls, [])
        self.clock.now += 600
        self.mm.remove_leftover_helpers()
        self.assertTrue(self.calls)

    def test_timed_out_create_is_deleted_by_name(self):
        run_threads_inline(self.mm)
        self.mm.HELPER_CLEANUP["last"] = self.clock.now  # skip the sweep
        state = {"deletes": 0}

        def docker(method, path, payload=None, timeout=5, ok_statuses=()):
            self.calls.append((method, path))
            if method == "POST" and path.startswith("/containers/create"):
                raise TimeoutError("timed out")
            if method == "DELETE":
                state["deletes"] += 1
                if state["deletes"] < 3:
                    raise RuntimeError("Docker returned HTTP 404: no such container")
            return b""
        self.mm.docker_request = docker
        self.mm.own_image = lambda: "image"
        with self.assertRaises(TimeoutError):
            self.mm.host_public_ip()
        name = next(c[1] for c in self.calls if c[1].startswith("/containers/create")).split("name=")[1]
        self.assertTrue(name.startswith("media-manager-ipcheck-"))
        self.assertEqual([c for c in self.calls if c[0] == "DELETE"],
                         [("DELETE", f"/containers/{name}?force=1")] * 3, "keeps trying until it's gone")


class HomeIPThroughHostContainerTests(unittest.TestCase):
    """The home IP is looked up through a container already on the host network."""

    def setUp(self):
        self.mm = load_validator(self)
        self.clock = FakeClock().install(self.mm)
        self.containers = [
            {"Id": "plex", "Names": ["/Plex-Media-Server"], "Image": "plexinc/pms-docker", "Labels": {},
             "State": "running", "Status": "", "HostConfig": {"NetworkMode": "host"}},
            {"Id": "qbit", "Names": ["/qbittorrent"], "Image": "q", "Labels": {},
             "State": "running", "Status": "", "HostConfig": {"NetworkMode": "eth3"}},
        ]
        self.exec_fails = set()
        self.execs, self.created = [], []
        self.mm.docker_request = self.docker
        self.mm.own_image = lambda: "image"
        self.mm.helper_public_ip = lambda: self.created.append(1) or HOME_IP

    def docker(self, method, path, payload=None, timeout=5, ok_statuses=()):
        if path.startswith("/containers/json"):
            return json.dumps(self.containers).encode()
        if path.endswith("/exec"):
            cid = path.split("/")[2]
            self.execs.append(cid)
            return json.dumps({"Id": "x-" + cid}).encode()
        if path.startswith("/exec/") and path.endswith("/start"):
            text = (HOME_IP + "\n").encode()
            return bytes([1, 0, 0, 0]) + len(text).to_bytes(4, "big") + text
        if path.startswith("/exec/") and path.endswith("/json"):
            cid = path.split("/")[2][2:]
            return json.dumps({"ExitCode": 1 if cid in self.exec_fails else 0}).encode()
        return b""

    def test_uses_plex_and_creates_nothing(self):
        self.assertEqual(self.mm.home_ip(), HOME_IP)
        self.assertEqual(self.execs, ["plex"], "only host-network containers are asked")
        self.assertEqual(self.created, [])
        self.assertEqual(self.mm.read_vpn_status()["home_ip_via"], "Plex-Media-Server")

    def test_skips_one_without_curl_and_tries_the_next(self):
        self.containers.append({"Id": "ha", "Names": ["/HomeAssistant"], "Image": "ha", "Labels": {},
                                "State": "running", "Status": "", "HostConfig": {"NetworkMode": "host"}})
        self.exec_fails.add("ha")
        self.mm.home_ip()
        self.assertEqual(self.execs, ["ha", "plex"])
        self.assertEqual(self.created, [])

    def test_no_host_network_container_falls_back_to_helper(self):
        self.containers = self.containers[1:]
        self.assertEqual(self.mm.home_ip(), HOME_IP)
        self.assertEqual(self.created, [1])
        self.assertEqual(self.mm.read_vpn_status()["home_ip_via"], "a temporary helper")

    def test_stopped_container_is_not_used(self):
        self.containers[0]["State"] = "exited"
        self.mm.home_ip()
        self.assertEqual((self.execs, self.created), ([], [1]))

    def test_chosen_container_and_forced_helper(self):
        configure(self.mm, vpn_home_ip_source="Plex-Media-Server")
        self.mm.home_ip()
        self.assertEqual(self.execs, ["plex"])
        configure(self.mm, vpn_home_ip_source=self.mm.HOME_IP_HELPER)
        self.clock.now += 301
        self.mm.home_ip()
        self.assertEqual((self.execs, self.created), (["plex"], [1]))

    def test_chosen_container_missing_falls_back_to_helper(self):
        configure(self.mm, vpn_home_ip_source="Gone")
        self.mm.home_ip()
        self.assertEqual((self.execs, self.created), ([], [1]))

    def test_setting_is_validated(self):
        with self.assertRaises(ValueError):
            self.mm.normalize_settings(dict(self.mm.CONFIG, vpn_home_ip_source="bad name!"))


if __name__ == "__main__":
    unittest.main()


STARLINK_IP = "98.97.112.1"


class StarlinkTests(unittest.TestCase):
    """Stopping the apps while the home internet is on the Starlink backup."""

    def setUp(self):
        self.mm = load_validator(self)
        self.clock = FakeClock().install(self.mm)
        run_threads_inline(self.mm)
        self.docker = FakeDocker(self.mm)
        self.home = HOME_IP
        self.mm.home_ip = lambda: self.home
        self.names = {HOME_IP: "203-0-113-9.fiber.example.net", STARLINK_IP: "customer.tmpeazx1.isp.starlink.com"}
        self.looked_up = []
        self.mm.reverse_dns = lambda address: self.looked_up.append(address) or self.names.get(address, "")
        self.notes = []
        self.mm.notify = lambda subject, description, importance="normal": self.notes.append((subject, importance))
        configure(self.mm, **dict(BASE, vpn_auto_restart=False, vpn_stop_on_starlink=True))

    def status(self):
        return self.mm.read_vpn_status()

    def checks(self, times=3):
        for _ in range(times):
            self.mm.run_vpn_check(trigger=True)

    def test_fiber_is_fine(self):
        self.checks()
        self.assertEqual(self.status()["state"], "protected")
        self.assertEqual(self.docker.stopped, [])
        self.assertEqual(self.looked_up, [HOME_IP], "each address is looked up once")

    def test_starlink_stops_the_apps_and_says_why(self):
        self.home = STARLINK_IP
        self.checks(2)
        self.assertEqual(self.docker.stopped, [], "confirmed like any failed check")
        self.checks(1)
        self.assertEqual(sorted(self.docker.stopped), ["qbittorrent", "sonarr"])
        status = self.status()
        self.assertEqual((status["tripped"], status["cause"]), (True, "backup"))
        self.assertIn("on Starlink", status["last_message"])
        self.assertIn("back on fiber", status["last_message"])
        self.assertEqual(self.notes, [("On backup internet: apps stopped", "warning")])

    def test_apps_start_again_once_back_on_fiber_even_without_auto_restart(self):
        self.home = STARLINK_IP
        self.checks()
        for _ in range(3):
            self.clock.now += 600
            self.mm.run_vpn_recovery_check()
        self.assertEqual(self.docker.started, [], "still on Starlink")
        self.assertIn("still on Starlink", self.status()["last_message"])
        self.home = HOME_IP
        self.mm.run_vpn_recovery_check()
        self.clock.now += 600
        self.mm.run_vpn_recovery_check()
        self.assertEqual(sorted(self.docker.started), ["qbittorrent", "sonarr"])
        self.assertEqual((self.status()["tripped"], self.status()["cause"]), (False, ""))

    def test_a_vpn_stop_still_needs_auto_restart(self):
        self.docker.vpn_up = False
        self.checks()
        self.assertEqual(self.status()["cause"], "")
        self.docker.vpn_up = True
        self.clock.now += 600
        self.mm.run_vpn_recovery_check()
        self.clock.now += 600
        self.mm.run_vpn_recovery_check()
        self.assertEqual(self.docker.started, [])

    def test_off_by_default(self):
        configure(self.mm, **BASE)
        self.home = STARLINK_IP
        self.checks()
        self.assertEqual(self.docker.stopped, [])
        self.assertEqual(self.looked_up, [])

    def test_starlink_stop_is_remembered_after_a_restart(self):
        self.home = STARLINK_IP
        self.checks()
        self.mm.VPN_STATUS.update(tripped=False, cause="")
        self.mm.load_vpn_trip()
        self.assertEqual((self.status()["tripped"], self.status()["cause"]), (True, "backup"))

    def test_check_container_must_keep_running(self):
        with self.assertRaises(ValueError) as caught:
            self.mm.normalize_settings(dict(self.mm.CONFIG, vpn_shutdown_containers=["gluetun", "qbittorrent"]))
        self.assertIn("Stopping on Starlink needs gluetun", str(caught.exception))

    def test_recognising_starlink_by_dns_name(self):
        mm = load_validator(self)
        names = {"98.97.112.1": "customer.tmpeazx1.isp.starlink.com.", "98.97.0.2": "customer.x.pop.starlinkisp.net",
                 "203.0.113.9": "203-0-113-9.fiber.example.net", "203.0.113.10": "notstarlink.com.example.net"}

        def gethostbyaddr(address):
            if address not in names:
                raise OSError("no name")
            return names[address], [], [address]
        with mock.patch.object(mm.socket, "gethostbyaddr", gethostbyaddr):
            self.assertTrue(mm.on_starlink("98.97.112.1"))
            self.assertTrue(mm.on_starlink("98.97.0.2"))
            self.assertFalse(mm.on_starlink("203.0.113.9"))
            self.assertFalse(mm.on_starlink("203.0.113.10"))
            self.assertFalse(mm.on_starlink("192.0.2.1"), "no name: not treated as Starlink")
            self.assertFalse(mm.on_starlink(""))


class HomeAssistantSignalTests(unittest.TestCase):
    """Home Assistant says the backup internet (WAN2) is on or off."""

    def setUp(self):
        import threading
        self.mm = load_validator(self)
        self.clock = FakeClock().install(self.mm)
        server = self.mm.ThreadingHTTPServer(("127.0.0.1", 0), self.mm.SetupHandler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_address[1]}"
        run_threads_inline(self.mm)
        self.docker = FakeDocker(self.mm)
        self.notes = []
        self.mm.notify = lambda subject, description, importance="normal": self.notes.append(subject)
        configure(self.mm, **dict(BASE, vpn_auto_restart=False))
        self.key = self.mm.create_backup_key()

    def signal(self, active, key=None):
        import urllib.error
        import urllib.request
        request = urllib.request.Request(
            self.base + "/api/vpn/backup", data=json.dumps({"active": active}).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {key or self.key}"})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def status(self):
        return self.mm.read_vpn_status()

    def test_on_stops_the_apps_right_away(self):
        code, body = self.signal(True)
        self.assertEqual(code, 202, body)
        self.assertEqual(sorted(self.docker.stopped), ["qbittorrent", "sonarr"], "no waiting for 3 failed checks")
        self.assertEqual((self.status()["tripped"], self.status()["cause"]), (True, "backup"))
        self.assertIn("Home Assistant says the backup internet", self.status()["last_message"])
        self.assertEqual(self.notes, ["On backup internet: apps stopped"])

    def test_apps_stay_stopped_until_off_then_restart_after_the_stable_time(self):
        self.signal(True)
        for _ in range(3):
            self.clock.now += 600
            self.mm.run_vpn_recovery_check()
        self.assertEqual(self.docker.started, [])
        self.assertIn("still on", self.status()["last_message"])
        code, _ = self.signal(False)
        self.assertEqual(code, 200)
        self.mm.run_vpn_recovery_check()
        self.clock.now += 600
        self.mm.run_vpn_recovery_check()
        self.assertEqual(sorted(self.docker.started), ["qbittorrent", "sonarr"])
        self.assertFalse(self.status()["tripped"])

    def test_a_check_while_the_signal_is_on_stops_again(self):
        self.mm.set_vpn_status(backup_signal=True)
        self.mm.run_vpn_check(trigger=True)
        self.assertTrue(self.status()["tripped"])

    def test_wrong_or_missing_key_is_refused(self):
        code, body = self.signal(True, key="mm_wrong")
        self.assertEqual(code, 401)
        self.assertIn("Wrong or missing key", body["message"])
        self.assertEqual(self.docker.stopped, [])
        self.mm.remove_backup_key()
        self.assertEqual(self.signal(True)[0], 401, "no key, no signal")
        self.assertFalse(self.mm.backup_key_set())

    def test_only_the_fingerprint_is_kept_and_a_new_key_replaces_the_old(self):
        stored = self.mm.BACKUP_KEY_FILE.read_text()
        self.assertNotIn(self.key, stored)
        old, self.key = self.key, self.mm.create_backup_key()
        self.assertEqual(self.signal(True, key=old)[0], 401)
        self.assertEqual(self.signal(True)[0], 202)

    def test_bad_body_is_explained(self):
        code, body = self.signal("yes")
        self.assertEqual(code, 400)
        self.assertIn('"active": true', body["message"])

    def test_vpn_guard_off_says_so(self):
        configure(self.mm, vpn_enabled=False)
        code, body = self.signal(True)
        self.assertEqual(code, 409)
        self.assertIn("VPN Guard is turned off", body["message"])

    def test_signal_is_remembered_after_a_restart(self):
        self.signal(True)
        self.mm.VPN_STATUS.update(backup_signal=False, tripped=False)
        self.mm.load_vpn_trip()
        self.assertTrue(self.status()["backup_signal"])
        self.assertTrue(self.status()["tripped"])

    def test_a_stop_saved_by_1_21_0_still_restarts_on_fiber(self):
        self.mm.VPN_TRIP_FILE.write_text(json.dumps({"tripped": True, "stopped_containers": ["qbittorrent"],
                                                     "cause": "starlink"}))
        self.mm.load_vpn_trip()
        self.assertEqual(self.status()["cause"], "backup")
