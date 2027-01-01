"""The Echo's wake word, picked from here: Home Assistant's wake word select is ESPHome's, so without it hassmic
2026-11-22 takes `hassmic-wake-word {"engine", "set"}` over Wyoming and answers each with `hassmic-wake-words`
(engine, active id, the engine's words, why an engine switch was refused).

Two engines: Amazon's (the firmware's "Alexa" and what Download from Amazon brought: "Echo", "Computer", ...; hears
best, has "<word>, stop") and microWakeWord (ESPHome's models such as "Hey Jarvis"; hears worse).  A word of the
other engine switches the engine first.  By voice: "change the wake word to Computer"; or the dashboard.

Two words can listen at once (hassmic 2026-12-23, "second"), both on the same engine: the first starts a normal request,
the second live mode (live_echo.wants_run).  "Make Ziggy the second wake word", "remove the second wake word".
"""
import asyncio
import logging
import re

from wyoming.event import Event

log = logging.getLogger("echo.wakeword")

ENGINES = ("amazon", "microwakeword")
CHANGE_RE = re.compile(r"\b(?:change|switch|set|make)\b.{0,20}\bwake ?word\b.{0,10}?\b(?:to|as)\b\W*(?P<w>.+?)\W*$"
                       r"|\buse\b\W*(?P<w2>.+?)\W+as (?:the |my )?wake ?word\b", re.I)
SECOND_RE = re.compile(r"\b(?:change|switch|set|make)\b.{0,20}\bsecond wake ?word\b.{0,10}?\b(?:to|as)\b\W*(?P<w>.+?)\W*$"
                       r"|\b(?:use|add|set|make)\b\W*(?P<w2>.+?)\W+(?:as |to be )?(?:the |my |a )?second wake ?word\b", re.I)
SECOND_OFF_RE = re.compile(r"\b(?:remove|delete|turn off|switch off|stop|disable|no)\b.{0,12}\bsecond wake ?word\b"
                           r"|\b(?:only|just) (?:use )?one wake ?word\b", re.I)
LIST_RE = re.compile(r"\b(?:what(?:'?s| is| are)?|which) (?:the |my )?wake ?words?\b|\blist (?:the )?wake ?words\b", re.I)


def change_request(text: str) -> str | None:
    """The word asked for in "change the wake word to Computer" / "use Alexa as the wake word", else None"""
    m = CHANGE_RE.search(text or "")
    if not m:
        return None
    return (m.group("w") or m.group("w2") or "").strip(" .!?\"'") or None


def second_request(text: str) -> str | None:
    """The word asked for in "make Ziggy the second wake word", "" for "remove the second wake word", else None.  Asked
    before change_request, which would take the first two for the only wake word"""
    if SECOND_OFF_RE.search(text or ""):
        return ""
    m = SECOND_RE.search(text or "")
    return ((m.group("w") or m.group("w2") or "").strip(" .!?\"'") or None) if m else None


def list_request(text: str) -> bool:
    return bool(LIST_RE.search(text or "")) and len((text or "").split()) <= 10


def norm(name: str) -> str:
    return " ".join(re.sub(r"\(.*?\)", " ", name or "").lower().replace("_", " ").split())


