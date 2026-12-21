import base64
import csv
import re
import hmac
import os
import secrets
import time
import json
import socket
import sqlite3
import hashlib
import ipaddress
import shutil
import subprocess
import tempfile
import threading
import http.client
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from urllib.error import HTTPError, URLError
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import parse_qs, quote, urlencode, urlsplit

STATE = Path(os.getenv("STATE_DIR", "/state")).expanduser()
CONFIG_FILE = STATE / "config.json"
CONFIG_LOCK = threading.RLock()
SESSION_COOKIE = "media_manager_session"
SESSION_TTL_SECONDS = 12 * 60 * 60
SESSION_LOCK = threading.RLock()
SESSIONS = {}
LOGIN_MAX_FAILURES = 5
LOGIN_WINDOW_SECONDS = 15 * 60
LOGIN_LOCK = threading.Lock()
LOGIN_FAILURES = {}

CONTAINER_NAME_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")
DISC_AUTO_MODES = ("off", "media_manager", "makemkv")
DISC_ENCODERS = ("nvenc_h265", "nvenc_h265_10bit", "nvenc_h264", "x265", "x265_10bit", "x264")


def default_settings():
    return {
        "input_path": os.getenv("INPUT", "/data/Downloads/Complete"),
        "quarantine_path": os.getenv("QUARANTINE", "/data/Quarantine"),
        "clamav_host": os.getenv("CLAMAV_HOST", "clamav"),
        "clamav_port": os.getenv("CLAMAV_PORT", "3310"),
        "clamav_scan_root": os.getenv("CLAMAV_SCAN_ROOT", "/scan"),
        "clamav_timeout": os.getenv("CLAMAV_TIMEOUT", "900"),
        "radarr_url": os.getenv("RADARR_URL", ""),
        "radarr_api_key": os.getenv("RADARR_API_KEY", ""),
        "sonarr_url": os.getenv("SONARR_URL", ""),
        "sonarr_api_key": os.getenv("SONARR_API_KEY", ""),
        "radarr_import_root": os.getenv(
            "RADARR_IMPORT_ROOT",
            "/data/Quarantine/Pending/Movies"
        ),
        "sonarr_import_root": os.getenv(
            "SONARR_IMPORT_ROOT",
            "/data/Quarantine/Pending/TV"
        ),
        "scan_interval": os.getenv("SCAN_INTERVAL", "60"),
        "settle_seconds": os.getenv("SETTLE_SECONDS", "120"),
        "min_free_gb": os.getenv("MIN_FREE_GB", "50"),
        "import_retry_seconds": os.getenv("IMPORT_RETRY_SECONDS", "300"),
        "vpn_enabled": False,
        "vpn_check_container": "",
        "vpn_home_ip_source": "",
        "vpn_shutdown_containers": [],
        "vpn_check_interval": "5",
        "vpn_failure_threshold": "3",
        "vpn_auto_restart": False,
        "vpn_restart_after_minutes": "10",
        "vpn_ha_watchdog_minutes": "0",
        "qbittorrent_url": os.getenv("QBITTORRENT_URL", ""),
        "qbittorrent_username": os.getenv("QBITTORRENT_USERNAME", ""),
        "qbittorrent_password": os.getenv("QBITTORRENT_PASSWORD", ""),
        "plex_url": os.getenv("PLEX_URL", ""),
        "plex_token": os.getenv("PLEX_TOKEN", ""),
        "prowlarr_url": os.getenv("PROWLARR_URL", ""),
        "prowlarr_api_key": os.getenv("PROWLARR_API_KEY", ""),
        "pulsarr_url": os.getenv("PULSARR_URL", ""),
        "pulsarr_api_key": os.getenv("PULSARR_API_KEY", ""),
        "transmission_url": os.getenv("TRANSMISSION_URL", ""),
        "transmission_username": os.getenv("TRANSMISSION_USERNAME", ""),
        "transmission_password": os.getenv("TRANSMISSION_PASSWORD", ""),
        "deluge_url": os.getenv("DELUGE_URL", ""),
        "deluge_password": os.getenv("DELUGE_PASSWORD", ""),
        "sabnzbd_url": os.getenv("SABNZBD_URL", ""),
        "sabnzbd_api_key": os.getenv("SABNZBD_API_KEY", ""),
        "nzbget_url": os.getenv("NZBGET_URL", ""),
        "nzbget_username": os.getenv("NZBGET_USERNAME", ""),
        "nzbget_password": os.getenv("NZBGET_PASSWORD", ""),
        "jellyfin_url": os.getenv("JELLYFIN_URL", ""),
        "jellyfin_api_key": os.getenv("JELLYFIN_API_KEY", ""),
        "overseerr_url": os.getenv("OVERSEERR_URL", ""),
        "overseerr_api_key": os.getenv("OVERSEERR_API_KEY", ""),
        "notify_enabled": False,
        "notify_ready": True,
        "notify_after_minutes": "15",
        "discs_enabled": False,
        "makemkv_container": "",
        "handbrake_container": "",
        "disc_encode": True,
        "disc_encoder": "nvenc_h265",
        "disc_quality": "22",
        "disc_keep_rips": False,
        "disc_eject": True,
        "disc_use_discdb": True,
        "disc_auto": "off",
        "setup_mode": "auto",
    }


def normalize_settings(raw):
    settings = default_settings()
    settings.update({key: value for key, value in raw.items() if key in settings})

    string_fields = (
        "input_path", "quarantine_path", "clamav_host", "clamav_scan_root",
        "radarr_url", "radarr_api_key", "sonarr_url", "sonarr_api_key",
        "qbittorrent_url", "qbittorrent_username", "qbittorrent_password", "plex_url", "plex_token",
        "prowlarr_url", "prowlarr_api_key", "pulsarr_url", "pulsarr_api_key",
        "transmission_url", "transmission_username", "transmission_password", "deluge_url", "deluge_password", "sabnzbd_url", "sabnzbd_api_key", "nzbget_url", "nzbget_username", "nzbget_password", "jellyfin_url", "jellyfin_api_key", "overseerr_url", "overseerr_api_key",
        "radarr_import_root", "sonarr_import_root",
    )
    for field in string_fields:
        value = settings[field]
        if not isinstance(value, str):
            raise ValueError(f"{field.replace('_', ' ').capitalize()} must be text.")
        settings[field] = value.strip()

    if settings["setup_mode"] not in ("auto", "manual"):
        raise ValueError("Setup mode must be automatic or manual.")
    if not isinstance(settings["vpn_enabled"], bool):
        raise ValueError("VPN Guard enabled must be true or false.")
    if not isinstance(settings["notify_enabled"], bool):
        raise ValueError("Notifications on/off must be true or false.")
    if not isinstance(settings["notify_ready"], bool):
        raise ValueError("Ready-to-watch notifications on/off must be true or false.")
    if not isinstance(settings["vpn_auto_restart"], bool):
        raise ValueError("Auto-restart must be true or false.")
    for field in ("discs_enabled", "disc_encode", "disc_keep_rips", "disc_eject", "disc_use_discdb"):
        if not isinstance(settings[field], bool):
            raise ValueError(f"{field.replace('_', ' ').capitalize()} must be true or false.")
    for field in ("makemkv_container", "handbrake_container"):
        value = settings[field]
        if not isinstance(value, str):
            raise ValueError(f"{field.replace('_', ' ').capitalize()} must be text.")
        settings[field] = value.strip()
        if len(settings[field]) > 128 or any(c not in CONTAINER_NAME_CHARS for c in settings[field]):
            raise ValueError("A disc ripping container name is invalid.")
    if settings["disc_encoder"] not in DISC_ENCODERS:
        raise ValueError("Choose one of the listed encoders.")
    if settings["disc_auto"] not in DISC_AUTO_MODES:
        raise ValueError("Choose one of the automatic ripping options.")
    for field in ("vpn_check_container", "vpn_home_ip_source"):
        value = settings[field]
        if not isinstance(value, str):
            raise ValueError(f"{field.replace('_', ' ').capitalize()} must be text.")
        settings[field] = value.strip()
    source = settings["vpn_home_ip_source"]
    if source and source != HOME_IP_HELPER and (
        len(source) > 128 or any(c not in CONTAINER_NAME_CHARS for c in source)
    ):
        raise ValueError("The container chosen for the home IP lookup has an invalid name.")
    shutdown_containers = settings["vpn_shutdown_containers"]
    if not isinstance(shutdown_containers, list) or len(shutdown_containers) > 50:
        raise ValueError("Choose no more than 50 containers for VPN Guard to stop.")
    normalized_containers = []
    for name in shutdown_containers:
        if not isinstance(name, str):
            raise ValueError("VPN Guard container names must be text.")
        name = name.strip()
        if not name or len(name) > 128 or any(c not in CONTAINER_NAME_CHARS for c in name):
            raise ValueError("A selected VPN Guard container name is invalid.")
        if name not in normalized_containers:
            normalized_containers.append(name)
    settings["vpn_shutdown_containers"] = normalized_containers

    for field in ("input_path", "quarantine_path", "radarr_import_root", "sonarr_import_root", "clamav_scan_root"):
        if not Path(settings[field]).is_absolute():
            raise ValueError(f"{field.replace('_', ' ').capitalize()} must be an absolute container path.")

    if not settings["clamav_host"] or any(c.isspace() for c in settings["clamav_host"]):
        raise ValueError("ClamAV host is required and cannot contain spaces.")

    try:
        settings["clamav_port"] = int(settings["clamav_port"])
    except (TypeError, ValueError):
        raise ValueError("ClamAV port must be a number.")
    if not 1 <= settings["clamav_port"] <= 65535:
        raise ValueError("ClamAV port must be between 1 and 65535.")

    for field, minimum, maximum in (
        ("scan_interval", 1, 3600),
        ("clamav_timeout", 30, 7200),
        ("settle_seconds", 0, 86400),
        ("import_retry_seconds", 1, 86400),
        ("vpn_check_interval", 5, 120),
        ("vpn_failure_threshold", 1, 10),
        ("vpn_restart_after_minutes", 1, 1440),
        ("vpn_ha_watchdog_minutes", 0, 1440),
        ("notify_after_minutes", 1, 1440),
        ("min_free_gb", 0, 1_000_000),
        ("disc_quality", 0, 51),
    ):
        try:
            settings[field] = int(settings[field])
        except (TypeError, ValueError):
            raise ValueError(f"{field.replace('_', ' ').capitalize()} must be a number.")
        if not minimum <= settings[field] <= maximum:
            raise ValueError(f"{field.replace('_', ' ').capitalize()} is outside the allowed range.")

    if 0 < settings["vpn_ha_watchdog_minutes"] < 2:
        raise ValueError("The Home Assistant check-in time must be 0 (off) or at least 2 minutes.")

    for field, label in (("radarr_url", "Radarr"), ("sonarr_url", "Sonarr"), ("qbittorrent_url", "qBittorrent"), ("plex_url", "Plex"),
                         ("prowlarr_url", "Prowlarr"), ("pulsarr_url", "Pulsarr"),
                         ("transmission_url", "Transmission"), ("deluge_url", "Deluge"), ("sabnzbd_url", "SABnzbd"),
                         ("nzbget_url", "NZBGet"), ("jellyfin_url", "Jellyfin/Emby"),
                         ("overseerr_url", "Overseerr/Jellyseerr")):
        value = settings[field].rstrip("/")
        if value:
            parsed = urlsplit(value)
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                raise ValueError(f"{label} URL must start with http:// or https:// and include a host.")
            if parsed.username or parsed.password or parsed.query or parsed.fragment:
                raise ValueError(f"{label} URL cannot contain credentials, query parameters, or a fragment.")
        settings[field] = value

    if settings["vpn_enabled"]:
        if not settings["vpn_check_container"]:
            raise ValueError("Choose the container whose VPN connection should be checked.")
        if not settings["vpn_shutdown_containers"]:
            raise ValueError("Choose at least one container to stop if the VPN check fails.")
        if settings["vpn_auto_restart"] and settings["vpn_check_container"] in settings["vpn_shutdown_containers"]:
            raise ValueError(
                f"Auto-restart needs {settings['vpn_check_container']} to keep running so it can confirm the VPN is back. "
                "Remove it from Containers to stop, or turn off auto-restart."
            )
    return settings


def load_settings():
    raw = {}
    try:
        raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        pass
    except (OSError, json.JSONDecodeError):
        raise RuntimeError("Stored configuration could not be read. Check /state/config.json.")
    if not isinstance(raw, dict):
        raise RuntimeError("Stored configuration must be a JSON object.")
    if raw and "setup_mode" not in raw:
        raw["setup_mode"] = "manual"  # set up before automatic setup existed: keep it as it was
    return normalize_settings(raw)


def apply_settings(settings):
    global CONFIG, INPUT, QUARANTINE, CLAMAV_HOST, CLAMAV_PORT
    global CLAMAV_SCAN_ROOT, RADARR_URL, RADARR_API_KEY, SONARR_URL
    global SONARR_API_KEY, RADARR_IMPORT_ROOT, SONARR_IMPORT_ROOT
    global SCAN_INTERVAL, SETTLE_SECONDS, IMPORT_RETRY_SECONDS
    global CLAMAV_TIMEOUT

    with CONFIG_LOCK:
        CONFIG = dict(settings)
        INPUT = Path(CONFIG["input_path"]).expanduser()
        QUARANTINE = Path(CONFIG["quarantine_path"]).expanduser()
        CLAMAV_HOST = CONFIG["clamav_host"]
        CLAMAV_PORT = CONFIG["clamav_port"]
        CLAMAV_SCAN_ROOT = CONFIG["clamav_scan_root"].rstrip("/")
        CLAMAV_TIMEOUT = CONFIG["clamav_timeout"]
        RADARR_URL = CONFIG["radarr_url"]
        RADARR_API_KEY = CONFIG["radarr_api_key"]
        SONARR_URL = CONFIG["sonarr_url"]
        SONARR_API_KEY = CONFIG["sonarr_api_key"]
        RADARR_IMPORT_ROOT = CONFIG["radarr_import_root"].rstrip("/")
        SONARR_IMPORT_ROOT = CONFIG["sonarr_import_root"].rstrip("/")
        SCAN_INTERVAL = CONFIG["scan_interval"]
        SETTLE_SECONDS = CONFIG["settle_seconds"]
        IMPORT_RETRY_SECONDS = CONFIG["import_retry_seconds"]


def chown_root_owned(root, uid, gid):
    """Give entries still owned by root (from older versions) to uid:gid.

    Files owned by anyone else are left alone; quarantined videos are
    hardlinks to the original downloads and keep their owner.
    """
    root = Path(root)
    if not root.exists():
        return 0
    changed = 0
    paths = [root]
    for current, dirs, files in os.walk(root):
        paths.extend(Path(current) / name for name in dirs + files)
    for path in paths:
        try:
            info = path.lstat()
            if info.st_uid == 0 and not path.is_symlink():
                os.chown(path, uid, gid)
                changed += 1
        except OSError:
            pass
    return changed


def drop_privileges():
    """Start-up only: tidy ownership, then switch from root to PUID:PGID for good."""
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return  # already running as a normal user
    try:
        puid = int(os.getenv("PUID", "99"))
        pgid = int(os.getenv("PGID", "100"))
        umask = int(os.getenv("UMASK", "002"), 8)
    except ValueError:
        raise RuntimeError("PUID and PGID must be numbers and UMASK an octal value such as 002.")
    if puid == 0:
        print("[startup] PUID=0: running as root because it was requested.", flush=True)
        return

    STATE.mkdir(parents=True, exist_ok=True)
    fixed = chown_root_owned(STATE, puid, pgid)
    quarantine = os.getenv("QUARANTINE", "/data/Quarantine")
    try:
        saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        if isinstance(saved, dict) and isinstance(saved.get("quarantine_path"), str):
            quarantine = saved["quarantine_path"] or quarantine
    except (OSError, ValueError):
        pass
    fixed += chown_root_owned(quarantine, puid, pgid)

    groups = [pgid]
    socket_path = os.getenv("DOCKER_SOCKET", "/var/run/docker.sock")
    try:
        socket_gid = os.stat(socket_path).st_gid
        if socket_gid not in groups:
            groups.append(socket_gid)
    except OSError:
        pass  # no Docker socket mapped; VPN Guard is optional

    os.setgroups(groups)
    os.setgid(pgid)
    os.setuid(puid)
    os.umask(umask)
    print(
        f"[startup] Running as {puid}:{pgid} (groups {', '.join(map(str, groups))}, umask {umask:03o}); "
        f"gave {fixed} root-owned item(s) to {puid}:{pgid}.",
        flush=True,
    )


drop_privileges()
STATE.mkdir(parents=True, exist_ok=True)
apply_settings(load_settings())

VIDEO_EXTENSIONS = {
    ".mkv", ".mp4", ".m4v", ".avi", ".mov", ".webm",
    ".ts", ".m2ts", ".mpg", ".mpeg", ".wmv"
}

RISKY_EXTENSIONS = {
    ".exe", ".com", ".scr", ".bat", ".cmd", ".ps1",
    ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh",
    ".msi", ".dll", ".lnk", ".jar", ".apk",
    ".dmg", ".pkg", ".sh", ".py",
    ".zip", ".rar", ".7z", ".iso"
}

JUNK_VIDEO_WORDS = {
    "sample", "trailer", "featurette",
    "behindthescenes", "behind-the-scenes", "extras"
}

DB_LOCK = threading.RLock()
db = sqlite3.connect(STATE / "validator.db", check_same_thread=False)

db.execute("""
CREATE TABLE IF NOT EXISTS jobs (
    signature TEXT PRIMARY KEY,
    job TEXT,
    result TEXT,
    timestamp TEXT
)
""")

db.execute("""
CREATE TABLE IF NOT EXISTS imports (
    signature TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    job TEXT NOT NULL,
    destination TEXT NOT NULL,
    state TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_attempt REAL NOT NULL DEFAULT 0
)
""")

db.execute("""
CREATE TABLE IF NOT EXISTS activity_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    level TEXT NOT NULL,
    message TEXT NOT NULL
)
""")

db.execute("""
CREATE INDEX IF NOT EXISTS activity_events_timestamp
ON activity_events(timestamp)
""")

_import_columns = {row[1] for row in db.execute("PRAGMA table_info(imports)")}
if "last_error" not in _import_columns:
    db.execute("ALTER TABLE imports ADD COLUMN last_error TEXT")
if "note" not in _import_columns:
    db.execute("ALTER TABLE imports ADD COLUMN note TEXT")
if "imported_at" not in _import_columns:
    db.execute("ALTER TABLE imports ADD COLUMN imported_at REAL")
# Look at blocked imports again soon after a start, not up to an hour later.
db.execute("UPDATE imports SET last_attempt=0 WHERE state='BLOCKED'")

db.execute("""
CREATE TABLE IF NOT EXISTS downloads (
    key TEXT PRIMARY KEY,
    title TEXT, release TEXT, app TEXT, episodes TEXT, quality TEXT,
    indexer TEXT, size INTEGER,
    grabbed_at REAL, downloaded_at REAL, checked_at REAL, imported_at REAL,
    plex_at REAL, plex_checked_at REAL,
    level TEXT, status TEXT, updated_at REAL, match_info TEXT
)
""")

db.commit()


SECRET_FIELDS = ("radarr_api_key", "sonarr_api_key", "qbittorrent_password", "plex_token",
                 "prowlarr_api_key", "pulsarr_api_key", "transmission_password", "deluge_password",
                 "sabnzbd_api_key", "nzbget_password", "jellyfin_api_key", "overseerr_api_key")


def public_settings():
    with CONFIG_LOCK:
        result = {key: value for key, value in CONFIG.items() if key not in SECRET_FIELDS}
        for field in SECRET_FIELDS:
            result[f"{field}_set"] = bool(CONFIG[field])
        result["discs_feature"] = DISCS_FEATURE
        return result


DOCKER_SOCKET_PATH = os.getenv("DOCKER_SOCKET", "/var/run/docker.sock")
# Disc ripping is hidden unless the container sets ENABLE_DISCS=true; the code stays for later.
DISCS_FEATURE = os.getenv("ENABLE_DISCS", "").strip().lower() in ("1", "true", "yes", "on")


def discs_on(settings):
    return DISCS_FEATURE and bool(settings.get("discs_enabled"))


def docker_connection_message(exc):
    if isinstance(exc, FileNotFoundError):
        return "Not connected: there is no Docker socket at /var/run/docker.sock inside the Media Manager container."
    if isinstance(exc, PermissionError):
        return "Found the Docker socket but cannot use it. Set its Access Mode to Read/Write."
    return "Could not talk to Unraid's Docker service through /var/run/docker.sock. Check that Docker is running and the socket path is correct."


VPN_STATUS_LOCK = threading.RLock()
VPN_CHECK_LOCK = threading.Lock()
VPN_STATUS = {
    "state": "disabled",
    "enabled": False,
    "last_check": "",
    "check_ip": "",
    "container_ip": "",
    "check_ok": None,
    "consecutive_failures": 0,
    "tripped": False,
    "last_message": "VPN Guard is turned off.",
    "stopped_containers": [],
    "recovery_started": 0,
    "restart_at": "",
    "restart_attempts": 0,
    "next_restart_try": 0,
    "home_ip_via": "",
}

# After the VPN is back, apps are started one at a time and checked; any that
# didn't come up are tried again with a growing wait, until they run.
RESTART_SETTLE_SECONDS = 5
RESTART_RETRY_SECONDS = (30, 60, 120, 300, 600, 900)
RESTART_NOTIFY_AFTER = 3


class UnixSocketHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path, timeout=5):
        super().__init__("localhost", timeout=timeout)
        self.socket_path = socket_path

    def connect(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        try:
            sock.connect(self.socket_path)
        except OSError:
            sock.close()
            raise
        self.sock = sock


def docker_request(method, path, payload=None, timeout=5, ok_statuses=(), max_bytes=1024 * 1024):
    connection = UnixSocketHTTPConnection(DOCKER_SOCKET_PATH, timeout=timeout)
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"} if body is not None else {}
    try:
        connection.request(method, "/v1.41" + path, body=body, headers=headers)
        response = connection.getresponse()
        response_body = response.read(max_bytes)
        if not (200 <= response.status < 300 or response.status in ok_statuses):
            detail = response_body.decode("utf-8", "replace")[:300]
            raise RuntimeError(f"Docker returned HTTP {response.status}: {detail}")
        return response_body
    finally:
        connection.close()


def is_media_manager_container(item, container_id):
    current_id = socket.gethostname().lower()
    labels = item.get("Labels") or {}
    image = str(item.get("Image", "")).lower()
    has_app_label = labels.get("org.opencontainers.image.title") == "Media Manager"
    is_manager_image = "media-manager" in image
    return container_id.startswith(current_id) or (has_app_label and is_manager_image)


def docker_container_records():
    body = docker_request("GET", "/containers/json?all=1")
    containers = json.loads(body.decode("utf-8"))
    result = []
    for item in containers:
        container_id = str(item.get("Id", ""))
        names = item.get("Names") or []
        name = str(names[0] if names else "").lstrip("/")
        labels = item.get("Labels") or {}
        if (
            not name
            or name.startswith(HELPER_PREFIX)
            or labels.get("net.mediamanager.helper")
            or is_media_manager_container(item, container_id)
        ):
            continue
        result.append({
            "id": container_id,
            "name": name,
            "running": str(item.get("State", "unknown")) == "running",
            "state": str(item.get("State", "unknown")),
            "status": str(item.get("Status", ""))[:100],
            "network": str((item.get("HostConfig") or {}).get("NetworkMode", ""))[:100],
            "image": str(item.get("Image", ""))[:200],
        })
    return sorted(result, key=lambda item: item["name"].lower())


def docker_stdout(output, encoding="ascii"):
    """Return stdout text from a Docker exec or logs stream (multiplexed or raw)."""
    stdout = bytearray()
    if output and len(output) >= 8 and output[0] in (1, 2):
        cursor = 0
        while cursor + 8 <= len(output):
            stream = output[cursor]
            size = int.from_bytes(output[cursor + 4:cursor + 8], "big")
            cursor += 8
            chunk = output[cursor:cursor + size]
            cursor += size
            if stream == 1:
                stdout.extend(chunk)
    else:
        stdout.extend(output)
    return stdout.decode(encoding, "ignore").strip()


DEFAULT_IMAGE = "ghcr.io/dotumzane/media-manager:latest"
HELPER_PREFIX = "media-manager-ipcheck-"
HOME_IP_HELPER = "__helper__"
HOME_IP_REFRESH_SECONDS = 5 * 60
HOME_IP_MAX_AGE_SECONDS = 60 * 60
HOME_IP_LOCK = threading.Lock()
HELPER_CLEANUP = {"last": 0.0}
HELPER_CLEANUP_SECONDS = 10 * 60
HELPER_STALE_SECONDS = 2 * 60


def remove_leftover_helpers(force=False):
    """Delete helper containers a slow or interrupted Docker call left behind.

    A helper is created, started and deleted within seconds. If Docker is slow
    to answer the create, Media Manager never learns the helper's id and can't
    delete it, so sweep for old ones now and then.
    """
    now = time.time()
    if not force and now - HELPER_CLEANUP["last"] < HELPER_CLEANUP_SECONDS:
        return []
    HELPER_CLEANUP["last"] = now
    filters = quote(json.dumps({"label": ["net.mediamanager.helper"]}), safe="")
    removed = []
    for item in json.loads(docker_request("GET", f"/containers/json?all=1&filters={filters}").decode("utf-8")):
        if now - float(item.get("Created") or 0) < HELPER_STALE_SECONDS:
            continue  # may be in use right now
        try:
            docker_request("DELETE", f"/containers/{quote(str(item.get('Id', '')), safe='')}?force=1", timeout=10)
            removed.append(str((item.get("Names") or ["?"])[0]).lstrip("/"))
        except Exception:
            pass
    if removed:
        log(f"Removed {len(removed)} leftover helper container(s): {', '.join(removed)}.")
    return removed


HELPER_REMOVE_RETRY_SECONDS = (2, 5, 10, 20, 30, 60)


def remove_helper_by_name(name):
    """A create that timed out may still finish inside Docker. Keep trying to
    delete it by name for a couple of minutes so it never shows up in Unraid."""
    for wait in HELPER_REMOVE_RETRY_SECONDS:
        time.sleep(wait)
        try:
            docker_request("DELETE", f"/containers/{quote(name, safe='')}?force=1", timeout=10)
            return True
        except Exception:
            pass  # not there (yet), or Docker still busy
    return False


def create_helper(name, config):
    """Create a helper container; if Docker doesn't answer in time, clean up after it."""
    try:
        created = docker_request("POST", f"/containers/create?name={name}", config, timeout=30)
    except Exception:
        threading.Thread(target=remove_helper_by_name, args=(name,), daemon=True).start()
        raise
    return json.loads(created.decode("utf-8"))["Id"]


def sweep_helpers():
    try:
        remove_leftover_helpers()
    except Exception:
        pass  # no Docker socket, or Docker busy; try again later
HOME_IP = {"value": "", "checked": 0.0}


def own_image():
    try:
        info = json.loads(docker_request(
            "GET", f"/containers/{quote(socket.gethostname(), safe='')}/json"
        ).decode("utf-8"))
        return (info.get("Config") or {}).get("Image") or DEFAULT_IMAGE
    except Exception:
        return DEFAULT_IMAGE


HOME_IP_VIA = {"name": ""}


def host_network_containers(preferred=""):
    """Running containers on Unraid's host network, which use the home connection."""
    found = [item for item in docker_container_records() if item["running"] and item["network"] == "host"]
    found.sort(key=lambda item: (item["name"] != preferred, item["name"].lower()))
    return found


def host_public_ip():
    """Look up the public IP of the Unraid host's own connection.

    Media Manager may sit on a network that is routed through the VPN, so its
    own public IP is not a reliable "home" reference. Ask a container that is
    already running on the host network (Plex, say) first, since that creates
    nothing. Only if there's none, or none can do it, run a short-lived helper.
    """
    with CONFIG_LOCK:
        source = CONFIG.get("vpn_home_ip_source", "")
    if source != HOME_IP_HELPER:
        try:
            candidates = host_network_containers(HOME_IP_VIA["name"])
        except Exception:
            candidates = []
        if source:
            candidates = [item for item in candidates if item["name"] == source]
        for item in candidates:
            try:
                value = container_public_ip(item["id"])
            except Exception:
                continue  # no curl or wget in that one; try the next
            if HOME_IP_VIA["name"] != item["name"]:
                log(f"VPN GUARD: Looking up the home IP through {item['name']}.")
                HOME_IP_VIA["name"] = item["name"]
            return value
        if source:
            log(f"VPN GUARD: {source} couldn't look up the home IP (is it running on the host network?). "
                "Using a temporary helper container instead.")
    if HOME_IP_VIA["name"] != HOME_IP_HELPER:
        log("VPN GUARD: Looking up the home IP with a temporary helper container.")
        HOME_IP_VIA["name"] = HOME_IP_HELPER
    return helper_public_ip()


def helper_public_ip():
    """Run a short-lived helper from Media Manager's image on the host network."""
    code = (
        "import urllib.request as u;"
        "r=u.Request('https://api.ipify.org',headers={'User-Agent':'MediaManager-VPNGuard/1.0'});"
        "print(u.urlopen(r,timeout=8).read(128).decode().strip())"
    )
    sweep_helpers()
    helper_id = create_helper(
        HELPER_PREFIX + secrets.token_hex(4),
        {
            "Image": own_image(),
            "Entrypoint": ["python3", "-c", code],
            "Cmd": [],
            "Labels": {"net.mediamanager.helper": "ipcheck"},
            "User": f"{os.getuid()}:{os.getgid()}",
            "HostConfig": {"NetworkMode": "host"},
        },
    )
    encoded = quote(helper_id, safe="")
    try:
        docker_request("POST", f"/containers/{encoded}/start", timeout=10, ok_statuses=(304,))
        waited = json.loads(docker_request("POST", f"/containers/{encoded}/wait", timeout=20).decode("utf-8"))
        logs = docker_request("GET", f"/containers/{encoded}/logs?stdout=1&stderr=0", timeout=10)
        value = docker_stdout(logs)
        if waited.get("StatusCode") != 0 or not value:
            raise RuntimeError("The home IP lookup did not return an address.")
        return str(ipaddress.ip_address(value))
    finally:
        try:
            docker_request("DELETE", f"/containers/{encoded}?force=1", timeout=10)
        except Exception:
            pass


def home_ip():
    """Home public IP, cached; a stale value is used if a refresh fails."""
    now = time.time()
    with HOME_IP_LOCK:
        if HOME_IP["value"] and now - HOME_IP["checked"] < HOME_IP_REFRESH_SECONDS:
            return HOME_IP["value"]
        try:
            value = host_public_ip()
        except Exception:
            if HOME_IP["value"] and now - HOME_IP["checked"] < HOME_IP_MAX_AGE_SECONDS:
                return HOME_IP["value"]
            raise
        if HOME_IP["value"] and value != HOME_IP["value"]:
            log("VPN GUARD: Home internet IP changed.")
        HOME_IP.update(value=value, checked=now)
        via = HOME_IP_VIA["name"]
        set_vpn_status(home_ip_via="a temporary helper" if via == HOME_IP_HELPER else via)
        return value


BACKUP_SIGNAL_FAILURE = "Home Assistant says the backup internet (WAN2) is on."
BACKUP_KEY_FILE = STATE / "backup_signal_key.json"
# When Home Assistant last checked in (time.time()), and the watchdog time it was
# judged against. None means "not yet": the wait starts at the first look.
HA_SEEN = {"at": None, "minutes": None}
HA_SEEN_LOCK = threading.Lock()


def ha_checked_in():
    with HA_SEEN_LOCK:
        HA_SEEN["at"] = time.time()


def ha_quiet_minutes(settings):
    """How many minutes Home Assistant has been quiet, once that's longer than the watchdog time; else 0."""
    minutes = settings.get("vpn_ha_watchdog_minutes") or 0
    if not minutes or not backup_key_set():
        with HA_SEEN_LOCK:
            HA_SEEN["minutes"] = 0     # turned back on later: the full wait starts again
        return 0
    now = time.time()
    with HA_SEEN_LOCK:
        # Just started, a new key, or the time was changed: give Home Assistant the full time.
        if HA_SEEN["at"] is None or HA_SEEN["minutes"] not in (None, minutes):
            HA_SEEN["at"] = now
        HA_SEEN["minutes"] = minutes
        quiet = now - HA_SEEN["at"]
    return int(quiet // 60) if quiet > minutes * 60 else 0


def ha_last_seen():
    with HA_SEEN_LOCK:
        at = HA_SEEN["at"]
    return datetime.fromtimestamp(at).astimezone().isoformat(timespec="seconds") if at else ""


def key_fingerprint(key):
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def backup_key_set():
    try:
        return bool(json.loads(BACKUP_KEY_FILE.read_text(encoding="utf-8")).get("sha256"))
    except (OSError, ValueError, AttributeError):
        return False


def create_backup_key():
    """A new key for Home Assistant, shown once; only its fingerprint is kept."""
    key = "mm_" + secrets.token_urlsafe(24)
    STATE.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".key-", suffix=".tmp", dir=STATE)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump({"sha256": key_fingerprint(key)}, handle)
    os.chmod(temp_name, 0o600)
    os.replace(temp_name, BACKUP_KEY_FILE)
    with HA_SEEN_LOCK:
        HA_SEEN["at"] = None     # a new key: give Home Assistant the full time to start checking in
    log("VPN GUARD: Created a new Home Assistant key; any older key stopped working.")
    return key


def remove_backup_key():
    try:
        BACKUP_KEY_FILE.unlink()
    except FileNotFoundError:
        pass
    log("VPN GUARD: Removed the Home Assistant key.")


def backup_key_matches(header):
    scheme, _, key = str(header or "").partition(" ")
    try:
        expected = json.loads(BACKUP_KEY_FILE.read_text(encoding="utf-8")).get("sha256", "")
    except (OSError, ValueError, AttributeError):
        return False
    return bool(expected) and scheme.lower() == "bearer" and hmac.compare_digest(key_fingerprint(key.strip()), expected)


def set_backup_signal(active):
    """Home Assistant says the backup internet is on or off. Returns (HTTP status, message)."""
    ha_checked_in()
    with CONFIG_LOCK:
        enabled = CONFIG["vpn_enabled"]
    if not enabled:
        return 409, "VPN Guard is turned off in Media Manager, so nothing was stopped or started."
    was = bool(read_vpn_status().get("backup_signal"))
    since = datetime.now().astimezone().isoformat(timespec="seconds") if active else ""
    set_vpn_status(backup_signal=active, backup_since=since if active != was else read_vpn_status().get("backup_since", ""))
    save_vpn_trip()
    if active:
        if not was:
            log("VPN GUARD: " + BACKUP_SIGNAL_FAILURE + " Stopping apps now.")
        threading.Thread(target=run_vpn_check, args=(True,), name="backup-stop", daemon=True).start()
        return 202, "Backup internet noted. Media Manager is stopping the apps VPN Guard protects."
    if was:
        log("VPN GUARD: Home Assistant says the backup internet is off.")
        with HOME_IP_LOCK:
            HOME_IP["checked"] = 0.0     # look the home IP up again on the next check
    return 200, "Back on the main internet. The apps start again once the VPN check passes for the Stable for time."


SELF_CHECK = "__media_manager__"
SELF_CHECK_LABEL = "Media Manager"


def self_public_ip():
    """Public IP of Media Manager's own network connection."""
    request = urllib.request.Request(
        "https://api.ipify.org",
        headers={"User-Agent": "MediaManager-VPNGuard/1.0"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        value = response.read(128).decode("ascii", "ignore").strip()
    return str(ipaddress.ip_address(value))


def find_check_target(containers, name):
    """The container VPN Guard checks, or Media Manager itself."""
    if name == SELF_CHECK:
        return {"id": SELF_CHECK, "name": SELF_CHECK_LABEL, "running": True}
    return next((item for item in containers if item["name"] == name), None)


def check_target_ip(target):
    if target["id"] == SELF_CHECK:
        return self_public_ip()
    return container_public_ip(target["id"])


def check_target_label(name):
    return SELF_CHECK_LABEL if name == SELF_CHECK else name


UNRAID_NOTIFY = "/usr/local/emhttp/webGui/scripts/notify"
NOTIFY_EVENT = "Media Manager"


def send_unraid_notification(subject, description, importance="normal"):
    """Send a real Unraid notification (bell, email and agents).

    A short-lived helper from Media Manager's image runs Unraid's own notify
    script on the host through chroot. Needs the Docker socket.
    """
    if importance not in ("normal", "warning", "alert"):
        importance = "normal"
    sweep_helpers()
    helper_id = create_helper(
        f"media-manager-notify-{secrets.token_hex(4)}",
        {
            "Image": own_image(),
            "User": "0:0",
            "Entrypoint": ["chroot", "/host", UNRAID_NOTIFY],
            "Cmd": [
                "-e", NOTIFY_EVENT,
                "-s", subject[:200],
                "-d", description[:500],
                "-i", importance,
            ],
            "Labels": {"net.mediamanager.helper": "notify"},
            "HostConfig": {"NetworkMode": "host", "Binds": ["/:/host"]},
        },
    )
    encoded = quote(helper_id, safe="")
    try:
        docker_request("POST", f"/containers/{encoded}/start", timeout=10, ok_statuses=(304,))
        waited = json.loads(docker_request("POST", f"/containers/{encoded}/wait", timeout=60).decode("utf-8"))
        if waited.get("StatusCode") != 0:
            output = docker_stdout(docker_request(
                "GET", f"/containers/{encoded}/logs?stdout=1&stderr=1", timeout=10
            ))
            raise RuntimeError(
                "Unraid's notify script did not run"
                + (f": {output[:160]}" if output else ". Is this an Unraid server?")
            )
    finally:
        try:
            docker_request("DELETE", f"/containers/{encoded}?force=1", timeout=10)
        except Exception:
            pass


def notify(subject, description, importance="normal"):
    """Send in the background if notifications are on; never blocks the caller."""
    with CONFIG_LOCK:
        enabled = CONFIG["notify_enabled"]
    if not enabled:
        return

    def worker():
        try:
            send_unraid_notification(subject, description, importance)
            log(f"NOTIFY: Sent Unraid notification: {subject}")
        except Exception as exc:
            reason = docker_connection_message(exc) if isinstance(exc, OSError) else str(exc)[:200]
            log(f"NOTIFY ERROR: Could not send Unraid notification ({reason.rstrip('.')}).")

    threading.Thread(target=worker, name="notify", daemon=True).start()


PROBLEMS_LOCK = threading.Lock()
PROBLEMS = {}
# A torrent can flip between stalled and moving all day. Warn about each
# download once a day at most, and skip the "Resolved" note for the quiet ones.
REPEAT_QUIET_SECONDS = 24 * 3600
REPEAT_QUIET_PREFIXES = ("download:",)
LAST_NOTIFIED = {}


def problem_set(key, title, detail):
    """Record an ongoing problem; notified once it has lasted notify_after_minutes."""
    with PROBLEMS_LOCK:
        current = PROBLEMS.get(key)
        if current:
            current["detail"] = detail
            current["title"] = title
        else:
            PROBLEMS[key] = {"title": title, "detail": detail, "since": time.time(), "notified": False}


def problem_clear(key, recovered_message):
    with PROBLEMS_LOCK:
        current = PROBLEMS.pop(key, None)
    if current and current["notified"] and not current.get("quiet"):
        notify(f"Resolved: {current['title']}", recovered_message, "normal")


def check_problems():
    """Notify about problems that have lasted long enough (called every scan cycle)."""
    with CONFIG_LOCK:
        after = CONFIG["notify_after_minutes"] * 60
    due = []
    now = time.time()
    with PROBLEMS_LOCK:
        for key, problem in PROBLEMS.items():
            if not problem["notified"] and now - problem["since"] >= after:
                problem["notified"] = True
                if key.startswith(REPEAT_QUIET_PREFIXES):
                    if now - LAST_NOTIFIED.get(key, 0) < REPEAT_QUIET_SECONDS:
                        problem["quiet"] = True
                        continue
                    LAST_NOTIFIED[key] = now
                due.append(dict(problem))
        for key in [k for k, at in LAST_NOTIFIED.items() if now - at >= REPEAT_QUIET_SECONDS]:
            del LAST_NOTIFIED[key]
    for problem in due:
        minutes = max(1, int((now - problem["since"]) // 60))
        notify(problem["title"], f"{problem['detail']} (for {minutes} minute{'s' if minutes != 1 else ''})", "warning")


# ---- disk space ----

GB = 1024 ** 3


def disk_space():
    """Free space for the downloads and quarantine folders (one entry per disk)."""
    with CONFIG_LOCK:
        folders = (("Downloads", INPUT), ("Quarantine", QUARANTINE))
    found, seen = [], {}
    for label, folder in folders:
        try:
            device = folder.stat().st_dev
            usage = shutil.disk_usage(folder)
        except OSError:
            continue
        if device in seen:
            seen[device]["label"] += f" and {label}"
            continue
        seen[device] = {"label": label, "free": usage.free, "total": usage.total}
        found.append(seen[device])
    return found


def size_text(size):
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if size < 1024 or unit == "PB":
            return f"{size:.0f} {unit}" if unit in ("B", "KB") or size >= 100 else f"{size:.1f} {unit}"
        size /= 1024


def check_disk_space():
    """Raise a problem when a download or quarantine disk is nearly full."""
    with CONFIG_LOCK:
        limit = int(CONFIG.get("min_free_gb") or 0)
    low = set()
    for disk in disk_space():
        key = "disk:" + disk["label"]
        if limit and disk["free"] < limit * GB:
            low.add(key)
            problem_set(key, f"Low disk space: {disk['label']}",
                        f"Only {size_text(disk['free'])} free (warning below {limit} GB). "
                        "Downloads and imports fail once the disk is full.")
    with PROBLEMS_LOCK:
        stale = [key for key in PROBLEMS if key.startswith("disk:") and key not in low]
    for key in stale:
        problem_clear(key, f"{key[5:]} has enough free space again.")


def health_problems():
    now = time.time()
    with PROBLEMS_LOCK:
        items = [
            {"title": p["title"], "detail": p["detail"], "minutes": int((now - p["since"]) // 60)}
            for p in PROBLEMS.values()
        ]
    status = read_vpn_status()
    if status.get("tripped"):
        items.insert(0, {"title": "VPN Guard stopped apps", "detail": status.get("last_message", ""), "minutes": 0})
    return items


def container_healthy():
    """What Docker's health check reports. A stalled torrent is waiting on other
    people, not a fault in Media Manager, so it doesn't count."""
    if read_vpn_status().get("tripped"):
        return False
    with CONFIG_LOCK:
        after = CONFIG["notify_after_minutes"] * 60
    now = time.time()
    with PROBLEMS_LOCK:
        return not any(
            now - problem["since"] >= after
            for key, problem in PROBLEMS.items() if not key.startswith("download:")
        )


def container_public_ip(container_id):
    encoded_id = quote(container_id, safe="")
    command = [
        "sh", "-c",
        "curl -fsS --max-time 5 https://api.ipify.org 2>/dev/null"
        " || wget -qO- -T 5 https://api.ipify.org",
    ]
    create = docker_request(
        "POST",
        f"/containers/{encoded_id}/exec",
        {"AttachStdout": True, "AttachStderr": True, "Tty": False, "Cmd": command},
    )
    exec_id = json.loads(create.decode("utf-8"))["Id"]
    encoded_exec_id = quote(exec_id, safe="")
    output = docker_request(
        "POST",
        f"/exec/{encoded_exec_id}/start",
        {"Detach": False, "Tty": False},
        timeout=8,
    )
    exit_info = docker_request("GET", f"/exec/{encoded_exec_id}/json")
    exit_code = json.loads(exit_info.decode("utf-8")).get("ExitCode")
    value = docker_stdout(output)
    if exit_code != 0 or not value:
        raise RuntimeError("The selected container could not check its public IP. Confirm it is running and has curl or wget installed.")
    return str(ipaddress.ip_address(value))


def masked_ip(value):
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return ""
    if address.version == 4:
        parts = str(address).split(".")
        return ".".join(parts[:3]) + ".×"
    return ":".join(address.exploded.split(":")[:4]) + ":…"


def read_vpn_status():
    with VPN_STATUS_LOCK:
        return dict(VPN_STATUS)


VPN_TRIP_FILE = STATE / "vpn_guard.json"


def save_vpn_trip():
    """Keep a VPN Guard stop across restarts (state is otherwise in memory)."""
    with VPN_STATUS_LOCK:
        data = {
            "tripped": bool(VPN_STATUS.get("tripped")),
            "stopped_containers": list(VPN_STATUS.get("stopped_containers") or []),
            "last_message": VPN_STATUS.get("last_message", ""),
            "cause": VPN_STATUS.get("cause", ""),
            "backup_signal": bool(VPN_STATUS.get("backup_signal")),
            "backup_since": VPN_STATUS.get("backup_since", ""),
        }
    try:
        fd, temp_name = tempfile.mkstemp(prefix=".vpn-", suffix=".tmp", dir=STATE)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        os.replace(temp_name, VPN_TRIP_FILE)
    except OSError:
        pass


def load_vpn_trip():
    try:
        data = json.loads(VPN_TRIP_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(data, dict):
        return
    if data.get("backup_signal"):
        with VPN_STATUS_LOCK:
            VPN_STATUS.update(backup_signal=True, backup_since=str(data.get("backup_since") or ""))
    if not data.get("tripped"):
        return
    stopped = [name for name in data.get("stopped_containers") or [] if isinstance(name, str)]
    with VPN_STATUS_LOCK:
        VPN_STATUS.update(
            state="tripped", tripped=True, stopped_containers=stopped,
            cause="backup" if data.get("cause") in ("backup", "starlink") else "",
            last_message=(str(data.get("last_message") or "VPN Guard had stopped apps.")
                          + " (Remembered after Media Manager restarted.)"),
        )


def set_vpn_status(**updates):
    with VPN_STATUS_LOCK:
        changed = (
            ("tripped" in updates and updates["tripped"] != VPN_STATUS.get("tripped"))
            or ("stopped_containers" in updates and updates["stopped_containers"] != VPN_STATUS.get("stopped_containers"))
        )
        VPN_STATUS.update(updates)
        result = dict(VPN_STATUS)
    if changed:
        save_vpn_trip()
    return result


load_vpn_trip()


def stop_container(container_id, grace_seconds=10):
    encoded_id = quote(container_id, safe="")
    # Docker answers only once the app has stopped, which can take the whole
    # grace period, so wait longer than that.
    docker_request("POST", f"/containers/{encoded_id}/stop?t={int(grace_seconds)}", timeout=grace_seconds + 30)


def start_container(container_id):
    encoded_id = quote(container_id, safe="")
    # 304 means the container is already running. Docker can be slow to start
    # a container on a busy macvlan network, so allow plenty of time.
    docker_request("POST", f"/containers/{encoded_id}/start", timeout=60, ok_statuses=(304,))


def record_vpn_failure(settings, containers, timestamp, failure, check_address="", container_address="", trigger=True,
                       cause="", immediate=False):
    if not trigger:
        return set_vpn_status(
            state="warning", enabled=settings["vpn_enabled"], last_check=timestamp,
            check_ip=masked_ip(check_address), container_ip=masked_ip(container_address),
            check_ok=False,
            last_message=failure,
        )

    failures = int(read_vpn_status().get("consecutive_failures", 0)) + 1
    set_vpn_status(
        state="warning", enabled=settings["vpn_enabled"], last_check=timestamp,
        check_ip=masked_ip(check_address), container_ip=masked_ip(container_address),
        check_ok=False,
        consecutive_failures=failures, last_message=failure,
    )
    if failures < settings["vpn_failure_threshold"] and not immediate:
        log(f"VPN GUARD: Check failed ({failures}/{settings['vpn_failure_threshold']}); confirming before stopping containers.")
        return read_vpn_status()

    selected = set(settings["vpn_shutdown_containers"])
    targets = [item for item in containers if item["name"] in selected and item["running"]]
    errors = {}
    for item in targets:
        try:
            stop_container(item["id"])
        except Exception as exc:
            errors[item["name"]] = str(exc)[:160]
    # A stop that errored (a timeout, say) may still have worked; look again so
    # every app that's now stopped is remembered and started again later.
    if errors:
        try:
            now_running = {item["name"] for item in docker_container_records() if item["running"]}
        except Exception:
            now_running = set(errors)
        errors = {name: error for name, error in errors.items() if name in now_running}
    stopped = [item["name"] for item in targets if item["name"] not in errors]
    stop_errors = [f"{name}: {error}" for name, error in errors.items()]
    message = f"VPN Guard triggered: {failure}"
    if stopped:
        message += " Stopped: " + ", ".join(stopped) + "."
    if stop_errors:
        message += " Stop errors: " + "; ".join(stop_errors)
    if cause == "backup" and stopped:
        message += (
            f" They will start again once Home Assistant checks in to say the main internet is on and the VPN check passes "
            f"for {settings['vpn_restart_after_minutes']} minute(s)."
        )
    elif settings["vpn_auto_restart"] and stopped:
        message += (
            f" They will start again after the VPN check passes for "
            f"{settings['vpn_restart_after_minutes']} minute(s) in a row."
        )
    set_vpn_status(
        state="tripped", enabled=settings["vpn_enabled"], tripped=True, cause=cause,
        stopped_containers=stopped, last_message=message,
        recovery_started=0, restart_at="",
    )
    log("ERROR " + message)
    if cause == "backup":
        notify("On backup internet: apps stopped", message, "warning")
    else:
        notify("VPN Guard stopped apps", message, "alert")
    return read_vpn_status()


def run_vpn_check(trigger=True):
    with VPN_CHECK_LOCK:
        with CONFIG_LOCK:
            settings = dict(CONFIG)
            settings["vpn_shutdown_containers"] = list(CONFIG["vpn_shutdown_containers"])
        if read_vpn_status().get("tripped"):
            return read_vpn_status()
        if trigger and not settings["vpn_enabled"]:
            return set_vpn_status(
                state="disabled", enabled=False, last_message="VPN Guard is turned off."
            )

        set_vpn_status(state="checking", enabled=settings["vpn_enabled"])
        timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
        try:
            containers = docker_container_records()
            if trigger and read_vpn_status().get("backup_signal"):
                return record_vpn_failure(settings, containers, timestamp, BACKUP_SIGNAL_FAILURE,
                                          cause="backup", immediate=True)
            quiet = ha_quiet_minutes(settings) if trigger else 0
            if quiet:
                return record_vpn_failure(
                    settings, containers, timestamp,
                    f"Home Assistant hasn't checked in for {quiet} minutes, so Media Manager can't tell "
                    "whether the backup internet is on.",
                    cause="backup", immediate=True)
            monitor = find_check_target(containers, settings["vpn_check_container"])
            if not monitor:
                return set_vpn_status(
                    state="unavailable", enabled=settings["vpn_enabled"],
                    last_check=timestamp, last_message="The selected VPN check container is unavailable.",
                    check_ip="", container_ip="", check_ok=None,
                )
            if not monitor["running"]:
                return set_vpn_status(
                    state="waiting", enabled=settings["vpn_enabled"],
                    last_check=timestamp,
                    last_message=f"Waiting for {monitor['name']} to start.",
                    check_ip="", container_ip="", check_ok=None,
                    consecutive_failures=0,
                )

            check_address = ""
            container_address = ""
            check_error = ""
            try:
                check_address = home_ip()
            except Exception:
                check_error = "Could not look up your home internet IP from the Unraid host."
            try:
                container_address = check_target_ip(monitor)
            except Exception:
                check_error = f"{monitor['name']} could not reach the public IP check service."

            if check_error:
                return record_vpn_failure(
                    settings, containers, timestamp, check_error,
                    check_address, container_address, trigger,
                )
            if check_address == container_address:
                failure = f"{monitor['name']} is using your home internet IP, not the VPN."
                check_ok = False
            else:
                failure = "The monitored container public IP could not be verified as different."
                check_ok = bool(check_address and container_address)
            if check_ok:
                previous_status = read_vpn_status()
                previous_failures = previous_status.get("consecutive_failures", 0)
                success_state = "protected" if settings["vpn_enabled"] else "disabled"
                success_message = f"{monitor['name']} is using a different public IP from your home connection."
                if not settings["vpn_enabled"]:
                    success_message += " VPN Guard is off."
                set_vpn_status(
                    state=success_state, enabled=settings["vpn_enabled"], last_check=timestamp,
                    check_ip=masked_ip(check_address), container_ip=masked_ip(container_address),
                    check_ok=True,
                    consecutive_failures=0,
                    last_message=success_message,
                )
                if previous_failures:
                    log(f"VPN GUARD: Connection check recovered for {monitor['name']}.")
                elif previous_status.get("state") != "protected":
                    log(f"VPN GUARD: Connection verified for {monitor['name']}.")
                return read_vpn_status()

            return record_vpn_failure(
                settings, containers, timestamp, failure,
                check_address, container_address, trigger,
            )
        except Exception as exc:
            message = docker_connection_message(exc)
            previous_status = read_vpn_status()
            set_vpn_status(
                state="unavailable", enabled=settings["vpn_enabled"],
                last_check=timestamp, last_message=message, check_ok=None,
            )
            if previous_status.get("state") != "unavailable" or previous_status.get("last_message") != message:
                log("VPN GUARD: " + message)
            return read_vpn_status()


def run_vpn_recovery_check():
    """While tripped with auto-restart on, restart the stopped containers once
    the VPN check has passed continuously for the configured time."""
    with VPN_CHECK_LOCK:
        with CONFIG_LOCK:
            settings = dict(CONFIG)
        status = read_vpn_status()
        backup_stop = status.get("cause") == "backup"
        if not status.get("tripped") or not (settings["vpn_auto_restart"] or backup_stop):
            return status
        stopped_names = list(status.get("stopped_containers") or [])

        now = time.time()
        timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
        check_name = check_target_label(settings["vpn_check_container"])
        check_address = ""
        container_address = ""
        reason = ""
        containers = []
        try:
            containers = docker_container_records()
            monitor = find_check_target(containers, settings["vpn_check_container"])
            if status.get("backup_signal"):
                reason = "Home Assistant says the backup internet is still on"
            elif ha_quiet_minutes(settings):
                reason = "Home Assistant hasn't checked in"
            elif not monitor:
                reason = f"{check_name} was not found"
            elif not monitor["running"]:
                reason = f"{check_name} is not running, so the VPN cannot be confirmed"
            else:
                try:
                    check_address = home_ip()
                    container_address = check_target_ip(monitor)
                except Exception:
                    reason = "the VPN check could not complete"
                if not reason and check_address == container_address:
                    reason = f"{check_name} is using your home internet IP"
        except Exception as exc:
            reason = docker_connection_message(exc)

        names = ", ".join(stopped_names) or "no apps"
        if reason:
            if status.get("recovery_started"):
                log(f"VPN GUARD: Auto-restart countdown reset: {reason}.")
            waiting_for = "the main internet and a stable VPN" if backup_stop else "a stable VPN"
            return set_vpn_status(
                last_check=timestamp, check_ok=False if check_address or container_address else None,
                check_ip=masked_ip(check_address), container_ip=masked_ip(container_address),
                recovery_started=0, restart_at="",
                last_message=f"Stopped: {names}. Waiting for {waiting_for} before restarting them: {reason}.",
            )

        started_at = status.get("recovery_started") or now
        wait_seconds = settings["vpn_restart_after_minutes"] * 60
        if not status.get("recovery_started"):
            log(
                f"VPN GUARD: VPN check passed. Restarting {names} if it stays up for "
                f"{settings['vpn_restart_after_minutes']} minute(s)."
            )
        if now - started_at < wait_seconds:
            restart_at = datetime.fromtimestamp(started_at + wait_seconds).astimezone().isoformat(timespec="seconds")
            remaining = max(1, int((started_at + wait_seconds - now + 59) // 60))
            return set_vpn_status(
                last_check=timestamp, check_ok=True,
                check_ip=masked_ip(check_address), container_ip=masked_ip(container_address),
                recovery_started=started_at, restart_at=restart_at,
                last_message=(
                    f"VPN is back. Restarting {names} in about {remaining} minute(s) "
                    "if every check keeps passing." if stopped_names else
                    f"VPN is back. Re-arming in about {remaining} minute(s) if every check keeps passing."
                ),
            )

        if now < status.get("next_restart_try", 0):
            return status
        if not stopped_names:
            message = (f"VPN stable for {settings['vpn_restart_after_minutes']} minute(s). "
                       "VPN Guard hadn't stopped any apps, so there was nothing to start.")
            log("VPN GUARD: " + message)
            return set_vpn_status(
                state="protected", enabled=settings["vpn_enabled"], tripped=False, cause="",
                last_check=timestamp, check_ok=True,
                check_ip=masked_ip(check_address), container_ip=masked_ip(container_address),
                consecutive_failures=0, stopped_containers=[],
                recovery_started=0, restart_at="", restart_attempts=0, next_restart_try=0,
                last_message=message,
            )

        by_name = {item["name"]: item for item in containers}
        errors = {}
        for name in stopped_names:
            item = by_name.get(name)
            if not item:
                errors[name] = "not found"
            elif not item["running"]:
                try:
                    start_container(item["id"])
                except Exception as exc:
                    errors[name] = str(exc)[:160]
                time.sleep(RESTART_SETTLE_SECONDS)  # one at a time, so they don't race for network addresses

        # Docker accepting the start doesn't mean the app stayed up; look again.
        try:
            by_name = {item["name"]: item for item in docker_container_records()}
        except Exception as exc:
            by_name = {}
            reason = docker_connection_message(exc)
        not_running = []
        for name in stopped_names:
            item = by_name.get(name)
            if item and item["running"]:
                errors.pop(name, None)
                continue
            not_running.append(name)
            if name not in errors:
                errors[name] = (item["status"] or item["state"] or "stopped") if item else (reason or "not found")
        started = [name for name in stopped_names if name not in not_running]
        attempts = int(status.get("restart_attempts", 0)) + 1
        problems = "; ".join(f"{name}: {errors[name]}" for name in not_running)

        if not_running:
            wait = RESTART_RETRY_SECONDS[min(attempts, len(RESTART_RETRY_SECONDS)) - 1]
            message = "VPN is back."
            if started:
                message += " Started: " + ", ".join(started) + "."
            when = f"{wait // 60} minute(s)" if wait >= 60 else f"{wait} seconds"
            message += f" Could not start: {problems}. Trying again in {when}."
            log("ERROR VPN GUARD: " + message + f" (attempt {attempts})")
            if attempts == RESTART_NOTIFY_AFTER:
                notify("VPN Guard couldn't restart apps", message, "alert")
            return set_vpn_status(
                last_check=timestamp, check_ok=True,
                check_ip=masked_ip(check_address), container_ip=masked_ip(container_address),
                stopped_containers=not_running, recovery_started=started_at,
                restart_at=datetime.fromtimestamp(now + wait).astimezone().isoformat(timespec="seconds"),
                restart_attempts=attempts, next_restart_try=now + wait, last_message=message,
            )

        message = f"VPN stable for {settings['vpn_restart_after_minutes']} minute(s). Started: {', '.join(stopped_names)}."
        if attempts > 1:
            message += f" (Took {attempts} tries.)"
        log("VPN GUARD: " + message)
        notify("VPN Guard restarted apps", message, "normal")
        return set_vpn_status(
            state="protected", enabled=settings["vpn_enabled"], tripped=False, cause="",
            last_check=timestamp, check_ok=True,
            check_ip=masked_ip(check_address), container_ip=masked_ip(container_address),
            consecutive_failures=0, stopped_containers=[],
            recovery_started=0, restart_at="", restart_attempts=0, next_restart_try=0,
            last_message=message,
        )


def vpn_guard_worker():
    while True:
        with CONFIG_LOCK:
            enabled = CONFIG["vpn_enabled"]
            interval = CONFIG["vpn_check_interval"]
        if enabled and not read_vpn_status().get("tripped"):
            run_vpn_check(trigger=True)
        elif enabled:
            run_vpn_recovery_check()
        elif not enabled:
            set_vpn_status(state="disabled", enabled=False, last_message="VPN Guard is turned off.")
        time.sleep(interval if enabled else 2)


def request_settings(payload, allow_clear=False):
    if not isinstance(payload, dict):
        raise ValueError("Settings must be sent as a JSON object.")

    with CONFIG_LOCK:
        candidate = dict(CONFIG)

    for key in candidate:
        if key in SECRET_FIELDS:
            if key not in payload:
                continue
            value = payload[key]
            if not isinstance(value, str):
                raise ValueError("API keys must be text.")
            clear_flag = f"clear_{key}"
            if allow_clear and payload.get(clear_flag):
                candidate[key] = ""
            elif value.strip():
                candidate[key] = value.strip()
            continue

        if key in payload:
            candidate[key] = payload[key]

    return normalize_settings(candidate)


def persist_settings(payload):
    candidate = request_settings(payload, allow_clear=True)
    STATE.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=STATE)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(candidate, handle, indent=2)
            handle.write("\n")
        os.replace(temp_name, CONFIG_FILE)
        os.chmod(CONFIG_FILE, 0o600)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise

    apply_settings(candidate)
    return public_settings()


# ---- settings backup ----

BACKUP_FORMAT = "media-manager-settings"


def settings_backup(include_secrets=True):
    with CONFIG_LOCK:
        settings = dict(CONFIG)
    if not include_secrets:
        for field in SECRET_FIELDS:
            settings[field] = ""
    return {"format": BACKUP_FORMAT, "version": 1, "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "includes_secrets": include_secrets, "settings": settings}


def backup_settings(payload):
    """The settings inside a backup file, checked. Passwords and keys left
    out of the backup keep their current values."""
    if not isinstance(payload, dict) or payload.get("format") != BACKUP_FORMAT:
        raise ValueError("That isn't a Media Manager settings backup.")
    settings = payload.get("settings")
    if not isinstance(settings, dict):
        raise ValueError("The backup has no settings in it.")
    return {key: value for key, value in settings.items() if not str(key).startswith("clear_")}


def test_arr_connection(app_name, candidate):
    prefix = app_name.lower()
    base_url = candidate[f"{prefix}_url"]
    api_key = candidate[f"{prefix}_api_key"]
    if not base_url or not api_key:
        return {"ok": False, "configured": False, "message": f"Enter the {app_name} URL and API key first."}

    request = urllib.request.Request(
        f"{base_url}/api/v3/system/status",
        headers={"X-Api-Key": api_key, "Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=6) as response:
            if 200 <= response.status < 300:
                return {"ok": True, "message": f"Connected to {app_name}."}
            return {"ok": False, "message": f"{app_name} returned HTTP {response.status}."}
    except HTTPError as exc:
        if exc.code in (401, 403):
            return {"ok": False, "message": f"{app_name} rejected the API key."}
        return {"ok": False, "message": f"{app_name} returned HTTP {exc.code}."}
    except (URLError, TimeoutError, socket.timeout, OSError):
        return {"ok": False, "message": f"Could not reach {app_name}. Check the URL and network."}


def test_clamav_connection(candidate):
    try:
        with socket.create_connection(
            (candidate["clamav_host"], candidate["clamav_port"]),
            timeout=4,
        ) as sock:
            # clamd's null-terminated commands need the "z" prefix, matching
            # the zSCAN command used for real scans.
            sock.sendall(b"zPING\0")
            response = b""
            while b"\0" not in response and len(response) < 256:
                data = sock.recv(64)
                if not data:
                    break
                response += data
        response = response.split(b"\0", 1)[0].decode("utf-8", "replace").strip()
        if response == "PONG":
            return {"ok": True, "message": "ClamAV is responding."}
        detail = f" It said: {response[:80]}" if response else ""
        return {"ok": False, "message": f"ClamAV replied unexpectedly. Check the host and port.{detail}"}
    except (OSError, TimeoutError):
        return {"ok": False, "message": "Could not reach ClamAV. Check the host, port, and network."}


def test_paths(candidate):
    input_path = Path(candidate["input_path"])
    quarantine_path = Path(candidate["quarantine_path"])
    input_ok = input_path.is_dir() and os.access(input_path, os.R_OK | os.X_OK)
    write_target = quarantine_path
    while not write_target.exists() and write_target.parent != write_target:
        write_target = write_target.parent
    quarantine_ok = write_target.is_dir() and os.access(write_target, os.W_OK | os.X_OK)
    details = [
        {"ok": input_ok, "message": "Completed downloads folder is readable." if input_ok else "Completed downloads folder is missing or unreadable."},
        {"ok": quarantine_ok, "message": "Quarantine location is writable." if quarantine_ok else "Quarantine location or its parent is not writable."},
    ]
    ok = all(item["ok"] for item in details)
    if input_ok:
        # Optional: someone using only Radarr or only Sonarr needs just one.
        for name, app in (("Movies", "Radarr"), ("TV", "Sonarr")):
            found = (input_path / name).is_dir()
            details.append({
                "ok": found,
                "optional": True,
                "message": f"{name} folder found." if found
                else f"No {name} folder inside the completed downloads folder (needed for {app} downloads).",
            })
    return {"ok": ok, "details": details}


WEB_ROOT = Path(__file__).parent / "web"
ICON_FILE = Path(__file__).parent / "icon.svg"


def create_session():
    now = time.time()
    token = secrets.token_urlsafe(32)
    with SESSION_LOCK:
        expired = [key for key, expires in SESSIONS.items() if expires <= now]
        for key in expired:
            SESSIONS.pop(key, None)
        SESSIONS[token] = now + SESSION_TTL_SECONDS
    return token


def login_retry_after(client_ip):
    """Seconds until this address may try again, or 0 if it is not locked."""
    now = time.time()
    with LOGIN_LOCK:
        recent = [t for t in LOGIN_FAILURES.get(client_ip, []) if now - t < LOGIN_WINDOW_SECONDS]
        if recent:
            LOGIN_FAILURES[client_ip] = recent
        else:
            LOGIN_FAILURES.pop(client_ip, None)
        if len(recent) < LOGIN_MAX_FAILURES:
            return 0
        return max(1, int(recent[0] + LOGIN_WINDOW_SECONDS - now))


def record_login_failure(client_ip):
    now = time.time()
    with LOGIN_LOCK:
        if len(LOGIN_FAILURES) > 10000:
            for key in [k for k, v in LOGIN_FAILURES.items() if now - v[-1] >= LOGIN_WINDOW_SECONDS]:
                LOGIN_FAILURES.pop(key, None)
        failures = [t for t in LOGIN_FAILURES.get(client_ip, []) if now - t < LOGIN_WINDOW_SECONDS]
        failures.append(now)
        LOGIN_FAILURES[client_ip] = failures[-LOGIN_MAX_FAILURES:]
        locked = len(failures) == LOGIN_MAX_FAILURES
    if locked:
        log(
            f"LOGIN LOCKED: {LOGIN_MAX_FAILURES} failed sign-ins from {client_ip}. "
            f"Sign-in from that address is paused for {LOGIN_WINDOW_SECONDS // 60} minutes."
        )


def clear_login_failures(client_ip):
    with LOGIN_LOCK:
        LOGIN_FAILURES.pop(client_ip, None)


def session_is_valid(token):
    if not token:
        return False
    now = time.time()
    with SESSION_LOCK:
        expires = SESSIONS.get(token)
        if expires is None:
            return False
        if expires <= now:
            SESSIONS.pop(token, None)
            return False
        return True


class SetupHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Do not log setup request bodies or connection-test details.
        return

    def send_content(self, status, body, content_type, extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "connect-src 'self'; img-src 'self'; object-src 'none'; "
            "base-uri 'self'; form-action 'self'; frame-ancestors 'none'",
        )
        for name, value in extra_headers or []:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, data, extra_headers=None):
        self.send_content(
            status,
            json.dumps(data).encode("utf-8"),
            "application/json; charset=utf-8",
            extra_headers,
        )

    def session_token(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except Exception:
            return ""
        morsel = cookie.get(SESSION_COOKIE)
        return morsel.value if morsel else ""

    def authenticated(self):
        return bool(os.getenv("WEB_PASSWORD", "")) and session_is_valid(self.session_token())

    def require_authentication(self):
        if not os.getenv("WEB_PASSWORD", ""):
            self.send_json(503, {
                "ok": False,
                "message": "Set WEB_PASSWORD in the container settings to enable the setup page.",
            })
            return False
        if not self.authenticated():
            self.send_json(401, {"ok": False, "message": "Please sign in to continue."})
            return False
        return True

    def send_asset(self, filename, content_type, icon=False):
        try:
            body = (ICON_FILE if icon else WEB_ROOT / filename).read_bytes()
        except OSError:
            self.send_json(500, {"ok": False, "message": "Setup page files are missing."})
            return
        self.send_content(200, body, content_type)

    def read_json(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ValueError("Invalid request body length.")
        if length < 0 or length > 65536:
            raise ValueError("Request body is too large.")
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("Request body must be valid JSON.")

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/api/healthz":
            # Unauthenticated, for Docker's health check: no details.
            healthy = container_healthy()
            self.send_json(200 if healthy else 503, {"ok": healthy})
            return
        if path == "/api/session":
            configured = bool(os.getenv("WEB_PASSWORD", ""))
            self.send_json(200, {
                "ok": True,
                "configured": configured,
                "authenticated": configured and self.authenticated(),
                "message": "" if configured else "Set WEB_PASSWORD in the Unraid container settings to enable sign-in.",
            })
            return

        public_assets = {
            "/login.css": ("login.css", "text/css; charset=utf-8"),
            "/login.js": ("login.js", "text/javascript; charset=utf-8"),
            "/login-dark.css": ("login-dark.css", "text/css; charset=utf-8"),
            "/theme.js": ("theme.js", "text/javascript; charset=utf-8"),
            "/icon.svg": (None, "image/svg+xml"),
        }
        if path in public_assets:
            filename, content_type = public_assets[path]
            self.send_asset(filename, content_type, icon=path == "/icon.svg")
            return

        if path in ("/", "/index.html"):
            filename = "index.html" if self.authenticated() else "login.html"
            content_type = "text/html; charset=utf-8"
            self.send_asset(filename, content_type)
            return

        if not self.require_authentication():
            return

        if path == "/api/config":
            self.send_json(200, {"ok": True, "settings": public_settings()})
            return
        if path == "/api/health":
            self.send_json(200, {"ok": True, "problems": health_problems()})
            return
        if path == "/api/backup":
            include = parse_qs(urlsplit(self.path).query).get("secrets", ["1"])[0] != "0"
            stamp = datetime.now().strftime("%Y-%m-%d")
            body = json.dumps(settings_backup(include), indent=2).encode("utf-8")
            self.send_content(200, body, "application/json; charset=utf-8", [
                ("Content-Disposition", f'attachment; filename="media-manager-settings-{stamp}.json"'),
                ("Cache-Control", "no-store"),
            ])
            log("SETTINGS: Downloaded a settings backup" + ("." if include else " without passwords or keys."))
            return
        if path == "/api/vpn":
            try:
                containers = docker_container_records()
                self.send_json(200, {
                    "ok": True,
                    "docker_available": True,
                    "containers": [
                        {key: value for key, value in item.items() if key != "id"}
                        for item in containers
                    ],
                    "status": read_vpn_status(),
                    "backup_key_set": backup_key_set(),
                    "ha_last_seen": ha_last_seen(),
                })
            except Exception as exc:
                self.send_json(200, {
                    "ok": True,
                    "docker_available": False,
                    "containers": [],
                    "status": read_vpn_status(),
                    "backup_key_set": backup_key_set(),
                    "ha_last_seen": ha_last_seen(),
                    "message": docker_connection_message(exc),
                })
            return
        if path == "/api/discs":
            self.send_json(200, dict(public_disc_state(), ok=True, enabled=discs_on(CONFIG)))
            return
        if path == "/api/downloads":
            include_all = parse_qs(urlsplit(self.path).query).get("all", ["0"])[0] == "1"
            with CONFIG_LOCK:
                settings = dict(CONFIG)
            self.send_json(200, {"ok": True, **build_downloads(settings, include_all)})
            return
        if path == "/api/dashboard":
            with CONFIG_LOCK:
                settings = dict(CONFIG)
            self.send_json(200, {"ok": True, **build_dashboard(settings)})
            return
        if path == "/api/autosetup":
            self.send_json(200, autosetup_scan())
            return
        if path == "/api/vpn/status":
            self.send_json(200, {"ok": True, "status": read_vpn_status(), "ha_last_seen": ha_last_seen()})
            return
        if path in ("/api/history", "/api/activity"):
            try:
                limit, offset, search = activity_query_params(
                    urlsplit(self.path).query
                )
            except ValueError as exc:
                self.send_json(400, {"ok": False, "message": str(exc)})
                return
            if path == "/api/history":
                result = get_media_history(limit, offset, search)
            else:
                result = get_activity_events(limit, offset, search)
            self.send_json(200, {"ok": True, **result})
            return

        assets = {
            "/styles.css": ("styles.css", "text/css; charset=utf-8"),
            "/dark.css": ("dark.css", "text/css; charset=utf-8"),
            "/app.js": ("app.js", "text/javascript; charset=utf-8"),
        }
        asset = assets.get(path)
        if asset is None:
            self.send_json(404, {"ok": False, "message": "Not found."})
            return
        filename, content_type = asset
        self.send_asset(filename, content_type)

    def do_POST(self):
        path = urlsplit(self.path).path
        if path == "/api/login":
            expected = os.getenv("WEB_PASSWORD", "")
            if not expected:
                self.send_json(503, {
                    "ok": False,
                    "message": "Set WEB_PASSWORD in the Unraid container settings to enable sign-in.",
                })
                return
            client_ip = self.client_address[0]
            retry_after = login_retry_after(client_ip)
            if retry_after:
                minutes = (retry_after + 59) // 60
                self.send_json(429, {
                    "ok": False,
                    "message": f"Too many failed sign-ins. Try again in {minutes} minute{'s' if minutes != 1 else ''}.",
                }, [("Retry-After", str(retry_after))])
                return
            try:
                payload = self.read_json()
            except ValueError as exc:
                self.send_json(400, {"ok": False, "message": str(exc)})
                return
            username = payload.get("username", "") if isinstance(payload, dict) else ""
            password = payload.get("password", "") if isinstance(payload, dict) else ""
            username_bytes = username.encode("utf-8") if isinstance(username, str) else b""
            password_bytes = password.encode("utf-8") if isinstance(password, str) else b""
            username_ok = hmac.compare_digest(username_bytes, b"admin")
            password_ok = hmac.compare_digest(password_bytes, expected.encode("utf-8"))
            if not (username_ok and password_ok):
                record_login_failure(client_ip)
                self.send_json(401, {"ok": False, "message": "The username or password is incorrect."})
                return
            clear_login_failures(client_ip)
            token = create_session()
            cookie_value = (
                f"{SESSION_COOKIE}={token}; Path=/; Max-Age={SESSION_TTL_SECONDS}; "
                "HttpOnly; SameSite=Strict"
            )
            self.send_json(200, {"ok": True}, [("Set-Cookie", cookie_value)])
            return

        if path == "/api/vpn/backup":
            # Home Assistant's signal; it signs in with the key from the VPN Guard page, not a session.
            client_ip = self.client_address[0]
            retry_after = login_retry_after(client_ip)
            if retry_after:
                self.send_json(429, {"ok": False, "message": "Too many wrong keys. Try again later."},
                               [("Retry-After", str(retry_after))])
                return
            if not backup_key_matches(self.headers.get("Authorization", "")):
                record_login_failure(client_ip)
                self.send_json(401, {"ok": False, "message": "Wrong or missing key. Create one on Media Manager's VPN Guard page."})
                return
            clear_login_failures(client_ip)
            try:
                payload = self.read_json()
            except ValueError as exc:
                self.send_json(400, {"ok": False, "message": str(exc)})
                return
            active = payload.get("active") if isinstance(payload, dict) else None
            if not isinstance(active, bool):
                self.send_json(400, {"ok": False, "message": 'Send {"active": true} or {"active": false}.'})
                return
            status, message = set_backup_signal(active)
            self.send_json(status, {"ok": status < 400, "message": message})
            return

        if path == "/api/logout":
            token = self.session_token()
            with SESSION_LOCK:
                SESSIONS.pop(token, None)
            clear_cookie = f"{SESSION_COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict"
            self.send_json(200, {"ok": True}, [("Set-Cookie", clear_cookie)])
            return

        if not self.require_authentication():
            return

        try:
            payload = self.read_json()
            if path in ("/api/config", "/api/restore"):
                was_vpn_enabled = CONFIG["vpn_enabled"]
                if path == "/api/restore":
                    payload = backup_settings(payload)
                settings = persist_settings(payload)
                if path == "/api/restore":
                    log("SETTINGS: Restored from a backup.")
                if not settings["vpn_enabled"]:
                    set_vpn_status(
                        state="disabled", enabled=False,
                        tripped=False, cause="", consecutive_failures=0,
                        stopped_containers=[], recovery_started=0, restart_at="",
                        last_message="VPN Guard is turned off.",
                    )
                if settings["vpn_enabled"] != was_vpn_enabled:
                    log("VPN GUARD: " + ("Enabled." if settings["vpn_enabled"] else "Disabled."))
                self.send_json(200, {"ok": True, "settings": settings})
                return

            if path == "/api/vpn/check":
                result = run_vpn_check(trigger=CONFIG["vpn_enabled"])
                self.send_json(200, {"ok": result["state"] not in ("unavailable", "warning", "tripped"), "status": result})
                return

            if path == "/api/notify/test":
                try:
                    send_unraid_notification(
                        "Test notification",
                        "If you can read this, Media Manager can send Unraid notifications.",
                    )
                    log("NOTIFY: Sent a test Unraid notification.")
                    self.send_json(200, {"ok": True, "message": "Sent. Check the Unraid notification bell."})
                except Exception as exc:
                    message = docker_connection_message(exc) if isinstance(exc, OSError) else str(exc)[:200]
                    self.send_json(200, {"ok": False, "message": f"Could not send: {message}"})
                return

            if path == "/api/vpn/backup-key":
                if isinstance(payload, dict) and payload.get("action") == "remove":
                    remove_backup_key()
                    self.send_json(200, {"ok": True, "key_set": False})
                else:
                    self.send_json(200, {"ok": True, "key_set": True, "key": create_backup_key()})
                return

            if path == "/api/vpn/rearm":
                set_vpn_status(
                    state="waiting" if CONFIG["vpn_enabled"] else "disabled",
                    enabled=CONFIG["vpn_enabled"], tripped=False, cause="", backup_signal=False, backup_since="",
                    consecutive_failures=0, stopped_containers=[],
                    recovery_started=0, restart_at="",
                    last_message="VPN Guard re-armed. It will not restart stopped containers.",
                )
                save_vpn_trip()
                log("VPN GUARD: Manually re-armed. Stopped containers were not restarted.")
                self.send_json(200, {"ok": True, "status": read_vpn_status()})
                return

            if path.startswith("/api/discs/"):
                try:
                    settings = disc_settings()
                    if not isinstance(payload, dict):
                        raise ValueError("Send the request as a JSON object.")
                    if not discs_on(settings):
                        raise ValueError("Turn on disc ripping first.")
                    if path == "/api/discs/search":
                        kind = "tv" if payload.get("kind") == "tv" else "movie"
                        term = str(payload.get("term", "")).strip()[:100]
                        if not term:
                            raise ValueError("Type a title to search for.")
                        self.send_json(200, {"ok": True, "results": disc_lookup(settings, term, kind)})
                    elif path == "/api/discs/discdb":
                        key = str(payload.get("match", ""))
                        if (DISC_MATCHES.get(key) or {}).get("kind") == "tv":
                            if settings["disc_use_discdb"]:
                                match_discdb_tv(key)
                                with DISC_LOCK:
                                    disc = {field: DISC.get(field) for field in DISC_DECISION_FIELDS}
                                season, episode, _ = tv_start(disc)
                                set_disc(season=season, first_episode=episode)
                        else:
                            match_discdb(key)
                        self.send_json(200, dict(public_disc_state(), ok=True))
                    elif path == "/api/discs/rip":
                        self.send_json(200, {"ok": True, "message": start_disc_rip(settings, payload)})
                    elif path == "/api/discs/cancel":
                        self.send_json(200, {"ok": True, "message": cancel_disc_job(str(payload.get("job", "")))})
                    elif path == "/api/discs/reread":
                        set_disc(state="empty", label="")
                        self.send_json(200, {"ok": True, "message": "Reading the disc again."})
                    elif path == "/api/discs/eject":
                        tools = disc_tools(dict(settings, disc_encode=False))
                        with DISC_LOCK:
                            device = DISC.get("device") or "/dev/sr0"
                            busy = any(job["state"] == "ripping" for job in DISC_JOBS)
                        if busy:
                            raise ValueError("A rip is using the drive. Cancel it first.")
                        docker_exec(tools["makemkv"], ["eject", device], timeout=30)
                        set_disc(state="empty", label="", titles=[], suggestions=[])
                        self.send_json(200, {"ok": True, "message": "Ejected."})
                    else:
                        self.send_json(404, {"ok": False, "message": "Not found."})
                except ValueError:
                    raise
                except Exception as exc:
                    raise ValueError(service_error_text(exc) if isinstance(exc, (HTTPError, URLError, OSError))
                                     else str(exc)[:300])
                return

            if path == "/api/autosetup":
                if not isinstance(payload, dict):
                    raise ValueError("Send the setup as a JSON object.")
                extra = {name: payload.get(name) for name in
                         ("qbittorrent_username", "qbittorrent_password", "pulsarr_api_key")
                         if isinstance(payload.get(name), str) and payload.get(name).strip()}
                extra = {name: value.strip() for name, value in extra.items()}
                if payload.get("apply"):
                    if not isinstance(payload["apply"], list):
                        raise ValueError("Choose the changes to make.")
                    self.send_json(200, autosetup_apply(extra, [str(i) for i in payload["apply"]]))
                else:
                    self.send_json(200, autosetup_scan(extra))
                return

            if path == "/api/action":
                with CONFIG_LOCK:
                    settings = dict(CONFIG)
                if not isinstance(payload, dict):
                    raise ValueError("Send the action as a JSON object.")
                try:
                    message = run_action(settings, payload.get("action"), payload.get("key"))
                except ValueError:
                    raise
                except Exception as exc:
                    self.send_json(200, {"ok": False, "message": f"Couldn't do that: {service_error_text(exc)}"})
                    return
                self.send_json(200, {"ok": True, "message": message})
                return

            candidate = request_settings(payload)
            if path == "/api/test/paths":
                result = test_paths(candidate)
            elif path == "/api/test/clamav":
                result = test_clamav_connection(candidate)
            elif path == "/api/test/radarr":
                result = test_arr_connection("Radarr", candidate)
            elif path == "/api/test/sonarr":
                result = test_arr_connection("Sonarr", candidate)
            elif path == "/api/test/qbittorrent":
                result = test_qbittorrent_connection(candidate)
            elif path == "/api/test/plex":
                result = test_plex_connection(candidate)
            elif path == "/api/test/prowlarr":
                result = test_prowlarr_connection(candidate)
            elif path == "/api/test/pulsarr":
                result = test_pulsarr_connection(candidate)
            elif path == "/api/test/transmission":
                result = test_transmission_connection(candidate)
            elif path == "/api/test/deluge":
                result = test_deluge_connection(candidate)
            elif path == "/api/test/sabnzbd":
                result = test_sabnzbd_connection(candidate)
            elif path == "/api/test/nzbget":
                result = test_nzbget_connection(candidate)
            elif path == "/api/test/jellyfin":
                result = test_jellyfin_connection(candidate)
            elif path == "/api/test/overseerr":
                result = test_overseerr_connection(candidate)
            else:
                self.send_json(404, {"ok": False, "message": "Not found."})
                return
            self.send_json(200, result)
        except ValueError as exc:
            self.send_json(400, {"ok": False, "message": str(exc)})
        except Exception:
            # Do not return exceptions that might contain request or credential data.
            self.send_json(500, {"ok": False, "message": "The request could not be completed."})


def log(msg):
    timestamp = datetime.now().isoformat(timespec="seconds")
    print(f"[{timestamp}] {msg}", flush=True)

    upper = msg.upper()
    if upper.startswith(("ERROR", "REJECTED", "IMPORT RETRY", "IMPORT BLOCKED", "LOGIN LOCKED")):
        level = "error"
    elif upper.startswith("SCAN RETRY"):
        level = "working"
    elif upper.startswith(("APPROVED", "IMPORT COMPLETE", "IMPORT RESUMED", "VPN GUARD: CONNECTION VERIFIED", "VPN GUARD: CONNECTION CHECK RECOVERED")):
        level = "success"
    elif upper.startswith(("CHECKING", "VPN GUARD: CHECK FAILED")):
        level = "working"
    else:
        level = "info"

    try:
        with DB_LOCK:
            cursor = db.execute(
                "INSERT INTO activity_events (timestamp, level, message) VALUES (?, ?, ?)",
                (timestamp, level, msg[:2000]),
            )
            if cursor.lastrowid % 500 == 0:
                db.execute(
                    """
                    DELETE FROM activity_events
                    WHERE id < (
                        SELECT id FROM activity_events
                        ORDER BY id DESC LIMIT 1 OFFSET 4999
                    )
                    """
                )
            db.commit()
    except sqlite3.Error:
        # Console logging still works if the history database is unavailable.
        pass


def safe_name(name):
    cleaned = "".join(
        c if c.isalnum() or c in " ._-" else "_"
        for c in name
    ).strip()

    return cleaned[:180] or "unnamed"


def get_files(entry):
    if entry.is_file():
        return [entry]

    return sorted(
        p for p in entry.rglob("*")
        if p.is_file()
    )


def job_signature(category, entry, files):
    h = hashlib.sha256()

    h.update(category.encode())
    h.update(entry.name.encode("utf-8", "replace"))

    for p in files:
        try:
            st = p.stat()
        except FileNotFoundError:
            continue

        h.update(
            str(p.relative_to(INPUT)).encode(
                "utf-8", "replace"
            )
        )

        h.update(str(st.st_size).encode())
        h.update(str(st.st_mtime_ns).encode())

    return h.hexdigest()


def already_processed(signature, label=None):
    """True if this exact content was checked, or this download was approved.

    An approved download is not checked again when its files change later
    (for example after a client re-check), so it is imported only once.
    Rejected downloads are checked again if their files change.
    """
    with DB_LOCK:
        row = db.execute(
            """
            SELECT 1 FROM jobs
            WHERE signature=?
               OR (? IS NOT NULL AND job=? AND result IN ('APPROVED', 'IMPORTED'))
            LIMIT 1
            """,
            (signature, label, label)
        ).fetchone()

    return row is not None


def dedupe_jobs():
    """Merge duplicate approvals of the same download left by older versions."""
    removed = 0
    with DB_LOCK:
        labels = db.execute(
            """
            SELECT job FROM jobs WHERE result IN ('APPROVED', 'IMPORTED')
            GROUP BY job HAVING COUNT(*) > 1
            """
        ).fetchall()
        for (label,) in labels:
            rows = db.execute(
                """
                SELECT j.signature
                FROM jobs AS j LEFT JOIN imports AS i ON i.signature = j.signature
                WHERE j.job = ? AND j.result IN ('APPROVED', 'IMPORTED')
                ORDER BY CASE WHEN COALESCE(i.state, j.result) = 'IMPORTED' THEN 0 ELSE 1 END,
                         j.timestamp DESC
                """,
                (label,),
            ).fetchall()
            for (signature,) in rows[1:]:
                db.execute("DELETE FROM imports WHERE signature=?", (signature,))
                db.execute("DELETE FROM jobs WHERE signature=?", (signature,))
                removed += 1
        db.commit()
    if removed:
        log(f"Merged {removed} duplicate entr{'y' if removed == 1 else 'ies'} for downloads that were recorded more than once.")
    return removed


def pending_destination_in_use(destination):
    with DB_LOCK:
        row = db.execute(
            "SELECT 1 FROM imports WHERE destination=? AND state != 'IMPORTED' LIMIT 1",
            (str(destination),),
        ).fetchone()
    return row is not None


SCAN_RETRY_LOG_SECONDS = 15 * 60
SCAN_RETRIES = {}


def note_scan_retry(signature, label, reason):
    problem_set("clamav", "ClamAV is not scanning", f"Downloads are waiting to be scanned: {reason}")
    # Log the first failure, then at most every SCAN_RETRY_LOG_SECONDS,
    # so a ClamAV outage does not flood the activity log every cycle.
    now = time.time()
    for key, (_, last_logged) in list(SCAN_RETRIES.items()):
        if now - last_logged > 86400:
            SCAN_RETRIES.pop(key, None)

    first_seen, last_logged = SCAN_RETRIES.get(signature, (now, 0))
    if now - last_logged >= SCAN_RETRY_LOG_SECONDS:
        last_logged = now
        log(
            f"SCAN RETRY {label}: {reason}. "
            "The download was not rejected and will be checked again."
        )
    SCAN_RETRIES[signature] = (first_seen, last_logged)


def remember(signature, job, result):
    SCAN_RETRIES.pop(signature, None)
    with DB_LOCK:
        db.execute(
            """
            INSERT OR REPLACE INTO jobs
            (signature, job, result, timestamp)
            VALUES (?, ?, ?, ?)
            """,
            (
                signature,
                job,
                result,
                datetime.now().isoformat()
            )
        )
        db.commit()


def activity_query_params(query_string):
    params = parse_qs(query_string)
    try:
        limit = int(params.get("limit", ["15"])[0])
        offset = int(params.get("offset", ["0"])[0])
    except (TypeError, ValueError):
        raise ValueError("Activity paging values must be numbers.")
    if limit < 1 or offset < 0:
        raise ValueError("Activity paging values are outside the allowed range.")
    return min(limit, 50), min(offset, 100000), params.get("q", [""])[0][:100].strip()


def get_media_history(limit, offset, search):
    pattern = f"%{search}%"
    with DB_LOCK:
        total = db.execute(
            """
            SELECT COUNT(*)
            FROM jobs
            WHERE (? = '' OR job LIKE ? COLLATE NOCASE OR result LIKE ? COLLATE NOCASE)
            """,
            (search, pattern, pattern),
        ).fetchone()[0]
        rows = db.execute(
            """
            SELECT j.job, j.result, j.timestamp, i.state, i.attempts, i.last_error, i.note
            FROM jobs AS j
            LEFT JOIN imports AS i ON i.signature = j.signature
            WHERE (? = '' OR j.job LIKE ? COLLATE NOCASE OR j.result LIKE ? COLLATE NOCASE)
            ORDER BY j.timestamp DESC, j.rowid DESC
            LIMIT ? OFFSET ?
            """,
            (search, pattern, pattern, limit, offset),
        ).fetchall()
        stats = db.execute(
            """
            SELECT
                COUNT(*),
                COALESCE(SUM(CASE WHEN j.result = 'REJECTED' THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN i.state = 'IMPORTED' OR j.result = 'IMPORTED' THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN j.result != 'REJECTED' AND COALESCE(i.state, 'PENDING') != 'IMPORTED' THEN 1 ELSE 0 END), 0)
            FROM jobs AS j
            LEFT JOIN imports AS i ON i.signature = j.signature
            """
        ).fetchone()

    items = [
        {
            "job": row[0],
            "result": row[1],
            "timestamp": row[2],
            "import_state": row[3],
            "attempts": row[4] or 0,
            "import_error": row[5] or "",
            "import_note": row[6] or "",
        }
        for row in rows
    ]
    return {
        "items": items,
        "total": total,
        "stats": {
            "processed": stats[0],
            "rejected": stats[1],
            "imported": stats[2],
            "waiting": stats[3],
        },
    }


def get_activity_events(limit, offset, search):
    pattern = f"%{search}%"
    with DB_LOCK:
        total = db.execute(
            """
            SELECT COUNT(*) FROM activity_events
            WHERE (? = '' OR message LIKE ? COLLATE NOCASE)
            """,
            (search, pattern),
        ).fetchone()[0]
        rows = db.execute(
            """
            SELECT id, timestamp, level, message
            FROM activity_events
            WHERE (? = '' OR message LIKE ? COLLATE NOCASE)
            ORDER BY id DESC
            LIMIT ? OFFSET ?
            """,
            (search, pattern, limit, offset),
        ).fetchall()
    return {
        "items": [
            {"id": row[0], "timestamp": row[1], "level": row[2], "message": row[3]}
            for row in rows
        ],
        "total": total,
    }


def clamav_scan(path):
    rel = path.relative_to(INPUT).as_posix()
    daemon_path = f"{CLAMAV_SCAN_ROOT}/{rel}"

    command = (
        "zSCAN " + daemon_path
    ).encode("utf-8") + b"\0"

    # Returns ("clean" | "infected" | "error", detail). "error" means the
    # file could not be scanned and the job should be retried later.
    try:
        with socket.create_connection(
            (CLAMAV_HOST, CLAMAV_PORT),
            timeout=CLAMAV_TIMEOUT
        ) as sock:

            sock.sendall(command)

            response = b""

            while b"\0" not in response:
                data = sock.recv(4096)

                if not data:
                    break

                response += data

    except socket.timeout:
        return "error", (
            f"ClamAV did not finish within {CLAMAV_TIMEOUT} seconds"
        )

    except OSError as exc:
        return "error", f"ClamAV communication failure: {exc}"

    text = response.split(
        b"\0", 1
    )[0].decode(
        "utf-8", "replace"
    )

    if text.endswith(" FOUND"):
        if "Heuristics.Limits.Exceeded" in text:
            return "infected", (
                "File is larger than ClamAV's scan limits "
                "(raise MaxFileSize and MaxScanSize in clamd.conf): "
                f"{text}"
            )
        return "infected", f"MALWARE DETECTED: {text}"

    if text.endswith(" OK"):
        return "clean", text

    return "error", f"ClamAV error: {text or 'empty response'}"


def ffprobe_video(path):
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v", "error",
                "-show_entries",
                "stream=codec_type",
                "-of", "json",
                str(path)
            ],
            capture_output=True,
            text=True,
            timeout=45
        )

    except subprocess.TimeoutExpired:
        return False, "ffprobe timeout"

    if result.returncode != 0:
        return False, (
            result.stderr.strip()
            or "ffprobe failed"
        )

    try:
        data = json.loads(result.stdout)

    except json.JSONDecodeError:
        return False, "invalid ffprobe response"

    streams = data.get("streams", [])

    has_video = any(
        s.get("codec_type") == "video"
        for s in streams
    )

    if not has_video:
        return False, "no video stream"

    return True, "valid video stream"


def rejected_report(category, entry, reason):
    name = safe_name(
        f"{category}-{entry.name}"
    )

    stamp = datetime.now().strftime(
        "%Y%m%d-%H%M%S"
    )

    report = (
        QUARANTINE
        / "Rejected"
        / f"{name}-{stamp}.txt"
    )

    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(
        f"Rejected: {entry}\n"
        f"Time: {datetime.now().isoformat()}\n"
        f"Reason: {reason}\n",
        encoding="utf-8"
    )


def hardlink_approved(category, entry, approved):
    job_name = safe_name(
        entry.stem
        if entry.is_file()
        else entry.name
    )

    base = QUARANTINE / "Pending" / category / job_name
    destination = base
    suffix = 2
    # Two downloads can clean up to the same folder name; never reuse a
    # folder that another download is still waiting to import from.
    while destination.exists() and pending_destination_in_use(destination):
        destination = base.with_name(f"{job_name}-{suffix}")
        suffix += 1

    if destination.exists():
        shutil.rmtree(destination)  # leftover that nothing is tracking

    destination.mkdir(
        parents=True,
        exist_ok=True
    )

    if category == "Movies":

        source = max(
            approved,
            key=lambda p: p.stat().st_size
        )

        os.link(
            source,
            destination / source.name
        )

        log(
            f"APPROVED MOVIE: {source.name}"
        )

        return destination

    for source in approved:

        if entry.is_file():
            relative = Path(source.name)

        else:
            relative = source.relative_to(
                entry
            )

        target = destination / relative

        target.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        os.link(
            source,
            target
        )

    log(
        f"APPROVED TV: "
        f"{len(approved)} video file(s) "
        f"from {entry.name}"
    )

    return destination


def queue_import(
    signature,
    category,
    job,
    destination
):
    with DB_LOCK:
        db.execute(
            """
            INSERT OR IGNORE INTO imports
            (
                signature,
                category,
                job,
                destination,
                state,
                attempts,
                last_attempt
            )
            VALUES (?, ?, ?, ?, 'PENDING', 0, 0)
            """,
            (
                signature,
                category,
                job,
                str(destination)
            )
        )
        db.commit()


def arr_details(category, destination):
    if category == "Movies":

        return (
            "Radarr",
            RADARR_URL,
            RADARR_API_KEY,
            "DownloadedMoviesScan",
            f"{RADARR_IMPORT_ROOT}/"
            f"{destination.name}"
        )

    return (
        "Sonarr",
        SONARR_URL,
        SONARR_API_KEY,
        "DownloadedEpisodesScan",
        f"{SONARR_IMPORT_ROOT}/"
        f"{destination.name}"
    )


def trigger_arr_import(
    category,
    destination
):
    (
        app,
        base_url,
        api_key,
        command_name,
        import_path
    ) = arr_details(
        category,
        destination
    )

    if not base_url or not api_key:
        raise RuntimeError(
            f"{app} URL/API key is not configured"
        )

    payload = json.dumps({
        "name": command_name,
        "path": import_path,
        "importMode": "Move"
    }).encode("utf-8")

    request = urllib.request.Request(
        f"{base_url}/api/v3/command",
        data=payload,
        method="POST",
        headers={
            "X-Api-Key": api_key,
            "Content-Type": "application/json",
            "Accept": "application/json"
        }
    )

    with urllib.request.urlopen(
        request,
        timeout=20
    ) as response:

        body = response.read().decode(
            "utf-8",
            "replace"
        )

    command_id = None

    try:
        command_id = json.loads(
            body
        ).get("id")

    except Exception:
        pass

    message = (
        f"QUEUED {app.upper()} IMPORT: "
        f"{import_path}"
    )

    if command_id:
        message += (
            f" (command {command_id})"
        )

    log(message)


IMPORT_LOG_REPEAT_SECONDS = 60 * 60
IMPORT_PROBLEMS = {}


def import_app(category):
    return "Radarr" if category == "Movies" else "Sonarr"


def import_error_text(exc):
    """A short, readable reason for a failed import request."""
    if isinstance(exc, HTTPError):
        if exc.code in (401, 403):
            return "the API key was rejected"
        return f"it answered with HTTP {exc.code}"
    if isinstance(exc, URLError):
        reason = exc.reason
        if isinstance(reason, (socket.timeout, TimeoutError)):
            return "no answer within 20 seconds"
        text = getattr(reason, "strerror", None) or str(reason)
        return f"could not connect ({str(text).lower()})"
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "no answer within 20 seconds"
    return (str(exc) or exc.__class__.__name__)[:200]


def app_not_answering(exc):
    """True when retrying the same app again this round would only wait again."""
    if isinstance(exc, HTTPError):
        return exc.code in (401, 403) or exc.code >= 500
    return isinstance(exc, (URLError, socket.timeout, TimeoutError, ConnectionError, RuntimeError))


def retry_interval_text():
    if IMPORT_RETRY_SECONDS % 60 == 0:
        minutes = IMPORT_RETRY_SECONDS // 60
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    return f"{IMPORT_RETRY_SECONDS} seconds"


def log_import_round(failures, accepted, now):
    """One line per app when imports start failing, change reason, or every hour."""
    for app, problem in failures.items():
        previous = IMPORT_PROBLEMS.get(app)
        if (
            not previous
            or previous["reason"] != problem["reason"]
            or now - previous["logged"] >= IMPORT_LOG_REPEAT_SECONDS
        ):
            count = problem["count"]
            log(
                f"IMPORT RETRY: {count} download{'s' if count != 1 else ''} waiting. "
                f"{problem['reason']}. Trying again every {retry_interval_text()}."
            )
            IMPORT_PROBLEMS[app] = {"reason": problem["reason"], "logged": now}
        count = problem["count"]
        problem_set(
            f"imports:{app}", f"{app} imports are failing",
            f"{problem['reason']}. {count} download{'s' if count != 1 else ''} waiting to import.",
        )
    for app in accepted - set(failures):
        if IMPORT_PROBLEMS.pop(app, None):
            log(f"IMPORT RESUMED: {app} is accepting imports again.")
        problem_clear(f"imports:{app}", f"{app} is accepting imports again.")


BLOCKED_RECHECK_SECONDS = 60 * 60
MAX_RETRY_DELAY_SECONDS = 60 * 60


def retry_delay(state, attempts):
    """Every IMPORT_RETRY_SECONDS at first; slower once an app has accepted it."""
    if state == "BLOCKED":
        return BLOCKED_RECHECK_SECONDS
    if state == "QUEUED" and attempts > 1:
        return min(IMPORT_RETRY_SECONDS * 2 ** (attempts - 1), max(IMPORT_RETRY_SECONDS, MAX_RETRY_DELAY_SECONDS))
    return IMPORT_RETRY_SECONDS


def rejection_texts(item):
    texts = []
    for rejection in item.get("rejections") or []:
        text = rejection.get("reason") if isinstance(rejection, dict) else rejection
        if text and str(text) not in texts:
            texts.append(str(text))
    return texts


def arr_rejections(category, destination):
    """Ask Radarr/Sonarr why the files left in a Pending folder won't import.

    Returns {file name: [reasons]} for the files still there (empty list =
    the app would import it), or None if the app couldn't be asked.
    """
    app, base_url, api_key, _command, import_path = arr_details(category, destination)
    if not base_url or not api_key:
        return None
    request = urllib.request.Request(
        f"{base_url}/api/v3/manualimport?folder={quote(import_path, safe='')}&filterExistingFiles=false",
        headers={"X-Api-Key": api_key, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            items = json.loads(response.read().decode("utf-8", "replace"))
    except Exception:
        return None
    if not isinstance(items, list):
        return None
    reasons = {}
    for item in items:
        if isinstance(item, dict) and item.get("path"):
            reasons[str(item["path"]).replace("\\", "/").rsplit("/", 1)[-1]] = rejection_texts(item)
    remaining = {path.name for path in Path(destination).rglob("*") if path.is_file()}
    return {name: reasons.get(name, []) for name in remaining}


def arr_lookup(base_url, api_key, path):
    request = urllib.request.Request(base_url + path, headers={"X-Api-Key": api_key, "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def already_in_library(category, job):
    """For a blocked import: does Radarr/Sonarr already have it, imported some other way
    (by hand, or from a different download)? Returns a note saying so, or "".

    Sonarr counts only if every episode the release covers has a file; Radarr if the
    movie has one. Any doubt (no match, no episodes, an error) means no.
    """
    name = Path(job).name
    app, base_url, api_key, _command, _path = arr_details(category, Path(name))
    if not base_url or not api_key:
        return ""
    try:
        parsed = arr_lookup(base_url, api_key, f"/api/v3/parse?title={quote(name, safe='')}")
        if not isinstance(parsed, dict):
            return ""
        if app == "Radarr":
            movie = parsed.get("movie") or {}
            return "Radarr already has this movie" if movie.get("hasFile") else ""
        series = parsed.get("series") or {}
        info = parsed.get("parsedEpisodeInfo") or {}
        episodes = parsed.get("episodes") or []
        if series.get("id") and info.get("fullSeason") and isinstance(info.get("seasonNumber"), int):
            episodes = arr_lookup(base_url, api_key,
                                  f"/api/v3/episode?seriesId={int(series['id'])}&seasonNumber={info['seasonNumber']}")
        episodes = [item for item in episodes or [] if isinstance(item, dict)]
        if episodes and all(item.get("hasFile") for item in episodes):
            return f"Sonarr already has all {len(episodes)} episode{'s' if len(episodes) != 1 else ''}"
    except Exception:
        return ""
    return ""


def blocked_note(app, rejections):
    unique = []
    for texts in rejections.values():
        for text in texts:
            if text not in unique:
                unique.append(text)
    files = len(rejections)
    return f"{app} won't import {files} file{'s' if files != 1 else ''}: " + "; ".join(unique[:3])


def update_blocked_problem():
    with DB_LOCK:
        count = db.execute("SELECT COUNT(*) FROM imports WHERE state='BLOCKED'").fetchone()[0]
    if count:
        problem_set(
            "imports:blocked",
            f"{count} download{'s' if count != 1 else ''} need{'s' if count == 1 else ''} attention",
            "Radarr or Sonarr won't import them. The reasons are on the Activity page.",
        )
    else:
        problem_clear("imports:blocked", "No downloads are waiting on Radarr or Sonarr decisions any more.")


# ---------------------------------------------------------------------------
# Download tracking: qBittorrent + Radarr/Sonarr queues + Media Manager
# ---------------------------------------------------------------------------

QBIT_LOCK = threading.Lock()
QBIT_SESSION = {"key": None, "cookie": ""}
# After a failed sign-in, background polling stops signing in until this
# passes, the settings change, or the Test button succeeds. qBittorrent bans
# an address after 5 failures, and the Downloads page polls every 5 seconds.
QBIT_LOGIN_FAILURE = {"key": None, "until": 0, "error": ""}
QBIT_LOGIN_BACKOFF_SECONDS = 30 * 60
RECENT_FINISHED_SECONDS = 48 * 60 * 60


class SetupMissing(RuntimeError):
    """The service hasn't been set up (no URL/key)."""


def qbit_call(settings, path, data=None, cookie=""):
    base = settings["qbittorrent_url"]
    headers = {"Referer": base + "/", "Origin": base, "Accept": "application/json"}
    if cookie:
        headers["Cookie"] = cookie
    body = urlencode(data).encode() if data is not None else None
    request = urllib.request.Request(base + path, data=body, headers=headers,
                                     method="POST" if body is not None else "GET")
    with urllib.request.urlopen(request, timeout=10) as response:
        return response.read(), response.headers


def qbit_login(settings):
    """Sign in and return the session cookie(s) to send back.

    qBittorrent names its session cookie SID, or QBT_SID_<port> in newer
    versions, so every cookie it sets is kept rather than one fixed name.
    """
    try:
        body, headers = qbit_call(settings, "/api/v2/auth/login", {
            "username": settings["qbittorrent_username"],
            "password": settings["qbittorrent_password"],
        })
    except HTTPError as exc:
        if exc.code == 403:
            raise RuntimeError("qBittorrent is blocking this address after too many failed sign-ins. "
                               "Wait, or restart qBittorrent, then try again.")
        if exc.code == 401:
            raise RuntimeError("qBittorrent refused the request before checking the password. "
                               "In qBittorrent go to Settings → Web UI and turn off Host header validation, "
                               "or add this address to Server domains.")
        raise
    cookie = SimpleCookie()
    for value in headers.get_all("Set-Cookie") or []:
        try:
            cookie.load(value)
        except Exception:
            pass
    text = body.strip()
    if text == b"Fails." or (text != b"Ok." and not cookie):
        raise RuntimeError("qBittorrent rejected the username or password.")
    return "; ".join(f"{name}={morsel.value}" for name, morsel in cookie.items())


def qbit_get(settings, path, use_cache=True, data=None):
    """GET (or, with data, POST) a qBittorrent API path, signing in when needed."""
    if not settings["qbittorrent_url"]:
        raise SetupMissing("qBittorrent isn't set up yet.")
    key = (settings["qbittorrent_url"], settings["qbittorrent_username"], settings["qbittorrent_password"])
    with QBIT_LOCK:
        cookie = QBIT_SESSION["cookie"] if use_cache and QBIT_SESSION["key"] == key else ""
        try:
            return qbit_call(settings, path, data, cookie=cookie)[0]
        except HTTPError as exc:
            if exc.code not in (401, 403):
                raise
        if use_cache and QBIT_LOGIN_FAILURE["key"] == key and time.time() < QBIT_LOGIN_FAILURE["until"]:
            raise RuntimeError(QBIT_LOGIN_FAILURE["error"] + " (Not retrying on its own for now: "
                               "click Test on the qBittorrent page to try again.)")
        try:
            cookie = qbit_login(settings)
        except RuntimeError as exc:
            QBIT_LOGIN_FAILURE.update(key=key, until=time.time() + QBIT_LOGIN_BACKOFF_SECONDS, error=str(exc))
            raise
        QBIT_LOGIN_FAILURE.update(key=None, until=0, error="")
        try:
            result = qbit_call(settings, path, data, cookie=cookie)[0]
        except HTTPError as exc:
            if exc.code not in (401, 403):
                raise
            raise RuntimeError("qBittorrent accepted the password but then refused the session. "
                               "In qBittorrent go to Settings → Web UI and turn off "
                               "\"Enable Cross-Site Request Forgery protection\" and Host header validation, then test again.")
        if use_cache:
            QBIT_SESSION.update(key=key, cookie=cookie)
        return result


def service_error_text(exc):
    if isinstance(exc, SetupMissing):
        return str(exc)
    if isinstance(exc, RuntimeError):
        return str(exc)
    return import_error_text(exc)


def test_qbittorrent_connection(candidate):
    if not candidate["qbittorrent_url"]:
        return {"ok": False, "configured": False, "message": "Enter the qBittorrent Web UI address first."}
    try:
        version = qbit_get(candidate, "/api/v2/app/version", use_cache=False).decode("utf-8", "replace").strip()
    except Exception as exc:
        return {"ok": False, "message": f"qBittorrent: {service_error_text(exc)}"}
    return {"ok": True, "message": f"Connected to qBittorrent {version}."}


def qbit_torrents(settings):
    items = json.loads(qbit_get(settings, "/api/v2/torrents/info").decode("utf-8", "replace"))
    return items if isinstance(items, list) else []


# ---- download clients ----
#
# Every client returns its downloads in one shape, keyed by the id that
# Radarr/Sonarr use as the queue's downloadId (the torrent hash, SABnzbd's
# nzo_id, NZBGet's NZBID). States use qBittorrent's names, so the rest of
# Media Manager doesn't care which client it is.

def download(id, name, size, progress, speed, eta, state, added=0, completed=0, seed=None):
    return {"id": id, "name": name or "", "size": int(size or 0), "progress": progress, "speed": int(speed or 0),
            "eta": eta, "state": state, "added": int(added or 0), "completed": int(completed or 0), "seed": seed}


def seed_stats(ratio, uploaded, upload_speed, seconds):
    """Seeding numbers from a torrent client (Usenet clients have none)."""
    def number(value, kind=int):
        try:
            return max(0, kind(value or 0))
        except (TypeError, ValueError):
            return 0
    return {"ratio": number(ratio, float), "uploaded": number(uploaded), "upload_speed": number(upload_speed),
            "seconds": number(seconds)}


def basic_auth(username, password):
    if not username and not password:
        return {}
    token = base64.b64encode(f"{username or ''}:{password or ''}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}"}


def post_json(url, body, headers=None, timeout=10):
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json", "Accept": "application/json",
                                              **(headers or {})})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", "replace") or "null"), response.headers


def clock_seconds(text):
    """'1:02:03' -> 3723."""
    try:
        parts = [int(part) for part in str(text).split(":")]
    except ValueError:
        return None
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + part
    return seconds or None


# qBittorrent (sign-in and session handling are above)

def qbit_list(settings):
    return [download(t.get("hash", ""), t.get("name"), t.get("size"), t.get("progress"), t.get("dlspeed"),
                     t.get("eta"), t.get("state", ""), t.get("added_on"), t.get("completion_on"),
                     seed_stats(t.get("ratio"), t.get("uploaded"), t.get("upspeed"), t.get("seeding_time")))
            for t in qbit_torrents(settings)]


def qbit_control(settings, client_id, action):
    qbit_toggle(settings, client_id, action)


# Transmission

TRANSMISSION_SESSION = {}


def transmission_rpc(settings, method, arguments=None):
    base = settings.get("transmission_url")
    if not base:
        raise SetupMissing("Transmission isn't set up yet.")
    url = base if base.endswith("/rpc") else base + "/transmission/rpc"
    auth = basic_auth(settings.get("transmission_username"), settings.get("transmission_password"))
    for attempt in range(2):
        headers = dict(auth)
        if TRANSMISSION_SESSION.get(base):
            headers["X-Transmission-Session-Id"] = TRANSMISSION_SESSION[base]
        try:
            data, _ = post_json(url, {"method": method, "arguments": arguments or {}}, headers)
        except HTTPError as exc:
            if exc.code == 409 and attempt == 0:
                # Transmission hands out a session id on the first request.
                TRANSMISSION_SESSION[base] = exc.headers.get("X-Transmission-Session-Id", "")
                continue
            if exc.code == 401:
                raise RuntimeError("Transmission rejected the username or password.")
            if exc.code == 403:
                raise RuntimeError("Transmission refused this address. Add Media Manager's IP to rpc-whitelist "
                                   "in Transmission's settings.json, or set rpc-whitelist-enabled to false.")
            raise
        if not isinstance(data, dict) or data.get("result") != "success":
            raise RuntimeError(f"Transmission said: {(data or {}).get('result', 'no answer')}")
        return data.get("arguments") or {}
    raise RuntimeError("Transmission didn't accept the session.")


def transmission_state(torrent):
    done = (torrent.get("percentDone") or 0) >= 1
    if torrent.get("error"):
        return "error"
    status = torrent.get("status")
    if status == 0:
        return "stoppedUP" if done else "stoppedDL"
    if status in (1, 2):
        return "checkingDL"
    if status == 3:
        return "queuedDL"
    if status == 4:
        return "stalledDL" if torrent.get("isStalled") else "downloading"
    return "uploading"


def transmission_list(settings):
    fields = ["hashString", "name", "totalSize", "percentDone", "rateDownload", "eta", "status",
              "addedDate", "doneDate", "error", "isStalled", "uploadRatio", "uploadedEver", "rateUpload",
              "secondsSeeding"]
    torrents = transmission_rpc(settings, "torrent-get", {"fields": fields}).get("torrents") or []
    return [download(t.get("hashString", ""), t.get("name"), t.get("totalSize"), t.get("percentDone"),
                     t.get("rateDownload"), t.get("eta"), transmission_state(t), t.get("addedDate"), t.get("doneDate"),
                     seed_stats(t.get("uploadRatio"), t.get("uploadedEver"), t.get("rateUpload"), t.get("secondsSeeding")))
            for t in torrents]


def transmission_control(settings, client_id, action):
    transmission_rpc(settings, "torrent-stop" if action == "pause" else "torrent-start", {"ids": [client_id]})


def test_transmission_connection(candidate):
    if not candidate.get("transmission_url"):
        return {"ok": False, "configured": False, "message": "Enter the Transmission address first."}
    try:
        version = transmission_rpc(candidate, "session-get", {"fields": ["version"]}).get("version", "")
    except Exception as exc:
        return {"ok": False, "message": f"Transmission: {service_error_text(exc)}"}
    return {"ok": True, "message": f"Connected to Transmission {version}.".replace(" .", ".")}


# Deluge (Web UI JSON-RPC)

DELUGE_SESSION = {}


def deluge_call(settings, method, params, cookie):
    data, headers = post_json(settings["deluge_url"] + "/json", {"method": method, "params": params, "id": 1},
                              {"Cookie": cookie} if cookie else None)
    if not isinstance(data, dict):
        raise RuntimeError("Deluge sent a reply Media Manager doesn't understand.")
    return data, headers


def deluge_login(settings):
    data, headers = deluge_call(settings, "auth.login", [settings.get("deluge_password", "")], "")
    if data.get("result") is not True:
        raise RuntimeError("Deluge rejected the password.")
    cookie = SimpleCookie()
    for value in headers.get_all("Set-Cookie") or []:
        try:
            cookie.load(value)
        except Exception:
            pass
    session = "; ".join(f"{name}={morsel.value}" for name, morsel in cookie.items())
    connected, _ = deluge_call(settings, "web.connected", [], session)
    if connected.get("result") is not True:
        hosts, _ = deluge_call(settings, "web.get_hosts", [], session)
        host_list = hosts.get("result") or []
        if not host_list:
            raise RuntimeError("Deluge's Web UI has no daemon to connect to. Open the Web UI's Connection Manager.")
        deluge_call(settings, "web.connect", [host_list[0][0]], session)
    return session


def deluge_rpc(settings, method, params):
    base = settings.get("deluge_url")
    if not base:
        raise SetupMissing("Deluge isn't set up yet.")
    key = (base, settings.get("deluge_password", ""))
    for attempt in range(2):
        if DELUGE_SESSION.get("key") != key or not DELUGE_SESSION.get("cookie"):
            DELUGE_SESSION.update(key=key, cookie=deluge_login(settings))
        data, _ = deluge_call(settings, method, params, DELUGE_SESSION["cookie"])
        error = data.get("error")
        if error and attempt == 0 and "auth" in str(error.get("message", "")).lower():
            DELUGE_SESSION["cookie"] = ""  # session expired: sign in again
            continue
        if error:
            raise RuntimeError(f"Deluge: {error.get('message', 'error')}")
        return data.get("result")
    raise RuntimeError("Deluge didn't accept the session.")


DELUGE_STATES = {"Downloading": "downloading", "Seeding": "uploading", "Paused": "pausedDL", "Checking": "checkingDL",
                 "Queued": "queuedDL", "Error": "error", "Moving": "moving", "Allocating": "allocating"}


def deluge_list(settings):
    fields = ["name", "total_size", "progress", "download_payload_rate", "eta", "state", "time_added", "completed_time",
              "ratio", "total_uploaded", "upload_payload_rate", "seeding_time"]
    torrents = deluge_rpc(settings, "core.get_torrents_status", [{}, fields]) or {}
    result = []
    for torrent_id, t in torrents.items():
        progress = (t.get("progress") or 0) / 100
        state = DELUGE_STATES.get(t.get("state"), "downloading")
        if state == "pausedDL" and progress >= 1:
            state = "pausedUP"
        if state == "downloading" and not t.get("download_payload_rate"):
            state = "stalledDL"
        result.append(download(torrent_id, t.get("name"), t.get("total_size"), progress, t.get("download_payload_rate"),
                               int(t.get("eta") or 0), state, t.get("time_added"), t.get("completed_time"),
                               seed_stats(t.get("ratio"), t.get("total_uploaded"), t.get("upload_payload_rate"),
                                          t.get("seeding_time"))))
    return result


def deluge_control(settings, client_id, action):
    verb = "pause" if action == "pause" else "resume"
    try:
        deluge_rpc(settings, f"core.{verb}_torrents", [[client_id]])   # Deluge 2
    except RuntimeError:
        deluge_rpc(settings, f"core.{verb}_torrent", [[client_id]])    # Deluge 1.3


def test_deluge_connection(candidate):
    if not candidate.get("deluge_url"):
        return {"ok": False, "configured": False, "message": "Enter the Deluge Web UI address first."}
    DELUGE_SESSION.clear()
    try:
        version = deluge_rpc(candidate, "daemon.info", []) or ""
    except Exception as exc:
        DELUGE_SESSION.clear()
        return {"ok": False, "message": f"Deluge: {service_error_text(exc)}"}
    return {"ok": True, "message": f"Connected to Deluge {version}.".replace(" .", ".")}


# SABnzbd

def sab_api(settings, mode, **params):
    base, key = settings.get("sabnzbd_url"), settings.get("sabnzbd_api_key")
    if not base or not key:
        raise SetupMissing("SABnzbd isn't set up yet.")
    query = urlencode({"mode": mode, "output": "json", "apikey": key, **params})
    with urllib.request.urlopen(f"{base}/api?{query}", timeout=10) as response:
        data = json.loads(response.read().decode("utf-8", "replace") or "{}")
    if isinstance(data, dict) and data.get("status") is False:
        error = str(data.get("error") or "error")
        if "key" in error.lower():
            raise RuntimeError("SABnzbd rejected the API key.")
        raise RuntimeError(f"SABnzbd: {error}")
    return data


SAB_QUEUE_STATES = {"Downloading": "downloading", "Paused": "pausedDL", "Queued": "queuedDL", "Fetching": "metaDL",
                    "Grabbing": "metaDL", "Propagating": "queuedDL", "Checking": "checkingDL"}


def sab_list(settings):
    queue = (sab_api(settings, "queue", limit=200) or {}).get("queue") or {}
    overall = int(float(queue.get("kbpersec") or 0) * 1024)
    result = []
    speed_given = False
    for slot in queue.get("slots") or []:
        size = float(slot.get("mb") or 0) * 1024 * 1024
        left = float(slot.get("mbleft") or 0) * 1024 * 1024
        state = SAB_QUEUE_STATES.get(slot.get("status"), "downloading")
        speed = 0
        if state == "downloading" and not speed_given:
            speed, speed_given = overall, True   # SABnzbd downloads one at a time
        result.append(download(slot.get("nzo_id", ""), slot.get("filename"), size,
                               (1 - left / size) if size else 0, speed, clock_seconds(slot.get("timeleft")), state,
                               slot.get("time_added")))
    history = (sab_api(settings, "history", limit=50) or {}).get("history") or {}
    for slot in history.get("slots") or []:
        status = slot.get("status") or ""
        if status == "Completed":
            state, progress = "uploading", 1
        elif status == "Failed":
            state, progress = "error", 0
        else:  # Verifying, Repairing, Extracting, Moving, Running, Queued
            state, progress = "postProcessing", 0.99
        result.append(download(slot.get("nzo_id", ""), slot.get("name"), slot.get("bytes"), progress, 0, None, state,
                               completed=slot.get("completed") if status == "Completed" else 0))
    return result


def sab_control(settings, client_id, action):
    sab_api(settings, "queue", name="pause" if action == "pause" else "resume", value=client_id)


def test_sabnzbd_connection(candidate):
    if not candidate.get("sabnzbd_url") or not candidate.get("sabnzbd_api_key"):
        return {"ok": False, "configured": False, "message": "Enter the SABnzbd address and API key first."}
    try:
        version = (sab_api(candidate, "version") or {}).get("version", "")
        sab_api(candidate, "queue", limit=1)  # checks the key
    except Exception as exc:
        return {"ok": False, "message": f"SABnzbd: {service_error_text(exc)}"}
    return {"ok": True, "message": f"Connected to SABnzbd {version}.".replace(" .", ".")}


# NZBGet

def nzbget_rpc(settings, method, params=None):
    base = settings.get("nzbget_url")
    if not base:
        raise SetupMissing("NZBGet isn't set up yet.")
    try:
        data, _ = post_json(base + "/jsonrpc", {"method": method, "params": params or [], "id": 1},
                            basic_auth(settings.get("nzbget_username"), settings.get("nzbget_password")))
    except HTTPError as exc:
        if exc.code == 401:
            raise RuntimeError("NZBGet rejected the username or password.")
        raise
    if not isinstance(data, dict) or data.get("error"):
        raise RuntimeError(f"NZBGet: {((data or {}).get('error') or {}).get('message', 'error')}")
    return data.get("result")


NZBGET_STATES = {"QUEUED": "queuedDL", "PAUSED": "pausedDL", "DOWNLOADING": "downloading", "FETCHING": "metaDL"}


def nzbget_list(settings):
    rate = int((nzbget_rpc(settings, "status") or {}).get("DownloadRate") or 0)
    result = []
    for group in nzbget_rpc(settings, "listgroups", [0]) or []:
        size = float(group.get("FileSizeMB") or 0) * 1024 * 1024
        left = float(group.get("RemainingSizeMB") or 0) * 1024 * 1024
        status = group.get("Status") or ""
        state = NZBGET_STATES.get(status, "postProcessing")
        progress = (1 - left / size) if size else 0
        if state == "postProcessing":
            progress = 0.99
        speed = rate if state == "downloading" else 0
        eta = int(left / rate) if state == "downloading" and rate else None
        result.append(download(str(group.get("NZBID", "")), group.get("NZBName"), size, progress, speed, eta, state))
    for entry in (nzbget_rpc(settings, "history", [False]) or [])[:50]:
        status = str(entry.get("Status") or "")
        ok = status.startswith("SUCCESS")
        result.append(download(str(entry.get("NZBID", "")), entry.get("Name") or entry.get("NZBName"),
                               float(entry.get("FileSizeMB") or 0) * 1024 * 1024, 1 if ok else 0, 0, None,
                               "uploading" if ok else "error", completed=entry.get("HistoryTime") if ok else 0))
    return result


def nzbget_control(settings, client_id, action):
    command = "GroupPause" if action == "pause" else "GroupResume"
    nzbget_rpc(settings, "editqueue", [command, "", [int(client_id)]])


def test_nzbget_connection(candidate):
    if not candidate.get("nzbget_url"):
        return {"ok": False, "configured": False, "message": "Enter the NZBGet address first."}
    try:
        version = nzbget_rpc(candidate, "version") or ""
    except Exception as exc:
        return {"ok": False, "message": f"NZBGet: {service_error_text(exc)}"}
    return {"ok": True, "message": f"Connected to NZBGet {version}.".replace(" .", ".")}


DOWNLOAD_CLIENTS = [
    {"name": "qBittorrent", "enabled": lambda s: bool(s.get("qbittorrent_url")), "list": qbit_list,
     "control": qbit_control},
    {"name": "Transmission", "enabled": lambda s: bool(s.get("transmission_url")), "list": transmission_list,
     "control": transmission_control},
    {"name": "Deluge", "enabled": lambda s: bool(s.get("deluge_url")), "list": deluge_list,
     "control": deluge_control},
    {"name": "SABnzbd", "enabled": lambda s: bool(s.get("sabnzbd_url") and s.get("sabnzbd_api_key")),
     "list": sab_list, "control": sab_control},
    {"name": "NZBGet", "enabled": lambda s: bool(s.get("nzbget_url")), "list": nzbget_list,
     "control": nzbget_control},
]


def client_control(settings, client_name, client_id, action):
    for client in DOWNLOAD_CLIENTS:
        if client["name"] == client_name:
            return client["control"](settings, client_id, action)
    raise ValueError("That download client isn't connected any more.")


def arr_queue(app, settings):
    prefix = app.lower()
    base, key = settings[f"{prefix}_url"], settings[f"{prefix}_api_key"]
    if not base or not key:
        raise SetupMissing(f"{app} isn't set up yet.")
    extra = ("includeUnknownMovieItems=true&includeMovie=true" if app == "Radarr"
             else "includeUnknownSeriesItems=true&includeSeries=true&includeEpisode=true")
    request = urllib.request.Request(
        f"{base}/api/v3/queue?page=1&pageSize=500&{extra}",
        headers={"X-Api-Key": key, "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        data = json.loads(response.read().decode("utf-8", "replace"))
    return data.get("records", []) if isinstance(data, dict) else []


QBIT_STATES = {
    "downloading": ("working", "Downloading"),
    "forcedDL": ("working", "Downloading"),
    "metaDL": ("working", "Getting torrent details"),
    "forcedMetaDL": ("working", "Getting torrent details"),
    "allocating": ("working", "Preparing files"),
    "checkingDL": ("working", "Checking files"),
    "checkingUP": ("working", "Checking files"),
    "checkingResumeData": ("working", "Checking files"),
    "moving": ("working", "Moving files"),
    "postProcessing": ("working", "Unpacking and checking in the download client"),
    "queuedDL": ("waiting", "Queued in qBittorrent"),
    "stalledDL": ("warning", "Stalled: nobody is sending data"),
    "pausedDL": ("warning", "Paused in qBittorrent"),
    "stoppedDL": ("warning", "Paused in qBittorrent"),
    "error": ("error", "qBittorrent reports an error"),
    "missingFiles": ("error", "qBittorrent can't find the files"),
}


def episode_label(record):
    episode = record.get("episode") or {}
    season, number = episode.get("seasonNumber"), episode.get("episodeNumber")
    if isinstance(season, int) and isinstance(number, int):
        return f"S{season:02d}E{number:02d}"
    return ""


def media_manager_results():
    """Latest result per download name from Media Manager's own history."""
    with DB_LOCK:
        rows = db.execute(
            """
            SELECT j.job, j.result, j.timestamp, i.state, i.last_error, i.note, i.imported_at, j.signature
            FROM jobs AS j LEFT JOIN imports AS i ON i.signature = j.signature
            ORDER BY j.timestamp
            """
        ).fetchall()
    results = {}
    for job, result, timestamp, state, error, note, imported_at, signature in rows:
        name = job.split("/", 1)[-1]
        try:
            checked_at = datetime.fromisoformat(timestamp).timestamp()
        except (TypeError, ValueError):
            checked_at = 0
        results[name] = {"job": job, "result": result, "timestamp": timestamp, "checked_at": checked_at,
                         "import_state": state, "import_error": error or "", "import_note": note or "",
                         "imported_at": imported_at or 0, "signature": signature}
    return results


def new_download(key):
    return {
        "key": key, "title": "", "release": "", "name": "", "app": "", "episodes": [], "quality": "",
        "indexer": "", "size": 0, "progress": 0.0, "speed": 0, "eta": None,
        "added": 0, "completed": 0, "client": "", "client_state": "", "messages": [],
        "has_torrent": False, "match": {}, "queue_ids": [], "wanted_ids": [],
        "client_kind": "", "client_id": "", "seed": None,
    }


def collect_live(settings):
    """Current downloads from the Radarr/Sonarr queues and qBittorrent."""
    sources = {}
    items = {}

    for app in ("Radarr", "Sonarr"):
        try:
            records = arr_queue(app, settings)
            sources[app] = {"ok": True}
        except Exception as exc:
            sources[app] = {"ok": False, "configured": not isinstance(exc, SetupMissing),
                            "message": f"{app}: {service_error_text(exc)}"}
            continue
        for record in records:
            download_id = str(record.get("downloadId") or "").lower()
            key = download_id or f"{app}:{record.get('id')}"
            item = items.setdefault(key, new_download(key))
            item["app"] = app
            if isinstance(record.get("id"), int) and record["id"] not in item["queue_ids"]:
                item["queue_ids"].append(record["id"])
            if app == "Radarr":
                movie = record.get("movie") or {}
                year = movie.get("year")
                item["title"] = (f"{movie['title']} ({year})" if movie.get("title") and year
                                 else movie.get("title") or record.get("title", ""))
                if movie.get("title"):
                    item["match"] = {"kind": "movie", "title": movie["title"], "year": year}
            else:
                series = record.get("series") or {}
                item["title"] = series.get("title") or record.get("title", "")
                label = episode_label(record)
                if label and label not in item["episodes"]:
                    item["episodes"].append(label)
                episode = record.get("episode") or {}
                if series.get("title") and isinstance(episode.get("seasonNumber"), int):
                    match = item["match"] or {"kind": "episodes", "show": series["title"], "episodes": []}
                    pair = [episode["seasonNumber"], episode.get("episodeNumber")]
                    if pair not in match["episodes"]:
                        match["episodes"].append(pair)
                    item["match"] = match
            item["release"] = item["release"] or record.get("title", "")
            item["quality"] = ((record.get("quality") or {}).get("quality") or {}).get("name", "") or item["quality"]
            item["indexer"] = record.get("indexer") or item["indexer"]
            item["client"] = record.get("downloadClient") or item["client"]
            size, left = record.get("size") or 0, record.get("sizeleft") or 0
            if size and not item["has_torrent"]:
                item["size"] = max(item["size"], size)
                item["progress"] = max(0.0, min(1.0, 1 - left / size))
            status = str(record.get("trackedDownloadStatus") or "").lower()
            if status in ("warning", "error"):
                for message in record.get("statusMessages") or []:
                    for text in message.get("messages") or [message.get("title")]:
                        text = f"{app}: {text}"
                        if text and text not in item["messages"]:
                            item["messages"].append(text)

    configured_clients = [client for client in DOWNLOAD_CLIENTS if client["enabled"](settings)]
    if not configured_clients:
        sources["Download client"] = {"ok": False, "configured": False,
                                      "message": "No download client is connected."}
    for client in configured_clients:
        name = client["name"]
        try:
            downloads = client["list"](settings)
            sources[name] = {"ok": True}
        except Exception as exc:
            sources[name] = {"ok": False, "message": f"{name}: {service_error_text(exc)}"}
            continue
        for download in downloads:
            key = str(download["id"]).lower()
            item = items.setdefault(key, new_download(key))
            item["has_torrent"] = True
            item["client_kind"], item["client_id"] = name, download["id"]
            item["release"] = item["release"] or download["name"]
            item["name"] = download["name"]
            item["title"] = item["title"] or download["name"]
            item["size"] = download["size"] or item["size"]
            item["progress"] = max(0.0, min(1.0, float(download["progress"] or 0)))
            item["speed"] = download["speed"] or 0
            eta = download["eta"]
            item["eta"] = eta if isinstance(eta, int) and 0 < eta < 8640000 and item["progress"] < 1 else None
            item["added"] = download["added"] or 0
            item["completed"] = download["completed"] if (download["completed"] or 0) > 0 else 0
            item["client_state"] = download["state"]
            item["client"] = item["client"] or name
            item["seed"] = download.get("seed")
    return items, sources


def match_result(results, names):
    return next((results[name] for name in names if name and name in results), None)


def plex_enabled(settings):
    return bool(settings.get("plex_url") and settings.get("plex_token"))


HISTORY_COLUMNS = ("key", "title", "release", "app", "episodes", "quality", "indexer", "size",
                   "grabbed_at", "downloaded_at", "checked_at", "imported_at", "plex_at",
                   "plex_checked_at", "level", "status", "updated_at", "match_info")


def load_history():
    with DB_LOCK:
        rows = db.execute(f"SELECT {', '.join(HISTORY_COLUMNS)} FROM downloads").fetchall()
    history = {}
    for row in rows:
        entry = dict(zip(HISTORY_COLUMNS, row))
        for field, default in (("episodes", []), ("match_info", {})):
            try:
                entry[field] = json.loads(entry[field]) if entry[field] else default
            except ValueError:
                entry[field] = default
        history[entry["key"]] = entry
    return history


def save_history(entry):
    values = dict(entry)
    values["episodes"] = json.dumps(values.get("episodes") or [])
    values["match_info"] = json.dumps(values.get("match_info") or {})
    with DB_LOCK:
        db.execute(
            f"INSERT OR REPLACE INTO downloads ({', '.join(HISTORY_COLUMNS)}) "
            f"VALUES ({', '.join('?' for _ in HISTORY_COLUMNS)})",
            [values.get(column) for column in HISTORY_COLUMNS],
        )
        db.commit()


def apply_plex_stage(described, timeline, plex_on, now):
    """Add the In Plex step once a download has been imported."""
    if not plex_on:
        return
    server = plex_on if isinstance(plex_on, str) else "Plex"
    stages = described["stages"]
    if timeline.get("plex"):
        stages["plex"] = "done"
        described["level"], described["status"] = "done", f"Ready to watch in {server}"
    elif stages.get("imported") == "done":
        imported_at = timeline.get("imported") or now
        if now - imported_at > 30 * 60:
            stages["plex"] = "warning"
            described["level"] = "warning"
            described["status"] = (f"Imported, but not in {server} after 30 minutes. Check that Radarr/Sonarr tell "
                                   f"{server} to scan (Settings → Connect), or click Scan {server}.")
        else:
            stages["plex"] = "current"
            described["level"], described["status"] = "waiting", f"Imported, waiting for {server} to add it"
    elif stages.get("checked") == "skip":
        stages["plex"] = "skip"
    else:
        stages["plex"] = "todo"


def describe_download(item, mm, now, hist=None, plex_on=False):
    """Stage tracker, timeline and one-line status for a joined download."""
    hist = hist or {}
    progress = item["progress"]
    downloaded = progress >= 1 or (mm is not None)
    stages = {"grabbed": "done", "downloading": "done" if downloaded else "current",
              "checked": "todo", "imported": "todo"}
    level, status = "working", "Downloading"
    finished, finished_at = False, 0

    if not downloaded:
        level, status = QBIT_STATES.get(item["client_state"], ("working", "Downloading"))
        if not item["has_torrent"] and not item["client_state"]:
            level, status = "working", f"Downloading in {item['client'] or 'the download client'}"
        if level in ("warning", "error"):
            stages["downloading"] = level
    elif mm is None and not item["app"]:
        # Finished torrent Radarr/Sonarr didn't send (or that's just seeding).
        stages["checked"] = stages["imported"] = "skip"
        level, status = "done", "Downloaded (not sent by Radarr or Sonarr)"
        finished, finished_at = True, item["completed"] or item["added"] or now
    elif mm is None:
        stages["checked"] = "current"
        level, status = "waiting", "Downloaded, waiting to be checked"
    elif mm["result"] == "REJECTED":
        stages["checked"] = "error"
        level, status = "error", "Rejected by Media Manager (see Activity for the reason)"
        finished = True
    else:
        stages["checked"] = "done"
        state = mm["import_state"] or ("IMPORTED" if mm["result"] == "IMPORTED" else "PENDING")
        target = "Radarr" if mm["job"].startswith("Movies/") else "Sonarr"
        if state == "IMPORTED":
            stages["imported"] = "done"
            level, status = "done", "Imported into your library"
            finished = True
        elif state == "BLOCKED":
            stages["imported"] = "error"
            level, status = "error", mm["import_note"] or f"{target} won't import it"
        elif state == "RETRY":
            stages["imported"] = "warning"
            level, status = "warning", mm["import_error"] or f"Can't reach {target}"
        else:
            stages["imported"] = "current"
            level, status = "waiting", mm["import_note"] or f"Approved, waiting for {target} to import"

    if item["messages"] and level not in ("error", "done"):
        level = "warning"

    timeline = {
        "grabbed": hist.get("grabbed_at") or item["added"] or 0,
        "downloaded": hist.get("downloaded_at") or (item["completed"] if downloaded else 0) or 0,
        "checked": hist.get("checked_at") or (mm["checked_at"] if mm else 0),
        "imported": hist.get("imported_at") or (mm["imported_at"] if mm and stages["imported"] == "done" else 0),
        "plex": hist.get("plex_at") or 0,
    }
    if finished and mm is not None:
        finished_at = max(timeline["imported"] or timeline["checked"] or now, item["completed"] or 0)

    described = {
        "key": item["key"], "title": item["title"] or item["release"], "release": item["release"],
        "app": item["app"], "episodes": item["episodes"][:12], "episode_count": len(item["episodes"]),
        "quality": item["quality"], "indexer": item["indexer"], "client": item["client"],
        "size": item["size"], "progress": round(progress, 4), "speed": item["speed"], "eta": item["eta"],
        "added": item["added"], "stages": stages, "level": level, "status": status,
        "messages": item["messages"][:4], "finished": finished, "finished_at": finished_at,
        "timeline": timeline, "live": True, "requested_by": "", "seeding": seeding_info(item),
    }
    apply_plex_stage(described, timeline, plex_on, now)
    return described


SEEDING_STATES = {"uploading", "stalledUP", "forcedUP", "queuedUP", "checkingUP"}


def seeding_info(item):
    """Seeding numbers for a finished torrent that's still in the client."""
    seed = item.get("seed")
    if not seed or item["progress"] < 1:
        return None
    return dict(seed, active=item["client_state"] in SEEDING_STATES, client=item["client_kind"])


def seeding_summary(described):
    seeding = [d["seeding"] for d in described if d.get("seeding") and d["seeding"]["active"]]
    return {"count": len(seeding), "upload_speed": sum(s["upload_speed"] for s in seeding),
            "uploaded": sum(s["uploaded"] for s in seeding)}


def describe_history(hist, mm, now, plex_on=False):
    """A download that's no longer in qBittorrent or the Radarr/Sonarr queue."""
    imported = hist.get("imported_at") or (mm["imported_at"] if mm and mm["import_state"] == "IMPORTED" else 0)
    checked = hist.get("checked_at") or (mm["checked_at"] if mm else 0)
    stages = {"grabbed": "done", "downloading": "done" if hist.get("downloaded_at") or checked else "warning",
              "checked": "done" if checked else "todo", "imported": "done" if imported else "todo"}
    if mm and mm["result"] == "REJECTED":
        stages["checked"] = "error"
        level, status = "error", "Rejected by Media Manager (see Activity for the reason)"
    elif imported:
        level, status = "done", "Imported into your library"
    else:
        level, status = "warning", "No longer in qBittorrent, Radarr or Sonarr (removed before it finished?)"
    timeline = {"grabbed": hist.get("grabbed_at") or 0, "downloaded": hist.get("downloaded_at") or 0,
                "checked": checked, "imported": imported, "plex": hist.get("plex_at") or 0}
    episodes = hist.get("episodes") or []
    described = {
        "key": hist["key"], "title": hist.get("title") or hist.get("release") or "", "release": hist.get("release") or "",
        "app": hist.get("app") or "", "episodes": episodes[:12], "episode_count": len(episodes),
        "quality": hist.get("quality") or "", "indexer": hist.get("indexer") or "", "client": "",
        "size": hist.get("size") or 0, "progress": 1.0 if stages["downloading"] == "done" else 0.0,
        "speed": 0, "eta": None, "added": hist.get("grabbed_at") or 0, "stages": stages, "level": level,
        "status": status, "messages": [], "finished": True,
        "finished_at": imported or checked or hist.get("updated_at") or now,
        "timeline": timeline, "live": False, "requested_by": "", "seeding": None,
    }
    apply_plex_stage(described, timeline, plex_on, now)
    return described


def build_downloads(settings, include_all=False, now=None, with_requests=False):
    """Live downloads plus recent history, one row per download."""
    now = time.time() if now is None else now
    items, sources = collect_live(settings)
    results = media_manager_results()
    history = load_history()
    plex_on = media_name(settings)
    output, matches = [], {}
    for key, item in items.items():
        mm = match_result(results, (item["name"], item["release"]))
        described = describe_download(item, mm, now, history.get(key), plex_on)
        register_download(described, item, mm, settings)
        output.append(described)
        matches[key] = item["match"] or (history.get(key) or {}).get("match_info")
    for key, hist in history.items():
        if key not in items:
            mm = match_result(results, (hist.get("release"),))
            described = describe_history(hist, mm, now, plex_on)
            register_download(described, None, mm, settings)
            output.append(described)
            matches[key] = hist.get("match_info")

    pulsarr_items = request_service_items(settings, now, sources)
    attach_requesters(output, matches, pulsarr_items)

    # Downloading now, or finished in the last two weeks: not waiting for a release.
    handled = [matches.get(d["key"]) for d in output
               if not d["finished"] or (d["level"] != "error" and now - (d["finished_at"] or 0) < RECENT_REQUEST_SECONDS)]

    seeding = seeding_summary(output)

    if not include_all:
        output = [d for d in output if not d["finished"] or now - d["finished_at"] < RECENT_FINISHED_SECONDS]
    rank = {"error": 0, "warning": 1, "working": 2, "waiting": 3, "done": 4}
    output.sort(key=lambda d: (rank.get(d["level"], 5), -(d["finished_at"] or d["added"] or 0)))
    if plex_on:
        sources[plex_on] = {"ok": True}
    result = {"items": output, "sources": sources, "media_server": plex_on, "seeding": seeding}
    if with_requests:
        result["requests"], extra = build_requests(settings, handled, pulsarr_items, now)
        sources.update(extra)
    return result


# ---- background tracker ----

PLEX_CHECK_SECONDS = 5 * 60
PLEX_GIVE_UP_SECONDS = 3 * 24 * 60 * 60
TRACKER_SECONDS = 60
STALLED_STATES = {"stalledDL": "stalled", "error": "has an error", "missingFiles": "is missing its files"}


def track_downloads(settings, now=None):
    """Record when each download reaches each stage, look for it in Plex,
    and raise or clear stalled-download problems. Runs every minute."""
    now = time.time() if now is None else now
    if not (settings.get("qbittorrent_url") or settings.get("radarr_url") or settings.get("sonarr_url")):
        return
    items, sources = collect_live(settings)
    if not any(source.get("ok") for source in sources.values()):
        return
    results = media_manager_results()
    history = load_history()
    plex_on = media_name(settings)
    stalled_now = set()

    for key, item in items.items():
        mm = match_result(results, (item["name"], item["release"]))
        if not item["app"] and mm is None:
            continue  # not from Radarr/Sonarr and never checked: don't keep history
        hist = history.get(key) or {"key": key}
        described = describe_download(item, mm, now, hist, False)
        stages, timeline = described["stages"], described["timeline"]
        hist.update({
            "title": described["title"] or hist.get("title"), "release": item["release"] or hist.get("release"),
            "app": item["app"] or hist.get("app"),
            "episodes": item["episodes"] or hist.get("episodes") or [],
            "quality": item["quality"] or hist.get("quality"), "indexer": item["indexer"] or hist.get("indexer"),
            "size": item["size"] or hist.get("size"),
            "match_info": item["match"] or hist.get("match_info") or {},
            "grabbed_at": hist.get("grabbed_at") or item["added"] or now,
            "downloaded_at": hist.get("downloaded_at") or (
                (item["completed"] or now) if stages["downloading"] == "done" else None),
            "checked_at": hist.get("checked_at") or (timeline["checked"] or now
                                                     if stages["checked"] in ("done", "error") else None),
            "imported_at": hist.get("imported_at") or (timeline["imported"] or now
                                                       if stages["imported"] == "done" else None),
            "level": described["level"], "status": described["status"], "updated_at": now,
        })
        save_history(hist)
        history[key] = hist

        problem = STALLED_STATES.get(item["client_state"])
        if problem and stages["downloading"] != "done":
            stalled_now.add(key)
            problem_set(f"download:{key}", f"Download {problem}: {described['title']}",
                        f"{described['status']} ({int(item['progress'] * 100)}% downloaded).")

    with PROBLEMS_LOCK:
        old_keys = [k for k in PROBLEMS if k.startswith("download:") and k[len("download:"):] not in stalled_now]
    for problem_key in old_keys:
        problem_clear(problem_key, "The download is moving again (or was removed).")

    if plex_on:
        check_plex_for_imports(settings, history, now)


def check_plex_for_imports(settings, history, now):
    server = media_name(settings)
    for hist in history.values():
        imported_at = hist.get("imported_at")
        if not imported_at or hist.get("plex_at") or now - imported_at > PLEX_GIVE_UP_SECONDS:
            continue
        if not hist.get("match_info") or now - (hist.get("plex_checked_at") or 0) < PLEX_CHECK_SECONDS:
            continue
        try:
            found = media_has(settings, hist["match_info"])
        except Exception:
            found = False
        hist["plex_checked_at"] = now
        if found:
            hist["plex_at"] = now
            hist["level"], hist["status"] = "done", f"Ready to watch in {server}"
            episodes = hist.get("episodes") or []
            what = hist.get("title") or "A download"
            if episodes:
                what += f" ({episodes[0]})" if len(episodes) == 1 else f" ({len(episodes)} episodes)"
            log(f"READY: {what} is ready to watch in {server}.")
            with CONFIG_LOCK:
                ready_on = CONFIG.get("notify_ready", True)
            if ready_on:
                notify("Ready to watch", f"{what} is now in {server}.", "normal")
        save_history(hist)


def download_tracker_worker():
    while True:
        try:
            with CONFIG_LOCK:
                settings = dict(CONFIG)
            track_downloads(settings)
        except Exception as exc:
            log(f"ERROR Download tracker: {str(exc)[:200]}")
        try:
            track_prowlarr(settings, retest=True)
        except Exception as exc:
            log(f"ERROR Prowlarr check: {str(exc)[:200]}")
        # Right after startup, then every 10 minutes: remove helper containers
        # a failed delete left behind, so they don't sit in Unraid's Docker list.
        sweep_helpers()
        time.sleep(TRACKER_SECONDS)


# ---- Plex ----

def plex_get(settings, path):
    request = urllib.request.Request(
        settings["plex_url"] + path,
        headers={"X-Plex-Token": settings["plex_token"], "Accept": "application/json",
                 "X-Plex-Product": "Media Manager", "X-Plex-Client-Identifier": "media-manager"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8", "replace") or "{}")


def test_plex_connection(candidate):
    if not candidate.get("plex_url") or not candidate.get("plex_token"):
        return {"ok": False, "configured": False, "message": "Enter the Plex address and token first."}
    try:
        sections = plex_get(candidate, "/library/sections").get("MediaContainer", {}).get("Directory", [])
    except HTTPError as exc:
        if exc.code == 401:
            return {"ok": False, "message": "Plex rejected the token."}
        return {"ok": False, "message": f"Plex answered with HTTP {exc.code}."}
    except Exception as exc:
        return {"ok": False, "message": f"Plex: {import_error_text(exc)}"}
    return {"ok": True, "message": f"Connected to Plex ({len(sections)} librar{'y' if len(sections) == 1 else 'ies'})."}


def simple_title(value):
    text = "".join(ch for ch in str(value).lower() if ch.isalnum() or ch == " ")
    text = " ".join(text.split())
    return text[4:] if text.startswith("the ") else text


def plex_search(settings, query):
    """Movies and shows Plex finds for a title."""
    found = []
    try:
        container = plex_get(settings, f"/hubs/search?query={quote(query)}&limit=20").get("MediaContainer", {})
        for hub in container.get("Hub", []):
            found.extend(hub.get("Metadata", []))
    except HTTPError:
        container = plex_get(settings, f"/search?query={quote(query)}").get("MediaContainer", {})
        found.extend(container.get("Metadata", []))
    return found


def plex_has(settings, match):
    """True once the movie, or every episode in a download, is in Plex."""
    if match.get("kind") == "movie":
        wanted, year = simple_title(match["title"]), match.get("year")
        for item in plex_search(settings, match["title"]):
            if item.get("type") != "movie" or simple_title(item.get("title", "")) != wanted:
                continue
            if not year or not item.get("year") or abs(int(item["year"]) - int(year)) <= 1:
                return True
        return False
    if match.get("kind") == "episodes":
        wanted = simple_title(match["show"])
        shows = [item for item in plex_search(settings, match["show"])
                 if item.get("type") == "show" and simple_title(item.get("title", "")) == wanted]
        needed = {(s, e) for s, e in match.get("episodes", []) if isinstance(s, int) and isinstance(e, int)}
        if not needed:
            return False
        for show in shows:
            leaves = plex_get(settings, f"/library/metadata/{show['ratingKey']}/allLeaves")
            have = {(ep.get("parentIndex"), ep.get("index")) for ep in leaves.get("MediaContainer", {}).get("Metadata", [])}
            if needed <= have:
                return True
        return False
    return False


# ---- Jellyfin / Emby ----

JELLYFIN_PRODUCT = {}


def jellyfin_enabled(settings):
    return bool(settings.get("jellyfin_url") and settings.get("jellyfin_api_key"))


def jellyfin_get(settings, path, method="GET"):
    request = urllib.request.Request(
        settings["jellyfin_url"] + path, method=method, data=b"" if method == "POST" else None,
        headers={"X-Emby-Token": settings["jellyfin_api_key"], "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        body = response.read().decode("utf-8", "replace")
    return json.loads(body) if body.strip() else {}


def jellyfin_product(settings):
    """'Jellyfin' or 'Emby' (they share an API)."""
    base = settings.get("jellyfin_url", "")
    if base not in JELLYFIN_PRODUCT:
        try:
            info = jellyfin_get(settings, "/System/Info/Public")
        except Exception:
            return "Jellyfin"
        product = str((info or {}).get("ProductName") or "")
        JELLYFIN_PRODUCT[base] = "Jellyfin" if "jellyfin" in product.lower() else "Emby"
    return JELLYFIN_PRODUCT[base]


def test_jellyfin_connection(candidate):
    if not jellyfin_enabled(candidate):
        return {"ok": False, "configured": False, "message": "Enter the Jellyfin/Emby address and API key first."}
    try:
        info = jellyfin_get(candidate, "/System/Info")
    except HTTPError as exc:
        if exc.code in (401, 403):
            return {"ok": False, "message": "Jellyfin/Emby rejected the API key."}
        return {"ok": False, "message": f"Jellyfin/Emby answered with HTTP {exc.code}."}
    except Exception as exc:
        return {"ok": False, "message": f"Jellyfin/Emby: {import_error_text(exc)}"}
    JELLYFIN_PRODUCT.pop(candidate["jellyfin_url"], None)
    product = jellyfin_product(candidate)
    version = (info or {}).get("Version") or ""
    server = (info or {}).get("ServerName") or ""
    return {"ok": True, "message": f"Connected to {product} {version}".strip() + (f" ({server})." if server else ".")}


def jellyfin_items(settings, title, kind):
    query = urlencode({"searchTerm": title, "IncludeItemTypes": kind, "Recursive": "true",
                       "Fields": "ProductionYear", "Limit": "25"})
    return (jellyfin_get(settings, f"/Items?{query}") or {}).get("Items") or []


def jellyfin_has(settings, match):
    if match.get("kind") == "movie":
        wanted, year = simple_title(match["title"]), match.get("year")
        for item in jellyfin_items(settings, match["title"], "Movie"):
            if simple_title(item.get("Name", "")) != wanted:
                continue
            found_year = item.get("ProductionYear")
            if not year or not found_year or abs(int(found_year) - int(year)) <= 1:
                return True
        return False
    if match.get("kind") == "episodes":
        wanted = simple_title(match["show"])
        needed = {(s, e) for s, e in match.get("episodes", []) if isinstance(s, int) and isinstance(e, int)}
        if not needed:
            return False
        for show in jellyfin_items(settings, match["show"], "Series"):
            if simple_title(show.get("Name", "")) != wanted or not show.get("Id"):
                continue
            episodes = (jellyfin_get(settings, f"/Shows/{quote(str(show['Id']))}/Episodes") or {}).get("Items") or []
            have = {(ep.get("ParentIndexNumber"), ep.get("IndexNumber")) for ep in episodes}
            if needed <= have:
                return True
        return False
    return False


# ---- whichever media server is connected ----

def media_servers(settings):
    servers = []
    if plex_enabled(settings):
        servers.append("Plex")
    if jellyfin_enabled(settings):
        servers.append(jellyfin_product(settings))
    return servers


def media_name(settings):
    """The name shown on the last step: 'Plex', 'Jellyfin', 'Emby', or '' if none."""
    servers = media_servers(settings)
    return servers[0] if servers else ""


def media_has(settings, match):
    for name in media_servers(settings):
        try:
            if (plex_has if name == "Plex" else jellyfin_has)(settings, match):
                return True
        except Exception:
            continue
    return False


def media_scan(settings, app):
    """Ask each connected media server to scan; returns what was asked."""
    asked = []
    if plex_enabled(settings):
        plex_scan(settings, app)
        asked.append("Plex")
    if jellyfin_enabled(settings):
        jellyfin_get(settings, "/Library/Refresh", method="POST")
        asked.append(jellyfin_product(settings))
    if not asked:
        raise SetupMissing("No media server is set up.")
    return asked


# ---- shared helpers for Prowlarr, Pulsarr and the "wanted" lists ----

def iso_seconds(value):
    """Seconds since the epoch for an ISO time like 2026-11-29T04:29:56Z (0 if missing)."""
    if not value or not isinstance(value, str):
        return 0
    try:
        moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return 0
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp()


def iso_time(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def service_json(base, path, key, header="X-Api-Key", timeout=10):
    request = urllib.request.Request(base + path, headers={header: key, "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", "replace") or "null")


def plain_title(value):
    """'Dune: Part Three (2026)' -> 'Dune: Part Three'."""
    text = str(value or "").strip()
    if len(text) > 7 and text.endswith(")") and text[-6] == "(" and text[-5:-1].isdigit():
        text = text[:-6].strip()
    return text


def title_key(kind, title):
    return ("movie" if kind == "movie" else "show", simple_title(plain_title(title)))


def match_title_key(match):
    if not match:
        return None
    if match.get("kind") == "movie" and match.get("title"):
        return title_key("movie", match["title"])
    if match.get("kind") == "episodes" and match.get("show"):
        return title_key("show", match["show"])
    return None


def days_text(seconds):
    days = int(seconds // 86400)
    if days >= 1:
        return f"{days} day{'s' if days != 1 else ''}"
    hours = max(1, int(seconds // 3600))
    return f"{hours} hour{'s' if hours != 1 else ''}"


# ---- Prowlarr ----

PROWLARR_CHECK_SECONDS = 5 * 60
PROWLARR_LOCK = threading.Lock()
PROWLARR_STATE = {"key": None, "checked_at": 0, "ok": False, "message": "", "total": 0, "failing": []}
# Prowlarr waits longer and longer before trying a paused indexer again, so
# Media Manager runs Prowlarr's own Test on it every 15 minutes: a pass un-pauses it.
PROWLARR_RETEST_SECONDS = 15 * 60
PROWLARR_RETESTS = {}        # indexer id -> {"at": time, "reason": text}
PROWLARR_FAILING_SINCE = {}  # indexer id -> when Media Manager first saw it paused
# One indexer down while others still work isn't worth a notification at once.
PROWLARR_QUIET_SECONDS = 6 * 3600
# After an indexer comes back, search again for what's wanted (at most hourly).
PROWLARR_RESEARCH_SECONDS = 3600
PROWLARR_RESEARCH = {"at": 0}
RESEARCH_LIMIT = 50


def prowlarr_enabled(settings):
    return bool(settings.get("prowlarr_url") and settings.get("prowlarr_api_key"))


def prowlarr_indexer_health(settings, now=None):
    """Enabled indexers, and the ones Prowlarr has paused after errors."""
    now = time.time() if now is None else now
    base, key = settings["prowlarr_url"], settings["prowlarr_api_key"]
    indexers = service_json(base, "/api/v1/indexer", key) or []
    statuses = service_json(base, "/api/v1/indexerstatus", key) or []
    enabled = {item.get("id"): item.get("name") or f"Indexer {item.get('id')}"
               for item in indexers if isinstance(item, dict) and item.get("enable", True)}
    failing = []
    for status in statuses:
        if not isinstance(status, dict):
            continue
        until = iso_seconds(status.get("disabledTill"))
        if status.get("indexerId") in enabled and until > now:
            failing.append({"id": status["indexerId"], "name": enabled[status["indexerId"]], "until": until,
                            "since": iso_seconds(status.get("initialFailure"))})
    failing.sort(key=lambda item: item["name"].lower())
    return {"total": len(enabled), "failing": failing}


def prowlarr_retest(settings, indexer_id):
    """Run Prowlarr's Test on one indexer. "" if it passed, else Prowlarr's error."""
    base, key = settings["prowlarr_url"], settings["prowlarr_api_key"]
    definition = service_json(base, f"/api/v1/indexer/{int(indexer_id)}", key)
    request = urllib.request.Request(
        base + "/api/v1/indexer/test", method="POST", data=json.dumps(definition).encode("utf-8"),
        headers={"X-Api-Key": key, "Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            response.read()
        return ""
    except HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8", "replace") or "null")
        except (ValueError, OSError):
            body = None
        if isinstance(body, list):
            messages = [str(item.get("errorMessage") or "") for item in body if isinstance(item, dict)]
            text = " ".join(m for m in messages if m)
            if text:
                return text
        if isinstance(body, dict) and body.get("message"):
            return str(body["message"])
        return f"HTTP {exc.code}"


def indexer_reason(error):
    """Prowlarr's test error in plain words: (what's wrong, what to do)."""
    text = (error or "").lower()
    if any(word in text for word in ("cloudflare", "flaresolverr", "403", "forbidden", "captcha")):
        return ("blocked by Cloudflare",
                "The site is up but is blocking Prowlarr's address, which usually means it blocks your VPN server. "
                "Switching the VPN to another server, or adding FlareSolverr in Prowlarr, fixes it.")
    if any(word in text for word in ("429", "too many", "rate limit", "ratelimit")):
        return ("limiting searches", "The site is limiting how often Prowlarr can search. This clears on its own.")
    if any(word in text for word in ("resolve", "no such host", "name or service", "dns")):
        return ("address not found",
                "Prowlarr can't look up the site's address. The site may have moved, or DNS through the VPN is failing.")
    if any(word in text for word in ("timed out", "timeout", "timed-out")):
        return ("not answering", "The site isn't answering in time. It may be down or slow from your VPN server.")
    if any(word in text for word in ("ssl", "certificate", "tls")):
        return ("secure connection failed", "The site's secure connection failed. This is usually on the site's end.")
    if any(code in text for code in ("500", "502", "503", "504", "520", "521", "522", "523", "524")):
        return ("site is down", "The site itself is having problems. Waiting usually fixes it.")
    if text:
        return ("test failed", f"Prowlarr says: {error.strip()[:200]}")
    return ("", "")


def research_wanted(settings, now):
    """Ask Radarr and Sonarr to search again for what's wanted. Returns a sentence, or ""."""
    with PROWLARR_LOCK:
        if now - PROWLARR_RESEARCH["at"] < PROWLARR_RESEARCH_SECONDS:
            return ""
        PROWLARR_RESEARCH["at"] = now
    parts = []
    for app, noun in (("Radarr", "movie"), ("Sonarr", "episode")):
        prefix = app.lower()
        if not settings.get(f"{prefix}_url") or not settings.get(f"{prefix}_api_key"):
            continue
        items, error = arr_wanted(app, settings, now)
        ids = [item["id"] for item in items
               if isinstance(item.get("id"), int) and item.get("available", True)][:RESEARCH_LIMIT]
        if error or not ids:
            continue
        try:
            arr_search(settings, app, ids)
        except Exception as exc:
            log(f"PROWLARR: Couldn't ask {app} to search again ({service_error_text(exc)}).")
            continue
        parts.append(f"{len(ids)} {noun}{'s' if len(ids) != 1 else ''} in {app}")
    if not parts:
        return ""
    sentence = f"Media Manager searched again for {' and '.join(parts)} that you're waiting on."
    log(f"PROWLARR: {sentence}")
    return sentence


def test_prowlarr_connection(candidate):
    if not prowlarr_enabled(candidate):
        return {"ok": False, "configured": False, "message": "Enter the Prowlarr address and API key first."}
    try:
        status = service_json(candidate["prowlarr_url"], "/api/v1/system/status", candidate["prowlarr_api_key"])
        health = prowlarr_indexer_health(candidate)
    except HTTPError as exc:
        if exc.code in (401, 403):
            return {"ok": False, "message": "Prowlarr rejected the API key."}
        return {"ok": False, "message": f"Prowlarr answered with HTTP {exc.code}. Check the address."}
    except Exception as exc:
        return {"ok": False, "message": f"Prowlarr: {import_error_text(exc)}"}
    version = (status or {}).get("version") if isinstance(status, dict) else ""
    total, failing = health["total"], len(health["failing"])
    message = f"Connected to Prowlarr{' v' + version if version else ''} ({total} indexer{'s' if total != 1 else ''} on"
    message += f", {failing} failing)." if failing else ")."
    return {"ok": True, "message": message}


def track_prowlarr(settings, now=None, force=False, retest=False):
    """Check indexer health every few minutes; failing indexers become a problem.
    With retest (the background worker), paused indexers are tested again."""
    now = time.time() if now is None else now
    if not prowlarr_enabled(settings):
        with PROWLARR_LOCK:
            PROWLARR_STATE.update(key=None, checked_at=0, ok=False, message="", total=0, failing=[])
        problem_clear("prowlarr:indexers", "Prowlarr is no longer being checked.")
        return None
    key = (settings["prowlarr_url"], settings["prowlarr_api_key"])
    with PROWLARR_LOCK:
        if not force and PROWLARR_STATE["key"] == key and now - PROWLARR_STATE["checked_at"] < PROWLARR_CHECK_SECONDS:
            return dict(PROWLARR_STATE)
    try:
        health = prowlarr_indexer_health(settings, now)
    except Exception as exc:
        with PROWLARR_LOCK:
            PROWLARR_STATE.update(key=key, checked_at=now, ok=False, total=0, failing=[],
                                  message=f"Prowlarr: {service_error_text(exc)}")
            return dict(PROWLARR_STATE)
    failing = []
    for item in health["failing"]:
        with PROWLARR_LOCK:
            last = PROWLARR_RETESTS.get(item["id"])
        if retest and not (last and now - last["at"] < PROWLARR_RETEST_SECONDS):
            try:
                error = prowlarr_retest(settings, item["id"])
            except Exception as exc:
                error = service_error_text(exc)
            if not error:
                log(f"PROWLARR: {item['name']} passed a retest, so Prowlarr is using it again.")
                with PROWLARR_LOCK:
                    PROWLARR_RETESTS.pop(item["id"], None)
                continue
            short, advice = indexer_reason(error)
            last = {"at": now, "reason": short, "advice": advice}
            with PROWLARR_LOCK:
                PROWLARR_RETESTS[item["id"]] = last
            log(f"PROWLARR: {item['name']} still fails its test ({error[:200]}).")
        if last:
            item = dict(item, reason=last["reason"], advice=last["advice"])
        failing.append(item)
    health["failing"] = failing

    failing_ids = {item["id"] for item in failing}
    with PROWLARR_LOCK:
        recovered = [i for i in PROWLARR_FAILING_SINCE if i not in failing_ids]
        for indexer_id in recovered:
            del PROWLARR_FAILING_SINCE[indexer_id]
            PROWLARR_RETESTS.pop(indexer_id, None)
        for item in failing:
            PROWLARR_FAILING_SINCE.setdefault(item["id"], min(now, item.get("since") or now))
        oldest = min((PROWLARR_FAILING_SINCE[i] for i in failing_ids), default=now)
        PROWLARR_STATE.update(key=key, checked_at=now, ok=True, message="", **health)
        state = dict(PROWLARR_STATE)
    searched = research_wanted(settings, now) if recovered and len(failing) < health["total"] else ""

    everything = bool(failing) and len(failing) >= health["total"]
    if everything or (failing and now - oldest >= PROWLARR_QUIET_SECONDS):
        names = ", ".join(item["name"] for item in failing[:5])
        if len(failing) > 5:
            names += f" and {len(failing) - 5} more"
        title = ("All indexers are failing" if everything
                 else f"{'Indexer' if len(failing) == 1 else 'Indexers'} failing: {names}")
        detail = (f"Prowlarr has paused {names} after errors, so Radarr and Sonarr can't search "
                  f"{'for anything' if everything else 'them'} until they recover.")
        reasons = [f"{item['name']}: {item['advice']}" for item in failing[:5] if item.get("advice")]
        if reasons:
            detail += " " + " ".join(reasons)
        detail += (" Media Manager tests them again every 15 minutes and will search again for what you're "
                   "waiting on once they're back.")
        problem_set("prowlarr:indexers", title, detail)
    else:
        problem_clear("prowlarr:indexers", " ".join(
            part for part in ("Prowlarr's indexers are working again.", searched) if part))
    return state


# ---- Pulsarr ----

PULSARR_CACHE_SECONDS = 60
PULSARR_LOCK = threading.Lock()
PULSARR_STATE = {"key": None, "at": 0, "items": [], "error": ""}
PULSARR_PREFIX = {}


def pulsarr_enabled(settings):
    return bool(settings.get("pulsarr_url") and settings.get("pulsarr_api_key"))


def pulsarr_get(settings, path):
    """GET a Pulsarr API path. Pulsarr serves its API at /v1/... (or /api/v1/...
    on some installs), so the working prefix is found once and remembered."""
    base, key = settings["pulsarr_url"], settings["pulsarr_api_key"]
    known = PULSARR_PREFIX.get(base)
    prefixes = [known] if known is not None else ["", "/api"]
    for index, prefix in enumerate(prefixes):
        last = index == len(prefixes) - 1
        try:
            data = service_json(base, prefix + path, key, header="X-API-Key")
        except HTTPError as exc:
            if exc.code == 404 and not last:
                continue
            raise
        except ValueError:
            # The web app answered with a page instead of JSON: wrong prefix.
            if not last:
                continue
            raise ValueError("Pulsarr answered with a web page instead of data. Check the address.")
        PULSARR_PREFIX[base] = prefix
        return data
    raise ValueError("Pulsarr didn't answer.")


def pulsarr_recent(settings):
    try:
        data = pulsarr_get(settings, "/v1/stats/recent-requests?limit=50")
    except HTTPError as exc:
        if exc.code != 400:
            raise
        data = pulsarr_get(settings, "/v1/stats/recent-requests")
    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError("Pulsarr sent a reply Media Manager doesn't understand.")
    requests = []
    for item in items:
        if not isinstance(item, dict) or not item.get("title"):
            continue
        times = item.get("statusTimes") or {}
        created = iso_seconds(item.get("createdAt"))
        requests.append({
            "title": plain_title(item["title"]),
            "kind": "movie" if str(item.get("contentType", "")).lower() == "movie" else "show",
            "user": str(item.get("userName") or ""),
            "status": str(item.get("status") or ""),
            "requested_at": iso_seconds(times.get("requested")) or created,
            "created_at": created,
        })
    return requests


APPROVAL_STATE = {"key": None, "at": 0, "items": []}


def pulsarr_approvals(settings, now=None, use_cache=True):
    """Requests waiting for approval in Pulsarr (only when its approval
    rules are in use). Older Pulsarr versions have no approval API: empty."""
    if not pulsarr_enabled(settings):
        return []
    now = time.time() if now is None else now
    key = (settings["pulsarr_url"], settings["pulsarr_api_key"])
    with PULSARR_LOCK:
        if use_cache and APPROVAL_STATE["key"] == key and now - APPROVAL_STATE["at"] < PULSARR_CACHE_SECONDS:
            return list(APPROVAL_STATE["items"])
    try:
        data = pulsarr_get(settings, "/v1/approval/requests?status=pending&limit=50") or {}
        found = data.get("approvalRequests") if isinstance(data, dict) else None
    except Exception:
        found = None
    items = []
    for item in found or []:
        if not isinstance(item, dict) or not isinstance(item.get("id"), int) or not item.get("contentTitle"):
            continue
        if item.get("status", "pending") != "pending":
            continue
        reason = str(item.get("approvalReason") or "").strip()
        items.append({
            "id": item["id"], "title": plain_title(item["contentTitle"]),
            "kind": "movie" if str(item.get("contentType", "")).lower() == "movie" else "show",
            "user": str(item.get("userName") or ""), "reason": reason,
            "created_at": iso_seconds(item.get("createdAt")),
        })
    with PULSARR_LOCK:
        APPROVAL_STATE.update(key=key, at=now, items=items)
    return list(items)


def pulsarr_decide(settings, approval_id, approve):
    """Approve or reject one Pulsarr approval request."""
    base, key = settings["pulsarr_url"], settings["pulsarr_api_key"]
    verb = "approve" if approve else "reject"
    body = {"notes": "Approved in Media Manager"} if approve else {"reason": "Rejected in Media Manager"}
    url = f"{base}{PULSARR_PREFIX.get(base, '')}/v1/approval/requests/{int(approval_id)}/{verb}"
    try:
        data, _ = post_json(url, body, {"X-API-Key": key}, timeout=30)
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise ValueError(f"Pulsarr didn't let Media Manager {verb} requests with its API key. "
                             f"{verb.capitalize()} it in Pulsarr instead.")
        if exc.code in (404, 409):
            raise ValueError("Pulsarr says that request was already handled or no longer exists.")
        if exc.code == 503:
            raise ValueError("Pulsarr couldn't reach Radarr/Sonarr to send it. Try again in a moment.")
        raise
    finally:
        with PULSARR_LOCK:
            APPROVAL_STATE["at"] = 0
            PULSARR_STATE["at"] = 0
    if isinstance(data, dict) and data.get("success") is False:
        raise ValueError(f"Pulsarr: {data.get('message') or 'it refused'}")


def pulsarr_requests(settings, now=None, use_cache=True):
    """(requests, error message). Cached for a minute."""
    if not pulsarr_enabled(settings):
        return [], ""
    now = time.time() if now is None else now
    key = (settings["pulsarr_url"], settings["pulsarr_api_key"])
    with PULSARR_LOCK:
        if use_cache and PULSARR_STATE["key"] == key and now - PULSARR_STATE["at"] < PULSARR_CACHE_SECONDS:
            return list(PULSARR_STATE["items"]), PULSARR_STATE["error"]
    try:
        items, error = pulsarr_recent(settings), ""
    except Exception as exc:
        items, error = [], f"Pulsarr: {service_error_text(exc)}"
    with PULSARR_LOCK:
        PULSARR_STATE.update(key=key, at=now, items=items, error=error)
    return list(items), error


def test_pulsarr_connection(candidate):
    if not pulsarr_enabled(candidate):
        return {"ok": False, "configured": False, "message": "Enter the Pulsarr address and API key first."}
    try:
        requests = pulsarr_recent(candidate)
    except HTTPError as exc:
        if exc.code in (401, 403):
            return {"ok": False, "message": "Pulsarr rejected the API key."}
        if exc.code == 404:
            return {"ok": False, "message": "Pulsarr answered with HTTP 404. Check the address (usually port 3003)."}
        return {"ok": False, "message": f"Pulsarr answered with HTTP {exc.code}."}
    except Exception as exc:
        return {"ok": False, "message": f"Pulsarr: {import_error_text(exc)}"}
    count = len(requests)
    return {"ok": True, "message": f"Connected to Pulsarr ({count} recent request{'s' if count != 1 else ''})."}


# ---- Overseerr / Jellyseerr ----

OVERSEERR_LOCK = threading.Lock()
OVERSEERR_STATE = {"key": None, "at": 0, "items": [], "error": ""}
OVERSEERR_TITLES = {}
OVERSEERR_TITLE_LOOKUPS = 20   # new titles looked up per refresh, at most


def overseerr_enabled(settings):
    return bool(settings.get("overseerr_url") and settings.get("overseerr_api_key"))


def overseerr_get(settings, path):
    return service_json(settings["overseerr_url"], "/api/v1" + path, settings["overseerr_api_key"])


def overseerr_user(user):
    for field in ("username", "plexUsername", "jellyfinUsername", "displayName"):
        value = str((user or {}).get(field) or "").strip()
        if value and "@" not in value:   # never show an email address
            return value
    return ""


def overseerr_recent(settings):
    data = overseerr_get(settings, "/request?take=50&skip=0&sort=added&filter=all")
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        raise ValueError("Overseerr/Jellyseerr sent a reply Media Manager doesn't understand.")
    requests, lookups = [], 0
    for request in results:
        media = request.get("media") or {}
        kind = "movie" if (media.get("mediaType") or request.get("type")) == "movie" else "show"
        tmdb_id = media.get("tmdbId")
        if not isinstance(tmdb_id, int) or request.get("status") == 3:   # 3 = declined
            continue
        cache_key = (settings["overseerr_url"], kind, tmdb_id)
        if cache_key not in OVERSEERR_TITLES:
            if lookups >= OVERSEERR_TITLE_LOOKUPS:
                continue
            lookups += 1
            try:
                details = overseerr_get(settings, f"/{'movie' if kind == 'movie' else 'tv'}/{tmdb_id}") or {}
            except Exception:
                continue
            OVERSEERR_TITLES[cache_key] = str(details.get("title") or details.get("name") or "").strip()
        title = OVERSEERR_TITLES[cache_key]
        if not title:
            continue
        if request.get("status") == 1:
            status = "pending_approval"
        elif media.get("status") == 5:
            status = "notified"       # available
        elif media.get("status") == 4:
            status = "grabbed"        # partly available
        else:
            status = "requested"
        created = iso_seconds(request.get("createdAt"))
        requests.append({"title": plain_title(title), "kind": kind, "user": overseerr_user(request.get("requestedBy")),
                         "status": status, "requested_at": created, "created_at": created})
    return requests


def overseerr_requests(settings, now=None, use_cache=True):
    if not overseerr_enabled(settings):
        return [], ""
    now = time.time() if now is None else now
    key = (settings["overseerr_url"], settings["overseerr_api_key"])
    with OVERSEERR_LOCK:
        if use_cache and OVERSEERR_STATE["key"] == key and now - OVERSEERR_STATE["at"] < PULSARR_CACHE_SECONDS:
            return list(OVERSEERR_STATE["items"]), OVERSEERR_STATE["error"]
    try:
        items, error = overseerr_recent(settings), ""
    except Exception as exc:
        items, error = [], f"Overseerr/Jellyseerr: {service_error_text(exc)}"
    with OVERSEERR_LOCK:
        OVERSEERR_STATE.update(key=key, at=now, items=items, error=error)
    return list(items), error


def test_overseerr_connection(candidate):
    if not overseerr_enabled(candidate):
        return {"ok": False, "configured": False, "message": "Enter the Overseerr/Jellyseerr address and API key first."}
    try:
        status = overseerr_get(candidate, "/status") or {}
        page = overseerr_get(candidate, "/request?take=1") or {}
    except HTTPError as exc:
        if exc.code in (401, 403):
            return {"ok": False, "message": "Overseerr/Jellyseerr rejected the API key."}
        return {"ok": False, "message": f"Overseerr/Jellyseerr answered with HTTP {exc.code}. Check the address."}
    except Exception as exc:
        return {"ok": False, "message": f"Overseerr/Jellyseerr: {import_error_text(exc)}"}
    total = (page.get("pageInfo") or {}).get("results")
    version = status.get("version") if isinstance(status, dict) else ""
    message = f"Connected{' (version ' + version + ')' if version else ''}"
    if isinstance(total, int):
        message += f", {total} request{'s' if total != 1 else ''}"
    return {"ok": True, "message": message + "."}


REQUEST_SERVICES = (
    ("Pulsarr", pulsarr_enabled, pulsarr_requests),
    ("Overseerr/Jellyseerr", overseerr_enabled, overseerr_requests),
)


def request_service_items(settings, now, sources):
    """Requests from every connected request app, plus a source entry for each."""
    items = []
    for name, enabled, fetch in REQUEST_SERVICES:
        if not enabled(settings):
            continue
        found, error = fetch(settings, now)
        sources[name] = {"ok": not error, **({"message": error} if error else {})}
        items += found
    return items


# ---- requested but not downloading yet ----

WANTED_CACHE_SECONDS = 5 * 60
WANTED_LOCK = threading.Lock()
WANTED_CACHE = {}
RECENT_REQUEST_SECONDS = 14 * 24 * 60 * 60
SONARR_AIRED_SECONDS = 3 * 24 * 60 * 60
NOT_FOUND_WARNING_SECONDS = 2 * 24 * 60 * 60


def radarr_wanted(settings, now):
    """Movies added recently that don't have a file yet."""
    movies = service_json(settings["radarr_url"], "/api/v3/movie", settings["radarr_api_key"], timeout=30) or []
    wanted = []
    for movie in movies:
        if not isinstance(movie, dict) or not movie.get("monitored") or movie.get("hasFile"):
            continue
        added = iso_seconds(movie.get("added"))
        if not added or now - added > RECENT_REQUEST_SECONDS:
            continue
        wanted.append({"id": movie.get("id"), "title": movie.get("title") or "", "year": movie.get("year"), "added": added,
                       "available": bool(movie.get("isAvailable", True))})
    return wanted


def sonarr_wanted(settings, now):
    """Monitored episodes that aired in the last few days and haven't downloaded."""
    path = (f"/api/v3/calendar?start={iso_time(now - SONARR_AIRED_SECONDS)}&end={iso_time(now)}"
            "&includeSeries=true&unmonitored=false")
    episodes = service_json(settings["sonarr_url"], path, settings["sonarr_api_key"]) or []
    wanted = []
    for episode in episodes:
        if not isinstance(episode, dict) or episode.get("hasFile") or not episode.get("monitored", True):
            continue
        aired = iso_seconds(episode.get("airDateUtc"))
        if not aired or aired > now:
            continue
        series = episode.get("series") or {}
        wanted.append({"id": episode.get("id"), "title": series.get("title") or episode.get("seriesTitle") or "",
                       "season": episode.get("seasonNumber"), "episode": episode.get("episodeNumber"),
                       "aired": aired})
    return wanted


def arr_wanted(app, settings, now):
    """(items, error message), cached for a few minutes."""
    prefix = app.lower()
    if not settings.get(f"{prefix}_url") or not settings.get(f"{prefix}_api_key"):
        return [], ""
    key = (settings[f"{prefix}_url"], settings[f"{prefix}_api_key"])
    with WANTED_LOCK:
        cached = WANTED_CACHE.get(app)
        if cached and cached["key"] == key and now - cached["at"] < WANTED_CACHE_SECONDS:
            return cached["items"], cached["error"]
    try:
        items = (radarr_wanted if app == "Radarr" else sonarr_wanted)(settings, now)
        error = ""
    except Exception as exc:
        items, error = [], f"{app}: couldn't list what's wanted ({service_error_text(exc)})"
    with WANTED_LOCK:
        WANTED_CACHE[app] = {"key": key, "at": now, "items": items, "error": error}
    return items, error


def new_request(key, title, app, since):
    return {"key": key, "kind": "request", "title": title, "app": app, "episodes": [], "episode_count": 0,
            "requested_by": "", "requested_at": since, "level": "waiting", "status": "", "since": since,
            "headline": "Searching", "search_ids": [], "actions": [], "coming_soon": False}


def build_requests(settings, handled, pulsarr_items, now):
    """Things that were asked for but aren't downloading yet. `handled` holds
    the matches of downloads that are running or finished recently."""
    sources = {}
    busy_titles, busy_episodes = set(), set()
    for match in handled:
        key = match_title_key(match)
        if key:
            busy_titles.add(key)
        for pair in (match or {}).get("episodes", []):
            busy_episodes.add((key, tuple(pair)))

    entries = {}
    movies, error = arr_wanted("Radarr", settings, now)
    if error:
        sources["Radarr requests"] = {"ok": False, "message": error}
    for movie in movies:
        key = title_key("movie", movie["title"])
        if key in busy_titles or key in entries:
            continue
        title = f"{movie['title']} ({movie['year']})" if movie.get("year") else movie["title"]
        entry = new_request(f"request:movie:{key[1]}", title, "Radarr", movie["added"])
        if isinstance(movie.get("id"), int) and movie["available"]:
            entry["search_ids"] = [movie["id"]]
        if not movie["available"]:
            entry["coming_soon"] = True
            entry["headline"] = "Not released yet"
            entry["status"] = "Not released yet. Radarr will search once it's out."
        elif now - movie["added"] > NOT_FOUND_WARNING_SECONDS:
            entry["level"] = "warning"
            entry["status"] = (f"Searching for {days_text(now - movie['added'])} with no release found. "
                               "Check Radarr's Wanted list and your indexers.")
        else:
            entry["status"] = "Searching for a release"
        entries[key] = entry

    episodes, error = arr_wanted("Sonarr", settings, now)
    if error:
        sources["Sonarr requests"] = {"ok": False, "message": error}
    for episode in sorted(episodes, key=lambda e: (e["season"] or 0, e["episode"] or 0)):
        key = title_key("show", episode["title"])
        pair = (episode["season"], episode["episode"])
        if (key, pair) in busy_episodes:
            continue
        entry = entries.get(key)
        if entry is None:
            entry = entries[key] = new_request(f"request:show:{key[1]}", episode["title"], "Sonarr", episode["aired"])
        if isinstance(episode.get("id"), int):
            entry["search_ids"].append(episode["id"])
        if isinstance(pair[0], int) and isinstance(pair[1], int):
            label = f"S{pair[0]:02d}E{pair[1]:02d}"
            if label not in entry["episodes"]:
                entry["episodes"].append(label)
        entry["since"] = min(entry["since"], episode["aired"])
        entry["requested_at"] = entry["since"]
        if now - entry["since"] > 24 * 60 * 60:
            entry["level"] = "warning"
            entry["status"] = (f"Aired {days_text(now - entry['since'])} ago, no release found yet. "
                               "Check Sonarr's Wanted list and your indexers.")
        else:
            entry["status"] = "Aired, waiting for a release"
        entry["headline"] = "Waiting for a release"

    for request in pulsarr_items:
        key = title_key(request["kind"], request["title"])
        if key in entries:
            entries[key]["requested_by"] = entries[key]["requested_by"] or request["user"]
            continue
        if request["status"] in ("grabbed", "notified") or key in busy_titles:
            continue
        since = request["requested_at"] or request["created_at"]
        if not since or now - since > RECENT_REQUEST_SECONDS:
            continue
        app = "Radarr" if request["kind"] == "movie" else "Sonarr"
        entry = new_request(f"request:{key[0]}:{key[1]}", request["title"], app, since)
        entry["requested_by"] = request["user"]
        if request["status"] == "pending_approval":
            entry["headline"] = "Awaiting approval"
            entry["status"] = "Waiting for approval in Pulsarr"
        elif request["status"] == "pending":
            entry["headline"] = "Requested"
            entry["status"] = f"Requested, not sent to {app} yet"
        elif now - since > NOT_FOUND_WARNING_SECONDS:
            entry["level"] = "warning"
            entry["status"] = (f"Requested {days_text(now - since)} ago, no release found yet. "
                               f"Check {app}'s Wanted list and your indexers.")
        else:
            entry["status"] = f"Sent to {app}, searching for a release"
        entries[key] = entry

    for approval in pulsarr_approvals(settings, now):
        key = title_key(approval["kind"], approval["title"])
        app = "Radarr" if approval["kind"] == "movie" else "Sonarr"
        entry = entries.get(key)
        if entry is None:
            entry = entries[key] = new_request(f"request:{key[0]}:{key[1]}", approval["title"], app,
                                               approval["created_at"] or now)
        entry.update(level="warning", headline="Awaiting approval", approval_id=approval["id"],
                     coming_soon=False, requested_by=approval["user"] or entry["requested_by"])
        entry["status"] = "Waiting for your approval in Pulsarr" + (f": {approval['reason']}" if approval["reason"] else "")

    output = list(entries.values())
    for entry in output:
        register_request(entry)
        entry["episode_count"] = len(entry["episodes"])
        entry["episodes"] = entry["episodes"][:12]
    output.sort(key=lambda e: (0 if e["level"] == "warning" else 1, -(e["since"] or 0)))
    return output, sources


def attach_requesters(described, matches, pulsarr_items):
    """'Requested by …' on downloads, matched to Pulsarr requests by title."""
    if not pulsarr_items:
        return
    by_title = {}
    for request in pulsarr_items:
        key = title_key(request["kind"], request["title"])
        if key not in by_title or request["requested_at"] > by_title[key]["requested_at"]:
            by_title[key] = request
    for item in described:
        request = by_title.get(match_title_key(matches.get(item["key"])))
        if request:
            item["requested_by"] = request["user"]
            if request["requested_at"] and request["requested_at"] <= (item["timeline"].get("grabbed") or float("inf")):
                item["timeline"]["requested"] = request["requested_at"]


def dashboard_discs(settings, now):
    """Rips and encodes to show on the dashboard: everything running, plus failures from the last day."""
    if not discs_on(settings):
        return []
    running = ("waiting", "ripping", "ripped", "encoding", "encoded")
    return [job for job in public_disc_state()["jobs"]
            if job["state"] in running or (job["state"] == "failed" and now - (job.get("updated") or 0) < 86400)]


def build_dashboard(settings, now=None):
    now = time.time() if now is None else now
    data = build_downloads(settings, now=now, with_requests=True)
    indexers = None
    if prowlarr_enabled(settings):
        state = track_prowlarr(settings, now)
        data["sources"]["Prowlarr"] = ({"ok": True} if state["ok"]
                                       else {"ok": False, "message": state["message"]})
        if state["ok"]:
            indexers = {"total": state["total"], "failing": state["failing"]}
    data["indexers"] = indexers
    data["problems"] = health_problems()
    data["disks"] = disk_space()
    data["discs"] = dashboard_discs(settings, now)
    data["plex"] = bool(media_name(settings))
    data["requests_on"] = bool(settings.get("radarr_url") or settings.get("sonarr_url")
                               or any(enabled(settings) for _, enabled, _ in REQUEST_SERVICES))
    return data


# ---- automatic setup ----
#
# Finds the apps in Docker, reads their API keys from their own settings
# files, works out where each app sees the shared folders, and sets the apps
# up through their own APIs. A scan only looks; nothing changes until the
# person clicks Apply. Indexers are left to the person.

AUTO_APPS = (
    # kind, label, words to look for in the image or container name, port inside the container
    ("qbittorrent", "qBittorrent", ("qbittorrent",), 8080),
    ("radarr", "Radarr", ("radarr",), 7878),
    ("sonarr", "Sonarr", ("sonarr",), 8989),
    ("prowlarr", "Prowlarr", ("prowlarr",), 9696),
    ("clamav", "ClamAV", ("clamav",), 3310),
    ("pulsarr", "Pulsarr", ("pulsarr",), 3003),
    ("plex", "Plex", ("plex",), 32400),
)
AUTO_REQUIRED = ("qbittorrent", "radarr", "sonarr", "clamav")
AUTO_CATEGORIES = {"radarr": ("movieCategory", "radarr"), "sonarr": ("tvCategory", "tv-sonarr")}
AUTO_LIBRARY = {"radarr": "Movies", "sonarr": "TV"}
AUTO_DOWNLOADS = {"radarr": "Movies", "sonarr": "TV"}
AUTO_LOCK = threading.Lock()
AUTO_HOST_IP = {"value": "", "at": 0.0}
PLEX_PREFERENCES = "/config/Library/Application Support/Plex Media Server/Preferences.xml"


def clean_path(value):
    parts = [part for part in str(value or "").split("/") if part and part != "."]
    return "/" + "/".join(parts)


def path_inside(mounts, host_path):
    """Where a container sees a host folder: its longest matching mapping, or ""."""
    host_path = clean_path(host_path)
    best = None
    for source, destination in mounts:
        if host_path == source or host_path.startswith(source.rstrip("/") + "/"):
            if best is None or len(source) > len(best[0]):
                best = (source, destination)
    if best is None:
        return ""
    rest = host_path[len(best[0]):].strip("/")
    return clean_path(best[1] + ("/" + rest if rest else ""))


def path_on_host(mounts, inner_path):
    """The host folder behind a path inside a container, or ""."""
    return path_inside([(destination, source) for source, destination in mounts], inner_path)


def container_mounts(info):
    result = []
    for mount in info.get("Mounts") or []:
        source, destination = mount.get("Source"), mount.get("Destination")
        if source and destination:
            result.append((clean_path(source), clean_path(destination)))
    return result


def docker_exec(container_id, command, timeout=10):
    """Run a command in a running container: (exit code, stdout text)."""
    encoded_id = quote(container_id, safe="")
    create = docker_request("POST", f"/containers/{encoded_id}/exec",
                            {"AttachStdout": True, "AttachStderr": True, "Tty": False, "Cmd": command})
    exec_id = quote(json.loads(create.decode("utf-8"))["Id"], safe="")
    output = docker_request("POST", f"/exec/{exec_id}/start", {"Detach": False, "Tty": False}, timeout=timeout)
    exit_code = json.loads(docker_request("GET", f"/exec/{exec_id}/json").decode("utf-8")).get("ExitCode")
    return exit_code, docker_stdout(output, "utf-8")


def read_container_file(container_id, path):
    code, text = docker_exec(container_id, ["cat", path])
    return text if code == 0 else ""


def read_app_key(kind, container_id):
    """The API key (or Plex token) from the app's own settings file, or ""."""
    try:
        if kind in ("radarr", "sonarr", "prowlarr"):
            found = re.search(r"<ApiKey>\s*([^<\s]+)\s*</ApiKey>", read_container_file(container_id, "/config/config.xml"))
        elif kind == "plex":
            found = re.search(r'PlexOnlineToken="([^"]+)"', read_container_file(container_id, PLEX_PREFERENCES))
        else:
            return ""
    except Exception:
        return ""
    return found.group(1) if found else ""


def host_lan_ip():
    """The Unraid server's own address, for apps on the host or bridge network."""
    with AUTO_LOCK:
        if AUTO_HOST_IP["value"] and time.time() - AUTO_HOST_IP["at"] < 3600:
            return AUTO_HOST_IP["value"]
    code = ("import socket;s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);"
            "s.connect(('1.1.1.1',80));print(s.getsockname()[0])")
    sweep_helpers()
    helper_id = create_helper(HELPER_PREFIX + secrets.token_hex(4), {
        "Image": own_image(), "Entrypoint": ["python3", "-c", code], "Cmd": [],
        "Labels": {"net.mediamanager.helper": "ipcheck"}, "HostConfig": {"NetworkMode": "host"},
    })
    encoded = quote(helper_id, safe="")
    try:
        docker_request("POST", f"/containers/{encoded}/start", timeout=10, ok_statuses=(304,))
        docker_request("POST", f"/containers/{encoded}/wait", timeout=30)
        value = docker_stdout(docker_request("GET", f"/containers/{encoded}/logs?stdout=1", timeout=10))
    finally:
        try:
            docker_request("DELETE", f"/containers/{encoded}?force=1", timeout=10)
        except Exception:
            pass
    value = str(ipaddress.ip_address(value.strip()))
    with AUTO_LOCK:
        AUTO_HOST_IP.update(value=value, at=time.time())
    return value


def port_open(host, port, timeout=3):
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except (OSError, ValueError):
        return False


def app_addresses(info, port, host_ip_lookup):
    """Addresses to try for an app, best first: (host, port) pairs."""
    networks = (info.get("NetworkSettings") or {}).get("Networks") or {}
    mode = str((info.get("HostConfig") or {}).get("NetworkMode") or "")
    candidates = []
    for name, network in networks.items():
        address = (network or {}).get("IPAddress")
        if address and name not in ("bridge", "host"):
            candidates.append((address, port))
    if mode == "host" or "host" in networks:
        host_ip = host_ip_lookup()
        if host_ip:
            candidates.append((host_ip, port))
    published = ((info.get("NetworkSettings") or {}).get("Ports") or {}).get(f"{port}/tcp") or []
    for binding in published:
        if binding.get("HostPort"):
            host_ip = host_ip_lookup()
            if host_ip:
                candidates.append((host_ip, int(binding["HostPort"])))
            break
    bridge = (networks.get("bridge") or {}).get("IPAddress")
    if bridge:
        candidates.append((bridge, port))
    seen, result = set(), []
    for item in candidates:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def find_apps():
    """{kind: app} for the apps found in Docker, plus Media Manager's own folder mappings."""
    records = docker_container_records()
    own = json.loads(docker_request("GET", f"/containers/{quote(socket.gethostname(), safe='')}/json").decode("utf-8"))
    host_ip = {"value": None}

    def lookup():
        if host_ip["value"] is None:
            try:
                host_ip["value"] = host_lan_ip()
            except Exception:
                host_ip["value"] = ""
        return host_ip["value"]

    apps = {}
    for kind, label, words, port in AUTO_APPS:
        matches = [item for item in records
                   if any(word in item["image"].lower().rsplit("/", 1)[-1] or word in item["name"].lower()
                          for word in words)]
        if not matches:
            continue
        matches.sort(key=lambda item: (not item["running"], item["name"].lower()))
        record = matches[0]
        info = json.loads(docker_request("GET", f"/containers/{quote(record['id'], safe='')}/json").decode("utf-8"))
        env = dict(item.split("=", 1) for item in (info.get("Config") or {}).get("Env") or [] if "=" in item)
        inner_port = int(env.get("WEBUI_PORT") or port) if kind == "qbittorrent" else port
        address = None
        if record["running"]:
            for host, candidate_port in app_addresses(info, inner_port, lookup):
                if port_open(host, candidate_port):
                    address = (host, candidate_port)
                    break
        apps[kind] = {
            "kind": kind, "label": label, "name": record["name"], "id": record["id"],
            "running": record["running"], "address": address, "mounts": container_mounts(info),
            "others": [item["name"] for item in matches[1:]],
            "key": read_app_key(kind, record["id"]) if record["running"] else "",
        }
    return apps, container_mounts(own)


def app_url(app):
    host, port = app["address"]
    return f"http://{host}:{port}"


def api_call(base, key, method, path, body=None, timeout=20):
    request = urllib.request.Request(
        base + path, method=method, data=json.dumps(body).encode("utf-8") if body is not None else None,
        headers={"X-Api-Key": key, "Content-Type": "application/json", "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        text = response.read().decode("utf-8", "replace")
    return json.loads(text) if text.strip() else None


def api_error_text(exc):
    """What Radarr, Sonarr or Prowlarr said when they refused a change."""
    if isinstance(exc, HTTPError):
        try:
            body = json.loads(exc.read().decode("utf-8", "replace") or "null")
        except Exception:
            body = None
        if isinstance(body, list):
            messages = [str(item.get("errorMessage") or "") for item in body if isinstance(item, dict)]
            if any(messages):
                return " ".join(m for m in messages if m)[:300]
        if isinstance(body, dict) and body.get("message"):
            return str(body["message"])[:300]
        return f"HTTP {exc.code}"
    return service_error_text(exc)


def fill_fields(definition, values):
    for field in definition.get("fields") or []:
        if field.get("name") in values:
            field["value"] = values[field["name"]]
    return definition


def field_value(definition, name, default=None):
    for field in definition.get("fields") or []:
        if field.get("name") == name:
            return field.get("value", default)
    return default


def auto_item(item_id, group, title, state, detail, action=None, settings=None):
    return {"id": item_id, "group": group, "title": title, "state": state, "detail": detail,
            "_action": action, "_settings": settings}


def plan_setup(settings, extra=None):
    """Look at everything and list what's right, what Apply would change and
    what the person has to do. `extra` holds what they typed (qBittorrent
    sign-in, Pulsarr key)."""
    extra = extra or {}
    apps, own_mounts = find_apps()
    items = []
    candidate = dict(settings)
    for name in ("qbittorrent_username", "qbittorrent_password", "pulsarr_api_key"):
        if extra.get(name):
            candidate[name] = extra[name]

    # Apps found in Docker.
    for kind, label, _, _ in AUTO_APPS:
        app = apps.get(kind)
        required = kind in AUTO_REQUIRED
        if not app:
            items.append(auto_item(f"find:{kind}", "Apps", label, "manual" if required else "skip",
                                   f"Not found in Docker. Install {label} from the Apps tab in Unraid."
                                   if required else "Not installed (optional)."))
        elif not app["running"]:
            items.append(auto_item(f"find:{kind}", "Apps", label, "manual",
                                   f"Found {app['name']}, but it isn't running. Start it in Unraid's Docker tab."))
        elif not app["address"]:
            items.append(auto_item(f"find:{kind}", "Apps", label, "manual",
                                   f"Found {app['name']}, but Media Manager can't reach it. Give it its own IP on the "
                                   "same Docker network as Media Manager, or check its port."))
        else:
            note = f" (also found {', '.join(app['others'])}; using this one)" if app["others"] else ""
            where = "{}:{}".format(*app["address"]) if kind == "clamav" else app_url(app)
            items.append(auto_item(f"find:{kind}", "Apps", label, "ok", f"{app['name']} at {where}{note}."))
    usable = {kind: app for kind, app in apps.items() if app["running"] and app["address"]}

    # Media Manager's own folders.
    # The share is the mapping that holds the downloads folder (normally /data).
    holding = [(src, dst) for src, dst in own_mounts
               if path_inside([(dst, src)], candidate["input_path"])]
    share_host = max(holding, key=lambda pair: len(pair[1]))[0] if holding else ""
    input_host = path_on_host(own_mounts, candidate["input_path"])
    quarantine_host = path_on_host(own_mounts, candidate["quarantine_path"])
    if not (share_host and input_host and quarantine_host):
        items.append(auto_item("folders", "Folders", "Media Manager's folders", "manual",
                               "Media Manager's /data isn't mapped to an Unraid share. Edit Media Manager in Unraid "
                               "and map your media share (for example /mnt/user/data) to /data."))
        return finish_plan(items, apps)
    wanted_dirs = [Path(candidate["input_path"]) / "Movies", Path(candidate["input_path"]) / "TV",
                   Path(candidate["quarantine_path"]) / "Pending" / "Movies",
                   Path(candidate["quarantine_path"]) / "Pending" / "TV"]
    missing = [path for path in wanted_dirs if not path.is_dir()]

    def make_dirs(paths=tuple(missing)):
        for path in paths:
            path.mkdir(parents=True, exist_ok=True)
        return f"Created {len(paths)} folder{'s' if len(paths) != 1 else ''}."
    items.append(auto_item(
        "folders", "Folders", "Download and quarantine folders",
        "change" if missing else "ok",
        (f"Create {', '.join(path_on_host(own_mounts, str(p)) for p in missing)}." if missing
         else f"Downloads finish in {input_host}/Movies and /TV; checked files wait in {quarantine_host}/Pending."),
        make_dirs if missing else None))

    # Connections saved in Media Manager.
    for kind in ("radarr", "sonarr", "prowlarr"):
        app = usable.get(kind)
        if not app:
            continue
        label = app["label"]
        if not app["key"]:
            items.append(auto_item(f"connect:{kind}", "Connections", label, "manual",
                                   f"Couldn't read {label}'s API key from /config/config.xml. Use Manual setup for {label}."))
            continue
        want = {f"{kind}_url": app_url(app), f"{kind}_api_key": app["key"]}
        same = all(candidate.get(k) == v for k, v in want.items())
        items.append(auto_item(f"connect:{kind}", "Connections", label, "ok" if same else "change",
                               f"Connected to {app_url(app)}." if same
                               else f"Save {label}'s address ({app_url(app)}) and API key in Media Manager.",
                               settings=None if same else want))
        candidate.update(want)

    clamav = usable.get("clamav")
    if clamav:
        host, port = clamav["address"]
        scan_root = path_inside(clamav["mounts"], input_host)
        if not scan_root:
            items.append(auto_item("connect:clamav", "Connections", "ClamAV", "manual",
                                   f"ClamAV can't see your downloads. Edit {clamav['name']} in Unraid and map "
                                   f"{input_host} to /scan."))
        else:
            want = {"clamav_host": host, "clamav_port": str(port), "clamav_scan_root": scan_root}
            same = all(str(candidate.get(k)) == v for k, v in want.items())
            items.append(auto_item("connect:clamav", "Connections", "ClamAV", "ok" if same else "change",
                                   f"Scanning through {host}:{port}, which sees downloads at {scan_root}." if same
                                   else f"Use ClamAV at {host}:{port}, which sees downloads at {scan_root}.",
                                   settings=None if same else want))
            candidate.update(want)

    qbit = usable.get("qbittorrent")
    qbit_ok = False
    if qbit:
        candidate["qbittorrent_url"] = app_url(qbit)
        result = test_qbittorrent_connection(candidate)
        qbit_ok = result.get("ok", False)
        want = {"qbittorrent_url": app_url(qbit), "qbittorrent_username": candidate["qbittorrent_username"],
                "qbittorrent_password": candidate["qbittorrent_password"]}
        if not qbit_ok:
            items.append(auto_item("connect:qbittorrent", "Connections", "qBittorrent", "manual",
                                   "Enter qBittorrent's Web UI username and password below, then scan again. "
                                   f"({result.get('message', '')})", ))
        else:
            same = all(settings.get(k) == v for k, v in want.items())
            items.append(auto_item("connect:qbittorrent", "Connections", "qBittorrent", "ok" if same else "change",
                                   f"Signed in at {app_url(qbit)}." if same
                                   else f"Save qBittorrent's address ({app_url(qbit)}) and sign-in in Media Manager.",
                                   settings=None if same else want))

    plex = usable.get("plex")
    if plex:
        if not plex["key"]:
            items.append(auto_item("connect:plex", "Connections", "Plex", "manual",
                                   "Couldn't read Plex's token. Sign in to Plex on the server once, or use Manual setup."))
        else:
            want = {"plex_url": app_url(plex), "plex_token": plex["key"]}
            same = all(candidate.get(k) == v for k, v in want.items())
            items.append(auto_item("connect:plex", "Connections", "Plex", "ok" if same else "change",
                                   f"Connected to {app_url(plex)}." if same
                                   else f"Save Plex's address ({app_url(plex)}) and token in Media Manager.",
                                   settings=None if same else want))

    pulsarr = usable.get("pulsarr")
    if pulsarr:
        if not candidate.get("pulsarr_api_key"):
            items.append(auto_item("connect:pulsarr", "Connections", "Pulsarr", "manual",
                                   "Paste Pulsarr's API key below (Pulsarr: Settings → API Keys), then scan again."))
        else:
            want = {"pulsarr_url": app_url(pulsarr), "pulsarr_api_key": candidate["pulsarr_api_key"]}
            same = all(settings.get(k) == v for k, v in want.items())
            items.append(auto_item("connect:pulsarr", "Connections", "Pulsarr", "ok" if same else "change",
                                   f"Connected to {app_url(pulsarr)}." if same
                                   else f"Save Pulsarr's address ({app_url(pulsarr)}) and API key in Media Manager.",
                                   settings=None if same else want))

    # Radarr and Sonarr.
    categories = {}
    for kind in ("radarr", "sonarr"):
        app = usable.get(kind)
        if not app or not app["key"]:
            continue
        label, base, key = app["label"], app_url(app), app["key"]
        field, default_category = AUTO_CATEGORIES[kind]
        try:
            clients = api_call(base, key, "GET", "/api/v3/downloadclient") or []
            download_config = api_call(base, key, "GET", "/api/v3/config/downloadclient") or {}
            roots = api_call(base, key, "GET", "/api/v3/rootfolder") or []
        except Exception as exc:
            items.append(auto_item(f"{kind}:client", label, f"{label} settings", "error",
                                   f"Couldn't read {label}'s settings ({api_error_text(exc)})."))
            continue

        # The import folder Media Manager hands to it.
        pending_host = f"{quarantine_host}/Pending/{AUTO_DOWNLOADS[kind]}"
        import_root = path_inside(app["mounts"], pending_host)
        if not import_root:
            items.append(auto_item(f"{kind}:import", label, "Import folder", "manual",
                                   f"{label} can't see {pending_host}. Edit {app['name']} in Unraid and map {share_host} "
                                   "to /data."))
        else:
            want = {f"{kind}_import_root": import_root}
            same = candidate.get(f"{kind}_import_root") == import_root
            items.append(auto_item(f"{kind}:import", label, "Import folder", "ok" if same else "change",
                                   f"{label} imports checked files from {import_root}." if same
                                   else f"Tell Media Manager that {label} sees checked files at {import_root}.",
                                   settings=None if same else want))

        # Download client.
        existing = [c for c in clients if str(c.get("implementation", "")).lower() == "qbittorrent"]
        if existing:
            categories[kind] = field_value(existing[0], field) or default_category
            items.append(auto_item(f"{kind}:client", label, "Download client", "ok",
                                   f"Sends downloads to qBittorrent with the category \"{categories[kind]}\"."))
        elif not qbit or not qbit_ok:
            items.append(auto_item(f"{kind}:client", label, "Download client", "manual",
                                   "Waiting for qBittorrent's sign-in (above)."))
        else:
            categories[kind] = default_category
            host, port = qbit["address"]

            def add_client(base=base, key=key, label=label, field=field, host=host, port=port, kind=kind):
                schema = api_call(base, key, "GET", "/api/v3/downloadclient/schema") or []
                definition = next((s for s in schema if str(s.get("implementation", "")).lower() == "qbittorrent"), None)
                if not definition:
                    raise RuntimeError(f"{label} doesn't offer qBittorrent as a download client.")
                fill_fields(definition, {"host": host, "port": port, "useSsl": False,
                                         "username": candidate["qbittorrent_username"],
                                         "password": candidate["qbittorrent_password"],
                                         field: AUTO_CATEGORIES[kind][1]})
                definition.update(name="qBittorrent", enable=True, priority=1)
                api_call(base, key, "POST", "/api/v3/downloadclient", definition, timeout=60)
                return f"Added qBittorrent to {label}."
            items.append(auto_item(f"{kind}:client", label, "Download client", "change",
                                   f"Add qBittorrent ({host}:{port}) with the category \"{default_category}\".",
                                   add_client))

        # Media Manager does the importing.
        if download_config.get("enableCompletedDownloadHandling", True):
            def turn_off_cdh(base=base, key=key, label=label):
                current = api_call(base, key, "GET", "/api/v3/config/downloadclient") or {}
                current["enableCompletedDownloadHandling"] = False
                api_call(base, key, "PUT", f"/api/v3/config/downloadclient/{current.get('id', 1)}", current)
                return f"Turned off Completed Download Handling in {label}."
            items.append(auto_item(f"{kind}:cdh", label, "Completed Download Handling", "change",
                                   "Turn it off, so Media Manager checks downloads before they're imported.",
                                   turn_off_cdh))
        else:
            items.append(auto_item(f"{kind}:cdh", label, "Completed Download Handling", "ok",
                                   "Off, so Media Manager checks downloads first."))

        # Library folder.
        if roots:
            items.append(auto_item(f"{kind}:root", label, "Library folder", "ok",
                                   "Using " + ", ".join(str(r.get("path")) for r in roots[:3]) + "."))
        else:
            library_host = f"{share_host}/{AUTO_LIBRARY[kind]}"
            library_inner = path_inside(app["mounts"], library_host)
            if not library_inner:
                items.append(auto_item(f"{kind}:root", label, "Library folder", "manual",
                                       f"{label} can't see {library_host}. Map {share_host} to /data in {app['name']}."))
            else:
                mine = Path(path_inside(own_mounts, library_host))

                def add_root(base=base, key=key, label=label, inner=library_inner, mine=mine):
                    mine.mkdir(parents=True, exist_ok=True)
                    api_call(base, key, "POST", "/api/v3/rootfolder", {"path": inner})
                    return f"Set {label}'s library folder to {inner}."
                items.append(auto_item(f"{kind}:root", label, "Library folder", "change",
                                       f"Use {library_host} (seen by {label} as {library_inner}).", add_root))

    # qBittorrent categories and their folders.
    if qbit and qbit_ok:
        try:
            known = json.loads(qbit_get(candidate, "/api/v2/torrents/categories", use_cache=False) or b"{}")
            prefs = json.loads(qbit_get(candidate, "/api/v2/app/preferences") or b"{}")
        except Exception as exc:
            known, prefs = None, None
            items.append(auto_item("qbit:categories", "qBittorrent", "Categories", "error",
                                   f"Couldn't read qBittorrent's categories ({service_error_text(exc)})."))
        if known is not None:
            for kind in ("radarr", "sonarr"):
                if kind not in usable:
                    continue
                name = categories.get(kind, AUTO_CATEGORIES[kind][1])
                folder_host = f"{input_host}/{AUTO_DOWNLOADS[kind]}"
                save_path = path_inside(qbit["mounts"], folder_host)
                if not save_path:
                    items.append(auto_item(f"qbit:{kind}", "qBittorrent", f"Category \"{name}\"", "manual",
                                           f"qBittorrent can't see {folder_host}. Edit {qbit['name']} in Unraid and map "
                                           f"{share_host} (or {input_host}) into it."))
                    continue
                current = (known.get(name) or {}).get("savePath", None)
                if current is not None and clean_path(current) == save_path:
                    items.append(auto_item(f"qbit:{kind}", "qBittorrent", f"Category \"{name}\"", "ok",
                                           f"Saves to {save_path}."))
                    continue
                endpoint = "editCategory" if current is not None else "createCategory"

                def save_category(name=name, save_path=save_path, endpoint=endpoint):
                    qbit_get(candidate, f"/api/v2/torrents/{endpoint}", data={"category": name, "savePath": save_path})
                    return f"Category \"{name}\" now saves to {save_path}."
                items.append(auto_item(f"qbit:{kind}", "qBittorrent", f"Category \"{name}\"", "change",
                                       (f"Change its folder from {current} to {save_path}." if current is not None
                                        else f"Create it, saving to {save_path}."), save_category))
            if not prefs.get("auto_tmm_enabled"):
                def automatic_mode():
                    qbit_get(candidate, "/api/v2/app/setPreferences",
                             data={"json": json.dumps({"auto_tmm_enabled": True})})
                    return "qBittorrent now saves each download in its category's folder."
                items.append(auto_item("qbit:auto", "qBittorrent", "Use category folders", "change",
                                       "Switch new downloads to Automatic Torrent Management, so each one is saved "
                                       "in its category's folder.", automatic_mode))
            else:
                items.append(auto_item("qbit:auto", "qBittorrent", "Use category folders", "ok",
                                       "New downloads are saved in their category's folder."))

    # Prowlarr hands its indexers to Radarr and Sonarr. (Adding indexers is up to you.)
    prowlarr = usable.get("prowlarr")
    if prowlarr and prowlarr["key"]:
        base, key = app_url(prowlarr), prowlarr["key"]
        try:
            linked = api_call(base, key, "GET", "/api/v1/applications") or []
        except Exception as exc:
            linked = None
            items.append(auto_item("prowlarr:apps", "Prowlarr", "Apps", "error",
                                   f"Couldn't read Prowlarr's apps ({api_error_text(exc)})."))
        for kind in ("radarr", "sonarr"):
            app = usable.get(kind)
            if linked is None or not app or not app["key"]:
                continue
            label = app["label"]
            if any(str(a.get("implementation", "")).lower() == kind for a in linked):
                items.append(auto_item(f"prowlarr:{kind}", "Prowlarr", f"Send indexers to {label}", "ok",
                                       f"Prowlarr already sends its indexers to {label}."))
                continue

            def link_app(kind=kind, label=label, app=app):
                schema = api_call(base, key, "GET", "/api/v1/applications/schema") or []
                definition = next((s for s in schema if str(s.get("implementation", "")).lower() == kind), None)
                if not definition:
                    raise RuntimeError(f"Prowlarr doesn't offer {label} as an app.")
                fill_fields(definition, {"prowlarrUrl": base, "baseUrl": app_url(app), "apiKey": app["key"]})
                definition.update(name=label, syncLevel="fullSync")
                api_call(base, key, "POST", "/api/v1/applications", definition, timeout=60)
                return f"Prowlarr now sends its indexers to {label}."
            items.append(auto_item(f"prowlarr:{kind}", "Prowlarr", f"Send indexers to {label}", "change",
                                   f"Connect Prowlarr to {label}, so the indexers you add in Prowlarr show up there.",
                                   link_app))

    return finish_plan(items, apps)


def finish_plan(items, apps):
    return {"items": items, "apps": sorted(apps)}


def public_plan(plan):
    items = [{k: v for k, v in item.items() if not k.startswith("_")} for item in plan["items"]]
    counts = {state: sum(item["state"] == state for item in items) for state in ("ok", "change", "manual", "error")}
    return {"ok": True, "items": items, "counts": counts}


def autosetup_scan(extra=None):
    with CONFIG_LOCK:
        settings = dict(CONFIG)
    try:
        return public_plan(plan_setup(settings, extra))
    except Exception as exc:
        return {"ok": False, "message": "Automatic setup needs the Docker socket. "
                f"({docker_connection_message(exc) if isinstance(exc, OSError) else service_error_text(exc)})"}


def autosetup_apply(extra, chosen):
    """Apply the chosen changes: settings first, then each app in order."""
    with CONFIG_LOCK:
        settings = dict(CONFIG)
    plan = plan_setup(settings, extra)
    chosen = set(chosen or [])
    todo = [item for item in plan["items"] if item["state"] == "change" and item["id"] in chosen]
    results = []
    updates = {}
    for item in todo:
        if item["_settings"]:
            updates.update(item["_settings"])
    if updates:
        persist_settings(updates)
        log(f"AUTO SETUP: Saved {', '.join(sorted(k for k in updates if k not in SECRET_FIELDS)) or 'keys'}.")
    for item in todo:
        if item["_settings"]:
            results.append({"id": item["id"], "ok": True, "message": f"{item['title']}: saved."})
        if item["_action"]:
            try:
                message = item["_action"]()
                log(f"AUTO SETUP: {message}")
                results.append({"id": item["id"], "ok": True, "message": message})
            except Exception as exc:
                message = f"{item['title']}: {api_error_text(exc)}"
                log(f"ERROR AUTO SETUP: {message}")
                results.append({"id": item["id"], "ok": False, "message": message})
    after = autosetup_scan(extra)
    after["results"] = results
    return after


# ---- controls: pause, resume, remove, search, retry, Plex scan ----
#
# The page only sends an item's key and the action's name. What the key
# points at (torrent hash, Radarr/Sonarr queue ids, import signature) is
# looked up here, from the last time the downloads were listed.

ACTION_LOCK = threading.Lock()
ACTION_TARGETS = {}
PAUSED_STATES = {"pausedDL", "stoppedDL", "pausedUP", "stoppedUP"}
RETRYABLE_IMPORTS = ("PENDING", "QUEUED", "RETRY", "BLOCKED")


def download_actions(described, item, mm, settings):
    stages = described["stages"]
    actions = []
    if item and item["client_kind"] and stages.get("downloading") != "done":
        actions.append("resume" if item["client_state"] in PAUSED_STATES else "pause")
    if item and item["queue_ids"] and item["app"] and stages.get("imported") != "done":
        actions += ["remove_retry", "remove"]
    if mm and mm.get("signature") and mm.get("import_state") in RETRYABLE_IMPORTS:
        actions.append("retry_import")
    if stages.get("plex") in ("current", "warning"):
        actions.append("plex_scan")
    return actions


def register_download(described, item, mm, settings):
    described["actions"] = download_actions(described, item, mm, settings)
    target = {
        "title": described["title"] or described["release"] or "this download",
        "actions": described["actions"], "app": described["app"],
        "client_kind": item["client_kind"] if item else "",
        "client_id": item["client_id"] if item else "",
        "queue_ids": list(item["queue_ids"]) if item else [],
        "signature": (mm or {}).get("signature") or "",
        "history_key": described["key"],
    }
    with ACTION_LOCK:
        ACTION_TARGETS[described["key"]] = target


def register_request(entry):
    ids = entry.pop("search_ids", [])
    approval_id = entry.pop("approval_id", None)
    if approval_id is not None:
        entry["actions"] = ["approve", "reject"]
    else:
        entry["actions"] = ["search"] if ids else []
    with ACTION_LOCK:
        ACTION_TARGETS[entry["key"]] = {"title": entry["title"], "actions": entry["actions"],
                                        "app": entry["app"], "search_ids": ids, "approval_id": approval_id}


def arr_request(settings, app, method, path, body=None):
    prefix = app.lower()
    base, key = settings.get(f"{prefix}_url"), settings.get(f"{prefix}_api_key")
    if not base or not key:
        raise SetupMissing(f"{app} isn't set up yet.")
    request = urllib.request.Request(
        base + path, method=method,
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        headers={"X-Api-Key": key, "Content-Type": "application/json", "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.read()


def qbit_toggle(settings, torrent_hash, action):
    """qBittorrent 5 calls it stop/start; older versions pause/resume."""
    new, old = {"pause": ("stop", "pause"), "resume": ("start", "resume")}[action]
    try:
        qbit_get(settings, f"/api/v2/torrents/{new}", data={"hashes": torrent_hash})
    except HTTPError as exc:
        if exc.code != 404:
            raise
        qbit_get(settings, f"/api/v2/torrents/{old}", data={"hashes": torrent_hash})


def arr_remove(settings, app, queue_ids, search_again):
    """Remove from the queue and the download client, and blocklist the release
    so it isn't grabbed again. With search_again, look for a different one."""
    query = f"removeFromClient=true&blocklist=true&skipRedownload={'false' if search_again else 'true'}"
    removed = False
    for queue_id in queue_ids:
        try:
            arr_request(settings, app, "DELETE", f"/api/v3/queue/{int(queue_id)}?{query}")
            removed = True
        except HTTPError as exc:
            if exc.code != 404:  # already gone with the rest of a season pack
                raise
    if not removed:
        raise ValueError(f"{app} no longer has this download in its queue.")


def arr_search(settings, app, ids):
    body = ({"name": "MoviesSearch", "movieIds": ids} if app == "Radarr"
            else {"name": "EpisodeSearch", "episodeIds": ids})
    arr_request(settings, app, "POST", "/api/v3/command", body)


def plex_scan(settings, app):
    if not plex_enabled(settings):
        raise SetupMissing("Plex isn't set up yet.")
    wanted = {"Radarr": "movie", "Sonarr": "show"}.get(app)
    sections = plex_get(settings, "/library/sections").get("MediaContainer", {}).get("Directory", [])
    scanned = 0
    for section in sections:
        if section.get("key") is not None and (wanted is None or section.get("type") == wanted):
            plex_get(settings, f"/library/sections/{quote(str(section['key']))}/refresh")
            scanned += 1
    if not scanned:
        raise ValueError("Plex has no matching library to scan.")
    return scanned


def run_action(settings, action, key):
    """Do one control action; returns a short message for the page and the log."""
    if not isinstance(action, str) or not isinstance(key, str) or not key:
        raise ValueError("Choose a download and an action.")
    with ACTION_LOCK:
        target = ACTION_TARGETS.get(key)
    if target is None:
        build_downloads(settings, with_requests=True)
        with ACTION_LOCK:
            target = ACTION_TARGETS.get(key)
    if target is None:
        raise ValueError("That item isn't listed any more. The page will refresh.")
    if action not in target["actions"]:
        raise ValueError("That isn't available for this item right now. The page will refresh.")
    title, app = target["title"], target["app"]

    if action in ("pause", "resume"):
        client_control(settings, target["client_kind"], target["client_id"], action)
        message = f"{'Paused' if action == 'pause' else 'Resumed'} {title} in {target['client_kind']}."
    elif action == "remove_retry":
        arr_remove(settings, app, target["queue_ids"], search_again=True)
        message = f"Removed {title} and blocked that release. {app} is searching for another one."
    elif action == "remove":
        arr_remove(settings, app, target["queue_ids"], search_again=False)
        message = f"Removed {title} from {app} and qBittorrent. That release won't be grabbed again."
    elif action == "search":
        arr_search(settings, app, target["search_ids"])
        message = f"Asked {app} to search for {title} now."
    elif action in ("approve", "reject"):
        pulsarr_decide(settings, target["approval_id"], action == "approve")
        message = (f"Approved {title} in Pulsarr. It's being sent to {app}." if action == "approve"
                   else f"Rejected {title} in Pulsarr.")
    elif action == "retry_import":
        with DB_LOCK:
            db.execute("UPDATE imports SET last_attempt=0 WHERE signature=?", (target["signature"],))
            db.commit()
        message = f"Retrying the import of {title} on the next check."
    elif action == "plex_scan":
        asked = media_scan(settings, app)
        history = load_history().get(target["history_key"])
        if history:
            # Look for it again about a minute from now.
            history["plex_checked_at"] = time.time() - PLEX_CHECK_SECONDS + 60
            save_history(history)
        message = f"Asked {' and '.join(asked)} to scan for {title}."
    else:
        raise ValueError("Unknown action.")
    with ACTION_LOCK:
        ACTION_TARGETS.pop(key, None)
    log(f"ACTION: {message}")
    return message


def process_pending_imports():

    with DB_LOCK:
        rows = db.execute(
            """
            SELECT
                signature,
                category,
                job,
                destination,
                state,
                attempts,
                last_attempt
            FROM imports
            WHERE state != 'IMPORTED'
            """
        ).fetchall()

    now = time.time()
    failures = {}
    accepted = set()

    for (
        signature,
        category,
        job,
        dest_text,
        state,
        attempts,
        last_attempt
    ) in rows:

        destination = Path(dest_text)

        # If Radarr/Sonarr successfully moved
        # the staged file into the final library,
        # the Pending job folder disappears.
        if not destination.exists():
            with DB_LOCK:
                db.execute(
                    """
                    UPDATE imports
                    SET state='IMPORTED', imported_at=?
                    WHERE signature=?
                    """,
                    (time.time(), signature)
                )
                db.execute(
                    """
                    UPDATE jobs
                    SET result='IMPORTED'
                    WHERE signature=?
                    """,
                    (signature,)
                )
                db.commit()

            log(
                f"IMPORT COMPLETE: {job}"
            )

            continue

        files = [
            p for p
            in destination.rglob("*")
            if p.is_file()
        ]

        if not files:

            try:
                destination.rmdir()
            except OSError:
                pass

            with DB_LOCK:
                db.execute(
                    """
                    UPDATE imports
                    SET state='IMPORTED', imported_at=?
                    WHERE signature=?
                    """,
                    (time.time(), signature)
                )
                db.execute(
                    """
                    UPDATE jobs
                    SET result='IMPORTED'
                    WHERE signature=?
                    """,
                    (signature,)
                )
                db.commit()

            log(
                f"IMPORT COMPLETE: {job}"
            )

            continue

        if now - last_attempt < retry_delay(state, attempts):
            continue

        app = import_app(category)

        if state == "BLOCKED":
            have = already_in_library(category, job)
            if have:
                note = f"{have} from another download, so this copy wasn't needed and was deleted."
                try:
                    pending_root = (QUARANTINE / "Pending").resolve()
                    if pending_root not in destination.resolve().parents:
                        raise OSError("not inside the Pending folder")
                    shutil.rmtree(destination)
                except OSError as exc:
                    note = (f"{have} from another download. The leftover copy couldn't be deleted ({exc}); "
                            f"it's still in {destination}.")
                with DB_LOCK:
                    db.execute(
                        "UPDATE imports SET state='IMPORTED', imported_at=?, last_attempt=?, note=? WHERE signature=?",
                        (now, now, note, signature),
                    )
                    db.execute("UPDATE jobs SET result='IMPORTED' WHERE signature=?", (signature,))
                    db.commit()
                log(f"IMPORT COMPLETE: {job}: {note}")
                continue

        if state in ("QUEUED", "BLOCKED"):
            # The app accepted earlier requests but files are still here:
            # ask it why before sending the same request again.
            rejections = arr_rejections(category, destination)
            if rejections and all(rejections.values()):
                note = blocked_note(app, rejections)
                with DB_LOCK:
                    db.execute(
                        "UPDATE imports SET state='BLOCKED', last_attempt=?, note=? WHERE signature=?",
                        (now, note, signature),
                    )
                    db.commit()
                if state != "BLOCKED":
                    log(f"IMPORT BLOCKED {job}: {note}. Checking again every hour.")
                continue
            if state == "BLOCKED":
                log(f"IMPORT UNBLOCKED {job}: {app} will now import it.")
        problem = failures.get(app)
        if problem and problem["skip"]:
            # The app is not answering; don't wait on it again this round.
            problem["count"] += 1
            with DB_LOCK:
                db.execute(
                    "UPDATE imports SET state='RETRY', last_attempt=?, last_error=? WHERE signature=?",
                    (now, problem["reason"], signature),
                )
                db.commit()
            continue

        try:
            trigger_arr_import(category, destination)
            accepted.add(app)
            with DB_LOCK:
                db.execute(
                    """
                    UPDATE imports
                    SET state='QUEUED', attempts=attempts+1, last_attempt=?, last_error=NULL, note=?
                    WHERE signature=?
                    """,
                    (
                        now,
                        f"{app} accepted the import but hasn't moved the files yet. If this doesn't clear, "
                        f"check {app}'s log (System → Logs)." if attempts >= 2 else None,
                        signature,
                    ),
                )
                db.commit()

        except Exception as exc:
            reason = f"{app}: {import_error_text(exc)}"
            with DB_LOCK:
                db.execute(
                    """
                    UPDATE imports
                    SET state='RETRY', attempts=attempts+1, last_attempt=?, last_error=?
                    WHERE signature=?
                    """,
                    (now, reason, signature),
                )
                db.commit()
            problem = failures.setdefault(app, {"reason": reason, "count": 0, "skip": False})
            problem["count"] += 1
            if app_not_answering(exc):
                problem["skip"] = True

    log_import_round(failures, accepted, now)
    update_blocked_problem()


# ---- still downloading? ----
#
# Files that stop changing for a couple of minutes aren't always finished:
# a stalled or slow torrent (especially with pre-allocated files) looks
# exactly the same. So before checking anything, ask the download clients
# what they're still working on.

# ---------------------------------------------------------------------------
# Discs: rip with MakeMKV, encode with HandBrake, then hand the result to the
# normal check-and-import pipeline. Both tools run inside their own
# containers; Media Manager drives them with `docker exec`.
# ---------------------------------------------------------------------------

MAKEMKVCON = "/opt/makemkv/bin/makemkvcon"
HANDBRAKECLI = "HandBrakeCLI"
DISC_TICK_SECONDS = 5
DISC_DRIVE_POLL_SECONDS = 15
DISC_LOCK = threading.RLock()
DISC_JOBS_FILE = STATE / "discs.json"
DISC = {"state": "off", "message": "", "label": "", "device": "", "drive": None, "titles": [],
        "kind": "movie", "pick": [], "look_alikes": 0, "discdb": "", "suggestions": [], "checked": 0.0}
DISC_JOBS = []
DISC_MATCHES = {}        # opaque key -> Radarr/Sonarr lookup record; ids never go to the page
DISCDB_CACHE = {}
DISC_READ_THREAD = {"thread": None}
DISC_LABEL_NOISE = {"disc", "disk", "d1", "d2", "d3", "d4", "bluray", "blu", "ray", "bd", "bd25", "bd50", "4k",
                    "uhd", "us", "usa", "uk", "ws", "fs", "dvd", "region", "r1", "r2", "a", "b", "the_movie"}


def disc_settings():
    with CONFIG_LOCK:
        return dict(CONFIG)


# --- Docker helpers -------------------------------------------------------

def docker_exec(container, cmd, user="", env=None, timeout=30, detach=False, max_bytes=8 * 1024 * 1024):
    """Run a command in a container. Returns (exit code, stdout) or, detached, None."""
    body = {"AttachStdout": not detach, "AttachStderr": not detach, "Tty": False, "Cmd": cmd}
    if user:
        body["User"] = user
    if env:
        body["Env"] = [f"{key}={value}" for key, value in env.items()]
    created = docker_request("POST", f"/containers/{quote(container, safe='')}/exec", body, timeout=10)
    exec_id = quote(json.loads(created.decode("utf-8"))["Id"], safe="")
    output = docker_request("POST", f"/exec/{exec_id}/start", {"Detach": detach, "Tty": False},
                            timeout=timeout, max_bytes=max_bytes)
    if detach:
        return None
    info = json.loads(docker_request("GET", f"/exec/{exec_id}/json").decode("utf-8"))
    return info.get("ExitCode"), docker_stdout(output, "utf-8")


def container_info(name):
    return json.loads(docker_request("GET", f"/containers/{quote(name, safe='')}/json").decode("utf-8"))


def container_mounts(info):
    return [(m.get("Source", ""), m.get("Destination", "")) for m in info.get("Mounts") or []
            if m.get("Source") and m.get("Destination")]


def own_mounts():
    return container_mounts(container_info(socket.gethostname()))


def path_to_host(mounts, path):
    """A path inside a container, as it is on the server."""
    path = str(path)
    best = None
    for source, dest in mounts:
        if path == dest or path.startswith(dest.rstrip("/") + "/"):
            if best is None or len(dest) > len(best[1]):
                best = (source, dest)
    if not best:
        return None
    return best[0].rstrip("/") + path[len(best[1].rstrip("/")):]


def path_in_container(mounts, host_path):
    """A server path, as a container sees it (None if it isn't mounted)."""
    host_path = str(host_path)
    best = None
    for source, dest in mounts:
        if host_path == source or host_path.startswith(source.rstrip("/") + "/"):
            if best is None or len(source) > len(best[0]):
                best = (source, dest)
    if not best:
        return None
    return best[1].rstrip("/") + host_path[len(best[0].rstrip("/")):]


def find_disc_container(setting, word):
    """The named container, or the first whose image or name mentions the tool."""
    records = docker_container_records()
    if setting:
        return next((item for item in records if item["name"] == setting), None)
    for item in records:
        if word in item.get("image", "").lower() or word in item["name"].lower():
            return item
    return None


def exec_user(info):
    """Run as the container's own app user, so files belong to it and it can use the drive."""
    env = dict(entry.split("=", 1) for entry in (info.get("Config") or {}).get("Env") or [] if "=" in entry)
    if "USER_ID" in env:
        return "app"   # jlesage-style images create "app" with the drive's group added
    if env.get("PUID"):
        return f"{env['PUID']}:{env.get('PGID', env['PUID'])}"
    return ""


# --- Reading discs --------------------------------------------------------

def parse_makemkv(text):
    """Pull drives and titles out of `makemkvcon -r info` output."""
    drives, titles, messages = [], {}, []
    for line in text.splitlines():
        kind, _, rest = line.partition(":")
        try:
            fields = next(csv.reader([rest]))
        except Exception:
            continue
        if kind == "DRV" and len(fields) >= 7:
            index, visible = int(fields[0]), int(fields[1])
            if fields[4] or fields[6]:
                drives.append({"index": index, "has_disc": visible == 2, "drive": fields[4],
                               "label": fields[5], "device": fields[6]})
        elif kind == "TINFO" and len(fields) >= 4:
            title = titles.setdefault(int(fields[0]), {"index": int(fields[0])})
            title[int(fields[1])] = fields[3]
        elif kind == "SINFO" and len(fields) >= 5:
            title = titles.setdefault(int(fields[0]), {"index": int(fields[0])})
            if fields[1] == "0" and fields[2] == "19":
                title["resolution"] = fields[4]
        elif kind == "MSG" and len(fields) >= 4:
            messages.append(fields[3])
    result = []
    for index in sorted(titles):
        raw = titles[index]
        result.append({
            "index": index,
            "name": raw.get(2, ""),
            "chapters": int(raw.get(8) or 0),
            "seconds": clock_seconds(raw.get(9, "")) or 0,
            "size": int(raw.get(11) or 0),
            "size_text": raw.get(10, ""),
            "playlist": raw.get(16, ""),
            "segments": raw.get(26, ""),
            "file": raw.get(27, ""),
            "resolution": raw.get("resolution", ""),
        })
    return drives, result, messages


def title_height(title):
    try:
        return int(str(title.get("resolution", "")).lower().split("x")[1])
    except (IndexError, ValueError):
        return 0


def quality_name(title):
    height = title_height(title)
    if height >= 2000:
        return "Bluray-2160p"
    if height >= 1000:
        return "Bluray-1080p"
    if height >= 700:
        return "Bluray-720p"
    return "DVD"


def pick_titles(titles):
    """Choose what to rip: (kind guess, title indexes, number of look-alike titles)."""
    if not titles:
        return "movie", [], 0
    # A "play all" title is roughly the sum of the episodes; leave it out.
    longest = max(titles, key=lambda t: t["seconds"])
    others = [t for t in titles if t is not longest and t["seconds"] >= 15 * 60]
    total = sum(t["seconds"] for t in others)
    if len(others) >= 2 and abs(total - longest["seconds"]) <= longest["seconds"] * 0.03:
        titles = [t for t in titles if t is not longest]
        longest = max(titles, key=lambda t: t["seconds"])
    if longest["seconds"] >= 75 * 60:
        look_alikes = [t for t in titles if abs(t["seconds"] - longest["seconds"]) <= 60
                       and (not longest["size"] or abs(t["size"] - longest["size"]) <= longest["size"] * 0.03)]
        if len(look_alikes) == 1:
            return "movie", [longest["index"]], 0
        return "movie", [], len(look_alikes)
    episodes = [t for t in titles if 15 * 60 <= t["seconds"] <= 75 * 60]
    if len(episodes) >= 2:
        middle = sorted(t["seconds"] for t in episodes)[len(episodes) // 2]
        episodes = [t for t in episodes if abs(t["seconds"] - middle) <= middle * 0.25]
        return "tv", [t["index"] for t in episodes], 0
    return "movie", [longest["index"]], 0


def label_search_term(label):
    words = re.split(r"[\s_.\-]+", label.lower())
    words = [w for w in words if w and w not in DISC_LABEL_NOISE and not re.fullmatch(r"d(isc)?\d+", w)]
    return " ".join(words).strip()


def tv_label(label):
    """'THE_OFFICE_S1_D2' -> ('the office', 1, 2); season and disc are None when the name doesn't say."""
    words = [w for w in re.split(r"[\s_.\-]+", label.lower()) if w]
    show, season, disc = [], None, None
    i = 0
    while i < len(words):
        word, after = words[i], words[i + 1] if i + 1 < len(words) else ""
        found = re.fullmatch(r"s(\d{1,2})(?:d(\d{1,2}))?", word) or re.fullmatch(r"season(\d{1,2})", word)
        if found:
            season = int(found.group(1))
            if found.re.groups > 1 and found.group(2):
                disc = int(found.group(2))
        elif word == "season" and after.isdigit():
            season, i = int(after), i + 1
        elif re.fullmatch(r"d(?:isc|isk)?(\d{1,2})", word):
            disc = int(re.sub(r"\D", "", word))
        elif word in ("disc", "disk", "d") and after.isdigit():
            disc, i = int(after), i + 1
        elif word not in DISC_LABEL_NOISE or word in ("us", "uk", "usa"):
            show.append(word)   # keep the country: The Office (US) and The Office (UK) are different shows
        i += 1
    return " ".join(show), season, disc


def episodes_in_job(job, season):
    numbers = []
    for item in job.get("files", []):
        found = re.search(r" - S(\d+)E(\d+) ", item.get("name", ""))
        if found and int(found.group(1)) == season:
            numbers.append(int(found.group(2)))
    return numbers


def makemkv_drives(container, user):
    code, text = docker_exec(container, [MAKEMKVCON, "-r", "info", "disc:9999"],
                             user=user, env={"HOME": "/config"}, timeout=60)
    drives, _, messages = parse_makemkv(text)
    return drives, messages


def read_disc_titles(container, user, drive_index):
    keep = r"^(TINFO:[0-9]+,(2|8|9|10|11|16|26|27),|SINFO:[0-9]+,0,19,|MSG:|DRV:)"
    code, text = docker_exec(
        container,
        ["sh", "-c", f'{MAKEMKVCON} -r info disc:{int(drive_index)} 2>&1 | grep -E "{keep}"'],
        user=user, env={"HOME": "/config"}, timeout=900)
    return parse_makemkv(text)


# --- TheDiscDB ------------------------------------------------------------

DISCDB_API = "https://api.github.com/repos/TheDiscDb/data/contents/data"
DISCDB_RAW = "https://raw.githubusercontent.com/TheDiscDb/data/main/data"


def discdb_folder(title, year):
    name = "".join(c for c in title if c not in '\\/:*?"<>|').strip()
    return f"{name} ({year})"


def discdb_get(url):
    request = urllib.request.Request(url, headers={"User-Agent": "MediaManager", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=15) as response:
        return response.read(4 * 1024 * 1024).decode("utf-8", "replace")


def parse_discdb_summary(text):
    entries = []
    for block in re.split(r"\n\s*\n", text.strip()):
        entry = {}
        for line in block.splitlines():
            key, _, value = line.partition(":")
            entry[key.strip()] = value.strip()
        if entry:
            entries.append(entry)
    return entries


def discdb_main_movies(title, year):
    """Every main-movie segment map TheDiscDB lists for this movie, across its releases."""
    folder = discdb_folder(title, year)
    if folder in DISCDB_CACHE:
        return DISCDB_CACHE[folder]
    found = []
    base = f"{DISCDB_API}/movie/{quote(folder)}"
    for release in json.loads(discdb_get(base)):
        if release.get("type") != "dir":
            continue
        for item in json.loads(discdb_get(f"{base}/{quote(release['name'])}")):
            if not item.get("name", "").endswith("-summary.txt"):
                continue
            text = discdb_get(f"{DISCDB_RAW}/movie/{quote(folder)}/{quote(release['name'])}/{quote(item['name'])}")
            for entry in parse_discdb_summary(text):
                if entry.get("Type") == "MainMovie" and entry.get("Segment Map"):
                    found.append({"segments": entry["Segment Map"], "seconds": clock_seconds(entry.get("Duration", "")) or 0,
                                  "release": release["name"]})
    DISCDB_CACHE[folder] = found
    return found


def discdb_pick(titles, title, year):
    """The one title whose segment order matches TheDiscDB's main movie, or None."""
    known = {entry["segments"] for entry in discdb_main_movies(title, year)}
    matches = [t for t in titles if t["segments"] and t["segments"] in known]
    return matches[0] if len(matches) == 1 else None


def discdb_series_discs(title, year):
    """Every disc TheDiscDB lists for this show, with the episodes on it."""
    name = re.sub(r"\s*\((us|uk|\d{4})\)$", "", title, flags=re.I)   # Sonarr's "The Office (US)"
    folder = discdb_folder(name, year)
    cached = DISCDB_CACHE.get(("series", folder))
    if cached is not None:
        return cached
    found = []
    base = f"{DISCDB_API}/series/{quote(folder)}"
    try:
        releases = json.loads(discdb_get(base))
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        releases = []           # TheDiscDB doesn't list the show
    for release in releases:
        if release.get("type") != "dir":
            continue
        for item in json.loads(discdb_get(f"{base}/{quote(release['name'])}")):
            if not item.get("name", "").endswith("-summary.txt"):
                continue
            text = discdb_get(f"{DISCDB_RAW}/series/{quote(folder)}/{quote(release['name'])}/{quote(item['name'])}")
            episodes = []
            for entry in parse_discdb_summary(text):
                if entry.get("Type") == "Episode" and entry.get("Season", "").isdigit() and entry.get("Episode", "").isdigit():
                    episodes.append({"playlist": entry.get("Source file name", ""), "segments": entry.get("Segment Map", ""),
                                     "seconds": clock_seconds(entry.get("Duration", "")) or 0,
                                     "season": int(entry["Season"]), "episode": int(entry["Episode"])})
            if episodes:
                found.append({"release": release["name"], "disc": item["name"], "episodes": episodes})
    DISCDB_CACHE[("series", folder)] = found
    return found


def discdb_episodes(titles, title, year):
    """{title index: [season, episode]} when exactly one way of reading the disc fits TheDiscDB, else {}.

    A TheDiscDB disc fits when each of its episodes is exactly one title here with the same
    playlist, segment map and length. The same disc in two releases gives the same answer.
    """
    answers = []
    for disc in discdb_series_discs(title, year):
        mapping = {}
        for episode in disc["episodes"]:
            same = [t for t in titles if t["playlist"] == episode["playlist"] and t["segments"] == episode["segments"]
                    and abs(t["seconds"] - episode["seconds"]) <= 2]
            if len(same) != 1 or same[0]["index"] in mapping:
                break
            mapping[same[0]["index"]] = [episode["season"], episode["episode"]]
        else:
            if mapping not in answers:
                answers.append(mapping)
    return answers[0] if len(answers) == 1 else {}


# --- Identifying ----------------------------------------------------------

def disc_lookup(settings, term, kind):
    """Search Radarr or Sonarr; each result gets an opaque key for the page."""
    app = "Radarr" if kind == "movie" else "Sonarr"
    path = "/api/v3/movie/lookup" if kind == "movie" else "/api/v3/series/lookup"
    records = json.loads(arr_request(settings, app, "GET", f"{path}?term={quote(term)}").decode("utf-8"))
    results = []
    with DISC_LOCK:
        for record in records[:8]:
            key = secrets.token_urlsafe(9)
            DISC_MATCHES[key] = {"kind": kind, "record": record}
            results.append({"key": key, "kind": kind, "title": record.get("title", ""), "year": record.get("year") or "",
                            "in_library": bool(record.get("id"))})
        while len(DISC_MATCHES) > 200:
            DISC_MATCHES.pop(next(iter(DISC_MATCHES)))
    return results


TITLE_SMALL_WORDS = {"the", "a", "an", "of", "and", "in", "on", "to", "for", "at"}


def abbreviation_tail(term):
    """'fb the secrets of dumbledore' -> 'the secrets of dumbledore' (labels often shorten a series name)."""
    words = term.split()
    if len(words) >= 3 and re.fullmatch(r"[a-z]{2,5}", words[0]):
        return " ".join(words[1:])
    return ""


def initials_match(letters, words):
    """True when letters are the initials of words in order; small words like 'the' may be left out."""
    if not words:
        return not letters
    first, rest = words[0], words[1:]
    if letters and letters[0] == first[0] and initials_match(letters[1:], rest):
        return True
    return first in TITLE_SMALL_WORDS and initials_match(letters, rest)


def expands_abbreviation(term, title):
    """'fb the secrets of dumbledore' names 'Fantastic Beasts: The Secrets of Dumbledore'."""
    tail = abbreviation_tail(term).split()
    words = re.sub(r"[^a-z0-9]+", " ", str(title).lower()).split()
    lead = words[:len(words) - len(tail)]
    return bool(tail and lead and words[-len(tail):] == tail and initials_match(term.split()[0], lead))


def most_used(items, field):
    counts = {}
    for item in items:
        if item.get(field) is not None:
            counts[item[field]] = counts.get(item[field], 0) + 1
    return max(counts, key=counts.get) if counts else None


def ensure_in_library(settings, match):
    """Radarr/Sonarr only import things they already know; add it (without searching) if needed."""
    record = dict(match["record"])
    if record.get("id"):
        return record
    movie = match["kind"] == "movie"
    app = "Radarr" if movie else "Sonarr"
    library = json.loads(arr_request(settings, app, "GET", "/api/v3/movie" if movie else "/api/v3/series").decode("utf-8"))
    profiles = json.loads(arr_request(settings, app, "GET", "/api/v3/qualityprofile").decode("utf-8"))
    roots = json.loads(arr_request(settings, app, "GET", "/api/v3/rootfolder").decode("utf-8"))
    if not profiles or not roots:
        raise RuntimeError(f"{app} needs a quality profile and a root folder before it can add {record.get('title')}.")
    record["qualityProfileId"] = most_used(library, "qualityProfileId") or profiles[0]["id"]
    record["rootFolderPath"] = most_used(library, "rootFolderPath") if movie else None
    if not record["rootFolderPath"]:
        record["rootFolderPath"] = roots[0]["path"]
    record["monitored"] = True
    if movie:
        record["addOptions"] = {"searchForMovie": False}
    else:
        record["seasonFolder"] = True
        record["addOptions"] = {"searchForMissingEpisodes": False, "monitor": "none"}
    added = json.loads(arr_request(settings, app, "POST", "/api/v3/movie" if movie else "/api/v3/series", record).decode("utf-8"))
    log(f"DISCS: Added {record.get('title')} to {app} so the rip can be imported.")
    return added


def disc_file_name(text):
    return "".join(c for c in text if c not in '\\/:*?"<>|').strip().rstrip(".")[:150] or "Disc"


# --- Jobs -----------------------------------------------------------------

def save_disc_jobs():
    with DISC_LOCK:
        data = json.dumps(DISC_JOBS, indent=1)
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=".discs-", suffix=".tmp", dir=STATE)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data)
        os.replace(temp_name, DISC_JOBS_FILE)
    except OSError as exc:
        log(f"DISCS: Couldn't save the disc jobs: {exc}")


def load_disc_jobs():
    try:
        jobs = json.loads(DISC_JOBS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(jobs, list):
        with DISC_LOCK:
            DISC_JOBS[:] = [job for job in jobs if isinstance(job, dict) and job.get("id")]


load_disc_jobs()

ACTIVE_DISC_STATES = ("waiting", "ripping", "ripped", "encoding", "encoded")


def disc_job_update(job, **changes):
    with DISC_LOCK:
        job.update(changes, updated=time.time())
    save_disc_jobs()


def start_step(job, container, user, cmd, name):
    """Start a long command detached; its output and exit code go to files in the container's /tmp."""
    tag = f"mm-{job['id']}-{name}"
    script = (f'{" ".join(shell_quote(part) for part in cmd)} > /tmp/{tag}.log 2>&1 & '
              f'echo $! > /tmp/{tag}.pid; wait $!; echo $? > /tmp/{tag}.exit')
    docker_exec(container, ["sh", "-c", script], user=user, env={"HOME": "/config"}, detach=True)
    job["step"] = {"container": container, "user": user, "tag": tag, "started": time.time()}


def shell_quote(text):
    return "'" + str(text).replace("'", "'\\''") + "'"


def poll_step(job):
    """(finished, exit code, last output) for the job's running command."""
    step = job["step"]
    tag = step["tag"]
    code, text = docker_exec(step["container"], ["sh", "-c",
        f'echo "EXIT=$(cat /tmp/{tag}.exit 2>/dev/null)"; [ -f /tmp/{tag}.log ] && echo LOG=yes || echo LOG=no; '
        f'tail -c 4000 /tmp/{tag}.log 2>/dev/null'], user=step["user"], timeout=20)
    lines = text.split("\n", 2)
    exit_text = lines[0].partition("=")[2].strip() if lines else ""
    has_log = len(lines) > 1 and lines[1].strip() == "LOG=yes"
    tail = lines[2] if len(lines) > 2 else ""
    if exit_text:
        return True, int(exit_text) if exit_text.lstrip("-").isdigit() else 1, tail
    if not has_log and time.time() - step["started"] > 60:
        return True, -1, "The container restarted, so the step was lost."
    return False, None, tail


def stop_step(job):
    step = job.get("step")
    if not step:
        return
    tag = step["tag"]
    try:
        docker_exec(step["container"], ["sh", "-c", f"kill $(cat /tmp/{tag}.pid) 2>/dev/null"], user=step["user"], timeout=10)
    except Exception:
        pass


def makemkv_progress(text):
    values = re.findall(r"PRGV:(\d+),(\d+),(\d+)", text)
    if not values:
        return None
    current, total, maximum = (int(v) for v in values[-1])
    return min(100.0, total * 100.0 / maximum) if maximum else None


def makemkv_error(text):
    messages = re.findall(r'MSG:\d+,\d+,\d+,"([^"]*)"', text)
    useful = [m for m in messages if "fail" in m.lower() or "error" in m.lower()]
    return (useful or messages or ["MakeMKV stopped without saying why."])[-1][:200]


def handbrake_progress(text):
    values = re.findall(r"Encoding: task \d+ of \d+, ([\d.]+) %", text)
    return float(values[-1]) if values else None


def handbrake_eta(text):
    values = re.findall(r"ETA (\d+)h(\d+)m(\d+)s", text)
    if not values:
        return 0
    h, m, s = (int(v) for v in values[-1])
    return h * 3600 + m * 60 + s


def disc_tools(settings):
    """Find both containers and how to reach each one's files. Raises with a plain reason."""
    makemkv = find_disc_container(settings["makemkv_container"], "makemkv")
    if not makemkv:
        raise RuntimeError("No MakeMKV container found. Install one, or choose it on the Disc ripping page.")
    if not makemkv["running"]:
        raise RuntimeError(f"{makemkv['name']} isn't running.")
    tools = {"makemkv": makemkv["name"], "makemkv_info": container_info(makemkv["id"])}
    tools["makemkv_user"] = exec_user(tools["makemkv_info"])
    if settings["disc_encode"]:
        handbrake = find_disc_container(settings["handbrake_container"], "handbrake")
        if not handbrake:
            raise RuntimeError("No HandBrake container found. Install one, choose it on the Disc ripping page, "
                               "or turn off encoding.")
        if not handbrake["running"]:
            raise RuntimeError(f"{handbrake['name']} isn't running.")
        tools["handbrake"] = handbrake["name"]
        tools["handbrake_info"] = container_info(handbrake["id"])
        tools["handbrake_user"] = exec_user(tools["handbrake_info"])
    return tools


def job_paths(job, tools):
    """Where everything lives for this job, in each container's own terms."""
    mk_mounts = container_mounts(tools["makemkv_info"])
    output = next((dest for _, dest in mk_mounts if dest.rstrip("/") == "/output"), None)
    if not output:
        raise RuntimeError(f"{tools['makemkv']} has no /output folder to rip into.")
    rip_in_makemkv = f"/output/mm-{job['id']}"
    rip_on_host = path_to_host(mk_mounts, rip_in_makemkv)
    mine = own_mounts()
    rip_here = path_in_container(mine, rip_on_host)
    if not rip_here:
        raise RuntimeError(f"Media Manager can't see {tools['makemkv']}'s rip folder ({rip_on_host}). "
                           "Keep it inside the share Media Manager uses, for example Movies/Raw.")
    paths = {"rip_makemkv": rip_in_makemkv, "rip_host": rip_on_host, "rip_here": rip_here,
             "encoded_here": f"{rip_here}/encoded"}
    if "handbrake" in tools:
        hb_mounts = container_mounts(tools["handbrake_info"])
        rip_handbrake = path_in_container(hb_mounts, rip_on_host)
        if not rip_handbrake:
            raise RuntimeError(f"{tools['handbrake']} can't see the rip folder ({rip_on_host}). "
                               "Map a folder that contains it, for example /mnt/user.")
        paths["rip_handbrake"] = rip_handbrake
    return paths


def new_disc_job(settings, match, kind, titles, season, first_episode, numbers=None):
    record = ensure_in_library(settings, match)
    title, year = record.get("title", "Disc"), record.get("year") or ""
    name = disc_file_name(f"{title} ({year})" if year and kind == "movie" else title)
    files = []
    for number, index in enumerate(titles):
        source = next(t for t in DISC["titles"] if t["index"] == index)
        quality = quality_name(source)
        if kind == "movie":
            files.append({"title": index, "name": f"{name} {quality}", "height": title_height(source),
                          "file": source.get("file", "")})
        else:
            this_season, episode = numbers[index] if numbers else (season, first_episode + number)
            files.append({"title": index, "name": f"{name} - S{this_season:02d}E{episode:02d} {quality}",
                          "height": title_height(source), "file": source.get("file", "")})
    folder = name if kind == "movie" else disc_file_name(f"{name} - S{season:02d} Disc")
    job = {"id": secrets.token_hex(4), "created": time.time(), "updated": time.time(), "state": "waiting",
           "kind": kind, "title": title, "year": year, "label": DISC["label"], "drive": DISC["drive"],
           "folder": folder, "files": files, "done_rips": [], "done_encodes": [], "progress": 0.0,
           "message": "Waiting for the drive.", "eta": 0}
    with DISC_LOCK:
        DISC_JOBS.append(job)
    save_disc_jobs()
    log(f"DISCS: Queued {title} from {DISC['label'] or 'the disc'} ({len(files)} title(s)).")
    return job


def rip_eta(job, overall):
    """Time left, from how fast the rip has moved since it first showed progress (MakeMKV doesn't say)."""
    now = time.time()
    base = job.get("eta_base")
    if not base or overall < base[1]:
        if overall > 0:
            job["eta_base"] = [now, overall]
        return 0
    elapsed, gained = now - base[0], overall - base[1]
    if elapsed < 30 or gained <= 0:
        return 0
    return int((100 - overall) * elapsed / gained)


def advance_rip(job, settings, tools, paths):
    if job.get("step"):
        finished, code, tail = poll_step(job)
        current = job["files"][len(job["done_rips"])]
        if not finished:
            progress = makemkv_progress(tail)
            done = len(job["done_rips"])
            if progress is not None:
                overall = (done + progress / 100) / len(job["files"]) * 100
                disc_job_update(job, progress=round(overall, 1), eta=rip_eta(job, overall),
                                message=f"Ripping {done + 1} of {len(job['files'])}" if len(job["files"]) > 1 else "Ripping")
            return
        job.pop("step", None)
        rip_dir = Path(paths["rip_here"])
        made = [rip_dir / current["file"]] if current.get("file") and (rip_dir / current["file"]).exists() else \
            sorted(rip_dir.glob(f"*_t{current['title']:02d}*.mkv"))
        if code != 0 or not made:
            raise RuntimeError("MakeMKV couldn't rip the disc: " + makemkv_error(tail))
        current["rip"] = made[-1].name
        job["done_rips"].append(current["title"])
        disc_job_update(job)
        if len(job["done_rips"]) == len(job["files"]):
            if settings["disc_eject"]:
                try:
                    docker_exec(tools["makemkv"], ["eject", DISC.get("device") or "/dev/sr0"], timeout=30)
                except Exception:
                    pass
            job.pop("eta_base", None)
            disc_job_update(job, state="ripped", progress=100.0, eta=0, message="Ripped. Waiting to encode.")
            log(f"DISCS: Ripped {job['title']}.")
            return
    Path(paths["rip_here"]).mkdir(parents=True, exist_ok=True)
    current = job["files"][len(job["done_rips"])]
    start_step(job, tools["makemkv"], tools["makemkv_user"],
               [MAKEMKVCON, "-r", "--progress=-same", "mkv", f"disc:{int(job['drive'] or 0)}",
                str(current["title"]), paths["rip_makemkv"]], "rip")
    disc_job_update(job, state="ripping", message="Starting the rip…")


def encoder_for(settings, height):
    encoder = settings["disc_encoder"]
    if height > 1080 and encoder in ("nvenc_h265", "x265"):
        encoder += "_10bit"   # keep 4K HDR's 10-bit colour
    return encoder


def advance_encode(job, settings, tools, paths):
    target = Path(paths["encoded_here"]) / job["folder"]
    if job.get("step"):
        finished, code, tail = poll_step(job)
        current = job["files"][len(job["done_encodes"])]
        if not finished:
            progress = handbrake_progress(tail)
            done = len(job["done_encodes"])
            if progress is not None:
                overall = (done + progress / 100) / len(job["files"]) * 100
                disc_job_update(job, progress=round(overall, 1), eta=handbrake_eta(tail),
                                message=f"Encoding {done + 1} of {len(job['files'])}" if len(job["files"]) > 1 else "Encoding")
            return
        job.pop("step", None)
        out = target / f"{current['name']}.mkv.part"
        if code != 0 or not out.exists() or out.stat().st_size == 0:
            lines = [line for line in tail.replace("\r", "\n").splitlines() if line.strip()]
            raise RuntimeError("HandBrake couldn't encode it: " + (lines[-1][:200] if lines else "no output"))
        out.rename(target / f"{current['name']}.mkv")
        job["done_encodes"].append(current["title"])
        disc_job_update(job)
        if len(job["done_encodes"]) == len(job["files"]):
            disc_job_update(job, state="encoded", progress=100.0, eta=0, message="Encoded.")
            return
    target.mkdir(parents=True, exist_ok=True)
    current = job["files"][len(job["done_encodes"])]
    source = f"{paths['rip_handbrake']}/{current['rip']}"
    output = path_in_container(container_mounts(tools["handbrake_info"]),
                               path_to_host(own_mounts(), str(target / f"{current['name']}.mkv.part")) or "")
    if not output:
        raise RuntimeError(f"{tools['handbrake']} can't see the folder to write the encode to ({target}).")
    start_step(job, tools["handbrake"], tools["handbrake_user"], [
        HANDBRAKECLI, "-i", source, "-o", output, "--format", "av_mkv",
        "-e", encoder_for(settings, current.get("height", 0)), "-q", str(settings["disc_quality"]),
        "--encoder-preset", "slow", "--all-audio", "--aencoder", "copy", "--audio-fallback", "ac3",
        "--all-subtitles", "--markers"], "encode")
    disc_job_update(job, state="encoding", message="Starting the encode…")


def hand_off(job, settings, paths):
    """Move the finished folder into the completed-downloads folder, where the usual checks pick it up."""
    category = "Movies" if job["kind"] == "movie" else "TV"
    destination_root = INPUT / category
    destination_root.mkdir(parents=True, exist_ok=True)
    destination = destination_root / job["folder"]
    count = 2
    while destination.exists():
        destination = destination_root / f"{job['folder']} ({count})"
        count += 1
    if settings["disc_encode"]:
        shutil.move(str(Path(paths["encoded_here"]) / job["folder"]), str(destination))
    else:
        destination.mkdir()
        for item in job["files"]:
            shutil.move(str(Path(paths["rip_here"]) / item["rip"]), str(destination / f"{item['name']}.mkv"))
    if not settings["disc_keep_rips"] or not settings["disc_encode"]:
        shutil.rmtree(paths["rip_here"], ignore_errors=True)
    else:
        shutil.rmtree(paths["encoded_here"], ignore_errors=True)
    disc_job_update(job, state="done", progress=100.0, message=f"Handed to the usual checks as {category}/{destination.name}.")
    log(f"DISCS: {job['title']} is ready; checking it like a download ({category}/{destination.name}).")
    notify("Disc ready", f"{job['title']} was ripped and is being checked and imported.", "normal")


def fail_disc_job(job, reason):
    job.pop("step", None)
    disc_job_update(job, state="failed", message=str(reason)[:300], eta=0)
    log(f"ERROR DISCS: {job['title']}: {reason}")
    notify("Disc rip failed", f"{job['title']}: {reason}", "warning")


def advance_disc_jobs(settings):
    with DISC_LOCK:
        jobs = [job for job in DISC_JOBS if job["state"] in ACTIVE_DISC_STATES]
    if not jobs:
        return
    try:
        tools = disc_tools(settings)
    except Exception as exc:
        for job in jobs:
            if job.get("message") != str(exc):
                disc_job_update(job, message=f"Paused: {exc}")
        return
    ripping = next((job for job in jobs if job["state"] == "ripping"), None)
    encoding = next((job for job in jobs if job["state"] == "encoding"), None)
    for job in jobs:
        try:
            paths = job_paths(job, tools)
            if job["state"] == "ripping" or (job["state"] == "waiting" and not ripping):
                ripping = ripping or job
                advance_rip(job, settings, tools, paths)
            elif job["state"] == "ripped" and not settings["disc_encode"]:
                hand_off(job, settings, paths)
            elif job["state"] == "encoding" or (job["state"] == "ripped" and not encoding):
                encoding = encoding or job
                advance_encode(job, settings, tools, paths)
            elif job["state"] == "encoded":
                hand_off(job, settings, paths)
        except Exception as exc:
            fail_disc_job(job, exc)


def cancel_disc_job(job_id):
    with DISC_LOCK:
        job = next((j for j in DISC_JOBS if j["id"] == job_id), None)
    if not job:
        raise ValueError("That disc job isn't there any more.")
    if job["state"] in ACTIVE_DISC_STATES:
        stop_step(job)
        job.pop("step", None)
        disc_job_update(job, state="cancelled", message="Cancelled.", eta=0)
        log(f"DISCS: Cancelled {job['title']}.")
        return f"Cancelled {job['title']}."
    with DISC_LOCK:
        DISC_JOBS.remove(job)
    save_disc_jobs()
    return f"Removed {job['title']} from the list."


# --- Drive watching -------------------------------------------------------

def set_disc(**changes):
    with DISC_LOCK:
        DISC.update(changes)


def read_disc(settings, tools, drive):
    """Read the titles (slow: up to a few minutes), then pick what to rip and suggest a match."""
    try:
        drives, titles, messages = read_disc_titles(tools["makemkv"], tools["makemkv_user"], drive["index"])
        if not titles:
            reason = next((m for m in reversed(messages) if "fail" in m.lower() or "can't" in m.lower()), "")
            set_disc(state="error", message=f"MakeMKV couldn't read the disc. {reason}".strip())
            return
        kind, pick, look_alikes = pick_titles(titles)
        set_disc(state="ready", titles=titles, kind=kind, pick=pick, look_alikes=look_alikes, discdb="",
                 message="", discdb_episodes={})
        term = label_search_term(drive["label"])
        if kind == "tv" and tv_label(drive["label"])[0]:
            term = tv_label(drive["label"])[0]
        suggestions = []
        if term:
            try:
                suggestions = disc_lookup(settings, term, kind)
                if not suggestions and abbreviation_tail(term):
                    suggestions = disc_lookup(settings, abbreviation_tail(term), kind)
            except Exception as exc:
                set_disc(message=f"Couldn't search {'Radarr' if kind == 'movie' else 'Sonarr'}: {service_error_text(exc)}")
        set_disc(suggestions=suggestions, search=term)
        log(f"DISCS: Read {drive['label'] or 'a disc'}: {len(titles)} title(s).")
        if look_alikes and suggestions and settings["disc_use_discdb"]:
            match_discdb(suggestions[0]["key"])
        if kind == "tv" and settings["disc_use_discdb"]:
            show = next((s for s in suggestions if plain_words(s["title"]) == plain_words(term)), None)
            if show:
                match_discdb_tv(show["key"])
        with DISC_LOCK:
            disc = {key: DISC.get(key) for key in DISC_DECISION_FIELDS}
        season, episode, _ = tv_start(disc)
        set_disc(season=season, first_episode=episode)
        if settings["disc_auto"] == "media_manager":
            auto_rip(settings, drive["label"])
    except Exception as exc:
        set_disc(state="error", message=f"Couldn't read the disc: {exc}")


def match_discdb(key):
    """For discs with look-alike titles, ask TheDiscDB which one is the real movie."""
    with DISC_LOCK:
        match = DISC_MATCHES.get(key)
        titles = list(DISC["titles"])
    if not match or match["kind"] != "movie":
        return
    record = match["record"]
    try:
        found = discdb_pick(titles, record.get("title", ""), record.get("year") or "")
    except Exception as exc:
        set_disc(discdb=f"Couldn't reach TheDiscDB ({str(exc)[:80]}). Choose the title yourself.")
        return
    if found:
        set_disc(pick=[found["index"]],
                 discdb=f"TheDiscDB knows this disc: the movie is title {found['index']} ({found['playlist']}).")
    else:
        set_disc(discdb="TheDiscDB doesn't list this edition of the disc. Choose the title yourself, "
                        "for example from the MakeMKV forum's list for this release.")


def match_discdb_tv(key):
    """Ask TheDiscDB which title is which episode; without an answer, episodes go in title order."""
    with DISC_LOCK:
        match = DISC_MATCHES.get(key)
        titles = list(DISC["titles"])
    if not match or match["kind"] != "tv":
        return
    record = match["record"]
    set_disc(discdb_episodes={})
    try:
        found = discdb_episodes(titles, record.get("title", ""), record.get("year") or "")
    except Exception as exc:
        set_disc(discdb=f"Couldn't reach TheDiscDB ({str(exc)[:80]}). Episodes are numbered in title order.")
        return
    if not found:
        set_disc(discdb="TheDiscDB doesn't list this disc. Episodes are numbered in title order; check them.")
        return
    order = sorted(found, key=lambda index: found[index])
    first, last = found[order[0]], found[order[-1]]
    where = (f"season {first[0]}, episodes {first[1]} to {last[1]}" if first[0] == last[0]
             else f"S{first[0]:02d}E{first[1]:02d} to S{last[0]:02d}E{last[1]:02d}")
    set_disc(pick=sorted(found), discdb_episodes=found, discdb=f"TheDiscDB knows this disc: {where}.")


def plain_words(text):
    words = re.sub(r"[^a-z0-9]+", " ", str(text).lower()).split()
    return " ".join(words[1:] if words[:1] == ["the"] else words)


def tv_start(disc):
    """(season, first episode, reason) for a TV disc, from its name and the earlier discs ripped here.

    Disc 1 starts at episode 1; disc 2 carries on after the last episode ripped from disc 1 of
    the same show and season. Season and episode are None when it isn't clear.
    """
    known = disc.get("discdb_episodes") or {}
    if known:
        season, episode = min(known.values())
        return season, episode, ""
    _, season, number = tv_label(disc.get("label") or "")
    if season is None:
        return None, None, "The disc's name doesn't say which season it is; enter the season and first episode."
    number = number or 1
    if number == 1:
        return season, 1, ""
    shows = [s for s in disc.get("suggestions") or [] if s["kind"] == "tv"]
    wanted = plain_words(disc.get("search", ""))
    show = next((s["title"] for s in shows if plain_words(s["title"]) == wanted), None)
    with DISC_LOCK:
        earlier = [job for job in DISC_JOBS if job["kind"] == "tv" and job["title"] == show
                   and job.get("label") != disc.get("label") and tv_label(job.get("label") or "")[1:] == (season, number - 1)
                   and episodes_in_job(job, season)]
    if not show or not earlier:
        return season, None, (f"This is disc {number} of season {season}. Rip disc {number - 1} first so the "
                              "episode numbers carry on, or enter the first episode on this disc.")
    return season, max(episodes_in_job(earlier[-1], season)) + 1, ""


def season_too_short(record, season, last_episode):
    """The season's episode count when Sonarr knows it and the disc would go past it, else 0."""
    for item in record.get("seasons") or []:
        if item.get("seasonNumber") == season:
            total = (item.get("statistics") or {}).get("totalEpisodeCount") or 0
            return total if 0 < total < last_episode else 0
    return 0


def sure_about(disc):
    """(match key, reason): rip without asking only when both the titles and the movie or show are clear."""
    if disc["kind"] == "tv":
        return sure_about_tv(disc)
    if len(disc["pick"]) != 1:
        return None, ("It hides the movie among look-alike titles; choose the right one."
                      if disc["look_alikes"] else "It isn't clear which title is the movie.")
    suggestions = [s for s in disc["suggestions"] if s["kind"] == "movie"]
    if not suggestions:
        return None, "Radarr didn't find a match for the disc's name."
    wanted = plain_words(disc.get("search", ""))
    same = ([s for s in suggestions if plain_words(s["title"]) == wanted]
            or [s for s in suggestions if expands_abbreviation(disc.get("search", ""), s["title"])])
    if len(same) != 1:
        return None, (f"More than one movie is called {same[0]['title']}; choose the right year." if same
                      else f"The disc's name ({disc['label']}) doesn't clearly match a movie in Radarr.")
    return same[0]["key"], ""


def sure_about_tv(disc):
    known = disc.get("discdb_episodes") or {}
    if len(disc["pick"]) < (1 if known else 2):
        return None, "It isn't clear which titles are the episodes."
    season, episode, reason = tv_start(disc)
    if episode is None:
        return None, reason
    shows = [s for s in disc["suggestions"] if s["kind"] == "tv"]
    if not shows:
        return None, "Sonarr didn't find a match for the disc's name."
    wanted = plain_words(disc.get("search", ""))
    same = [s for s in shows if plain_words(s["title"]) == wanted]
    if len(same) != 1:
        return None, (f"More than one show is called {same[0]['title']}; choose the right one." if same
                      else f"The disc's name ({disc['label']}) doesn't clearly match a show in Sonarr.")
    with DISC_LOCK:
        record = (DISC_MATCHES.get(same[0]["key"]) or {}).get("record") or {}
    last = (max(e for s, e in known.values() if s == season) if known else episode + len(disc["pick"]) - 1)
    total = season_too_short(record, season, last)
    if total:
        return None, (f"Season {season} has {total} episodes, but this disc would be episodes {episode} to {last}; "
                      "check the titles and the first episode.")
    return same[0]["key"], ""


DISC_DECISION_FIELDS = ("kind", "pick", "look_alikes", "suggestions", "search", "label", "discdb_episodes")


def auto_rip(settings, label):
    with DISC_LOCK:
        disc = {key: DISC.get(key) for key in DISC_DECISION_FIELDS}
    key, reason = sure_about(disc)
    if key:
        try:
            payload = {"match": key, "titles": disc["pick"]}
            if disc["kind"] == "tv":
                payload["season"], payload["episode"], _ = tv_start(disc)
            start_disc_rip(settings, payload)
            log(f"DISCS: Ripping {label} automatically.")
            return
        except Exception as exc:
            reason = str(exc)
    set_disc(message=f"Not ripped automatically: {reason}")
    log(f"DISCS: {label or 'The disc'} needs you: {reason}")
    notify("Disc needs you", f"{label or 'The disc in the drive'}: {reason} Open the Discs page to choose.", "normal")


def watch_drive(settings):
    reader = DISC_READ_THREAD["thread"]
    if reader is not None and getattr(reader, "is_alive", lambda: False)():
        return
    with DISC_LOCK:
        busy = next((job for job in DISC_JOBS if job["state"] in ("waiting", "ripping")), None)
        known = DISC["label"]
    if busy:
        if known != busy.get("label"):
            # e.g. after a restart mid-rip: show the disc being ripped without touching the drive
            set_disc(state="ripping", label=busy.get("label", ""), titles=[], pick=[], suggestions=[],
                     look_alikes=0, discdb="", message="")
        return
    try:
        tools = disc_tools(dict(settings, disc_encode=False))
        drives, messages = makemkv_drives(tools["makemkv"], tools["makemkv_user"])
    except Exception as exc:
        set_disc(state="unavailable", message=str(exc)[:300])
        return
    if not drives:
        reason = next((m for m in messages if "optical" in m.lower()), "No drive found.")
        set_disc(state="no-drive", message=f"{tools['makemkv']}: {reason}", titles=[], suggestions=[])
        return
    drive = next((d for d in drives if d["has_disc"]), None)
    if not drive:
        set_disc(state="empty", message="", label="", device=drives[0]["device"], drive=drives[0]["index"],
                 titles=[], pick=[], suggestions=[], look_alikes=0, discdb="", drive_name=drives[0]["drive"])
        return
    with DISC_LOCK:
        same = DISC["label"] == drive["label"] and DISC["state"] in ("ready", "reading", "error")
    if same:
        return
    set_disc(state="reading", label=drive["label"], device=drive["device"], drive=drive["index"],
             drive_name=drive["drive"], titles=[], pick=[], suggestions=[], look_alikes=0, discdb="",
             message="Reading the disc. Blu-rays take a minute or two.")
    thread = threading.Thread(target=read_disc, args=(settings, tools, drive), name="disc-reader", daemon=True)
    DISC_READ_THREAD["thread"] = thread
    thread.start()


TOOL_WATCH = {"makemkv": {"since": 0.0, "entry": None, "label": "", "last": ""},
              "handbrake": {"since": 0.0, "entry": None, "last": ""}}
WATCHED = []          # what MakeMKV's and HandBrake's own automatic modes are doing
WATCH_STARTED = time.time()
SERVICE_PREFIX = re.compile(r"^\[(?!makemkvcon\])[\w.-]+ *\]\s+")


def docker_time(text):
    """'2026-11-30T13:54:12.123456789Z' -> seconds."""
    try:
        base, _, fraction = text.rstrip("Z").partition(".")
        stamp = datetime.strptime(base, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
        return stamp + (float("0." + fraction[:6]) if fraction else 0.0)
    except ValueError:
        return 0.0


def container_log_lines(container, since):
    """New log lines as (time, text), oldest first."""
    query = "stdout=1&stderr=1&timestamps=1&" + (f"since={int(since)}" if since else "tail=3000")
    raw = docker_request("GET", f"/containers/{quote(container, safe='')}/logs?{query}", timeout=20,
                         max_bytes=8 * 1024 * 1024)
    text = bytearray()
    cursor = 0
    if raw[:1] in (b"\x01", b"\x02") and len(raw) >= 8:
        while cursor + 8 <= len(raw):
            size = int.from_bytes(raw[cursor + 4:cursor + 8], "big")
            text.extend(raw[cursor + 8:cursor + 8 + size])
            cursor += 8 + size
    else:
        text.extend(raw)
    lines = []
    for line in text.decode("utf-8", "replace").splitlines():
        stamp, _, message = line.partition(" ")
        when = docker_time(stamp)
        if when > since:
            lines.append((when, SERVICE_PREFIX.sub("", message.strip())))
    return lines


def watched_entry(kind, title, when):
    entry = {"id": secrets.token_hex(4), "watched": True, "kind": kind, "title": title, "year": "", "label": "",
             "state": "ripping" if kind == "rip" else "encoding", "progress": 0.0, "eta": 0, "message": "Starting…",
             "created": when, "updated": when}
    with DISC_LOCK:
        WATCHED.append(entry)
        del WATCHED[:-20]
    return entry


def watched_finish(entry, ok, message, when, tell):
    entry.update(state="done" if ok else "failed", message=message, updated=when, eta=0,
                 progress=100.0 if ok else entry["progress"])
    if tell and when >= WATCH_STARTED:
        what = "rip" if entry["kind"] == "rip" else "encode"
        notify(f"{'MakeMKV' if what == 'rip' else 'HandBrake'} {what} {'finished' if ok else 'failed'}",
               f"{entry['title']}: {message}", "normal" if ok else "warning")
        log(("DISCS: " if ok else "ERROR DISCS: ") + f"{entry['title']}: {message}")


def follow_makemkv(lines):
    watch = TOOL_WATCH["makemkv"]
    for when, line in lines:
        entry = watch["entry"]
        found = re.match(r"Disc detected in drive \d+ \(([^)]*)\): (.*)\.$", line)
        if found:
            watch["label"] = found.group(2)
        elif line.startswith("Not backing up disc: Service first run"):
            done = watched_entry("rip", watch["label"] or "Disc", when)
            done.update(state="skipped", message="MakeMKV's auto ripper just started, so it skips the disc already in the "
                                                 "drive. Eject it and put it back in to rip it.")
        elif line == "Starting disc rip...":
            watch["entry"] = watched_entry("rip", watch["label"] or "Disc", when)
            watch["entry"]["label"] = watch["label"]
            watch["last"] = ""
        elif entry and line.startswith("[makemkvcon] "):
            message = line[len("[makemkvcon] "):]
            progress = re.match(r"Current progress - \d+%, Total progress - (\d+)%", message)
            if progress:
                entry.update(progress=float(progress.group(1)), updated=when)
            elif message.startswith(("Current action: ", "Current operation: ")):
                entry.update(message=message.split(": ", 1)[1], updated=when)
            else:
                watch["last"] = message
        elif entry and line == "Disc rip terminated successfully.":
            watched_finish(entry, True, f"Ripped to the MakeMKV output folder ({watch['label'] or 'disc label'}).", when, True)
            watch["entry"] = None
        elif entry and line == "Disc rip terminated with failure.":
            watched_finish(entry, False, watch["last"] or "MakeMKV stopped with an error.", when, True)
            watch["entry"] = None
        elif line.startswith("ERROR: Failed to eject"):
            target = entry or (WATCHED[-1] if WATCHED else None)
            if target:
                target["message"] = (target["message"] + " Couldn't eject the disc.").strip()


def follow_handbrake(lines):
    watch = TOOL_WATCH["handbrake"]
    for when, line in lines:
        entry = watch["entry"]
        found = re.match(r"Starting conversion of '(.*)' \([0-9a-f]+\) using preset '(.*)'\.\.\.$", line)
        if found:
            watch["entry"] = watched_entry("encode", Path(found.group(1)).name, when)
            watch["entry"]["message"] = f"Encoding with {found.group(2)}"
            watch["last"] = ""
        elif entry and line.startswith("Encoding ") and " %" in line:
            progress = handbrake_progress(line.split(": ", 1)[-1])
            if progress is not None:
                entry.update(progress=progress, eta=handbrake_eta(line), updated=when)
        elif entry and line == "Conversion ended successfully.":
            watched_finish(entry, True, "Encoded to HandBrake's output folder.", when, True)
            watch["entry"] = None
        elif entry and line == "Conversion failed.":
            watched_finish(entry, False, watch["last"] or "HandBrake stopped with an error.", when, True)
            watch["entry"] = None
        elif line.startswith("ERROR: "):
            watch["last"] = line[len("ERROR: "):][:200]


def watch_tools(settings):
    """Follow MakeMKV's (and HandBrake's) own automatic modes through their logs."""
    try:
        tools = disc_tools(settings)
    except Exception as exc:
        set_disc(state="unavailable", message=str(exc)[:300])
        return
    set_disc(state="watching", message="", titles=[], suggestions=[])
    for name, follow in (("makemkv", follow_makemkv), ("handbrake", follow_handbrake)):
        if name not in tools:
            continue
        watch = TOOL_WATCH[name]
        try:
            lines = container_log_lines(tools[name], watch["since"])
        except Exception as exc:
            set_disc(message=f"Couldn't read {tools[name]}'s log: {str(exc)[:120]}")
            continue
        if lines:
            watch["since"] = lines[-1][0]
            follow(lines)


def disc_worker():
    last_poll = 0.0
    while True:
        settings = disc_settings()
        try:
            if discs_on(settings) and settings["disc_auto"] == "makemkv":
                watch_tools(settings)
            elif discs_on(settings):
                advance_disc_jobs(settings)
                if time.time() - last_poll >= DISC_DRIVE_POLL_SECONDS:
                    last_poll = time.time()
                    watch_drive(settings)
            else:
                set_disc(state="off", message="")
        except Exception as exc:
            log(f"DISCS: {exc}")
        time.sleep(DISC_TICK_SECONDS)


def public_disc_state():
    with DISC_LOCK:
        disc = {key: DISC.get(key) for key in ("state", "message", "label", "kind", "pick", "look_alikes", "discdb",
                                                 "suggestions", "search", "drive_name", "season", "first_episode")}
        disc["titles"] = [{key: t[key] for key in ("index", "name", "chapters", "seconds", "size_text", "playlist",
                                                   "resolution")} for t in DISC["titles"]]
        jobs = [{key: job.get(key) for key in ("id", "state", "kind", "title", "year", "label", "progress", "message",
                                              "eta", "created", "updated")} | {"count": len(job["files"])}
                for job in reversed(DISC_JOBS)]
        watched = [dict(entry, count=1) for entry in reversed(WATCHED)]
    jobs = sorted(jobs + watched, key=lambda job: job["created"], reverse=True)
    with CONFIG_LOCK:
        disc["auto"] = CONFIG["disc_auto"]
    return {"disc": disc, "jobs": jobs[:20]}


def start_disc_rip(settings, payload):
    with DISC_LOCK:
        match = DISC_MATCHES.get(str(payload.get("match", "")))
        state = DISC["state"]
        known = {t["index"] for t in DISC["titles"]}
    if settings["disc_auto"] == "makemkv":
        raise ValueError("MakeMKV's own automatic ripper is in charge. Change Automatic ripping to rip from here.")
    if state != "ready":
        raise ValueError("Wait until the disc has been read.")
    if not match:
        raise ValueError("Choose what this disc is first.")
    kind = match["kind"]
    titles = payload.get("titles")
    if not isinstance(titles, list) or not titles or any(not isinstance(t, int) or t not in known for t in titles):
        raise ValueError("Tick at least one title to rip.")
    if kind == "movie" and len(titles) != 1:
        raise ValueError("Tick one title for a movie.")
    season, episode = 1, 1
    if kind == "tv":
        try:
            season, episode = int(payload.get("season", 1)), int(payload.get("episode", 1))
        except (TypeError, ValueError):
            raise ValueError("Season and first episode must be numbers.")
        if not (0 <= season <= 100 and 1 <= episode <= 999):
            raise ValueError("Season or first episode is out of range.")
    with DISC_LOCK:
        if any(job["state"] in ("waiting", "ripping") and job.get("label") == DISC["label"] for job in DISC_JOBS):
            raise ValueError("This disc is already being ripped.")
        known = DISC.get("discdb_episodes") or {}
        # TheDiscDB's numbers, unless you changed the season or first episode on the page
        numbers = ({t: known[t] for t in titles} if kind == "tv" and known and all(t in known for t in titles)
                   and (season, episode) == (DISC.get("season"), DISC.get("first_episode")) else None)
    job = new_disc_job(settings, match, kind, sorted(titles), season, episode, numbers)
    return f"Ripping {job['title']}. You can follow it below."


INCOMPLETE_SUFFIXES = (".!qb", ".part", ".!ut", ".crdownload", ".tmp")
UNSURE_SETTLE_SECONDS = 30 * 60
BUSY_STATES = {"postProcessing", "checkingDL", "checkingUP", "checkingResumeData", "moving", "metaDL",
               "forcedMetaDL", "allocating"}
CLIENT_DOUBT_LOGGED = {"at": 0}


def downloads_in_progress(settings):
    """(lowercased names of downloads that aren't finished, whether every
    connected client answered)."""
    names, answered = set(), True
    for client in DOWNLOAD_CLIENTS:
        if not client["enabled"](settings):
            continue
        try:
            downloads = client["list"](settings)
        except Exception:
            answered = False
            continue
        for item in downloads:
            name = str(item.get("name") or "").strip().lower()
            if name and ((item.get("progress") or 0) < 1 or item.get("state") in BUSY_STATES):
                names.add(name)
    return names, answered


def still_downloading(entry, files, busy):
    if any(p.name.lower().endswith(INCOMPLETE_SUFFIXES) for p in files):
        return True
    if not busy:
        return False
    names, _ = busy
    return entry.name.lower() in names or entry.stem.lower() in names


def process_job(category, entry, busy=None):

    files = get_files(entry)

    if not files:
        return

    newest = max(
        p.stat().st_mtime
        for p in files
    )

    # If a download client couldn't be asked, wait much longer to be safe.
    settle = SETTLE_SECONDS if busy is None or busy[1] else max(SETTLE_SECONDS, UNSURE_SETTLE_SECONDS)
    if (
        time.time() - newest
        < settle
    ):
        return

    if still_downloading(entry, files, busy):
        return

    signature = job_signature(
        category,
        entry,
        files
    )

    label = (
        f"{category}/{entry.name}"
    )

    if already_processed(signature, label):
        return

    if signature not in SCAN_RETRIES:
        log(
            f"Checking {label}"
        )

    # Scan EVERY file using ClamAV.
    for p in files:

        try:
            verdict, reason = clamav_scan(p)

        except Exception as exc:
            verdict, reason = "error", f"ClamAV scan failed: {exc}"

        if verdict == "error":
            # Not a verdict on the file: leave the job unprocessed so the
            # next scan cycle tries again once ClamAV is reachable.
            note_scan_retry(signature, label, reason)
            return

        problem_clear("clamav", "ClamAV is scanning downloads again.")

        if verdict != "clean":

            rejected_report(
                category,
                entry,
                reason
            )

            remember(
                signature,
                label,
                "REJECTED"
            )

            log(
                f"REJECTED {label}: "
                f"{reason}"
            )

            return

    risky = [
        p for p in files
        if p.suffix.lower()
        in RISKY_EXTENSIONS
    ]

    if risky:

        reason = (
            "Risky extra file(s): "
            + ", ".join(
                str(
                    p.relative_to(INPUT)
                )
                for p in risky
            )
        )

        rejected_report(
            category,
            entry,
            reason
        )

        remember(
            signature,
            label,
            "REJECTED"
        )

        log(
            f"REJECTED {label}: "
            f"{reason}"
        )

        return

    approved = []

    for p in files:

        if (
            p.suffix.lower()
            not in VIDEO_EXTENSIONS
        ):
            continue

        lower_name = p.name.lower()

        if any(
            word in lower_name
            for word in JUNK_VIDEO_WORDS
        ):
            log(
                f"Ignoring sample/extra: "
                f"{p.name}"
            )

            continue

        valid, reason = ffprobe_video(p)

        if valid:
            approved.append(p)

        else:
            log(
                f"Video candidate rejected: "
                f"{p.name}: {reason}"
            )

    if not approved:

        reason = (
            "No validated video files were found"
        )

        rejected_report(
            category,
            entry,
            reason
        )

        remember(
            signature,
            label,
            "REJECTED"
        )

        log(
            f"REJECTED {label}: "
            f"{reason}"
        )

        return

    try:

        destination = hardlink_approved(
            category,
            entry,
            approved
        )

    except Exception as exc:

        reason = (
            f"Hardlink failure: {exc}"
        )

        rejected_report(
            category,
            entry,
            reason
        )

        remember(
            signature,
            label,
            "REJECTED"
        )

        log(
            f"REJECTED {label}: "
            f"{reason}"
        )

        return

    remember(
        signature,
        label,
        "APPROVED"
    )

    queue_import(
        signature,
        category,
        label,
        destination
    )


def scan_category(category, busy=None):

    root = INPUT / category

    if not root.exists():
        return

    for entry in sorted(
        root.iterdir()
    ):

        try:
            process_job(
                category,
                entry,
                busy
            )

        except Exception as exc:

            log(
                f"ERROR processing "
                f"{entry}: {exc}"
            )


def run_setup_server():
    host = os.getenv("WEB_HOST", "0.0.0.0")
    try:
        port = int(os.getenv("WEB_PORT", "8080"))
    except ValueError:
        raise RuntimeError("WEB_PORT must be a number.")
    if not 1 <= port <= 65535:
        raise RuntimeError("WEB_PORT must be between 1 and 65535.")

    server = ThreadingHTTPServer((host, port), SetupHandler)
    server.daemon_threads = True
    log(f"Setup UI listening on {host}:{port}")
    server.serve_forever()


def main():
    log("MediaValidator starting")
    dedupe_jobs()
    log("ClamAV endpoint: configured" if CLAMAV_HOST else "ClamAV endpoint: not configured")
    log(f"Radarr: {'configured' if RADARR_URL else 'not configured'}")
    log(f"Sonarr: {'configured' if SONARR_URL else 'not configured'}")

    web_thread = threading.Thread(
        target=run_setup_server,
        name="setup-ui",
        daemon=True,
    )
    web_thread.start()

    vpn_thread = threading.Thread(
        target=vpn_guard_worker,
        name="vpn-guard",
        daemon=True,
    )
    vpn_thread.start()

    threading.Thread(target=download_tracker_worker, name="download-tracker", daemon=True).start()
    threading.Thread(target=disc_worker, name="discs", daemon=True).start()

    while True:
        try:
            with CONFIG_LOCK:
                settings = dict(CONFIG)
            busy = downloads_in_progress(settings)
            if not busy[1] and time.time() - CLIENT_DOUBT_LOGGED["at"] > 3600:
                CLIENT_DOUBT_LOGGED["at"] = time.time()
                log("Couldn't ask the download client what's still downloading; "
                    "waiting 30 minutes after files stop changing before checking them.")
            scan_category("Movies", busy)
            scan_category("TV", busy)
            process_pending_imports()
            check_disk_space()
            check_problems()
        except Exception as exc:
            log(f"Scan-cycle error: {exc}")
        time.sleep(SCAN_INTERVAL)


if __name__ == "__main__":
    main()
