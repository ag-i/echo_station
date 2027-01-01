"""What the Echo tells a call: microphone audio, the wake word, the action button."""
import asyncio, logging
import time

from communication.phone.audio import down, frame
from communication.phone.config import ANSWER_RE, DECLINE_RE, ECHO_RATE, FRAME_MS, HANGUP_RE, STOP_MAX_WORDS

log = logging.getLogger("echo.phone")


class EventsMixin:
    """The Echo's events during a call."""

    # --- in: the Echo --------------------------------------------------------------------------------------------
    def on_mic(self, pcm: bytes) -> None:
        c = self.call
        if not c:
            return
        ic = self.ic
        if ic is not None:                                      # the intercom: the user answers about the call on hold
            self.last_mic, self.mic_seen = time.monotonic(), True
            playing = bool(self.playout and self.playout.playing())
            for ev in ic.vad.feed(pcm, playing):
                if ev[0] == "start" and playing and self.playout:
                    self.playout.clear()                        # he talks over the question: it stops
                elif ev[0] == "utterance":
                    ic.q.put_nowait(ev[1])
            return
        if c.ai_id and not c.patched:
            return
        self.last_mic, self.mic_seen = time.monotonic(), True
        if c.state == "active" and time.monotonic() - self.agc_log >= 2.0:
            self.agc_log = time.monotonic()
            log.info("phone: %s", self.agc.stats())
        if c.state == "active" and c.writer:
            c.txbuf += c.convert("mic", self.agc.process(pcm[:len(pcm) & ~3]), ECHO_RATE, c.rate)
            fb = c.rate * 2 * FRAME_MS // 1000                   # Asterisk wants whole 20 ms frames
            try:
                while len(c.txbuf) >= fb:
                    c.writer.write(frame(c.kind, bytes(c.txbuf[:fb])))
                    del c.txbuf[:fb]
                    c.tx += fb
            except ConnectionError:
                c.txbuf.clear()
        if self.cmd is not None and self.cmd.feed(pcm):
            turn, self.cmd = self.cmd, None
            self.checking = True
            self.tasks.append(asyncio.ensure_future(self._check(turn)))

    def on_wake(self) -> None:
        """The wake word (hassmic-wake): what follows may be answer / decline / hang up, and only that is transcribed"""
        if self.ic is not None:                                 # the intercom hears everything he says anyway
            return
        if self.call and not self.checking:
            log.info("phone: wake word, listening for a command")
            self.cmd = self.make_turn()

    def on_button(self) -> None:
        c = self.call
        if not c:
            return
        if self.ic is not None:                                 # the intercom: the button takes the call
            log.info("phone: the action button takes the call on hold")
            self.ic.flushed = True
            self.ic.decide("connect")
            return
        if c.state == "ringing":
            log.info("phone: the action button answers")
            asyncio.ensure_future(self.answer(flushed=True))
        else:
            log.info("phone: the action button ends the call")
            asyncio.ensure_future(self.end("button"))

    async def _check(self, turn) -> None:
        try:
            if turn.speech_ms < 300:
                return
            text = await asyncio.to_thread(self.brain.transcribe, turn)
        except Exception as e:
            log.error("phone: speech to text: %s", e)
            return
        finally:
            self.checking = False
        c = self.call
        if not c or len(text.split()) > STOP_MAX_WORDS:
            return
        log.info('phone: heard "%s"', text)
        if c.state == "ringing":
            if ANSWER_RE.search(text):
                await self.answer()
            elif DECLINE_RE.search(text) or HANGUP_RE.search(text):
                await self.end("declined")
        elif HANGUP_RE.search(text):
            await self.end("voice")
