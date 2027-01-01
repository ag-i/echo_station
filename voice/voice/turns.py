"""Turn-taking for a phone call: when has the person finished, and what did they say, as early as possible.

`Vad` (voice/live.py) ends an utterance after a fixed silence (600 ms on calls) and only then is the whole of it sent to
speech-to-text (about 1.5 s + 0.1 s per second of speech at the Wispr proxy, measured 2026-12-09).  `TurnTaker` keeps
Vad's level-based speech detection, and adds two things:

  * Smart Turn v3 (voice/smart_turn.py) is asked at the first short pause (PAUSE_MS of quiet) whether the person sounds
    finished.  Yes: the turn ends there.  No ("I want to talk to... umm"): it waits, asks again at RECHECK_MS, and ends the
    turn only after WAIT_MS of quiet.  Without the model: a fixed HANGOVER_MS, as before.
  * The turn goes to speech-to-text in pieces while it is being spoken: at each pause, the speech since the last piece
    is sent at once when there is at least CHUNK_MS of it (pieces end at pauses, never inside a word).  When the turn
    ends, only the last piece is still to send, so the words are back about when they would be for a one-second turn,
    however long the person talked.  `Turn.text()` joins the pieces in order.

Events, through `emit`: ("start",) speech began (cut or hold a reply), ("turn", Turn) the person finished, ("noise",)
something loud ended without being speech.  `speech_ms` tells how much of the current turn is speech (barge-in).
"""
import asyncio
import collections
import logging
import time

import numpy as np

from voice.live import BARGE_FRAMES, FLOOR_FACTOR, FRAME_MS, IN_FRAME, IN_RATE, MAX_UTT_S, MIN_SPEECH_MS, PRE_ROLL, \
    SPEECH_FRAMES

log = logging.getLogger("echo.turn")

PAUSE_MS = 200            # quiet before Smart Turn is asked (pipecat's own setting with this model)
RECHECK_MS = 600          # asked again when it said "not finished" and the quiet goes on
WAIT_MS = 1000            # "not finished", and still quiet this long: the turn ends anyway (1.6 s was too long on
                          # real calls, 2026-12-09: the model scores 8 kHz speech low, "On what topics...?" 0.11)
HANGOVER_MS = 600         # no model: the fixed silence that ends a turn
THRESHOLD = 0.4           # Smart Turn's chance of "finished" that ends a turn (the model's own cut is 0.5; finished
                          # questions on the phone line scored 0.36-0.52; ending early costs little: answers merge)
CHUNK_MS = 900            # speech in a piece before it is worth sending on its own at a pause
LEAD_MS = 300             # quiet kept in front of a piece's first speech


class Turn:
    """One turn of the person's: its audio, and the speech-to-text of its pieces (tasks, in order)"""

    def __init__(self, pcm: bytes, flags: list[bool]):
        self.pcm = bytearray(pcm)
        self.flags = list(flags)                  # one per 20 ms frame: speech or not
        self.sent = 0                             # frames already sent to speech-to-text
        self.parts: list[asyncio.Task] = []
        self.started = time.monotonic()
        self.ended = 0.0
        self.why = ""                             # "model" | "wait" | "silence" | "long"
        self.spoke = time.monotonic()             # when its last speech frame came: the person stopped then
        self.p = None                             # Smart Turn's last answer
        self.barge = False                        # it began while the assistant was speaking
        self.theirs = False                       # known to be the one person listened to (voice/speaker.py)

    @property
    def frames(self) -> int:
        return len(self.flags)

    def speech_ms(self, start: int = 0) -> int:
        return sum(self.flags[start:]) * FRAME_MS

    def audio(self) -> bytes:
        return bytes(self.pcm)

    async def text(self) -> str:
        """What was said: the pieces' words in order.  A piece that failed is left out (logged); all failed: raises"""
        if not self.parts:
            return ""
        res = await asyncio.gather(*self.parts, return_exceptions=True)
        words = [r.strip() for r in res if isinstance(r, str) and r.strip()]
        errs = [r for r in res if isinstance(r, BaseException)]
        if errs and not words:
            raise errs[0]
        if errs:
            log.warning("turn: %d of %d pieces were not transcribed: %s", len(errs), len(res), errs[0])
        return " ".join(words)