class WakeWords:
    def __init__(self):
        self.client = None
        self.state: dict | None = None     # the last hassmic-wake-words
        self.pending: list[asyncio.Future] = []
        self.lock = asyncio.Lock()

    def attach(self, client) -> None:
        self.client = client

    def detach(self) -> None:
        self.client = None
        for f in self.pending:
            if not f.done():
                f.cancel()
        self.pending.clear()

    async def ask(self, timeout: float = 4.0, **data) -> dict | None:
        """One hassmic-wake-word (engine=..., set=...), the answer to it; None: no Echo, or an older hassmic"""
        client = self.client
        if client is None:
            return None
        fut = asyncio.get_running_loop().create_future()
        async with self.lock:
            self.pending.append(fut)
            try:
                await client.write_event(Event(type="hassmic-wake-word", data=data))
            except Exception:
                self.pending.remove(fut)
                raise
        try:
            return await asyncio.wait_for(asyncio.shield(fut), timeout)
        except asyncio.TimeoutError:
            return None

    def on_words(self, data: dict) -> None:
        self.state = dict(data or {})
        while self.pending:
            f = self.pending.pop(0)
            if not f.done():
                f.set_result(self.state)
                break

    @staticmethod
    def find(state: dict, word: str) -> dict | None:
        want = norm(word)
        words = (state or {}).get("words") or []
        # an en-US set last: its Computer, Amazon and Ziggy are one model that knows the other words too
        words = sorted(words, key=lambda w: w["id"].endswith("en-US"))
        for w in words:                                   # the id or the name, as said; then the name's start
            if want in (norm(w["id"]), norm(w["name"])) or want == norm(w["id"]).replace(" en gb", ""):
                return w
        for w in words:
            if norm(w["name"]).startswith(want) or want.startswith(norm(w["name"])):
                return w
        return None

    async def choose(self, word: str) -> tuple[dict | None, str]:
        """The word picked by its name, on whichever engine has it: (the Echo's answer, what to say)"""
        st = await self.ask()
        if st is None:
            return None, "The Echo did not answer about wake words. It may need the latest update."
        w = self.find(st, word)
        if not w:                                         # the other engine's?
            other = "microwakeword" if st.get("engine") == "amazon" else "amazon"
            st2 = await self.ask(engine=other)
            w = self.find(st2, word) if st2 and st2.get("engine") == other else None
            if not w:
                if st2 and st2.get("engine") == other:
                    await self.ask(engine=st.get("engine"))       # back to where it was
                names = ", ".join(x["name"] for x in (st.get("words") or []))
                return st, f"I don't have a wake word called {word}. I have: {names}."
        got = await self.ask(set=w["id"])
        if got and got.get("active") == w["id"]:
            return got, f"Done. From now on, say {w['name']}."
        return got, f"I could not switch to {w['name']}."

    async def choose_second(self, word: str) -> tuple[dict | None, str]:
        """The word that listens beside the first and starts live mode; "" for none: (the Echo's answer, what to say)"""
        st = await self.ask()
        if st is None:
            return None, "The Echo did not answer about wake words. It may need the latest update."
        if "second" not in st:
            return st, "The Echo needs an update before it can listen for two wake words."
        first = next((w["name"] for w in st.get("words") or [] if w["id"] == st.get("active")), st.get("active"))
        if not word:
            got = await self.ask(second="")
            return got, f"Done. Only {first} wakes me now." if got and not got.get("second") else "I could not change that."
        w = self.find(st, word)
        if not w:
            names = ", ".join(x["name"] for x in st.get("words") or [] if x["id"] != st.get("active"))
            return st, (f"I can't use {word} beside {first}. Both wake words must come from the same engine. "
                        f"I have: {names or 'no other'}.")
        if w["id"] == st.get("active"):
            return st, f"{first} is the first wake word already."
        got = await self.ask(second=w["id"])
        if got and got.get("second") == w["id"]:
            return got, f"Done. {first} is for requests, and {w['name']} starts a live conversation."
        return got, f"I could not add {w['name']}."

    def spoken_list(self, st: dict | None) -> str:
        if not st:
            return "The Echo did not answer about wake words."
        act = next((w["name"] for w in st.get("words") or [] if w["id"] == st.get("active")), st.get("active"))
        second = next((w["name"] for w in st.get("words") or [] if w["id"] == st.get("second")), "")
        others = [w["name"] for w in st.get("words") or [] if w["id"] not in (st.get("active"), st.get("second"))]
        engine = "Amazon's" if st.get("engine") == "amazon" else "microWakeWord's"
        return f"The wake word is {act}, on {engine} engine." + (f" {second} starts a live conversation." if second else "") + (f" Also available: {', '.join(others)}." if others else "")
