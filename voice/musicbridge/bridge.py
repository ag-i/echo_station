"""The Echo's music bridge, network play only: DeskStation's music handed to the Echo and back (netplay.py).

    .venv/bin/python bridge.py <echo-ip> [--netplay ws://172.16.99.245:8927/sendspin] [--lead 2.0] [--port 4301]

The Echo's Sendspin pairing token (SP:0...) comes from --token, $ECHO_SENDSPIN_TOKEN or echo-sendspin.token here
(0600): with it the bridge pairs with the Echo once, and the Echo then plays it whatever its "without pairing" setting.

HTTP API on 127.0.0.1:<port>, the subset of the old bridge's API (voice/API.md, "Music bridge") the voice server and
the dashboard use:

    GET  /status                     {"playing": null, "echo_connected", "paused", "volume", "muted", "netplay", "where"}
    GET  /netplay                    where DeskStation's music plays (netplay.Netplay.status)
    POST /netplay {"on"}             on: the phone's music to the Echo; off: back to where it played before
    POST /pause {"on"}               pauses / resumes the phone (Prism) while the Echo is its output
    POST /stop                       pauses the phone while the Echo is its output
    POST /next, /previous            skip on the phone
    POST /volume {"percent"|"delta"|"mute"}   the Echo's music volume
    POST /netplay/remote {"action", "value"}  play, pause, toggle, next, previous on the phone
    GET  /debug                      the Echo link as the Sendspin library sees it (roles, player state, lead)

YouTube playback of its own (/play, /queue, /radio, /repeat) is not in this bridge: those answer 501.
"""
import argparse
import asyncio
import json
import logging
from pathlib import Path

from aiohttp import web

import deskstation
from netplay import Netplay, load_echo_token

log = logging.getLogger("bridge")
HERE = Path(__file__).resolve().parent
NOT_HERE = "this bridge has no queue, radio or repeat of its own: songs come from Music Station (/play)"


def _ok(data: dict, status: int = 200) -> web.Response:
    return web.json_response(data, status=status, dumps=lambda o: json.dumps(o, ensure_ascii=False))


async def _body(request: web.Request) -> dict:
    if not request.can_read_body:
        return {}
    try:
        d = await request.json(loads=json.loads)
        return d if isinstance(d, dict) else {}
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {}