class TurnTaker:
    def __init__(self, emit, transcribe, model=None, *, chunked: bool = True, min_rms: float = 300,
                 barge_rms: float = 1500, pause_ms: int = PAUSE_MS, recheck_ms: int = RECHECK_MS, wait_ms: int = WAIT_MS,
                 hangover_ms: int = HANGOVER_MS, chunk_ms: int = CHUNK_MS, threshold: float = THRESHOLD):
        """emit(event); transcribe: async fn(pcm16k) -> str; model: SmartTurn or None (a fixed hangover instead).
        chunked=False: one request per turn, at its end (the old way)"""
        self.emit, self.transcribe, self.model = emit, transcribe, model
        self.chunked = chunked
        self.min_rms, self.barge_rms = min_rms, barge_rms
        self.pause_ms, self.recheck_ms, self.wait_ms = pause_ms, recheck_ms, wait_ms
        self.hangover_ms, self.chunk_ms, self.threshold = hangover_ms, chunk_ms, threshold
        self.buf = bytearray()
        self.pre = collections.deque(maxlen=PRE_ROLL)
        self.floor = None
        self.turn: Turn | None = None
        self.run = 0
        self.silence_ms = 0
        self.checks: set[asyncio.Task] = set()
        self.closed = False

    # --- the stream ---------------------------------------------------------------------------------------------
    @property
    def speech_ms(self) -> int:
        """Speech in the turn under way (0 when none is)"""
        return self.turn.speech_ms() if self.turn else 0

    def feed(self, audio: bytes, playing: bool) -> None:
        self.buf += audio
        while len(self.buf) >= IN_FRAME:
            frame = bytes(self.buf[:IN_FRAME]); del self.buf[:IN_FRAME]
            x = np.frombuffer(frame, dtype="<i2").astype(np.float32)
            rms = float(np.sqrt(np.mean(x * x)))
            if self.turn is None:
                self._idle(frame, rms, playing)
            else:
                self._in_turn(frame, rms)

    def _idle(self, frame: bytes, rms: float, playing: bool) -> None:
        self.pre.append(frame)
        if playing:
            thr, need = max(self.barge_rms, (self.floor or 0) * 8), BARGE_FRAMES
        else:
            thr, need = max(self.min_rms, (self.floor or 0) * FLOOR_FACTOR), SPEECH_FRAMES
        if rms > thr:
            self.run += 1
        else:
            self.run = 0
            if not playing and rms > 1.0:
                self.floor = rms if self.floor is None else (
                    0.5 * self.floor + 0.5 * rms if rms < self.floor else self.floor + 0.01 * (rms - self.floor))
        if self.run >= need:
            n = len(self.pre)
            self.turn = Turn(b"".join(self.pre), [False] * (n - self.run) + [True] * self.run)
            self.turn.barge = playing
            self.pre.clear()
            self.silence_ms = 0
            self.emit(("start",))

    def _in_turn(self, frame: bytes, rms: float) -> None:
        t = self.turn
        t.pcm += frame
        speech = rms > max(self.min_rms, (self.floor or 0) * FLOOR_FACTOR)
        t.flags.append(speech)
        if speech:
            self.silence_ms = 0
            t.spoke = time.monotonic()
            return
        self.silence_ms += FRAME_MS
        if t.frames * FRAME_MS > MAX_UTT_S * 1000:
            self._end("long")
            return
        if t.speech_ms() < MIN_SPEECH_MS:
            if self.silence_ms >= self.hangover_ms:
                self._end("silence")                      # a knock, a cough: "noise"
            return
        if self.model is None:
            if self.silence_ms == self.pause_ms:
                self._piece(t, final=False)
            if self.silence_ms >= self.hangover_ms:
                self._end("silence")
            return
        if self.silence_ms in (self.pause_ms, self.recheck_ms):
            if self.silence_ms == self.pause_ms:
                self._piece(t, final=False)                  # sent now, whatever the model says: it is needed either way
            self._check(t)
        elif self.silence_ms >= self.wait_ms:
            self._end("wait")

    # --- Smart Turn ---------------------------------------------------------------------------------------------
    def _check(self, t: Turn) -> None:
        at, frames = self.silence_ms, t.frames
        task = asyncio.ensure_future(self._ask(t, at, frames))
        self.checks.add(task)
        task.add_done_callback(self.checks.discard)

    async def _ask(self, t: Turn, at: int, frames: int) -> None:
        try:
            p = await asyncio.to_thread(self.model.predict, bytes(t.pcm[:frames * IN_FRAME]))
        except Exception as e:
            log.warning("turn: smart turn failed (%s): waiting for the silence instead", e)
            return
        t.p = p
        still = self.turn is t and self.silence_ms >= at and not any(t.flags[frames:])
        log.info("turn: smart turn %.2f after %d ms of quiet (%.1f s of speech)%s", p, at, t.speech_ms() / 1000,
                 "" if still else ", they went on talking")
        if still and p >= self.threshold:
            self._end("model")

    # --- pieces and the end -------------------------------------------------------------------------------------
    def _piece(self, t: Turn, final: bool) -> None:
        """Send the speech since the last piece to speech-to-text (a pause: only when there is enough of it)"""
        if not self.chunked and not final:
            return
        speech = t.speech_ms(t.sent)
        if speech == 0 or (not final and speech < self.chunk_ms):
            return
        first = next(i for i in range(t.sent, t.frames) if t.flags[i])
        start = max(t.sent, first - LEAD_MS // FRAME_MS)
        end = t.frames
        pcm = bytes(t.pcm[start * IN_FRAME:end * IN_FRAME])
        t.sent = end
        t.parts.append(asyncio.ensure_future(self.transcribe(pcm)))
        if self.chunked:
            log.debug("turn: piece %d sent (%.1f s, %d ms speech)%s", len(t.parts), len(pcm) / (IN_RATE * 2),
                      speech, " (last)" if final else "")

    def _end(self, why: str) -> None:
        t, self.turn = self.turn, None
        self.run, self.silence_ms = 0, 0
        if t is None:
            return
        t.why, t.ended = why, time.monotonic()
        if t.speech_ms() < MIN_SPEECH_MS and not t.parts:
            self.emit(("noise",))
            return
        self._piece(t, final=True)
        if not t.parts:
            self.emit(("noise",))
            return
        self.emit(("turn", t))

    def end(self, why: str) -> None:
        """Their turn is over though somebody still talks"""
        self._end(why)

    def close(self) -> None:
        self.closed = True
        for task in list(self.checks):
            task.cancel()
