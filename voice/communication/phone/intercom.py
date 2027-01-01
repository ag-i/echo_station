"""The intercom: a caller holds while the assistant asks the user on the Echo, then puts the call through to him, passes on
what he said, or takes a message.  Also what the user tells the Echo about a call the assistant is on ("put him
through", "tell him I'm coming", "who is it?") in a request of his own.

    the caller <-> Asterisk <-> CallAgent ("please hold on")       the user <-> the Echo (a duplex stream, hassmic -D)
                                     \\_____ ask_owner(info) ____________/
    "put him through" / the action button -> the agent says so and leaves the line; the call goes on the Echo's stream
    "tell him ..."                        -> the agent says it on the line; the Echo's stream closes
    "no" / "take a message" / no answer   -> the agent takes a message; the Echo's stream closes

The Echo's side is the stream a call uses (echo_stream.py): a run-pipeline for the microphone, an audio stream fed in
real time.  While it is the intercom's, what the microphone hears goes to the intercom (events.on_mic), not to the line.
"""
import asyncio, json, logging
import re
import time

from wyoming.audio import AudioStop

from voice.live import JUNK, Vad, _norm

from agents.callagent.brief import number_words
from communication.phone.audio import tone
from communication.phone.call import Call
from communication.phone.config import (ECHO_RATE, IC_ASK_TEXT_RE, IC_BUSY_WAIT_S, IC_CONNECT_RE, IC_DECLINE_RE, IC_LISTEN_S,
                                        IC_MAX_S, IC_TELL_RE, IC_WAKE_RE, IC_WHO_RE, IC_YES_RE, SAY_CONNECT_RE, SAY_DECLINE_RE,
                                        SAY_HANGUP_RE, SAY_TELL_RE, SAY_WHO_RE)

log = logging.getLogger("echo.phone")

IC_BYE = {"message": "Okay, I'll tell them.", "decline": "Okay, I'll take a message.", "unavailable": "I'll take a message."}


def chime() -> bytes:
    """Two notes, down: someone wants you (not the ring of a call)"""
    gap = bytes(int(ECHO_RATE * 0.06) * 2)
    return tone(ECHO_RATE, (880, 1320), 0.22, 0.2) + gap + tone(ECHO_RATE, (660, 990), 0.32, 0.2) + bytes(int(ECHO_RATE * 0.25) * 2)


class Intercom:
    """One question to the user about a call on hold: the Echo's stream while it lasts, and his answer"""

    def __init__(self, call: Call, info: dict):
        self.call, self.info = call, info
        self.vad = Vad(hangover_ms=700)
        self.q: asyncio.Queue = asyncio.Queue()
        self.done = asyncio.get_running_loop().create_future()
        self.play: asyncio.Task | None = None           # the Echo's stream (Playout.run)
        self.talk: asyncio.Task | None = None           # the conversation with the user
        self.flushed = False                            # the action button: the Echo dropped our stream and began a run
        self.lost = False                               # the Echo moved on (a run of its own, the link went): no audio-stop
        self.paused_music = False
        self.want_text = False                          # "give him a message": his next words are it
        self.heard: list[str] = []
        self.t0 = time.monotonic()

    def decide(self, decision: str, **kw) -> None:
        if not self.done.done():
            self.done.set_result({"decision": decision, **kw})


