#!/usr/bin/env python3
"""integrations/ring.py: the phrases, the built-in animations, the system's lights by priority over your own choice, the "client"
stream flag, on a stand-in Echo answering hassmic-ring as proto_wyoming.c does.  Run: .venv/bin/python tests/test_ring.py"""
import asyncio, os, sys, types
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from integrations import ring as R
from integrations.ring import Ring, ring_request

PHRASES = {"light ring blue": ("color", "#0000ff"), "lights warm white": ("color", "#ffb46b"), "red lights": ("color", "#ff0000"),
           "make the ring purple": ("color", "#8000ff"), "music lights": ("effect", "Music beat"),
           "music lights on": ("effect", "Music beat"), "party lights": ("effect", "Music beat"),
           "aurora lights": ("effect", "Music aurora"), "spectrum mode": ("effect", "Music spectrum"),
           "rainbow lights": ("effect", "Rainbow"), "ring to fire": ("effect", "Fire"), "lights off": ("off", None),
           "turn off the light ring": ("off", None), "turn the lights off": ("off", None), "ring brighter": ("brighter", None),
           "dim the lights": ("dimmer", None), "play design Sunrise": ("design", "Sunrise"),
           "show the animation party spin": ("design", "party spin")}
NOT_RING = ("play some music", "play aurora by risa", "turn off the timer", "what's pending", "set a timer for 5 minutes",
            "pair my phone", "add buy red apples")


class Echo:
    def __init__(self, r):
        self.r, self.sent = r, []
        self.st = {"available": True, "live": False, "light_ok": True, "playing": "", "error": "",
                   "light": {"on": False, "color": "#ffffff", "brightness": 1.0, "effect": "None"},
                   "effects": ["None", "Rainbow", "Music beat"], "designs": ["Sunrise", "Party spin"]}

    async def write_event(self, ev):
        d = dict(ev.data); self.sent.append(d) if ev.type == "hassmic-ring" else self.sent.append({"stream": d})
        if ev.type != "hassmic-ring":
            return
        st = self.st; st["error"] = ""
        if d["do"] == "live": st["live"] = bool(d.get("on"))
        elif d["do"] == "light": st["light"] = {"on": d.get("on", True), "color": d.get("color", "#ffffff"),
                                               "brightness": d.get("brightness", 1.0), "effect": d.get("effect", "None")}
        elif d["do"] == "animation": st["playing"] = "animation"
        elif d["do"] == "design": st["playing"] = d["name"]
        elif d["do"] == "stop": st["playing"] = ""
        elif d["do"] == "clear": st["playing"] = ""; st["light"]["on"] = False
        asyncio.get_running_loop().call_soon(self.r.on_status, dict(st, light=dict(st["light"])))


async def settle():
    for _ in range(20):
        await asyncio.sleep(0.01)


async def main():
    for text, want in PHRASES.items():
        assert ring_request(text) == want, (text, ring_request(text), want)
    for text in NOT_RING:
        assert ring_request(text) is None, text
    for name, (prio, frames) in R.SYSTEM.items():
        lines = frames.split(";")
        assert 2 <= len(lines) <= 85 and len(frames) < 7000, name
        assert all(l.split(":")[1].count(",") == 11 and 1 <= int(l.split(":")[0]) <= 60000 for l in lines), name
    print("ok   phrases; built-in animations within what one message and a design take")

    r = Ring(types.SimpleNamespace()); echo = Echo(r); r.attach(echo)
    await settle()
    assert echo.st["live"], "live switched on at the link"
    st, said = await r.choose("color", "#0000ff")
    assert said == "Done." and echo.st["light"]["color"] == "#0000ff" and r.shown == "user", (said, r.shown)
    r.layer("meeting", True); await settle()
    assert r.shown == "meeting" and echo.sent[-1]["do"] == "animation", echo.sent[-1]
    st, said = await r.choose("effect", "Rainbow")
    assert said.startswith("Rainbow on. It shows once the recording is over") and r.shown == "meeting", (said, r.shown)
    r.layer("alarm", True, 0.2); await settle()
    assert r.shown == "alarm"
    await asyncio.sleep(0.35); await settle()
    assert r.shown == "meeting", "the alarm over: the recording's light again"
    r.layer("meeting", False); await settle()
    assert r.shown == "user" and echo.st["light"]["effect"] == "Rainbow" and echo.st["playing"] == "", (r.shown, echo.st)
    st, said = await r.choose("design", "party")
    assert said == "Playing Party spin." and echo.st["playing"] == "Party spin"
    st, said = await r.choose("design", "nope")
    assert said.startswith("I don't have a design called nope. I have: Sunrise, Party spin")
    st, said = await r.choose("effect", "Music beat")
    assert said == "Beat lights on. Play some music."
    b0 = echo.st["light"]["brightness"]
    await r.choose("dimmer"); assert echo.st["light"]["brightness"] == round(b0 - 0.25, 2), echo.st["light"]
    st, said = await r.choose("off")
    assert said == "Light ring off." and r.user is None and not echo.st["light"]["on"] and r.shown is None
    print("ok   your choice; the system's lights over it by priority, timed ones ending; designs, music, dimmer, off")

    await r.stream_start(echo, 24000)
    assert echo.sent[-1] == {"stream": {"rate": 24000, "width": 2, "channels": 1, "hassmic_ring": "client"}}
    r2 = Ring(types.SimpleNamespace(), enabled=False); e2 = Echo(r2); r2.attach(e2); await settle()
    await r2.stream_start(e2, 24000)
    assert "hassmic_ring" not in e2.sent[-1]["stream"] and not e2.st["live"], "--no-ring-lights: plain streams, live left alone"
    r2.layer("meeting", True); await settle(); assert r2.shown is None
    r.detach()
    assert (await r.choose("color", "#ff0000"))[1] == "The Echo is not connected."
    print("ok   streams drawn by the client only with the lights on\nPASS")


asyncio.run(main())
