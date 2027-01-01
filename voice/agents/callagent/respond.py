"""Answering the person: the language model's round, its tools and the voice."""
import asyncio, logging, re
import json
import time

from voice.live import Splitter

from agents.callagent.brief import system_prompt
from agents.callagent.config import (BYE_FALLBACK, CLOSE_RE, EMERGENCY_RE, EVIDENCE, FETCH_RE, FINISH, FINISH_EARLY,
                                     FINISH_SCREEN, INTERCOM, OUTCOMES, ROUNDS, SCREEN_OUTCOMES)

log = logging.getLogger("echo.callagent")

# What it said back to check it heard them ("..., right?"), and an answer to that which is not a yes
CHECK_RE = re.compile(r"\b(right|correct|is that it|is that so|did i get (that|it|you) right)\s*\?\s*$", re.I)
NO_RE = re.compile(r"^\W*(no\b|nope\b|nah\b|not\b|nahi|nahin|nai\b|naa?\b|galat|wrong|नहीं|नही|ना\b)", re.I)


def english(text: str) -> bool:
    """Written in Latin letters (English): not Devanagari, Urdu or any other script"""
    letters = [c for c in text if c.isalpha()]
    return not letters or sum(c.isascii() for c in letters) >= 0.8 * len(letters)


class RespondMixin:
    """The model's reply to the person."""

    # --- one answer ---------------------------------------------------------------------------------------------
    async def _respond(self) -> None:
        q: asyncio.Queue = asyncio.Queue()
        worker = asyncio.ensure_future(self._tts_worker(q))
        said: list[str] = []
        spoke = False                                         # anything said in this answer, over all its rounds
        everything: list[str] = []
        try:
            for _ in range(ROUNDS):
                calls = await self._round(q, said)
                spoke = spoke or bool(said)
                everything += said
                if not calls:
                    if said:
                        self.hist.append({"role": "assistant", "content": " ".join(said)})
                    break
                self.hist.append({"role": "assistant", "content": " ".join(said) or None, "tool_calls": [
                    {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
                    for c in calls]})
                for c in calls:
                    self.hist.append({"role": "tool", "tool_call_id": c["id"], "content": self._tool(c)})
                said.clear()
                if self.ending or self.want_intercom:
                    break
            if (not self.want_intercom and not self.ending and self.b.mode == "screen" and self._may_intercom()
                    and FETCH_RE.search(" ".join(everything))):
                # "I'll get Alex for you" with no intercom call (gemma4, one answer in four): do what it said
                res = self._intercom_tool({"caller": self.caller or self.b.name or "", "reason": self.last_heard})
                log.info("callagent: it said it would get %s but called no intercom: %s", self.b.owner_first, res.split(":")[0])
            await q.put(None)
            await worker
            if getattr(self, "foreign", False) and not spoke and not self.ending:
                self.foreign = False                    # all it had was another language: never leave them in silence
                await self._say_hist("Sorry, could you say that once more?")
            if self.refused_tool and not spoke and not self.ending:
                self.refused_tool = False
                if self.b.mode == "screen" or self.delivered:
                    await self._say_hist(f"Is there anything else you'd like me to tell {self.b.him}?")
                else:
                    await self._say(f"Sorry, this is {self.b.assistant}, AI calling assistant, calling for {self.b.owner_first}. "
                                    "Are you free for two minutes?")
            if self.want_intercom:
                info, self.want_intercom = self.want_intercom, None
                if not spoke:                               # the model went straight to the tool: they are told to hold
                    await self._say_hist(f"Please hold on a moment, let me check if {'he' if self.b.him == 'him' else self.b.him} is available.")
                self.start_intercom(info)
            elif self.ending:
                if not spoke:
                    await self._say(BYE_FALLBACK)           # a finish without a goodbye: never hang up in silence
                await self.playout.drain()
                self.finish("done")
        except asyncio.CancelledError:
            worker.cancel()
            while not q.empty():
                if (fut := q.get_nowait()) is not None:
                    fut.cancel()
            if said:
                self.hist.append({"role": "assistant", "content": " ".join(said)})
            raise
        except Exception as e:
            log.error("callagent: the model failed: %s", e)
            worker.cancel()
            await self._say("Sorry, could you say that again?")
        finally:
            self.activity = time.monotonic()
            del self.hist[:-40]
            while self.hist and self.hist[0]["role"] == "tool":
                self.hist.pop(0)

    def _tools(self) -> list[dict]:
        tools = [FINISH_SCREEN if self.b.mode == "screen" else FINISH if self.delivered else FINISH_EARLY]
        if self._may_intercom():
            tools.append(INTERCOM)
        return tools

    async def _round(self, q, said: list[str]) -> list[dict]:
        msgs = [{"role": "system", "content": system_prompt(self.b, self.delivered, self.owner, self._may_intercom())}, *self.hist]
        split, calls = Splitter(eager=True), []

        def say(sentence: str):
            if not english(sentence):                     # English only (2026-12-09): a sentence in another script is
                log.warning("callagent: not English, not said: %r", sentence)   # not said
                self.foreign = True
                return
            said.append(sentence)
            self._note("ai", sentence)
            q.put_nowait(asyncio.ensure_future(self.svc.speak(sentence)))

        async for kind, val in self.svc.llm_stream(msgs, self._tools()):
            if kind == "text":
                for s in split.feed(val):
                    say(s)
            else:
                calls.append(val)
        for s in split.flush():
            say(s)
        return calls

    async def _tts_worker(self, q: asyncio.Queue) -> None:
        while (fut := await q.get()) is not None:
            try:
                self._put(await fut)
            except Exception as e:
                log.warning("callagent: voice failed: %s", e)

    def _tool(self, call: dict) -> str:
        if call["name"] not in ("finish_call", "intercom"):
            return f"error: no tool called {call['name']}"
        try:
            args = json.loads(call["arguments"] or "{}")
        except ValueError:
            return "error: the arguments were not valid JSON"
        if call["name"] == "intercom":
            return self._intercom_tool(args)
        out = str(args.get("outcome", "other")).strip().lower().replace(" ", "_")
        if self.b.mode == "screen":
            return self._finish_screen(out, args)
        if out == "delivered" and not self.delivered:
            log.warning("callagent: the model tried to end the call as delivered before the message was said: refused")
            return "error: the message has not been given yet; it is said for you when the person agrees to listen. Carry on."
        out = out if out in OUTCOMES else "other"
        if out == "delivered" and self._no_to_readback():
            self.readback_asks = getattr(self, "readback_asks", 0) + 1
            log.warning("callagent: the model ended the call on %r, said to its read-back: refused", self.last_heard)
            return (f"error: they did not say yes to what you said back (\"{self.last_heard}\"). Do not end the call: ask "
                    f"them once more, simply, what they would like you to tell {self.b.owner_first}.")
        if not self.delivered:
            # before the message: only for a reason the person gave (the model likes to bail with no word at all)
            evid = EVIDENCE.get(out)
            ok = bool(evid and evid.search(self.last_heard)) if out in EVIDENCE else \
                any(r.search(self.last_heard) for r in EVIDENCE.values())
            if out == "no_response":
                ok = self.heard == 0
            if not ok:
                log.warning("callagent: the model tried to end the call as %s but %r does not say so: refused", out, self.last_heard)
                self.refused_tool = True
                return "error: the person did not say that. Answer them in one short sentence and ask again whether they have two minutes. Do not end the call."
        self.outcome = out
        self.summary = " ".join(str(args.get("summary", "")).split())[:600]
        self.ending = True
        log.info("callagent: finish_call %s: %s", self.outcome, self.summary)
        return "ok"

    def _no_to_readback(self) -> bool:
        """Their answer to "..., right?" starts with no (or mixes no and yes): not a yes.  Asked once"""
        if getattr(self, "readback_asks", 0) >= 1 or not NO_RE.match(self.last_heard or ""):
            return False
        ours = [x for x in self.transcript if x["who"] in ("ai", "them")]
        i = max((k for k, x in enumerate(ours) if x["who"] == "them"), default=-1)
        before = " ".join(x["text"] for x in ours[:i] if x["who"] == "ai")[-160:] if i > 0 else ""
        return bool(CHECK_RE.search(before))

    def _intercom_tool(self, args: dict) -> str:
        if not self._may_intercom():
            return f"error: {self.b.owner_first} cannot be asked now. Take a message instead."
        caller = " ".join(str(args.get("caller", "")).split())[:80]
        reason = " ".join(str(args.get("reason", "")).split())[:200]
        heard = " ".join(x["text"] for x in self.transcript if x["who"] == "them")
        if self.b.mode == "screen" and not self.b.known and not (EMERGENCY_RE.search(heard) or EMERGENCY_RE.search(reason)):
            # someone the user does not know is put through only when it is urgent in their own words
            log.info("callagent: intercom for an unknown caller with no urgency (%r): refused", reason)
            return (f"error: {self.b.owner_first} only takes urgent calls from people he does not know. Take a message "
                    "instead, unless they tell you it is urgent.")
        self.caller = self.caller or caller
        self.want_intercom = {"caller": caller or self.b.name, "reason": reason, "urgent": bool(EMERGENCY_RE.search(heard + " " + reason))}
        log.info("callagent: intercom asked for: %s", self.want_intercom)
        return "ok: they are on hold now; you will be told what he said. Say nothing more now."

    def _finish_screen(self, out: str, args: dict) -> str:
        """The end of a call answered for the user: only once they are done (2026-12-09: "don't cut the call until the
        request is processed"), or for a sales call or a machine"""
        out = out if out in SCREEN_OUTCOMES else "other"
        done = bool(CLOSE_RE.search(self.last_heard)) or out in ("spam", "voicemail") and self.heard > 0 or \
            out == "no_response" and self.heard == 0
        if not done:
            log.warning("callagent: the model tried to end the call as %s but %r is not a goodbye: refused", out, self.last_heard)
            self.refused_tool = True
            return "error: they have not finished. Answer what they said, and ask whether there is anything else. Do not end the call."
        caller = " ".join(str(args.get("caller", "")).split())[:80]
        self.caller = caller if caller and caller.lower() != "unknown" else self.caller
        self.outcome = out
        self.summary = " ".join(str(args.get("summary", "")).split())[:600]
        self.ending = True
        log.info("callagent: finish_call %s (%s): %s", self.outcome, self.caller, self.summary)
        return "ok"
