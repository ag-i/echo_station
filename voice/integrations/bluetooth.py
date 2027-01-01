"""Bluetooth on the Echo without Home Assistant: pair a phone (it plays through the Echo), find a speaker (the Echo
plays through it), switch between them.  hassmic 2026-11-22 takes `hassmic-bt {"do": ...}` over Wyoming and answers
each with `hassmic-bt-status`; it says `hassmic-bt-device` when a phone or speaker connects or goes.

By voice ("pair my phone", "find a Bluetooth speaker", "play on the speaker", "Bluetooth status") or the dashboard.
"""
import asyncio
import logging
import re
import time

from wyoming.event import Event

log = logging.getLogger("echo.bluetooth")

PAIR_SECONDS = 120                         # a2dp.h A2DP_PAIR_SECONDS
SEARCH_SECONDS = 60                        # a2dp.c OUT_SEARCH_S

RULES = [                                  # (pattern, do): the first that matches
    (r"\b(stop|cancel) (looking|searching) for (a |the )?speaker\b", "speaker-stop"),
    (r"\b(stop|cancel|end) (the )?(bluetooth )?(pairing|search(ing)?)\b", "pair-stop"),
    (r"\b(bluetooth (status|state)|what('?s| is) (connected|paired)|is (my |the |a )?(phone|speaker) connected)\b", "status"),
    (r"\b(play|switch|go|move|output|sound) (back )?(on|to|through|out of) (the )?echo\b|\b(disconnect|turn off|stop using) "
     r"(the |my )?(bluetooth )?(speaker|headphones?)\b|\bback (on|to) the echo\b", "speaker-off"),
    (r"\b(play|switch|go|move|output|sound) (on|to|through|out of) (the |my )?(bluetooth )?(speaker|headphones?)\b", "speaker-on"),
    (r"\b(find|search for|look for|connect|pair)( to)? (a |my |the |new )?(bluetooth )?(speaker|headphones?|earbuds|soundbar)\b",
     "speaker-search"),
    (r"\b(bluetooth pairing|pairing mode|pair (my |a |the |new )?(phone|device|laptop|tablet|ipad|iphone|mobile)|"
     r"connect (my |a |the )?(phone|device|laptop|tablet|mobile)|(turn on|start|enable) bluetooth|bluetooth (on|pair))\b", "pair"),
]
LEAD = r"^\W*(?:(?:hey|ok|okay|please|alexa|jarvis|echo|can you|could you|would you|now)\W+)*"   # said first, if at all
RULES = [(re.compile(LEAD + "(?:" + p + ")", re.I), d) for p, d in RULES]
COMMANDS = ("pair", "pair-stop", "speaker-search", "speaker-stop", "speaker-on", "speaker-off", "status")


def bt_request(text: str) -> str | None:
    if not text or len(text.split()) > 12:
        return None
    for rx, do in RULES:
        if rx.search(text):
            return do
    return None


