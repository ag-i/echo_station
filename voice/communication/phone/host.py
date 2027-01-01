"""PhoneHost: phone calls on the Echo (the parts are in contacts, incoming, echo_stream, dial, ai_calls, call_audio, events)."""
import asyncio, logging
import collections
import re
import time

from voice.live import Playout

from communication.phone.ai_calls import AiCallsMixin
from communication.phone.ami import Ami
from communication.phone.audio import Agc
from communication.phone.call import Call
from communication.phone.call_audio import CallAudioMixin
from communication.phone.contacts import ContactsMixin
from communication.phone.dial import DialMixin
from communication.phone.echo_stream import EchoStreamMixin
from communication.phone.events import EventsMixin
from communication.phone.incoming import IncomingMixin
from communication.phone.intercom import Intercom, IntercomMixin

log = logging.getLogger("echo.phone")


class PhoneHost(ContactsMixin, IncomingMixin, EchoStreamMixin, DialMixin, AiCallsMixin, IntercomMixin, CallAudioMixin,
                EventsMixin):
    """cfg: listen (host, port) | advertise "host:port" Asterisk connects to | ami (host, port, user, secret) or None |
    dial "PJSIP/trunk/sip:{number}@domain" | callerid | country | contacts (a JSON file: name -> number) | allow (the
    addresses that may connect) | ring_s | max_min | screen ("all": the assistant answers every call, "unknown": numbers
    that are no contact, "off": the Echo rings) | intercom (the assistant may ask the user on the Echo about a call)"""

    def __init__(self, brain, cfg, make_turn):
        self.brain, self.cfg, self.make_turn = brain, cfg, make_turn
        self.ami = Ami(*cfg.ami) if getattr(cfg, "ami", None) else None
        self.agc = Agc(getattr(cfg, "mic_target_db", -20.0), getattr(cfg, "mic_max_db", 45.0))
        self.agc_log = 0.0
        self.client = None
        self.sc = None                          # the link the call's stream is on
        self.call: Call | None = None
        self.ic: Intercom | None = None         # the Echo's stream asking the user about the call the assistant is on
        self.pending: dict[str, Call] = {}      # outgoing calls whose AudioSocket has not connected yet
        self.dead = collections.deque(maxlen=16)   # outgoing calls given up on: one that connects late is hung up
        self.playout: Playout | None = None
        self.wlock: asyncio.Lock | None = None
        self.tasks: list[asyncio.Task] = []
        self.run_wait: asyncio.Future | None = None   # a run-pipeline we sent: set once the Echo's run begins
        self.cmd = None                         # the Turn after a wake word: is it answer / decline / hang up?
        self.checking = False
        self.started = self.last_mic = 0.0
        self.mic_seen = False
        self.last = None
        self.on_event = None                    # fn(kind, text, **detail): the history (memory/store.py)
        self.server = None
        self.ev_task: asyncio.Task | None = None
        self.contacts: dict[str, str] = {}      # lower-cased name -> E.164 number
        self.names: dict[str, str] = {}         # lower-cased name -> the name as written
        self.store = None                       # store.Store: the AI call tasks (ai_calls)
        self.eleven = None                      # elevenlabs.ElevenTts: the assistant's voice on its calls (not the Echo's)
        self.ai_svc = None                      # the speech services of live mode: what an AI call talks with
        self.on_report = None                   # async fn(words): tell the user on the Echo how an AI call went
        self.unannounced: list[str] = []        # reports the Echo could not be told yet
        self.on_call = None                     # fn(record): each call that rang, when it ends (the dashboard's call history)
        self.load_contacts()

    # --- the Echo's link -----------------------------------------------------------------------------------------
    def attach(self, client) -> None:
        self.client = client
        if self.unannounced:
            asyncio.get_running_loop().call_later(4.0, lambda: asyncio.ensure_future(self._drain_reports()))

    def detach(self) -> None:
        self.client = None
        if self.ic is not None:                                 # the user cannot be asked: the agent takes a message
            self.ic.lost = True
            self.ic.decide("unavailable", why="the Echo went offline")
        if self.call and (not self.call.ai_id or self.call.patched):  # an AI call does not need the Echo
            asyncio.ensure_future(self.end("link"))

    def active(self) -> bool:
        """A call that uses the Echo (its speaker and microphone): an AI call does not, the Echo stays the user's, unless
        the user is asked about it on the intercom or took it"""
        c = self.call
        return c is not None and (not c.ai_id or c.patched or self.ic is not None)

    def status(self) -> dict:
        c = self.call
        if c:
            return {"active": True, "direction": c.direction, "state": c.state, "number": c.number, "name": c.name,
                    "ai": bool(c.ai_id), "ai_id": c.ai_id, "seconds": round(time.monotonic() - (c.answered or c.started), 1),
                    "screen": c.screen, "patched": c.patched, "intercom": self.ic is not None,
                    "holding": bool(c.agent and c.agent.holding)}
        return {"active": False, **(self.last or {})}

    def _event(self, text: str, **detail) -> None:
        if self.on_event:
            self.on_event("phone", text, **detail)

    async def voice(self, req) -> str | None:
        """A request heard in a run: None once it started (its stream carries the run on), else what to say"""
        if req[0] == "unknown":
            return self.unknown_words(req[1])
        if req[0] == "ai":                                       # the Echo is not used: this reply is all it says now
            instruction = req[3]
            if self.store and re.search(r"\b(the same|same (?:questions?|message|thing|things)|as before|as last time|as earlier|once more|repeat)\b", instruction, re.I):
                prev = self.store.ai_last_for(req[1])               # "call him again and ask the same questions"
                if prev:
                    log.info("phone: %r means the earlier message: %r", instruction, prev["instruction"])
                    instruction = prev["instruction"]
            try:
                ok, why = await self.dial_ai(req[1], req[2], instruction)
            except Exception as e:
                log.error("phone: %s", e)
                return "I could not place that call."
            return f"Okay, calling {req[2] or 'them'} now. I'll tell you what they say." if ok else why
        try:
            ok, why = await self.dial(req[1], req[2], in_run=True)       # heard in a run: its stream carries on
        except Exception as e:
            log.error("phone: %s", e)
            return "I could not place that call."
        return None if ok else why