class IntercomMixin:
    """The intercom, and putting a call the assistant is on through to the Echo."""

    def intercom_ready(self) -> str:
        """Why the user cannot be asked on the Echo now, as words; "" when he can"""
        b = self.brain
        if not getattr(self.cfg, "intercom", True):
            return "the intercom is off"
        if self.client is None:
            return "the Echo is not connected"
        if self.ic is not None:
            return "the intercom is in use"
        if (b.meeting and b.meeting.active()) or (b.live and b.live.active()):
            return "the Echo is busy (a meeting or live mode)"
        return ""

    # --- asking the user: the agent's on_intercom -----------------------------------------------------------------
    async def ask_owner(self, call: Call, info: dict) -> dict:
        """The caller holds; the user is asked on the Echo.  {"decision": connect | message | decline | unavailable, ...}.
        On connect the Echo's stream stays open: it becomes the call's once the agent has left the line (_patch)"""
        why = self.intercom_ready() if self.call is call else "the call is over"
        if why:
            log.info("phone: intercom: %s", why)
            return {"decision": "unavailable", "why": why}
        ic = self.ic = Intercom(call, info)
        self._event(f"intercom: {call.who()} is holding; asking you on the Echo", number=call.number, ai_id=call.ai_id)
        try:
            await self._ic_open(ic)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("phone: intercom: could not open the Echo's stream: %s", e)
            if self.ic is ic:
                self.ic = None
            return {"decision": "unavailable", "why": str(e)}
        ic.talk = asyncio.ensure_future(self._ic_talk(ic))
        ic.talk.add_done_callback(lambda t: t.cancelled() or not t.exception() or log.error("phone: intercom: %r", t.exception()))
        try:
            res = await asyncio.wait_for(asyncio.shield(ic.done), IC_MAX_S)
        except asyncio.TimeoutError:
            res = {"decision": "unavailable", "why": "no answer"}
        finally:
            if not ic.talk.done():
                ic.talk.cancel()
        log.info("phone: intercom: %s after %.0f s", res, time.monotonic() - ic.t0)
        self._event(f"intercom: you said {res['decision']}" + (f": {res['text']}" if res.get("text") else ""),
                    number=call.number, ai_id=call.ai_id)
        if res["decision"] != "connect" and self.ic is ic:
            await self._ic_close(ic, IC_BYE.get(res["decision"], ""))
        return res

    async def _ic_open(self, ic: Intercom) -> None:
        b = self.brain
        end = time.monotonic() + IC_BUSY_WAIT_S                  # the user may be in the middle of a request of his own
        while getattr(b, "status", {}).get("state") in ("listening", "thinking", "speaking") and time.monotonic() < end:
            await asyncio.sleep(0.25)
        await self._run_first()
        ic.paused_music = await self._pause_music()
        ic.play = await self._stream(ic.call, watch=False)

    async def _ic_close(self, ic: Intercom, words: str = "") -> None:
        """The question is answered (not by putting the call through): the Echo's stream ends, its music goes on"""
        if self.ic is ic:
            self.ic = None
        if ic.talk and ic.talk is not asyncio.current_task() and not ic.talk.done():
            ic.talk.cancel()
        try:
            if words and self.playout is not None and not ic.lost:
                await self.say(words)
                try:
                    await asyncio.wait_for(self.playout.drain(), 8.0)
                except asyncio.TimeoutError:
                    pass
        finally:
            if ic.play:
                ic.play.cancel()
            client, self.sc, self.playout = self.sc, None, None
            ring = getattr(self.brain, "ring", None)
            if ring:
                ring.layer("phone", False)
            if client is not None and not ic.lost:
                try:
                    async with self.wlock:
                        await client.write_event(AudioStop().event())
                except Exception as e:
                    log.warning("phone: intercom: the Echo's link: %s", e)
            if ic.paused_music:
                await self._resume_music()

    def _ic_who(self, ic: Intercom) -> str:
        c, caller = ic.call, " ".join(str(ic.info.get("caller") or "").split())
        if c.known and c.name:
            return c.name.split()[0]
        if caller and caller.lower() not in ("unknown", "the caller", "caller", "someone"):
            return caller
        return c.name or f"someone from {number_words(c.number)}"

    async def _ic_say(self, ic: Intercom, text: str) -> None:
        if self.playout is None or ic.lost:
            return
        await self.say(text)
        await self.playout.drain()                                # cut short when he talks over it (on_mic)

    async def _ic_talk(self, ic: Intercom) -> None:
        """Tell the user who is holding and why, and listen for what he wants"""
        first = (getattr(self.cfg, "owner", "") or "").split()[0] if getattr(self.cfg, "owner", "") else ""
        who = self._ic_who(ic)
        why = (ic.info.get("reason") or "").strip().rstrip(".")
        said = (ic.info.get("said") or "").strip().rstrip(".")
        what = f"{why}." if why else f"They said: {said}." if said else ""
        head = (f"{first + ', ' if first else ''}sorry to disturb you. An urgent call from {who}." if ic.info.get("urgent")
                else f"{first + ', ' if first else ''}{who} is on the phone and wants to talk to you.")
        if self.playout is not None:
            self.playout.put(chime())
        await self._ic_say(ic, f"{head} {what} Should I put them through, or give them a message?")
        asked = 0
        while not ic.done.done():
            try:
                pcm = await asyncio.wait_for(ic.q.get(), IC_LISTEN_S)
            except asyncio.TimeoutError:
                asked += 1
                if asked >= 2:
                    ic.decide("unavailable", why="no answer on the Echo")
                    return
                await self._ic_say(ic, f"{who} is holding. Should I put them through? You can also press the action button.")
                continue
            text = await self._ic_hear(pcm)
            if not text:
                continue
            ic.heard.append(text)
            d = await self._ic_understand(ic, text)
            log.info('phone: intercom: heard "%s": %s', text, d)
            kind = d.get("decision")
            if kind in ("connect", "decline"):
                ic.decide(kind)
                return
            if kind == "message" and d.get("text"):
                ic.decide("message", text=d["text"])
                return
            if kind == "ask_text":
                ic.want_text = True
                await self._ic_say(ic, "What should I tell them?")
            elif kind == "question":
                await self._ic_say(ic, (d.get("answer") or f"It's {who}. {what}").strip() + " Should I put them through?")
            else:
                await self._ic_say(ic, f"Sorry? Should I put {who} through, or tell them something?")

    async def _ic_hear(self, pcm: bytes) -> str:
        try:
            text = (await self.ai_svc.transcribe(pcm)).strip()
        except Exception as e:
            log.warning("phone: intercom: speech to text: %s", e)
            return ""
        text = IC_WAKE_RE.sub("", text).strip()
        return "" if not text or _norm(text) in JUNK else text

    async def _ic_understand(self, ic: Intercom, text: str) -> dict:
        """What the user wants done with the call: words first (most answers are plain), the model when they are not"""
        if IC_TELL_RE.search(text):
            return {"decision": "message", "text": text}
        if IC_ASK_TEXT_RE.search(text):
            return {"decision": "ask_text"}
        if IC_CONNECT_RE.search(text):
            return {"decision": "connect"}
        if ic.want_text:
            return {"decision": "message", "text": text}
        if IC_DECLINE_RE.search(text):
            return {"decision": "decline"}
        if IC_YES_RE.search(text) and len(text.split()) <= 6:
            return {"decision": "connect"}
        if IC_WHO_RE.search(text):
            return {"decision": "question"}
        return await self._ic_model(ic, text)

    async def _ic_model(self, ic: Intercom, text: str) -> dict:
        owner = getattr(self.cfg, "owner", "the owner")
        heard = " / ".join(x["text"] for x in (ic.call.agent.transcript if ic.call.agent else []) if x["who"] == "them")[-600:]
        prompt = (f"You relay a phone call for {owner}. A caller is on hold: {self._ic_who(ic)}. "
                  f"Why: {ic.info.get('reason') or ic.info.get('said') or 'not said'}. What the caller said: {heard or 'nothing yet'}.\n"
                  f"{owner} just answered you on the speaker in his room: \"{text}\"\n"
                  "What does he want? Answer with JSON only, one of: {\"decision\": \"connect\"} (he takes the call), "
                  "{\"decision\": \"message\", \"text\": \"what to tell the caller, as he said it\"}, {\"decision\": \"decline\"} "
                  "(not now: take a message), {\"decision\": \"question\", \"answer\": \"one short sentence answering him "
                  "about the call\"}, or {\"decision\": \"unclear\"}.")
        try:
            out = ""
            async def run():
                nonlocal out
                async for kind, val in self.ai_svc.llm_stream([{"role": "system", "content": prompt},
                                                               {"role": "user", "content": text}], []):
                    if kind == "text":
                        out += val
            await asyncio.wait_for(run(), 10.0)
            m = re.search(r"\{.*\}", out, re.S)
            d = json.loads(m.group(0)) if m else {}
            if d.get("decision") in ("connect", "message", "decline", "question"):
                return d
        except Exception as e:
            log.warning("phone: intercom: the model: %s", e)
        return {"decision": "unclear"}

    # --- putting the call through -----------------------------------------------------------------------------
    async def _patch(self, call: Call) -> None:
        """The user takes the call: the agent has left the line; the caller now talks with him on the Echo, as on any call"""
        agent = call.agent
        call.agent_result = agent.result() if agent else None
        call.agent, call.patched = None, True
        ic, self.ic = self.ic, None
        if ic and ic.talk and not ic.talk.done():
            ic.talk.cancel()
        try:
            if ic is None or ic.play is None or ic.lost or self.sc is None:
                if ic and ic.play:
                    ic.play.cancel()
                await self._open(call)                           # a stream of its own (the intercom's is gone)
            elif ic.flushed:
                ic.play.cancel()                                 # the action button: the Echo dropped what it was sent
                await self._reopen(call)
            else:
                self.tasks = [ic.play, asyncio.ensure_future(self._watch(call))]
                self.started = time.monotonic()
        except Exception as e:
            log.error("phone: could not put the call through to the Echo: %s", e)
            await self.end("failed")
            return
        if self.playout:
            self.playout.clear()
        log.info("phone: %s put through to the Echo", call.who())
        self._event(f"{call.who()} put through to you on the Echo", number=call.number, ai_id=call.ai_id)

    # --- what the user tells the Echo about a call the assistant is on (core/handle.py) ----------------------------
    def screen_request(self, text: str):
        """("connect",) / ("message", words) / ("decline",) / ("who",) / ("hangup",) for a request about the call the
        assistant is on; None for anything else (it is then not about the call)"""
        c = self.call
        if not c or not c.ai_id or c.patched or c.agent is None or self.ic is not None:
            return None
        if SAY_CONNECT_RE.search(text):
            return ("connect",)
        m = SAY_TELL_RE.search(text)
        if m:
            return ("message", text[m.start():].strip())
        if SAY_DECLINE_RE.search(text):
            return ("decline",)
        if SAY_WHO_RE.search(text):
            return ("who",)
        if SAY_HANGUP_RE.search(text):
            return ("hangup",)
        return None

    async def screen_voice(self, req) -> str | None:
        """Carry out a screen_request heard in a run: None once the call's stream carries the run on, else what to say"""
        c = self.call
        if not c or c.agent is None:
            return "The call has ended."
        who = c.name or c.agent.caller or "the caller"
        if req[0] == "connect":
            ic = self.ic = Intercom(c, {})
            ic.decide("connect")
            try:
                ic.paused_music = await self._pause_music()
                ic.play = await self._stream(c, watch=False)     # inside this run: its microphone carries on
            except Exception as e:
                log.error("phone: could not open the Echo's stream: %s", e)
                self.ic = None
                return "I could not put the call through."
            log.info("phone: the user takes the call from %s", c.who())
            c.agent.owner_reply({"decision": "connect"})
            return None
        if req[0] == "message":
            c.agent.owner_reply({"decision": "message", "text": req[1]})
            return f"Okay, I'll tell {who.split()[0] if who != 'the caller' else 'them'}."
        if req[0] == "decline":
            c.agent.owner_reply({"decision": "decline"})
            return "Okay, I'll take a message."
        if req[0] == "who":
            said = " ".join(x["text"] for x in c.agent.transcript if x["who"] == "them")[-240:]
            return (f"{who} is on the line." + (f" They said: {said}" if said else " They haven't said much yet.")
                    + " Say put them through to talk to them.")
        await self.end("voice")
        return "Okay, I hung up."
