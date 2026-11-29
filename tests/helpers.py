"""Shared helpers: load a fresh Media Manager per test, plus small fakes."""
import importlib.util
import os
import shutil
import socket
import tempfile
import threading
import time
import types
import uuid
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent

HOME_IP = "69.58.129.196"     # example "home" address
VPN_IP = "198.51.100.200"     # example VPN address (documentation range)


def load_validator(test, **env):
    """Import validator.py as a new module with its own temp state and folders.

    Importing does not start the web server, VPN Guard or the scan loop
    (that happens in main()). log() is replaced so tests can read messages.
    """
    tmp = Path(tempfile.mkdtemp(prefix="mm-test-"))
    test.addCleanup(shutil.rmtree, tmp, True)
    for folder in ("in/Movies", "in/TV", "q"):
        (tmp / folder).mkdir(parents=True)
    values = {
        "STATE_DIR": str(tmp / "state"),
        "INPUT": str(tmp / "in"),
        "QUARANTINE": str(tmp / "q"),
        "DOCKER_SOCKET": str(tmp / "no-docker.sock"),
        "WEB_PASSWORD": "test-password",
        "PUID": "99",
        "PGID": "100",
    }
    values.update(env)
    patcher = mock.patch.dict(os.environ, values)
    patcher.start()
    test.addCleanup(patcher.stop)

    name = f"validator_{uuid.uuid4().hex}"
    spec = importlib.util.spec_from_file_location(name, REPO / "validator.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    test.addCleanup(module.db.close)

    module.TMP = tmp
    module.LOGGED = []
    module.log = module.LOGGED.append
    return module


def configure(module, **settings):
    """Validate and apply settings, like saving the setup page."""
    module.apply_settings(module.normalize_settings(settings))


class FakeClock:
    def __init__(self, start=1_000_000.0):
        self.now = start

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def install(self, module):
        module.time = types.SimpleNamespace(time=self.time, sleep=self.sleep)
        return self


class SyncThread:
    """Runs a background thread's work immediately, so tests are deterministic."""

    def __init__(self, target=None, name=None, daemon=None, args=()):
        self.target = target
        self.args = args

    def start(self):
        self.target(*self.args)


def run_threads_inline(module):
    module.threading = types.SimpleNamespace(
        Thread=SyncThread, Lock=threading.Lock, RLock=threading.RLock
    )


def lines(module, prefix):
    return [line for line in module.LOGGED if line.startswith(prefix)]


class FakeClamd:
    """A clamd stand-in on localhost.

    mode: "ok" | "infected" | "limits" | "error" | "hang". Like real clamd it
    only answers PONG to the null-terminated zPING command.
    """

    def __init__(self, test, mode="ok"):
        self.mode = mode
        self.scanned = []
        self.server = socket.socket()
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(8)
        self.port = self.server.getsockname()[1]
        self.stopping = threading.Event()
        threading.Thread(target=self._serve, daemon=True).start()
        test.addCleanup(self.close)

    def close(self):
        self.stopping.set()
        try:
            self.server.close()
        except OSError:
            pass

    def _serve(self):
        while not self.stopping.is_set():
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        with conn:
            data = b""
            while b"\0" not in data and b"\n" not in data:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                data += chunk
            if data.startswith(b"zPING\0"):
                conn.sendall(b"PONG\0")
                return
            if not data.startswith(b"zSCAN "):
                conn.sendall(b"UNKNOWN COMMAND\n")
                return
            path = data[len(b"zSCAN "):].split(b"\0")[0].decode()
            self.scanned.append(path)
            if self.mode == "hang":
                time.sleep(3)
                return
            reply = {
                "ok": f"{path}: OK",
                "infected": f"{path}: Eicar-Signature FOUND",
                "limits": f"{path}: Heuristics.Limits.Exceeded.MaxFileSize FOUND",
                "error": f"{path}: lstat() failed: No such file or directory. ERROR",
            }[self.mode]
            conn.sendall(reply.encode() + b"\0")


def closed_port():
    """A localhost port with nothing listening."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def add_download(module, category, name, files=("video.mkv",), age_seconds=3600):
    """Create a finished download folder with old enough files."""
    folder = module.INPUT / category / name
    folder.mkdir(parents=True, exist_ok=True)
    old = time.time() - age_seconds
    for filename in files:
        path = folder / filename
        path.write_bytes(b"x" * 16)
        os.utime(path, (old, old))
    return folder