class Bluetooth:
    def __init__(self, brain):
        self.brain = brain
        self.client = None
        self.status: dict | None = None    # the Echo's last hassmic-bt-status
        self.at = 0.0
        # The Echo answers every hassmic-bt with one hassmic-bt-status, in order: a future per command sent, oldest
        # first, so each answer goes to the command it is for (a late one too: it is that one's, never the next's)
        self.pending: list[asyncio.Future] = []
        self.lock = asyncio.Lock()
        self.devices: list[tuple[float, str, bool]] = []     # what came and went, newest last

    def attach(self, client) -> None:
        self.client = client
        self._background(self.ask("status"))

    def detach(self) -> None:
        self.client = None
        for f in self.pending:
            if not f.done():
                f.cancel()
        self.pending.clear()

    @staticmethod
    def _background(coro) -> None:
        """A status refresh nobody waits for: its failure (the link just went) is logged, not left unretrieved"""
        def done(t: asyncio.Task):
            if not t.cancelled() and t.exception():
                log.debug("bluetooth: background status: %s", t.exception())
        asyncio.ensure_future(coro).add_done_callback(done)

    async def ask(self, do: str, timeout: float = 3.0) -> dict | None:
        """Send one command; the status the Echo answers it with (None: an older hassmic, or no Echo)"""
        client = self.client
        if client is None:
            return None
        fut = asyncio.get_running_loop().create_future()
        async with self.lock:                     # sent in the order queued, so answers line up with them
            self.pending.append(fut)
            try:
                await client.write_event(Event(type="hassmic-bt", data={"do": do}))
            except Exception:
                self.pending.remove(fut)
                raise
        try:
            return await asyncio.wait_for(asyncio.shield(fut), timeout)
        except asyncio.TimeoutError:
            return None                           # its answer, if it comes, is still taken off the queue for it

    async def command(self, do: str, settle: float = 1.0) -> dict | None:
        """A command, then the status once the Echo's Bluetooth thread has acted on it: the answer to the command
        itself is sent before that (proto_wyoming.c bt_command: a2dp.c's calls only set what its thread does next)"""
        if await self.ask(do) is None:
            return None
        if do == "pair-stop":                     # "stop" means both: a2dp_pair(0) leaves a speaker search running
            await self.ask("speaker-stop")
        if do == "status":
            return self.status
        await asyncio.sleep(settle)
        return await self.ask("status")

    def on_status(self, data: dict) -> None:
        self.status, self.at = dict(data or {}), time.time()
        while self.pending:
            f = self.pending.pop(0)
            if not f.done():
                f.set_result(self.status)
                break
            # done: cancelled by a detach; its answer was this one, so it ends here

    def on_device(self, data: dict) -> str:
        data = data or {}
        name = str(data.get("name") or "a device")
        on = data.get("on") is True or data.get("on") in (1, "1", "true")     # proto_wyoming.c sends JSON true/false
        self.devices = (self.devices + [(time.time(), name, on)])[-20:]
        self._background(self.ask("status"))
        return f"Connected to {name}." if on else f"Disconnected from {name}."

    def spoken(self, do: str, st: dict | None) -> str:
        """The reply to a voice request, from what the Echo said back"""
        if st is None:
            return "The Echo did not answer about Bluetooth. It may need the latest update."
        if not st.get("present"):
            return "This Echo's Bluetooth is not available."
        me = self.brain.status.get("echo") or "the Echo"
        speaker = st.get("speaker") or "none"
        if do == "pair":
            return (f"Bluetooth pairing is on for two minutes. On your phone, open Bluetooth and pick {me}."
                    if st.get("pairing") else "I could not turn on pairing.")
        if do == "pair-stop":
            still = [x for x, k in (("pairing", "pairing"), ("the speaker search", "searching")) if st.get(k)]
            return "Stopped." if not still else f"Could not stop {' and '.join(still)}; it ends by itself shortly."
        if do == "speaker-stop":
            return "Stopped looking for a speaker." if not st.get("searching") else "Still looking; it stops within a minute."
        if do == "speaker-search":
            return ("Looking for a Bluetooth speaker for a minute. Put it in pairing mode now, close to me."
                    if st.get("searching") else "I could not start looking for a speaker.")
        paired = not speaker.lower().startswith(("none", "searching"))
        name = speaker.split(":")[0].strip() if paired else ""
        if do == "speaker-on":
            if st.get("speaker_on") and paired:
                return f"Playing on {name}."
            if st.get("searching"):
                return "No speaker paired yet. Looking for one: put it in pairing mode now, close to me."
            if paired:
                return f"{name} is paired but not connected. Switch it on and I will play on it."
            return "I could not switch to a speaker."
        if do == "speaker-off":
            return "Playing on the Echo again." if not st.get("speaker_on") else "I could not switch back to the Echo."
        bits = []
        if st.get("pairing"):
            bits.append("pairing is on")
        if st.get("searching"):
            bits.append("looking for a speaker")
        bits.append(f"speaker: {speaker}" + ("" if st.get("speaker_on") else ", not in use"))
        last = next((n for _, n, on in reversed(self.devices) if on), None)
        if last:
            bits.append(f"last connected: {last}")
        return "Bluetooth: " + "; ".join(bits) + "."