class Api:
    def __init__(self, np: Netplay):
        self.np = np

    async def status(self, request):
        where = await self.np.status()
        vol, muted = self.np.volume()
        joined = where["echo_joined"]
        netplay = ({"group": where["source"], "phone": where["address"], "state": where["state"],
                    "streaming": where["streaming"], "title": (where["song"] or {}).get("title"),
                    "artist": (where["song"] or {}).get("artist")} if joined else None)
        # what plays on the Echo, as the voice server reads it (a call or a recording pauses it when this is set)
        song = where["song"] or {}
        playing = ({"id": None, "title": song.get("title") or where["source"], "artist": song.get("artist") or "",
                    "duration": None} if joined and where["state"] == "playing" else None)
        return _ok({"playing": playing, "echo_connected": where["echo_linked"],
                    "paused": bool(joined and (self.np.paused_here or where["state"] == "paused")),
                    "position": None, "volume": vol, "muted": muted, "radio": False, "repeat": False,
                    "queued": 0, "next": [], "netplay": netplay, "where": where})

    async def get_netplay(self, request):
        return _ok(await self.np.status())

    async def post_netplay(self, request):
        d = await _body(request)
        if d.get("url"):
            self.np.phone_url = str(d["url"])
        r = await (self.np.turn_on() if d.get("on", True) else self.np.turn_off())
        return _ok(r, 200 if r.get("ok") else 503)

    async def _phone(self, cmd: str, args: dict | None = None):
        try:
            await deskstation.phone_cmd(cmd, args)
        except deskstation.PhoneError as e:
            return _ok({"ok": False, "reason": str(e)}, 503)
        return _ok({"ok": True, **await self.np.status()})

    async def pause(self, request):
        on = bool((await _body(request)).get("on", True))
        if not (await self.np.status())["echo_joined"]:
            return _ok({"ok": False, "reason": "nothing plays on the Echo"}, 409)
        self.np.paused_here = False
        return await self._phone("media.pause" if on else "media.play")

    async def stop(self, request):
        if not (await self.np.status())["echo_joined"]:
            return _ok({"ok": True, "reason": "nothing plays on the Echo"})
        return await self._phone("media.pause")

    async def skip(self, request):
        return await self._phone("media.next" if request.path.endswith("next") else "media.prev")

    async def remote(self, request):
        d = await _body(request)
        action = str(d.get("action") or "")
        cmd = {"play": "media.play", "pause": "media.pause", "toggle": "media.toggle", "next": "media.next",
               "previous": "media.prev"}.get(action)
        if not cmd:
            return _ok({"ok": False, "reason": f"unknown action {action!r}"}, 400)
        return await self._phone(cmd)

    async def volume(self, request):
        d = await _body(request)
        vol, _ = self.np.volume()
        try:
            if "mute" in d:
                self.np.set_volume(mute=bool(d["mute"]))
            elif "delta" in d:
                self.np.set_volume(percent=(vol if vol is not None else 50) + int(d["delta"]))
            elif "percent" in d:
                self.np.set_volume(percent=int(d["percent"]))
        except (RuntimeError, ValueError) as e:
            return _ok({"ok": False, "reason": str(e)}, 503)
        await asyncio.sleep(0.3)            # the Echo answers with its new state
        vol, muted = self.np.volume()
        return _ok({"ok": True, "volume": vol, "muted": muted})

    async def debug(self, request):
        return _ok(self.np.debug())

    async def play(self, request):
        """Plays a song asked for by voice on Music Station, then puts it on the Echo (where: "echo", the default) or
        on DeskStation's player ("desk")."""
        d = await _body(request)
        query = str(d.get("query") or "").strip()
        if not query:
            return _ok({"ok": False, "reason": "no song named"}, 400)
        try:
            song = await deskstation.play_query(query)
        except deskstation.PhoneError as e:
            return _ok({"ok": False, "reason": str(e)}, 503)
        where = "desk" if d.get("where") == "desk" else "echo"
        moved = await (self.np.turn_off() if where == "desk" else self.np.turn_on())
        return _ok({"ok": True, "where": where, "moved": bool(moved.get("ok")), "reason": moved.get("reason"),
                    "playing": {"id": song.get("id"), "title": song.get("title"), "artist": song.get("artist", ""),
                                "duration": song.get("durationSec")}})

    async def tone(self, request):
        d = await _body(request)
        return _ok(await self.np.tone(float(d.get("seconds", 3)), float(d.get("hz", 440))))

    async def not_here(self, request):
        return _ok({"ok": False, "reason": NOT_HERE}, 501)

    async def empty(self, request):
        return _ok({"songs": [], "queue": [], "history": [], "note": NOT_HERE})


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("echo", help="the Echo's IP address")
    ap.add_argument("--echo-port", type=int, default=28928)
    ap.add_argument("--netplay", default=deskstation.sendspin_url(), help="Music Station's Sendspin server")
    ap.add_argument("--lead", type=float, default=2.0, help="seconds the Echo plays behind what arrives here")
    ap.add_argument("--port", type=int, default=4301)
    ap.add_argument("--token", help="the Echo's Sendspin pairing token (default: $ECHO_SENDSPIN_TOKEN, else the file "
                                    "echo-sendspin.token here); prefer the file: a command line is visible to ps")
    ap.add_argument("--debug", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if a.debug else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    for noisy in ("aiohttp.access", "zeroconf"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    logging.getLogger("aiosendspin").setLevel(logging.DEBUG if a.debug else logging.WARNING)

    np = Netplay(f"ws://{a.echo}:{a.echo_port}/sendspin", a.netplay, HERE, lead_s=a.lead,
                 token=load_echo_token(HERE, a.token))
    api = Api(np)
    app = web.Application()
    app.add_routes([
        web.get("/status", api.status), web.get("/netplay", api.get_netplay), web.post("/netplay", api.post_netplay),
        web.post("/pause", api.pause), web.post("/stop", api.stop), web.post("/next", api.skip),
        web.post("/previous", api.skip), web.post("/volume", api.volume), web.post("/netplay/remote", api.remote),
        web.get("/debug", api.debug), web.post("/tone", api.tone), web.post("/play", api.play), web.post("/queue", api.not_here), web.post("/radio", api.not_here),
        web.post("/repeat", api.not_here), web.get("/queue", api.empty), web.get("/history", api.empty),
    ])

    async def on_start(app):
        await np.start()

    async def on_stop(app):
        await np.close()

    app.on_startup.append(on_start)
    app.on_cleanup.append(on_stop)
    log.info("music bridge (network play) on 127.0.0.1:%d, Echo %s, phone %s", a.port, a.echo, a.netplay)
    web.run_app(app, host="127.0.0.1", port=a.port, print=None, access_log=None)


if __name__ == "__main__":
    main()
