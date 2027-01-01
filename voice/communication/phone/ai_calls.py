"""Calls the assistant makes by itself with something to say: the agent, its report, and trying again later."""
import asyncio, logging, re
import time
import uuid as uuidlib

from agents.callagent.agent import CallAgent
from agents.callagent.brief import Brief
from elevenlabs import VoiceOverride
from agents.callagent.brief import report as ai_report
from agents.callagent.config import SCREEN_MAX_S

from communication.phone.audio import frame
from voice.live import OUT_RATE
from communication.phone.call import Call
from communication.phone.config import AI_MAX_ATTEMPTS, AI_MIN_GAP_S, FRAME_MS
from communication.phone.words import STATUS_RE, TAIL_RE, normalize_number

log = logging.getLogger("echo.phone")


class AiCallsMixin:
    """Calls where the assistant talks (callagent)."""

    # --- calls the assistant makes and takes for the user ---------------------------------------------------------
    def call_status(self, text: str) -> str | None:
        """"Did you call Arjun?", "what did Rahul say?": what came of the last message call to that contact, in a sentence.
        None when the words are no such question or name no saved contact (2026-12-09: "Did you call Arjun?" rang him)"""
        m = STATUS_RE.match(text or "")
        if not m or self.store is None:
            return None
        target = TAIL_RE.sub("", (m.group(1) or m.group(2) or "").strip().lower())
        target = re.sub(r"^(?:my|the|to|up)\s+", "", target)
        target = re.sub(r"\s+(?:and\b.*|today|yet|already|back|again|earlier|just now)$", "", target)
        key = self._contact_in(target)
        if not key:
            return None
        number, name = self.contacts[key], self.names.get(key, key)
        first = name.split()[0].title() if name else key
        tail = lambda n: "".join(c for c in (n or "") if c.isdigit())[-10:]
        if self.call and tail(self.call.number) == tail(number):
            return f"I'm on the phone with {first} right now."
        rows = [r for r in self.store.ai_list(limit=60) if tail(r["number"]) == tail(number) and r.get("via") != "screen"]
        if not rows:
            return f"No, I haven't called {first} with a message lately."
        r = rows[0]
        if r["status"] in ("queued", "calling"):
            return f"I'm calling {first} with your message now."
        when = time.localtime(r["last_attempt"] or r["created"])
        at = time.strftime("%I:%M %p", when).lstrip("0")
        if time.strftime("%Y%m%d", when) != time.strftime("%Y%m%d"):
            at += time.strftime(" on %A", when)
        report = (r.get("report") or "").strip()
        if m.group(2):                                         # "what did he say?"
            return report or f"I called {first} at {at}, and have nothing from them yet."
        return f"Yes, at {at}. {report}" if report else f"Yes, I called {first} at {at}."

    def ai_ready(self) -> str:
        """Why the assistant cannot call for the user now, as words; "" when it can"""
        if self.ami is None:
            return "Calling out is not set up."
        if self.ai_svc is None or self.store is None:
            return "Calls on your behalf need live mode: the speech services are not on."
        return ""

    async def dial_ai(self, number: str, name: str = "", instruction: str = "", task_id: int | None = None) -> tuple[bool, str]:
        """The assistant phones number to give the message (a new one: instruction; a message that is waiting for another
        try: task_id).  The Echo is not used: it stays the user's, and is told how it went at the end"""
        why = self.ai_ready()
        if why:
            return False, why
        if task_id is not None and not number:
            t0 = self.store.ai_get(task_id)
            number = t0["number"] if t0 else ""
        num = normalize_number(number or "", self.cfg.country)
        if not num:
            return False, "That is not a number I can call."
        if self.call:
            return False, "I am on a call already."
        now = time.time()
        if task_id is None:
            instruction = " ".join((instruction or "").split())
            if not instruction:
                return False, "What should I tell them?"
            cap = getattr(self.cfg, "ai_max_per_day", 20)
            if sum(1 for t in self.store.ai_list(limit=200) if t["created"] > now - 86400 and t.get("via") != "screen") >= cap:
                return False, f"I have already made {cap} calls for you in a day. That is my limit."
            task_id = self.store.ai_add(num, name or self.name_of(num), instruction, getattr(self.cfg, "ai_ttl_h", 48.0))
            attempts = 0
        else:
            t = self.store.ai_get(task_id)
            if not t or t["status"] not in ("waiting", "queued"):
                return False, "That message is not waiting any more."
            if t["attempts"] >= AI_MAX_ATTEMPTS:
                return False, f"I have already tried {t['attempts']} times."
            if t["last_attempt"] and now - t["last_attempt"] < AI_MIN_GAP_S:
                return False, "I tried a moment ago. Give it a minute."
            num, name, attempts = t["number"], name or t["name"], t["attempts"]
        call = self.call = Call("out", num, name or self.name_of(num), str(uuidlib.uuid4()))
        call.ai_id = task_id
        self.pending[call.uid] = call
        self.store.ai_update(task_id, status="calling", attempts=attempts + 1, last_attempt=now)
        log.info("phone: the assistant calls %s for the user (message %d, try %d)", num, task_id, attempts + 1)
        self._event(f"AI call to {call.who()}: {self.store.ai_get(task_id)['instruction']}", number=num, ai_id=task_id)
        self.tasks = [asyncio.ensure_future(self._originate(call))]
        return True, ""

    async def _callback(self, uid: str, number: str, name: str, task: dict, waiting: bool) -> Call:
        """They rang back about a message: the assistant answers and delivers it, the Echo does not ring"""
        call = self.call = Call("in", number, name, uid)
        call.ai_id, call.callback = task["id"], True
        call.waiting = waiting
        if waiting:
            call.sock = asyncio.get_running_loop().create_future()
        self.store.ai_update(task["id"], status="calling", attempts=task["attempts"] + 1, last_attempt=time.time(), via="callback")
        log.info("phone: %s called back about message %d: the assistant answers", call.who(), task["id"])
        self._event(f"{call.who()} called back: the assistant answers to give your message", number=number, ai_id=task["id"])
        if waiting:
            await self._release(uid, True)                        # the dialplan answers; its AudioSocket connects
        return call

    def screens(self, number: str) -> bool:
        """Whether the assistant answers this incoming call for the user (cfg.screen), rather than the Echo ringing"""
        mode = getattr(self.cfg, "screen", "off")
        if mode == "off" or self.ai_ready():
            return False
        return mode == "all" or not (number and self.name_of(number))

    async def _screen(self, uid: str, number: str, name: str, waiting: bool) -> Call:
        """A call to the user: the assistant answers (who is it, what is it about, a message) and the Echo does not ring.
        If it cannot wait, the user is asked on the Echo (the intercom) and may take it.  Kept as an AI call (via "screen")
        for the dashboard: its transcript, what the caller wanted, and what the user was told"""
        call = self.call = Call("in", number, name, uid)
        call.screen, call.known = True, bool(number and self.name_of(number))
        call.ai_id = self.store.ai_add(number or "", name or "", "", 0.0)
        self.store.ai_update(call.ai_id, status="screening", via="screen", attempts=1, last_attempt=time.time())
        call.waiting = waiting
        if waiting:
            call.sock = asyncio.get_running_loop().create_future()
        log.info("phone: incoming from %s: the assistant answers", number or "(unknown)")
        self._event(f"incoming call from {call.who()}: the assistant answers", number=number, ai_id=call.ai_id)
        if waiting:
            await self._release(uid, True)                        # the dialplan answers; its AudioSocket connects
        return call

    def _start_agent(self, call: Call) -> None:
        t = self.store.ai_get(call.ai_id)
        cfg = self.cfg
        mode = "screen" if call.screen else "callback" if call.callback else "out"
        brief = Brief(name=call.name or t["name"] or "", number=call.number, instruction=t["instruction"],
                      mode=mode, owner=getattr(cfg, "owner", "Alex Morgan"),
                      alias=getattr(cfg, "alias", "Lex"), assistant=getattr(cfg, "assistant", "Echo"),
                      known=call.known if call.screen else bool(call.number and self.name_of(call.number)))
        call.brief = brief

        async def send(pcm24: bytes) -> None:                     # the agent's voice, a frame at a time, in real time
            if call.writer is None or self.call is not call:
                return
            call.txbuf += call.convert("voice", pcm24, OUT_RATE, call.rate)
            fb = call.rate * 2 * FRAME_MS // 1000
            try:
                while len(call.txbuf) >= fb:
                    call.writer.write(frame(call.kind, bytes(call.txbuf[:fb])))
                    del call.txbuf[:fb]
                    call.tx += fb
            except ConnectionError:
                call.txbuf.clear()

        svc = VoiceOverride(self.ai_svc, self.eleven) if self.eleven else self.ai_svc      # ElevenLabs speaks, on calls only
        max_s = getattr(cfg, "ai_max_s", 240.0)
        ask = (lambda info: self.ask_owner(call, info)) if getattr(cfg, "intercom", True) else None
        call.agent = CallAgent(svc, send, brief, max_s=max(max_s, SCREEN_MAX_S) if call.screen else max_s, on_intercom=ask,
                               turn_model=getattr(cfg, "turn_model", None), chunked=getattr(cfg, "stt_chunks", False),
                               two_readings=getattr(cfg, "stt_readings", True))
        call.agent_task = asyncio.ensure_future(self._agent_run(call))

    async def _agent_run(self, call: Call) -> None:
        try:
            await call.agent.run()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.exception("phone: the assistant's call failed: %s", e)
        if self.call is call:
            if call.agent is not None and call.agent.connected:
                await self._patch(call)                           # the user takes it: on the Echo from here
            else:
                await self.end("ai-done")                         # it said goodbye (or gave up): hang up

    async def _ai_finish(self, call: Call, res: dict | None, why: str) -> None:
        """The call for a message is over: what came of it into the task, then the user is told"""
        try:
            t = self.store.ai_get(call.ai_id)
            who = (call.name or t["name"] or "").split()[0] if (call.name or t["name"]) else (call.number or "them")
            now = time.time()
            if call.screen:                                        # a call the assistant answered for the user
                res = res or {"outcome": "no_response", "summary": "", "transcript": [], "caller": ""}
                out = "connected" if call.patched else res["outcome"]
                words = ai_report(call.brief, dict(res, outcome=out)) if call.brief else f"Missed call from {call.who()}."
                fields = dict(status="connected" if call.patched else "answered", outcome=out, summary=res["summary"],
                              report=words, transcript=res["transcript"], name=call.name or t["name"] or "")
                self.store.ai_update(call.ai_id, **fields)
                log.info("phone: answered call %d: %s: %s", call.ai_id, out, words or "(the user took it)")
                self._event(f"call from {call.who()} answered by the assistant: {words or 'put through to you'}",
                            number=call.number, ai_id=call.ai_id, status=fields["status"])
                if words and why != "voice":
                    await self._announce(words)
                return
            if res is None:                                        # never connected
                outcome = "no_answer" if why in ("no-answer", "missed") else "failed"
                status = "waiting"
                words = (f"{who} didn't pick up. I'll deliver your message if they call back." if outcome == "no_answer"
                         else f"The call to {who} did not go through. I'll try again if you ask, or when they call back.")
                fields = dict(status=status, outcome=outcome, report=words)
            else:
                out = "connected" if call.patched else res["outcome"]
                status = ("delivered" if res["delivered"] else "connected" if out == "connected" else "refused" if out == "refused"
                          else "failed" if out == "wrong_person" else "waiting")
                words = ai_report(call.brief, dict(res, outcome=out))
                trans = res["transcript"]
                if t.get("transcript"):                    # an earlier try's stays (2026-12-09: a call back wrote over it)
                    head = f"--- {'they called back' if call.callback else 'called again'} at {time.strftime('%H:%M')} ---"
                    trans = list(t["transcript"]) + [{"t": 0, "who": "note", "text": head}] + list(trans)
                fields = dict(status=status, outcome=out, summary=res["summary"], report=words, transcript=trans)
                if status == "delivered":
                    fields["delivered_at"] = now
            if t["status"] == "cancelled":                         # the user stopped waiting for it meanwhile: it stays so
                fields["status"] = "cancelled"
            self.store.ai_update(call.ai_id, **fields)
            log.info("phone: AI call %d: %s (%s): %s", call.ai_id, status, fields.get("outcome"), words)
            self._event(f"AI call to {call.who()}: {words or 'put through to you'}", number=call.number, ai_id=call.ai_id, status=status)
            if words and why != "voice":
                await self._announce(words)
        except Exception as e:
            log.exception("phone: AI call bookkeeping: %s", e)

    async def _announce(self, words: str) -> None:
        """Tell the user on the Echo; if it cannot be reached just now, when it is back"""
        if self.on_report and self.client is not None:
            try:
                await self.on_report(words)
                return
            except Exception as e:
                log.warning("phone: could not tell the Echo: %s", e)
        self.unannounced.append(words)

    async def _drain_reports(self) -> None:
        while self.unannounced and self.client is not None:
            words = self.unannounced.pop(0)
            try:
                await self.on_report(words)
            except Exception as e:
                log.warning("phone: could not tell the Echo: %s", e)
                self.unannounced.insert(0, words)
                return
            await asyncio.sleep(1.0)
