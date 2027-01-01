"""The Echo's light ring from here: hassmic 2026-11-22 takes `hassmic-ring {"do": ...}` over Wyoming (what Home
Assistant's "Light ring" light and light_ring_* actions do) and answers each with `hassmic-ring-status`.

Three users of it, in order of who wins:
  this system's own lights (RingDirector): a sound alarm, an announcement (a reminder, a timer), a meeting being
      recorded, live mode; each a built-in animation, made here (no design in the library needed)
  your own choice: a colour and effect (music ones too) or a design, from the dashboard or by voice
  nothing: the ring is the Echo's own (listening, thinking, its timers...), which always comes first anyway

The streams this side holds open (a recording, live mode) and the announcements are opened with "hassmic_ring":
"client" (proto_wyoming.c), so the Echo shows no talking pattern over them and these lights are seen.
"""
import asyncio
import logging
import math
import re
import time

from wyoming.event import Event

log = logging.getLogger("echo.ring")

LEDS = 12
COLORS = {"red": "#ff0000", "green": "#00ff00", "blue": "#0000ff", "yellow": "#ffd000", "orange": "#ff6000",
          "purple": "#8000ff", "violet": "#8000ff", "pink": "#ff3080", "magenta": "#ff00ff", "white": "#ffffff",
          "warm white": "#ffb46b", "warm": "#ffb46b", "cool white": "#d0e8ff", "cyan": "#00ffff", "teal": "#00c0a0",
          "gold": "#ffb000", "lime": "#a0ff00", "amber": "#ffa000", "indigo": "#4000ff", "turquoise": "#20e0c0"}
EFFECTS = {"music": "Music beat", "music beat": "Music beat", "beat": "Music beat", "spectrum": "Music spectrum",
           "music spectrum": "Music spectrum", "vu meter": "Music VU meter", "vu": "Music VU meter",
           "orbit": "Music orbit", "drums": "Music drums", "aurora": "Music aurora", "music aurora": "Music aurora",
           "rainbow": "Rainbow", "fire": "Fire", "breathe": "Breathe", "breathing": "Breathe", "comet": "Comet",
           "wave": "Wave", "sparkle": "Sparkle", "color loop": "Color loop", "colour loop": "Color loop",
           "pulse": "Pulse", "spin": "Spin", "blink": "Blink"}
LIGHTS = r"(?:light ?ring|ring|lights?)"
_c = "|".join(sorted(map(re.escape, COLORS), key=len, reverse=True))
_e = "|".join(sorted(map(re.escape, EFFECTS), key=len, reverse=True))
RULES = [
    ("off", re.compile(rf"\b(?:turn|switch|put)\s+(?:the\s+|my\s+)?{LIGHTS}\s+off\b|\b(?:turn|switch)\s+off\s+(?:the\s+|my\s+)?{LIGHTS}\b"
                       rf"|^\W*(?:the\s+)?{LIGHTS}\s+off\b|\bstop\s+the\s+{LIGHTS}\b", re.I)),
    ("brighter", re.compile(rf"\b{LIGHTS}\s+(?:brighter|up)\b|\bbrighter\s+{LIGHTS}\b|\bmake\s+(?:the\s+)?{LIGHTS}\s+brighter\b", re.I)),
    ("dimmer", re.compile(rf"\b{LIGHTS}\s+(?:dimmer|down|darker)\b|\bdim\s+(?:the\s+)?{LIGHTS}\b|\bmake\s+(?:the\s+)?{LIGHTS}\s+dimmer\b", re.I)),
    ("design", re.compile(r"\b(?:play|show|start)\s+(?:the\s+|my\s+)?(?:light\s+)?(?:ring\s+)?(?:design|animation)\s+(?P<name>.+?)\W*$", re.I)),
    ("music", re.compile(r"\bmusic\s+lights?(?:\s+on)?\b|\blights?\s+(?:to|with)\s+the\s+music\b|\bdance\s+lights?\b|\bparty\s+lights?\b", re.I)),
    ("effect", re.compile(rf"\b(?P<e>{_e})\s+(?:lights?|mode|effect|on the ring)\b|\b{LIGHTS}\s+(?:to\s+|on\s+)?(?P<e2>{_e})\b", re.I)),
    ("color", re.compile(rf"\b{LIGHTS}\s+(?:to\s+|in\s+)?(?P<c>{_c})\b|\b(?P<c2>{_c})\s+(?:light ?ring|ring|lights?)\b"
                         rf"|\b(?:make|turn|set)\s+(?:the\s+)?{LIGHTS}\s+(?:to\s+)?(?P<c3>{_c})\b", re.I)),
]


