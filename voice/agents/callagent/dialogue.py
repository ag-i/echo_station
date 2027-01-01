"""The person's utterances: what they said, asking again, delivering the message, and the intercom (holding the person
while the user is asked on the Echo, then passing on what he said)."""
import asyncio, logging
import time

from voice.live import JUNK, MIN_SPEECH_MS, PAUSE_RE, Splitter, _norm

from agents.callagent.brief import (Brief, asks_questions, fallback_message, message_ok, message_prompt, relay_fallback,
                                    relay_prompt)
from agents.callagent.classify import before_message
from agents.callagent.config import (BACKCHANNEL_RE, EMERGENCY_RE, HOLD_EVERY_S, HOLD_LINES, MAX_INTERCOMS, RECORDING_RE,
                                     VOICEMAIL_RE)

log = logging.getLogger("echo.callagent")


class DialogueMixin:
    """Taking in what the person says, saying the message, and the intercom."""

    async def _on_utterance(self, utt) -> None:
        """utt: a voice/turns.Turn (its words are on their way already, in pieces), or the audio of one"""
        if self.turns.turn is None:
            self.user_talking = False
        try:
            if isinstance(utt, (bytes, bytearray)):
                text = (await self.svc.transcribe(bytes(utt))).strip()
            else:
                text = (await utt.text()).strip()
        except Exception as e:
            log.warning("callagent: speech to text failed: %s", e)
            self._settle()
            return
        ended = getattr(utt, "spoke", 0.0)                # the delay counts from their last word, not the turn's end
        self.activity = time.monotonic()
        if not text or _norm(text) in JUNK:
            self._settle()
            return
        if RECORDING_RE.search(text) and len(text.split()) <= 12:
            self._note("them", text)
            log.info('callagent: a recording notice, not the person: "%s" (waiting for them)', text)
            return
        took = f" ({time.monotonic() - ended:.1f} s after they stopped: {utt.why}" + \
            (f", smart turn {utt.p:.2f}" if utt.p is not None else "") + \
            f", {len(utt.parts)} piece{'' if len(utt.parts) == 1 else 's'})" if ended else ""
        if getattr(utt, "interjection", False) and self._speaking() and not self.holding:
            if BACKCHANNEL_RE.match(text):                # "mm-hmm" while we talk: we went on, and still do
                self._note("them", text)
                log.info('callagent: "%s" over us%s: a backchannel, going on', text, took)
                return
            self._cut()                                   # short, but it means something ("no", "wait"): stop and answer
        self.heard += 1
        self.last_heard = text
        self._note("them", text)
        log.info('callagent: heard "%s"%s', text, took)
        self.stopped_at = ended or time.monotonic()
        if self.holding:                                  # on hold: kept for the model and the report, not answered now
            self.hist.append({"role": "user", "content": text})
            return
        if self.heard <= 2 and VOICEMAIL_RE.search(text) and not self.delivered and self.b.mode != "screen":
            self.outcome = "voicemail"
            self.finish("voicemail")
            return
        if PAUSE_RE.match(text):
            self._cut()
            return
        self.hist.append({"role": "user", "content": text})
        self.owed = False                                 # whatever answers this answers what came before it too
        if self.resp and not self.resp.done():
            self.resp.cancel()
        if self._may_intercom() and EMERGENCY_RE.search(text) and not self.intercoms:
            # it cannot wait for the model to decide: hold, and the user is asked on the Echo now
            log.info("callagent: %r sounds urgent: the intercom, at once", text)
            self.resp = asyncio.ensure_future(self._escalate(text))
            return
        if self.b.mode != "screen" and not self.delivered:
            kind = before_message(text, asks_questions(self.b))
            log.info("callagent: %r before the message: %s", text, kind)
            if kind == "hello" and (self.greets >= 1 or self.msg_cuts or self.b.mode == "callback"):
                kind = "deliver"                          # a second hello: they hear us now (they called: they listen)
            if kind == "wait" and self.waits >= 1:
                kind = "deliver"
            if kind in ("deliver", "quick"):              # the message is given now, by us
                self.resp = asyncio.ensure_future(self._deliver(quick=kind == "quick"))
                return
            if kind == "hello":                           # "hello?": ask again, no need to bother the model
                self.greets += 1
                self.resp = asyncio.ensure_future(self._ask_again())
                return
            if kind == "wait":
                self.waits += 1
                self.resp = asyncio.ensure_future(self._say_hist("Sure, take your time."))
                return
        if self._more_coming():
            # a pause between sentences ("Hi, this is Rahul. ... I wanted to..."): an answer now would come over the next
            # one; the next turn's answer covers both (or _settle answers this one, if nothing more comes of it)
            self.owed = True
            log.info("callagent: they went on talking: answered together with what comes next")
            return
        self.owed = False
        self.resp = asyncio.ensure_future(self._respond())

    def _more_coming(self) -> bool:
        return not self.q.empty() or self.turns.speech_ms >= MIN_SPEECH_MS

    def _settle(self) -> None:
        """An answer is owed (they went on talking) and what came next was nothing to answer: answer now"""
        if self.owed and not self._more_coming() and not (self.resp and not self.resp.done()) and not self.holding \
                and not self.ending:
            self.owed = False
            self.resp = asyncio.ensure_future(self._respond())

    async def _ask_again(self) -> None:
        await self._say_hist(f"Hello {self.b.first}, are you free for two minutes?")
        self.activity = time.monotonic()

    async def _say_hist(self, text: str) -> None:
        self.hist.append({"role": "assistant", "content": text})
        await self._say(text)

    async def _word(self, prompt: str, brief: Brief, fallback: str) -> str:
        """Words for the model to find (the message, a relay), kept only if they carry the request (brief.instruction)"""
        try:
            text = ""
            async for kind, val in self.svc.llm_stream([{"role": "system", "content": prompt},
                                                         {"role": "user", "content": "Say it now."}], []):
                if kind == "text":
                    text += val
            text = " ".join(text.split())
            if len(text) >= 20 and message_ok(text, brief):
                return text
            log.warning("callagent: the model worded it badly (%r): using the plain version", text)
        except Exception as e:
            log.warning("callagent: could not word it (%s): using the plain version", e)
        return fallback

    async def _compose(self, quick: bool = False) -> str:
        """The message in words to say aloud: the model words it (from the user's instruction), the code decides to say it"""
        return await self._word(message_prompt(self.b, quick), self.b, fallback_message(self.b, quick))

    async def _speak_all(self, text: str, marks: list | None = None) -> None:
        """Sentence by sentence, all their voices asked for at once; cancelled when the person talks over it.  marks: gets
        (where in the playout each sentence ends, the sentence), to know what was heard if they talk over it"""
        split = Splitter(eager=True)
        futs = []
        for sent in split.feed(text + " ") + split.flush():
            self._note("ai", sent)
            futs.append((sent, asyncio.ensure_future(self.svc.speak(sent))))
        try:
            for sent, fut in futs:
                try:
                    self._put(await fut)                  # held, like any answer, while they are talking
                except Exception as e:
                    log.warning("callagent: voice failed: %s", e)
                if marks is not None:
                    marks.append((self.playout.queued, sent))
        except asyncio.CancelledError:
            for _, fut in futs:
                fut.cancel()
            raise
        finally:
            self.activity = time.monotonic()

    async def _deliver(self, quick: bool = False) -> None:
        """Say the message: who is calling and for whom, what to tell them, and ask if they want to pass anything back.  Always
        said in full unless the person talks over it (that cancels this task: the model then handles what they said).
        quick: they are busy: the message in short and a goodbye, and the call ends"""
        text = await self._compose(quick)
        if self.msg_cuts:                                 # said again after they talked over it
            intro = f"This is {self.b.assistant}, AI calling assistant, calling for {self.b.owner_first}."
            if self.intro_heard and text.startswith(intro):
                text = text[len(intro):].strip()
            text = "As I was saying: " + text
        elif quick:
            text = "No problem, I'll be quick. " + text
        self.delivered, self.quick = True, quick
        entry = {"role": "assistant", "content": text}
        self.hist.append(entry)
        m = self.msg = {"marks": [], "queued": False, "hist": entry}
        log.info("callagent: delivering%s: %s", " in short" if quick else " again" if self.msg_cuts else "", text)
        await self._speak_all(text, m["marks"])
        m["queued"] = True
        if quick:
            await self.playout.drain()                    # delivered once it was heard to the end, not when queued
            self.outcome = "delivered"
            self.summary = self.summary or self.last_heard
            self.finish("done")

    async def _say(self, text: str) -> None:
        self._note("ai", text)
        try:
            self._put(await self.svc.speak(text))
        except Exception as e:
            log.warning("callagent: voice failed: %s", e)

    # --- the end: never before the request was carried out, if the line is still open -----------------------------
    async def _silence_end(self) -> None:
        """Nobody spoke after "are you still there?".  The message is said all the same if it was not yet (they may hear us
        without being heard: 2026-12-09, "don't cut the call until the request is processed"), then a goodbye"""
        if self.b.mode == "screen":
            await self._say(f"I'll tell {self.b.him} you called. Goodbye!")
        elif not self.delivered:
            self.left_anyway = True
            text = await self._compose(quick=True)
            self.delivered = True
            log.info("callagent: no answer on the line: the message said anyway: %s", text)
            await self._speak_all("In case you can hear me: " + text)
        else:
            await self._say(f"Okay, I'll let {self.b.owner_first} know. Goodbye!")
        self.finish("silence")

    async def _time_up(self) -> None:
        if self.b.mode == "screen":
            await self._say(f"I'm sorry, I have to go now. I'll pass this on to {self.b.him}. Goodbye.")
        elif not self.delivered:
            text = await self._compose(quick=True)
            self.delivered, self.quick = True, True
            await self._speak_all("I'm sorry, I have to go now. " + text)
            # heard by someone who spoke: delivered; by nobody who said a word: said anyway, given again on a call back
            self.outcome, self.left_anyway = ("delivered", False) if self.heard else ("no_response", True)
        else:
            await self._say("I'm sorry, I have to go now. Goodbye.")
        self.finish("time")

    # --- the intercom: the person holds while the user is asked on the Echo -----------------------------------------
    def _may_intercom(self) -> bool:
        """Whether the user may be asked on the Echo now: once per call he has answered (a message, a no, or no answer at
        all), he is not asked again"""
        return (self.on_intercom is not None and not self.holding and self.intercoms < MAX_INTERCOMS
                and not (self.ic_task and not self.ic_task.done()) and not self.owner)

    async def _escalate(self, text: str) -> None:
        await self._say_hist(f"Please hold on, let me get {self.b.him} right away.")
        self.start_intercom({"caller": self.caller or self.b.name or "", "said": text, "urgent": True})

    def start_intercom(self, info: dict) -> bool:
        if not self._may_intercom():
            return False
        self.ic_task = asyncio.ensure_future(self._intercom(info))
        return True

    async def _intercom(self, info: dict) -> None:
        self.intercoms += 1
        self.holding, t = True, time.monotonic()
        self._note("note", f"On hold: asking {self.b.owner_first} on the Echo ({info.get('reason') or 'they want to talk to him'})")
        log.info("callagent: on hold, asking the user: %s", info)
        await self.playout.drain()
        hold = asyncio.ensure_future(self._hold_lines())
        try:
            res = await self.on_intercom(info)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.error("callagent: the intercom failed: %s", e)
            res = {"decision": "unavailable", "why": str(e)}
        finally:
            hold.cancel()
            self.held += time.monotonic() - t
            self.holding = False
            self.activity = time.monotonic()
        self.owner_reply(dict(res, held=True))

    async def _hold_lines(self) -> None:
        """What the person on hold hears now and then: that we are still there"""
        i = 0
        while True:
            await asyncio.sleep(HOLD_EVERY_S)
            if not self.playout.playing() and not self.user_talking:
                await self._say(HOLD_LINES[i % len(HOLD_LINES)])
                i += 1

    def owner_reply(self, res: dict) -> None:
        """What the user said over the intercom (or to the Echo while this call was going): carried out on the line now"""
        if self.resp and not self.resp.done():
            self.resp.cancel()
        self.playout.clear()
        self.resp = asyncio.ensure_future(self._apply_owner(res))

    async def _apply_owner(self, res: dict) -> None:
        d = res.get("decision") or "unavailable"
        self.owner.append({k: v for k, v in res.items() if k in ("decision", "text", "why")})
        self._note("note", {"connect": f"{self.b.owner_first} takes the call", "message": f"{self.b.owner_first} said: {res.get('text', '')}",
                            "decline": f"{self.b.owner_first} can't take it now"}.get(d, f"{self.b.owner_first} did not answer"))
        log.info("callagent: the user answered: %s", res)
        first = self.b.him
        thanks = "Thank you for holding. " if res.get("held") else ""
        if d == "connect":
            self.connected = True
            await self._say_hist(f"{thanks}I'm putting you through to {first} now.")
            await self.playout.drain()
            self.outcome = "connected"
            self.finish("connected")
        elif d == "message":
            said = res.get("text", "")
            text = await self._word(relay_prompt(self.b, said), Brief(self.b.name, instruction=said), relay_fallback(self.b, said))
            self.hist.append({"role": "assistant", "content": text})
            log.info("callagent: passing on what the user said: %s", text)
            await self._speak_all(thanks + text)
        elif d == "decline":
            await self._say_hist(f"{thanks}{first[0].upper() + first[1:]} can't come to the phone right now. Can I take a message for him?")
        else:
            urgent = any(EMERGENCY_RE.search(x["text"]) for x in self.transcript if x["who"] == "them")
            await self._say_hist(f"{thanks}I couldn't reach {first} just now."
                                 + (" If someone is in danger, please call 112 right away." if urgent else "")
                                 + " Can I take a message? I'll make sure he gets it.")
