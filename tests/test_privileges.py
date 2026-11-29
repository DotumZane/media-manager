"""Start-up: hand root-owned files to PUID:PGID, then stop being root.

Tests can't run as root, so the system calls are faked and recorded.
"""
import os
import pathlib
import types
import unittest
from unittest import mock

from helpers import load_validator


class DropPrivilegesTests(unittest.TestCase):
    def setUp(self):
        self.mm = load_validator(self)
        tmp = self.mm.TMP
        q = self.mm.QUARANTINE
        (q / "Pending" / "TV" / "Show").mkdir(parents=True)
        self.video = q / "Pending" / "TV" / "Show" / "ep.mkv"
        self.video.write_text("hardlink owned by the download client")
        (q / "Rejected").mkdir()
        (q / "Rejected" / "r.txt").write_text("report")
        self.mm.CONFIG_FILE.write_text('{"quarantine_path": "%s"}' % q)
        self.socket_path = tmp / "docker.sock"
        self.socket_path.write_text("")
        state = self.mm.STATE
        self.root_owned = {state, self.mm.CONFIG_FILE, state / "validator.db", q, q / "Pending",
                           q / "Pending" / "TV", q / "Pending" / "TV" / "Show", q / "Rejected", q / "Rejected" / "r.txt"}

        real_lstat = pathlib.Path.lstat
        root_owned = self.root_owned

        def fake_lstat(path):
            info = real_lstat(path)
            return types.SimpleNamespace(st_uid=0 if path in root_owned else 99, st_gid=0, st_mode=info.st_mode)

        patcher = mock.patch.object(pathlib.Path, "lstat", fake_lstat)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.calls = []
        fake = types.SimpleNamespace(**{name: getattr(os, name) for name in dir(os) if not name.startswith("__")})
        fake.geteuid = lambda: 0
        fake.chown = lambda path, uid, gid: self.calls.append(("chown", str(path), uid, gid))
        fake.setgroups = lambda groups: self.calls.append(("setgroups", list(groups)))
        fake.setgid = lambda gid: self.calls.append(("setgid", gid))
        fake.setuid = lambda uid: self.calls.append(("setuid", uid))
        fake.umask = lambda mask: self.calls.append(("umask", mask))
        real_stat = os.stat
        fake.stat = lambda p, *a, **k: (types.SimpleNamespace(st_gid=281) if str(p) == str(self.socket_path)
                                        else real_stat(p, *a, **k))
        fake.environ = dict(os.environ, DOCKER_SOCKET=str(self.socket_path))
        fake.getenv = lambda key, default=None: fake.environ.get(key, default)
        self.fake_os = fake
        self.mm.os = fake
        self.mm.print = lambda *a, **k: None

    def chowned(self):
        return {call[1] for call in self.calls if call[0] == "chown"}

    def test_hands_root_owned_files_to_app_user(self):
        self.mm.drop_privileges()
        self.assertEqual(self.chowned(), {str(p) for p in self.root_owned})
        self.assertTrue(all(call[2:] == (99, 100) for call in self.calls if call[0] == "chown"))

    def test_leaves_downloaded_video_alone(self):
        self.mm.drop_privileges()
        self.assertNotIn(str(self.video), self.chowned())

    def test_switches_user_in_safe_order(self):
        self.mm.drop_privileges()
        order = [call[0] for call in self.calls if call[0] != "chown"]
        self.assertEqual(order, ["setgroups", "setgid", "setuid", "umask"])
        last_chown = max(i for i, call in enumerate(self.calls) if call[0] == "chown")
        self.assertLess(last_chown, self.calls.index(("setuid", 99)))
        self.assertIn(("umask", 0o002), self.calls)

    def test_joins_docker_socket_group(self):
        self.mm.drop_privileges()
        self.assertIn(("setgroups", [100, 281]), self.calls)

    def test_custom_puid_pgid(self):
        self.fake_os.environ.update(PUID="1000", PGID="1000")
        self.mm.drop_privileges()
        self.assertIn(("setuid", 1000), self.calls)
        self.assertIn(("setgid", 1000), self.calls)

    def test_nothing_when_already_non_root(self):
        self.fake_os.geteuid = lambda: 1000
        self.mm.drop_privileges()
        self.assertEqual(self.calls, [])

    def test_puid_zero_stays_root(self):
        self.fake_os.environ["PUID"] = "0"
        self.mm.drop_privileges()
        self.assertFalse(any(call[0] == "setuid" for call in self.calls))


if __name__ == "__main__":
    unittest.main()
