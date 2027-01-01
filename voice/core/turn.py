"""One request's audio, and the voice detector that decides when the speaker has finished."""
import time
import numpy as np

from core.config import (
    FLOOR_FACTOR,
    FRAME_BYTES,
    FRAME_MS,
    HANGOVER_MS,
    MAX_TURN_S,
    MIN_SPEECH_MS,
    MIN_SPEECH_RMS,
    NO_SPEECH_S,
    RATE,
    SPEECH_FRAMES,
    WIDTH,
)


class Turn:
    """Collects one request's audio and decides when the speaker has finished."""

    def __init__(self, min_rms: float = MIN_SPEECH_RMS):
        self.min_rms = min_rms            # lower for isolated voice: the noise is gone, and so is some level
        self.buf = bytearray()            # leftover bytes that do not fill a frame
        self.pcm = bytearray()            # everything, for the recogniser
        self.floor = 32768.0
        self.speech = 0
        self.speech_ms = 0                # speech heard in total, not just in a row
        self.started = False
        self.silence_ms = 0
        self.t0 = time.monotonic()

    def feed(self, audio: bytes) -> bool:
        """True once the turn is over."""
        self.pcm += audio
        self.buf += audio
        while len(self.buf) >= FRAME_BYTES:
            frame = bytes(self.buf[:FRAME_BYTES]); del self.buf[:FRAME_BYTES]
            x = np.frombuffer(frame, dtype="<i2").astype(np.float32)
            rms = float(np.sqrt(np.mean(x * x)))
            if rms > 1.0:                                   # the lead-in's zeros teach nothing
                self.floor = min(self.floor, rms)
            thr = max(self.min_rms, self.floor * FLOOR_FACTOR)
            if rms > thr:
                self.speech += 1
                self.silence_ms = 0
                if self.speech >= SPEECH_FRAMES:
                    self.started = True
                    self.speech_ms += FRAME_MS
            else:
                self.speech = 0
                if self.started:
                    self.silence_ms += FRAME_MS
                    if self.silence_ms >= HANGOVER_MS and self.speech_ms >= MIN_SPEECH_MS:
                        return True
        age = time.monotonic() - self.t0
        return age > MAX_TURN_S or (self.speech_ms < MIN_SPEECH_MS and age > NO_SPEECH_S)

    def samples(self) -> np.ndarray:
        return np.frombuffer(bytes(self.pcm), dtype="<i2").astype(np.float32) / 32768.0

    def seconds(self) -> float:
        return len(self.pcm) / (RATE * WIDTH)
