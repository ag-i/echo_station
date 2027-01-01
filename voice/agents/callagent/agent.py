"""CallAgent: talks on a phone call for the assistant (the parts are in dialogue and respond)."""
import asyncio, logging
import time

from voice.live import OUT_RATE, Playout
from voice.turns import TurnTaker

from agents.callagent.brief import Brief, message_ok, opening, sum_up_prompt
from agents.callagent.config import BARGE_COMMIT_MS, IDLE_S, MAX_S, OPEN_DELAY_S, OUTCOMES, SCREEN_OUTCOMES
from agents.callagent.dialogue import DialogueMixin
from agents.callagent.readings import pick
from agents.callagent.respond import RespondMixin, english

MAX_MSG_CUTS = 2              # the message is said again after being talked over, at most this often (a noisy street)

log = logging.getLogger("echo.callagent")


class CallAgent(DialogueMixin, RespondMixin):
    """on_intercom: async fn(info) -> {"decision": connect | message | decline | unavailable, "text": ...}: asks the user
    over the Echo while the person here holds (PhoneHost.ask_owner); None: no intercom on this call.
    turn_model: voice/smart_turn.SmartTurn (the person's turn ends when they sound finished), None: after 600 ms of quiet.
    chunked: their speech goes to speech-to-text in pieces, at their pauses, while they talk (voice/turns.py)"""

    def __init__(self, svc, send_audio, brief: Brief, *, max_s: float = MAX_S, idle_s: float = IDLE_S, on_intercom=None,
                 turn_model=None, chunked: bool = False, two_readings: bool = True):
        self.svc, self.b, self.max_s, self.idle_s = svc, brief, max_s, idle_s
        self.on_intercom = on_intercom
        self.playout = Playout(send_audio, OUT_RATE)
        self.two_readings = two_readings              # speech to text asked twice, its own language guess and English
        self.turns = TurnTaker(self._on_turn_event, self._transcribe, turn_model, chunked=chunked, min_rms=300,
                               barge_rms=1500, hangover_ms=600)
        self.barge = False                                # they talk over us: the voice is held until we know why
        self.owed = False                                 # a turn not yet answered: they went on talking
        self.stopped_at = 0.0                             # when they last finished a turn (for the reply's delay)
        self.q: asyncio.Queue = asyncio.Queue()
        self.hist: list[dict] = []
        self.transcript: list[dict] = []                  # {"t": seconds into the call, "who": "ai"|"them"|"note", "text"}
        self.t0 = time.monotonic()
        self.activity = self.t0
        self.resp: asyncio.Task | None = None
        self.user_talking = False
        self.ending = False
        self.prompted = False
        self.delivered = False                            # the message has been said aloud (by deliver(), never by the model alone)
        self.msg: dict | None = None                      # the message as it goes out: {"marks": [(end, sentence)], "queued", "hist"}
        self.msg_cuts = 0                                 # times it was talked over before it was all heard
        self.intro_heard = False                          # "This is Echo, ... calling for Alex." got out before a cut
        self.msg_heard = False                            # at the end: the request in the message got out to the line
        self.quick = False                                # ... in short, because they were busy
        self.left_anyway = False                          # ... into silence, before hanging up on it
        self.greets = 0
        self.waits = 0                                    # "hold on" before the message
        self.last_heard = ""                              # what the person said last (evidence for ending the call)
        self.refused_tool = False                         # the model tried to end the call without cause: say something instead
        self.outcome, self.summary, self.reason = "", "", ""
        self.caller = ""                                  # who called, as they said (a call answered for the user)
        self.heard = 0
        # the intercom: the person holds while the user is asked on the Echo
        self.holding = False
        self.held = 0.0                                   # seconds on hold: not counted against max_s
        self.intercoms = 0
        self.want_intercom: dict | None = None            # the model asked for it in this answer: started once it has spoken
        self.ic_task: asyncio.Task | None = None
        self.owner: list[dict] = []                       # what the user answered over the intercom, in order
        self.connected = False                            # the user took the call: the agent leaves the line
        self._ended = asyncio.Event()

    # --- the line -----------------------------------------------------------------------------------------------
    def on_mic(self, pcm16k: bytes) -> None:
        self.turns.feed(pcm16k, self.playout.playing() and not self.playout.paused)
        if self.barge and self.turns.speech_ms >= BARGE_COMMIT_MS:
            self.barge = False                            # they are saying something: what we were saying goes
            self._cut()

    def _put(self, pcm: bytes) -> None:
        """Speech out; the first after they finished a turn says how long they waited for it"""
        if self.stopped_at:
            log.info("callagent: first words %.1f s after they stopped", time.monotonic() - self.stopped_at)
            self.stopped_at = 0.0
        if self.turns.turn is not None and not self.barge:
            self.barge = True                             # they are talking: never start over them; held, and dropped
            self.playout.pause()                          # once it is clearly speech (on_mic), else it goes on
        self.playout.put(pcm)

    def _speaking(self) -> bool:
        return bool(self.resp and not self.resp.done()) or self.playout.playing()

    def _on_turn_event(self, ev: tuple) -> None:
        if ev[0] == "start":
            self.activity = time.monotonic()
            self.user_talking = True
            if self._speaking() and not self.barge:
                self.barge = True                         # held at once; dropped once it is clearly speech (on_mic)
                self.playout.pause()
        elif ev[0] == "turn":
            t = ev[1]
            if self.barge:                                # short: a backchannel, a cough, or a quick "no": go on for now
                self.barge = False
                t.interjection = True
                self.playout.resume()
            self.q.put_nowait(t)
        else:
            self.user_talking = False
            if self.barge:
                self.barge = False
                self.playout.resume()
            self._settle()

    def finish(self, reason: str) -> None:
        if not self._ended.is_set():
            self.reason = reason
            self._ended.set()

    def result(self) -> dict:
        """What came of the call, also when it was cut short"""
        screen = self.b.mode == "screen"
        outcome = self.outcome or {"silence": "no_response", "voicemail": "voicemail", "connected": "connected"}.get(self.reason, "other")
        if self.connected:
            outcome = "connected"
        if screen and self.reason == "silence" and self.heard and outcome == "no_response":
            outcome = "message" if self.summary else "no_message"
        if not screen and self.reason == "silence" and self.delivered and self.heard and not self.left_anyway:
            outcome = "delivered"                         # they took the message and had nothing to say back
        if not screen and self.reason == "remote" and self.msg_heard and self.heard and outcome == "other":
            outcome = "delivered"                         # they heard it all, then hung up (2026-12-09: "may not have been")
        summary = self.summary
        if not summary and self.heard:
            summary = " ".join(w for w in " ".join(x["text"] for x in self.transcript if x["who"] == "them").split()
                               if english(w))[:200]
        if outcome == "delivered" and not self.delivered:
            outcome = "other"                             # never report a delivery that did not happen
        valid = SCREEN_OUTCOMES if screen else OUTCOMES
        return {"outcome": outcome if outcome in valid else "other", "summary": summary, "reason": self.reason,
                "delivered": outcome == "delivered" and self.delivered, "quick": self.quick, "left_anyway": self.left_anyway,
                "caller": self.caller, "owner": list(self.owner), "intercoms": self.intercoms,
                "transcript": self.transcript, "seconds": round(time.monotonic() - self.t0, 1)}

    def _note(self, who: str, text: str) -> None:
        self.transcript.append({"t": round(time.monotonic() - self.t0, 1), "who": who, "text": text})
        if who != "them":                                 # their words are logged as heard; ours were not (2026-12-09)
            log.info("callagent: %s: %s", "says" if who == "ai" else who, text)

    async def _transcribe(self, pcm16k: bytes) -> str:
        """Their words.  With the HTTP speech-to-text, two readings at once and the one that makes sense (readings.py)"""
        both = getattr(self.svc, "readings", None) if self.two_readings else None
        pair = await both(pcm16k) if both else None
        if pair is None:
            return await self.svc.transcribe(pcm16k)
        said = next((x["text"] for x in reversed(self.transcript) if x["who"] == "ai"), "")
        complete = getattr(self.svc, "_complete", None)
        if complete is None:
            return pair[0]
        return await pick(complete, pair[0], pair[1], said)

    async def _sum_up(self) -> str:
        """What they said back, in a few English words, when the call ended before the model wrote it down (they hung up).
        2026-12-09: the report was their words run together and cut at 200 characters, Hindi script and all, read out"""
        them = [x["text"] for x in self.transcript if x["who"] == "them"]
        complete = getattr(self.svc, "_complete", None)
        if complete and them:
            who = self.b.first or "Them"
            lines = "\n".join(f'{"Assistant" if x["who"] == "ai" else who}: {x["text"]}'
                              for x in self.transcript if x["who"] in ("ai", "them"))
            try:
                out = " ".join((await asyncio.wait_for(complete(sum_up_prompt(self.b), lines, 120), 15)).split())
                if out and english(out):
                    return out
            except Exception as e:
                log.warning("callagent: could not sum up the call (%s)", e)
        return " ".join(w for w in " ".join(them).split() if english(w))[:200]

    # --- the call -----------------------------------------------------------------------------------------------
    async def run(self) -> dict:
        play = asyncio.ensure_future(self.playout.run())
        loop = asyncio.ensure_future(self._loop())
        for t in (play, loop):
            t.add_done_callback(self._died)
        try:
            await asyncio.sleep(OPEN_DELAY_S)
            if not self._ended.is_set():
                await self._say(opening(self.b))
                self.hist.append({"role": "assistant", "content": opening(self.b)})
                if self.b.mode == "callback" and not self.resp:
                    # they called: they can listen; the message at once, not "are you free?" (an answer to it was once taken for
                    # "hold on" and lost)
                    self.resp = asyncio.ensure_future(self._deliver())
            await self._ended.wait()
            if self.reason in ("done", "silence", "time", "connected"):
                await self.playout.drain()                # the goodbye is queued: let it be said
        finally:
            for t in (loop, play, self.resp, self.ic_task):
                if t:
                    t.cancel()
            self.turns.close()
            self.msg_heard = self._message_heard()        # before the clear: it counts what is dropped as gone out
            self.playout.clear()
        if not self.summary and self.heard and self.b.mode != "screen":
            self.summary = await self._sum_up()
        log.info("callagent: ended (%s): %s", self.reason, self.result()["outcome"])
        return self.result()

    def _died(self, task: asyncio.Task) -> None:
        if not task.cancelled() and task.exception():
            log.error("callagent: %s", task.exception(), exc_info=task.exception())
            self.finish("error")

    async def _loop(self) -> None:
        while True:
            try:
                utt = await asyncio.wait_for(self.q.get(), 0.25)
            except asyncio.TimeoutError:
                utt = None
            if utt:
                await self._on_utterance(utt)
            if self.holding:                              # on hold: no time limit, no "are you still there?"
                continue
            now = time.monotonic()
            if now - self.t0 - self.held > self.max_s and not self.ending:
                await self._time_up()
                return
            busy = ((self.resp and not self.resp.done()) or self.user_talking or self.playout.playing()
                    or not self.q.empty() or (self.ic_task and not self.ic_task.done()))
            if busy:                                      # quiet counts from when we (or they) stopped, not from their last
                self.activity = max(self.activity, now)   # words: an 18 s message was followed at once by "are you there?"
            idle = not busy
            if idle and now - self.activity > self.idle_s:
                if not self.prompted:
                    self.prompted = True
                    self.activity = now
                    await self._say("Hello? Are you still there?")
                else:
                    log.info("callagent: no one is talking")
                    await self._silence_end()
                    return

    def _message_heard(self) -> bool:
        """The part of the message that carries the request has gone out on the line"""
        m = self.msg
        if not self.delivered or m is None:
            return False
        got = " ".join(s for end, s in m["marks"] if end <= self.playout.played)
        return bool(got) and message_ok(got, self.b)

    def _message_cut(self) -> None:
        """They talk over the message.  If what got out of it does not carry the request, it was not given: it is said
        again once they stop (a message cut off early once counted as delivered)"""
        m = self.msg
        if not m or not self.delivered or self.msg_cuts >= MAX_MSG_CUTS:
            return
        heard = [s for end, s in m["marks"] if end <= self.playout.played]
        if m["queued"] and len(heard) == len(m["marks"]):
            return                                        # all of it was out already
        got = " ".join(heard)
        if heard and message_ok(got, self.b):
            return                                        # the request got out; only the "anything back?" was cut
        self.msg, self.msg_cuts = None, self.msg_cuts + 1
        self.delivered, self.quick = False, False
        self.intro_heard = self.intro_heard or any("calling assistant" in s for s in heard)
        if got:
            m["hist"]["content"] = got + " -"             # what they heard, then they talked
        elif m["hist"] in self.hist:
            self.hist.remove(m["hist"])
        self._note("note", "they talked over the message: it is said again")
        log.info("callagent: they talked over the message (out: %r): it is said again", got)

    def _cut(self) -> None:
        """The person speaks over us: stop at once"""
        busy = (self.resp and not self.resp.done()) or self.playout.playing()
        if busy:
            self.ending = False                           # a goodbye in the middle: they are not done
            self._message_cut()                           # before the clear: how much of the message got out
            log.info("callagent: barge-in, %.1f s of speech dropped", self.playout.clear() / (OUT_RATE * 2))
            if self.resp and not self.resp.done():
                self.resp.cancel()
        self.playout.resume()
