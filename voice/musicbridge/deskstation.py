"""Music Station (the TV box at 172.16.99.245, music_station/docs/CLIENT-GUIDE.md): where the music comes from and plays.

The bridge uses it to choose where the box's music plays (`outputs` / `select`, one place at a time), to pause, resume
and skip (`phone_cmd("media.pause")` ...), and to ask for a song (`play_query`).  Host and pairing token are shared with
DeskStation: `~/.config/deskstation/station.json` (or `$STATION_HOST` / `$STATION_TOKEN`); pair once with
`python3 -m dsmusic.station pair <code>` in deskstation/pc/agent.  Calls are short blocking HTTP requests run in a thread.
The module keeps its old name and `PhoneError` so netplay.py and bridge.py did not have to change.
"""
import asyncio
import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

log = logging.getLogger("bridge.station")

DEFAULT_HOST = "172.16.99.245"
API_PORT = 47320
CONFIG = Path(os.environ.get("DS_CONFIG_DIR") or Path.home() / ".config" / "deskstation") / "station.json"


class PhoneError(Exception):
    """Music Station did not answer or said no (the name is from when this was the phone)."""


def host() -> str:
    return os.environ.get("STATION_HOST") or _cfg().get("host") or DEFAULT_HOST


def sendspin_url() -> str:
    return f"ws://{host()}:8927/sendspin"


def _cfg() -> dict:
    try:
        return json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        return {}


def _call(path: str, body: dict | None = None, timeout: float = 15.0):
    token = os.environ.get("STATION_TOKEN") or _cfg().get("token", "")
    if not token:
        raise PhoneError("Music Station is not paired: run `python3 -m dsmusic.station pair <code>` (deskstation/pc/agent)")
    req = urllib.request.Request(f"http://{host()}:{API_PORT}{path}", method="GET" if body is None else "POST",
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + token, "X-Station": "1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 409:
            return {"ok": False}          # nothing to do (an empty queue ...)
        if e.code == 401:
            raise PhoneError("Music Station says this bridge is not paired any more") from e
        raise PhoneError(f"Music Station answered {e.code}") from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise PhoneError(f"Music Station not reachable at {host()}: {getattr(e, 'reason', e)}") from e


async def call(path: str, body: dict | None = None, timeout: float = 15.0):
    return await asyncio.to_thread(_call, path, body, timeout)


_CONTROL = {"media.play": "play", "media.pause": "pause", "media.toggle": "toggle", "media.next": "next",
            "media.prev": "previous"}


async def phone_cmd(cmd: str, args: dict | None = None, timeout: float = 17.0):
    """A player command for the box.  PhoneError when it can't."""
    action = _CONTROL.get(cmd)
    if action is None:
        raise PhoneError(f"{cmd} is not a Music Station command")
    r = await call("/api/control", {"action": action}, timeout)
    if r.get("ok") is False:
        raise PhoneError("nothing to do: the queue is empty")
    return r


async def outputs() -> dict:
    """`{phone: bool, players: [{id, name, connected, selected, kind, ...}], share}`: phone = the TV box's own output."""
    return await call("/api/outputs") or {}


async def select(ids: list[str], phone: bool = False) -> None:
    await call("/api/select", {"ids": ids, "phone": phone})


async def state() -> dict:
    return await call("/api/state") or {}


async def play_query(query: str) -> dict:
    """Searches the box's YouTube Music for `query`, plays the best song and returns it ({id, title, artist, ...})."""
    hits = await call("/api/search?q=" + urllib.parse.quote(query[:200]), None, 25)
    if not hits:
        raise PhoneError(f"nothing found for {query!r}")
    song = hits[0]
    await call("/api/playitem", {"type": "song", "id": song["id"], "title": song.get("title", ""),
                                 "artist": song.get("artist", ""), "art": song.get("art", ""), "radio": True})
    return song
