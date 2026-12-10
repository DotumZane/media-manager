"""Unraid notifications and problem tracking."""
import json
import unittest

from helpers import FakeClock, configure, load_validator, run_threads_inline


class SendTests(unittest.TestCase):
    """The helper container that runs Unraid's notify on the host."""

    def setUp(self):
        self.mm = load_validator(self)
        self.calls = []
        self.exit_code = 0
        self.mm.own_image = lambda: "ghcr.io/dotumzane/media-manager:v9"
        self.mm.docker_request = self.docker

    def docker(self, method, path, payload=None, timeout=5, ok_statuses=()):
        self.calls.append((method, path, payload))
        if path.startswith("/containers/create"):
            return json.dumps({"Id": "n1"}).encode()
        if path == "/containers/n1/wait":
            return json.dumps({"StatusCode": self.exit_code}).encode()
        return b""

    def created(self):
        return next(c[2] for c in self.calls if c[1].startswith("/containers/create"))

    def test_runs_unraid_notify_on_the_host(self):
        self.mm.send_unraid_notification("Sonarr imports are failing", "details", "warning")
        helper = self.created()
        self.assertEqual(helper["Entrypoint"], ["chroot", "/host", "/usr/local/emhttp/webGui/scripts/notify"])
        self.assertEqual(helper["Cmd"], ["-e", "Media Manager", "-s", "Sonarr imports are failing",
                                         "-d", "details", "-i", "warning"])
        self.assertEqual(helper["User"], "0:0")
        self.assertEqual(helper["HostConfig"], {"NetworkMode": "host", "Binds": ["/:/host"]})
        self.assertEqual(helper["Labels"], {"net.mediamanager.helper": "notify"})
        self.assertIn(("DELETE", "/containers/n1?force=1", None), self.calls)

    def test_unknown_importance_becomes_normal(self):
        self.mm.send_unraid_notification("s", "d", "urgent")
        self.assertEqual(self.created()["Cmd"][-1], "normal")

    def test_non_unraid_host_gives_clear_error_and_cleans_up(self):
        self.exit_code = 127
        with self.assertRaises(RuntimeError) as caught:
            self.mm.send_unraid_notification("s", "d")
        self.assertIn("notify script did not run", str(caught.exception))
        self.assertIn(("DELETE", "/containers/n1?force=1", None), self.calls)


class ProblemTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        self.clock = FakeClock(3_000_000.0).install(self.mm)
        run_threads_inline(self.mm)
        self.sent = []
        self.mm.send_unraid_notification = lambda s, d, i="normal": self.sent.append((s, d, i))
        configure(self.mm, notify_enabled=True, notify_after_minutes=15)

    def test_defaults(self):
        settings = self.mm.normalize_settings({})
        self.assertFalse(settings["notify_enabled"])
        self.assertEqual(settings["notify_after_minutes"], 15)

    def test_nothing_sent_while_off(self):
        configure(self.mm, notify_enabled=False)
        self.mm.problem_set("clamav", "ClamAV is not scanning", "x")
        self.clock.now += 3600
        self.mm.check_problems()
        self.assertEqual(self.sent, [])

    def test_waits_for_delay_then_notifies_once(self):
        self.mm.problem_set("clamav", "ClamAV is not scanning", "Downloads are waiting to be scanned")
        self.clock.now += 14 * 60
        self.mm.check_problems()
        self.assertEqual(self.sent, [])
        self.clock.now += 60
        self.mm.check_problems()
        self.assertEqual(len(self.sent), 1)
        subject, description, importance = self.sent[0]
        self.assertEqual((subject, importance), ("ClamAV is not scanning", "warning"))
        self.assertIn("(for 15 minutes)", description)
        self.clock.now += 3600
        self.mm.check_problems()
        self.assertEqual(len(self.sent), 1)

    def test_resolved_notice(self):
        self.mm.problem_set("clamav", "ClamAV is not scanning", "x")
        self.clock.now += 16 * 60
        self.mm.check_problems()
        self.mm.problem_clear("clamav", "ClamAV is scanning downloads again.")
        self.assertEqual(self.sent[-1], ("Resolved: ClamAV is not scanning", "ClamAV is scanning downloads again.", "normal"))

    def stall_for(self, minutes, key="download:abc"):
        self.mm.problem_set(key, "Download stalled: Outback Opal Hunters", "Stalled")
        self.clock.now += minutes * 60
        self.mm.check_problems()

    def test_flapping_download_warns_once_a_day(self):
        self.stall_for(16)
        self.assertEqual(len(self.sent), 1)
        self.mm.problem_clear("download:abc", "moving again")
        self.assertEqual(self.sent[-1][0], "Resolved: Download stalled: Outback Opal Hunters")
        for _ in range(5):
            self.stall_for(16)
            self.mm.problem_clear("download:abc", "moving again")
        self.assertEqual(len(self.sent), 2, "no new warnings or resolved notes while it keeps flapping")
        self.clock.now += 24 * 3600
        self.stall_for(16)
        self.assertEqual(len(self.sent), 3, "warns again the next day")

    def test_each_download_gets_its_own_warning(self):
        self.stall_for(16, "download:one")
        self.stall_for(16, "download:two")
        self.assertEqual(len(self.sent), 2)

    def test_other_problems_still_warn_each_time(self):
        for _ in range(2):
            self.mm.problem_set("clamav", "ClamAV is not scanning", "x")
            self.clock.now += 16 * 60
            self.mm.check_problems()
            self.mm.problem_clear("clamav", "ok")
        self.assertEqual(len(self.sent), 4)

    def test_brief_problem_sends_nothing(self):
        self.mm.problem_set("imports:Sonarr", "Sonarr imports are failing", "x")
        self.clock.now += 60
        self.mm.problem_clear("imports:Sonarr", "back")
        self.assertEqual(self.sent, [])

    def test_import_failures_are_tracked(self):
        self.mm.log_import_round({"Sonarr": {"reason": "Sonarr: could not connect (no route to host)",
                                             "count": 95, "skip": True}}, set(), self.clock.now)
        self.assertIn("95 downloads waiting", self.mm.PROBLEMS["imports:Sonarr"]["detail"])
        self.mm.log_import_round({}, {"Sonarr"}, self.clock.now)
        self.assertNotIn("imports:Sonarr", self.mm.PROBLEMS)

    def test_vpn_stop_alerts_immediately(self):
        self.mm.stop_container = lambda cid, grace_seconds=10: None
        configure(self.mm, notify_enabled=True, vpn_enabled=True, vpn_check_container=self.mm.SELF_CHECK,
                  vpn_shutdown_containers=["qbittorrent"], vpn_failure_threshold=1)
        settings = dict(self.mm.CONFIG)
        self.mm.record_vpn_failure(settings, [{"id": "q", "name": "qbittorrent", "running": True}], "t", "VPN down.")
        self.assertEqual(self.sent[-1][0], "VPN Guard stopped apps")
        self.assertEqual(self.sent[-1][2], "alert")
        self.assertEqual(self.mm.health_problems()[0]["title"], "VPN Guard stopped apps")


if __name__ == "__main__":
    unittest.main()