def ring_request(text: str):
    """(kind, value) for a request about the light ring, else None"""
    if not text or len(text.split()) > 12:
        return None
    for kind, rx in RULES:
        m = rx.search(text)
        if not m:
            continue
        if kind == "design":
            return kind, m.group("name").strip(" .\"'")
        if kind == "effect":
            return kind, EFFECTS[(m.group("e") or m.group("e2")).lower()]
        if kind == "color":
            return kind, COLORS[(m.group("c") or m.group("c2") or m.group("c3")).lower()]
        if kind == "music":
            return "effect", "Music beat"
        return kind, None
    return None


# --- built-in animations: lines "<ms>:RRGGBB,..." as a design's, joined with ';' for hassmic-ring --------------------
def _hex(rgb, k: float) -> str:
    return "".join(f"{max(0, min(255, round(c * k))):02X}" for c in rgb)


def _rgb(color: str):
    color = color.lstrip("#")
    return [int(color[i:i + 2], 16) for i in (0, 2, 4)]


def breathe(color: str, period_ms: int = 3000, steps: int = 24, low: float = 0.12) -> str:
    rgb, ms = _rgb(color), max(34, period_ms // steps)
    return ";".join(f"{ms}:" + ",".join([_hex(rgb, low + (1 - low) * (0.5 - 0.5 * math.cos(2 * math.pi * i / steps)))] * LEDS)
                    for i in range(steps))


def blink(color: str, on_ms: int = 200, off_ms: int = 200) -> str:
    rgb = _rgb(color)
    return f"{on_ms}:" + ",".join([_hex(rgb, 1)] * LEDS) + f";{off_ms}:" + ",".join(["000000"] * LEDS)


def spin(color: str, ms: int = 80, tail: int = 4) -> str:
    rgb = _rgb(color)
    return ";".join(f"{ms}:" + ",".join(_hex(rgb, max(0.0, 1 - ((i - j) % LEDS) / tail) if (i - j) % LEDS < tail else 0)
                                       for j in range(LEDS)) for i in range(LEDS))


SYSTEM = {                                  # layer: (priority, animation); higher wins
    "alarm": (60, blink("#ff0000", 180, 120)),
    "announce": (50, breathe("#ffa000", 1200, 16, 0.25)),
    "phone": (45, breathe("#20d060", 2500, 24, 0.2)),
    "meeting": (40, breathe("#ff1000", 4000, 24, 0.08)),
    "live": (30, breathe("#8040ff", 3000, 24, 0.15)),
}


class Ring:
    def __init__(self, brain, enabled: bool = True):
        self.brain, self.enabled = brain, enabled
        self.client = None
        self.status: dict | None = None
        self.pending: list[asyncio.Future] = []
        self.lock = asyncio.Lock()
        self.layers: dict[str, float] = {}          # system layer -> until (monotonic; 0 = until cleared)
        self.shown: str | None = None               # what apply() last put on: a layer name, "user", None
        self.user: dict | None = None               # your own choice: {"do": "light", ...} or {"do": "design", ...}
        self._apply_lock = asyncio.Lock()

    # --- link ----------------------------------------------------------------------------------------------------
    def attach(self, client) -> None:
        self.client = client
        self.shown = None
        self._bg(self._first())

    async def _first(self):
        st = await self.ask(do="status")
        if st and st.get("available") and self.enabled and not st.get("live"):
            await self.ask(do="live", on=True)     # the system's lights and the music effects are live ones
        await self.apply()

    def detach(self) -> None:
        self.client = None
        for f in self.pending:
            if not f.done():
                f.cancel()
        self.pending.clear()

    @staticmethod
    def _bg(coro) -> None:
        def done(t):
            if not t.cancelled() and t.exception():
                log.debug("ring: %s", t.exception())
        asyncio.ensure_future(coro).add_done_callback(done)

    async def ask(self, timeout: float = 4.0, **data) -> dict | None:
        client = self.client
        if client is None:
            return None
        fut = asyncio.get_running_loop().create_future()
        async with self.lock:
            self.pending.append(fut)
            try:
                await client.write_event(Event(type="hassmic-ring", data=data))
            except Exception:
                self.pending.remove(fut)
                raise
        try:
            return await asyncio.wait_for(asyncio.shield(fut), timeout)
        except asyncio.TimeoutError:
            return None

    def on_status(self, data: dict) -> None:
        self.status = dict(data or {})
        while self.pending:
            f = self.pending.pop(0)
            if not f.done():
                f.set_result(self.status)
                break

    def usable(self) -> bool:
        return bool(self.status and self.status.get("available") and self.status.get("live"))

    # --- the system's lights -------------------------------------------------------------------------------------
    def layer(self, name: str, on: bool, secs: float = 0.0) -> None:
        """A system light on (for secs, 0: until off) or off; the ring shows the highest one there is"""
        if not self.enabled:
            return
        if on:
            self.layers[name] = time.monotonic() + secs if secs else 0.0
            if secs:
                asyncio.get_running_loop().call_later(secs + 0.05, lambda: self._bg(self.apply()))
        else:
            self.layers.pop(name, None)
        self._bg(self.apply())

    def top(self) -> str | None:
        now = time.monotonic()
        for k in [k for k, u in self.layers.items() if u and u < now]:
            del self.layers[k]
        return max(self.layers, key=lambda k: SYSTEM[k][0], default=None)

    async def apply(self) -> None:
        """Put on what should show now, when it is not on already"""
        async with self._apply_lock:
            if self.client is None or not self.usable():
                return
            want = self.top() or ("user" if self.user else None)
            if want == self.shown:
                return
            if want in SYSTEM:
                await self.ask(do="animation", frames=SYSTEM[want][1], repeat=0, brightness=1)
            elif want == "user":
                await self.ask(do="stop")
                await self.ask(**self.user)
            else:
                await self.ask(do="stop")
            self.shown = want

    # --- your own choice -----------------------------------------------------------------------------------------
    async def choose(self, kind: str, value=None) -> tuple[dict | None, str]:
        """By voice or the dashboard: (the Echo's answer, what to say)"""
        if self.client is None:
            return None, "The Echo is not connected."
        st = self.status or await self.ask(do="status")
        if not st or not st.get("available"):
            return st, "This Echo's light ring cannot be drawn on from here."
        if not st.get("live"):
            st = await self.ask(do="live", on=True)
        light = dict((st or {}).get("light") or {})
        bri = float(light.get("brightness") or 1.0)
        if kind == "off":
            self.user = None
            await self.ask(do="stop")
            st = await self.ask(do="clear")
            self.shown = None
            await self.apply()
            return st, "Light ring off."
        if kind in ("brighter", "dimmer"):
            bri = min(1.0, bri + 0.25) if kind == "brighter" else max(0.1, bri - 0.25)
            self.user = dict(self.user or {"do": "light", "on": True, "color": light.get("color") or "#ffffff"},
                             brightness=round(bri, 2))
            if self.user.get("do") == "design":
                self.user["brightness"] = round(bri, 2)
            said = "Brighter." if kind == "brighter" else "Dimmer."
        elif kind == "color":
            self.user = {"do": "light", "on": True, "color": value, "effect": "None", "brightness": bri}
            said = "Done."
        elif kind == "effect":
            color = light.get("color") or "#ffffff"
            self.user = {"do": "light", "on": True, "color": color, "effect": value, "brightness": bri}
            said = f"{value} on." if not value.startswith("Music") else f"{value[6:].capitalize()} lights on. Play some music."
        elif kind == "design":
            names = (st or {}).get("designs") or []
            hit = next((n for n in names if n.lower() == str(value).lower()), None) or \
                next((n for n in names if str(value).lower() in n.lower()), None)
            if not hit:
                return st, (f"I don't have a design called {value}." +
                            (f" I have: {', '.join(names[:8])}." if names else " Draw one on the Echo's settings page."))
            self.user = {"do": "design", "name": hit, "repeat": 0, "brightness": bri}
            said = f"Playing {hit}."
        else:
            return st, "I can't do that with the light ring."
        self.shown = None
        await self.apply()
        st = await self.ask(do="status")
        if st and st.get("error"):
            return st, f"The light ring said: {st['error']}"
        if self.top():
            said += " It shows once the " + {"alarm": "alarm", "announce": "announcement", "meeting": "recording", "phone": "call",
                                             "live": "live conversation"}[self.top()] + " is over."
        return st, said

    async def stream_start(self, client, rate: int, width: int = 2, channels: int = 1):
        """audio-start for a stream whose ring is ours (proto_wyoming.c: no talking pattern while it plays)"""
        data = {"rate": rate, "width": width, "channels": channels}
        if self.enabled and self.usable():
            data["hassmic_ring"] = "client"
        await client.write_event(Event(type="audio-start", data=data))
