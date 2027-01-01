"""The dashboard's shared parts: constants, the password (PBKDF2), small helpers and the Context every request gets."""
import asyncio
import concurrent.futures
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from urllib.parse import quote
from urllib.request import Request, urlopen

log = logging.getLogger("echo.dashboard")


from core.paths import ROOT

STATIC = os.path.join(ROOT, "dashboard")
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".svg": "image/svg+xml", ".png": "image/png", ".webmanifest": "application/manifest+json"}
COOKIE = "echo_session"
ROUNDS = 600_000
TRIES_PER_MIN = 5
MEETING_NAME = re.compile(r"^meeting-[0-9_-]+\.(flac|wav)$")
YT_ID = re.compile(r"(?:v=|youtu\.be/|/shorts/|/embed/)([A-Za-z0-9_-]{11})")
SONG = ("id", "title", "artist", "duration")
MAX_IMPORT = 300


# --- the password ---------------------------------------------------------------------------------------------------
def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, ROUNDS)
    return f"pbkdf2_sha256${ROUNDS}${salt.hex()}${h.hex()}"


def check_password(pw: str, stored: str) -> bool:
    try:
        algo, rounds, salt, want = stored.strip().split("$")
        assert algo == "pbkdf2_sha256"
        got = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(rounds))
        return hmac.compare_digest(got.hex(), want)
    except Exception:
        return False


def read_password(path: str) -> str | None:
    try:
        with open(path) as f:
            s = f.read().strip()
        return s or None
    except OSError:
        return None


# --- small helpers --------------------------------------------------------------------------------------------------
def http_json(url: str, body=None, timeout: float = 30.0):
    data = json.dumps(body).encode() if body is not None else None
    req = Request(url, data=data, method="POST" if data is not None else "GET",
                  headers={"Content-Type": "application/json"} if data is not None else {})
    with urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def song_of(d: dict) -> dict:
    return {k: d.get(k) for k in SONG}


def say_secs(secs: float) -> str:
    """A timer's name from its length: "90 seconds", "5 minutes", "1 hour 30 minutes" """
    s = int(round(secs))
    if s < 120:
        return f"{s} second{'s' if s != 1 else ''}"
    h, m = divmod(s // 60, 60)
    return " ".join(x for x in (f"{h} hour{'s' if h != 1 else ''}" if h else "",
                                f"{m} minute{'s' if m != 1 else ''}" if m else "") if x)


def clean_title(t: str) -> str:
    return (t or "").replace(" - Topic", "")


class Context:
    """What every request needs, set once by start_dashboard"""

    def __init__(self, brain, a, loop):
        self.brain, self.a, self.loop = brain, a, loop
        self.store = brain.store
        self.pw_file = a.dashboard_pass
        self.fails: dict[str, list[float]] = {}
        self.fail_lock = threading.Lock()
        self.durations: dict[tuple, float] = {}
        self.pool = concurrent.futures.ThreadPoolExecutor(6, thread_name_prefix="dash")

    # the asyncio side (the Echo's link lives there)
    def run(self, coro, timeout: float = 30.0):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout=timeout)

    def call(self, fn, *args):
        self.loop.call_soon_threadsafe(fn, *args)

    def bridge(self, path: str, body=None, timeout: float = 30.0):
        if not self.a.music:
            raise LookupError("no music bridge (--music)")
        return http_json(self.a.music.rstrip("/") + path, body, timeout)

    def resolver(self, path: str, timeout: float = 60.0):
        return http_json(self.a.resolver.rstrip("/") + path, None, timeout)

    def search(self, query: str) -> dict | None:
        got = self.resolver(f"/search?q={quote(query)}")
        return song_of(got) if got.get("id") else None

    def radio(self, vid: str, n: int = 25) -> list[dict]:
        return [song_of(s) for s in self.resolver(f"/radio?v={quote(vid)}&n={n}").get("songs", []) if s.get("id")]

    # throttling of wrong passwords, per address
    def may_try(self, addr: str) -> bool:
        now = time.monotonic()
        with self.fail_lock:
            self.fails[addr] = [t for t in self.fails.get(addr, []) if now - t < 60]
            return len(self.fails[addr]) < TRIES_PER_MIN

    def failed(self, addr: str) -> None:
        with self.fail_lock:
            self.fails.setdefault(addr, []).append(time.monotonic())

    # meetings on disk
    def meeting_dir(self) -> str:
        return os.path.abspath(self.a.meeting_dir)

    def meeting_path(self, name: str) -> str | None:
        if not MEETING_NAME.match(name or ""):
            return None
        p = os.path.join(self.meeting_dir(), name)
        return p if os.path.isfile(p) else None

    def duration(self, path: str) -> float:
        key = (path, os.path.getmtime(path))
        if key not in self.durations:
            try:
                import soundfile as sf
                self.durations[key] = round(sf.info(path).duration, 1)
            except Exception:
                self.durations[key] = round(max(0, os.path.getsize(path) - 44) / 32000, 1)
        return self.durations[key]
