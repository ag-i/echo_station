"""AudioSocket frames, the tones heard on a call, 8 kHz <-> 16 kHz, and the gain that brings the Echo's voice up to a level."""
import asyncio
import math

import numpy as np

from voice.live import OUT_RATE, resample

from communication.phone.config import ECHO_RATE


# --- AudioSocket frames --------------------------------------------------------------------------------------------
def frame(kind: int, payload: bytes = b"") -> bytes:
    return bytes([kind]) + len(payload).to_bytes(2, "big") + payload


async def read_frame(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    head = await reader.readexactly(3)
    n = int.from_bytes(head[1:], "big")
    return head[0], (await reader.readexactly(n) if n else b"")


# --- tones ---------------------------------------------------------------------------------------------------------
def tone(rate: int, freqs, secs: float, amp: float = 0.25) -> bytes:
    t = np.arange(int(rate * secs)) / rate
    y = sum(np.sin(2 * math.pi * f * t) for f in freqs) / len(freqs) * amp
    fade = min(len(t) // 8, int(rate * 0.01))                 # no click at the edges
    if fade:
        y[:fade] *= np.linspace(0, 1, fade)
        y[-fade:] *= np.linspace(1, 0, fade)
    return (y * 32767).astype("<i2").tobytes()


def ring_cadence(rate: int, freqs=(400, 450)) -> bytes:
    """Indian ring: 0.4 s on, 0.2 off, 0.4 on, 2.0 off"""
    gap = lambda s: bytes(int(rate * s) * 2)
    on = tone(rate, freqs, 0.4)
    return on + gap(0.2) + on + gap(2.0)


class Rate:
    """A sample-rate converter for a stream that comes in 20 ms frames: an integer factor up or down through a proper
    low-pass (windowed sinc), its state carried from frame to frame.  Converting each frame on its own by straight-line
    interpolation (as before 2026-12-09) put a step at every frame edge, 50 a second, and left the 8 kHz line's mirror
    image above 4 kHz; averaging triples down to 8 kHz let the voice's top end fold back as hiss."""

    def __init__(self, src: int, dst: int):
        from scipy.signal import firwin
        self.src, self.dst, self.pos = src, dst, 0
        self.mode = None if src == dst else "up" if dst % src == 0 else "down" if src % dst == 0 else "interp"
        if self.mode in ("up", "down"):
            self.f = dst // src if self.mode == "up" else src // dst
            self.h = firwin(24 * self.f + 1, 0.9 / self.f) * (self.f if self.mode == "up" else 1.0)
            self.zi = np.zeros(len(self.h) - 1)

    def __call__(self, pcm: bytes) -> bytes:
        if self.mode is None or not pcm:
            return pcm
        if self.mode == "interp":
            return resample(pcm, self.src, self.dst)
        from scipy.signal import lfilter
        x = np.frombuffer(pcm[:len(pcm) & ~1], dtype="<i2").astype(np.float64)
        if self.mode == "up":
            u = np.zeros(len(x) * self.f)
            u[::self.f] = x
            y, self.zi = lfilter(self.h, 1.0, u, zi=self.zi)
        else:
            y, self.zi = lfilter(self.h, 1.0, x, zi=self.zi)
            y = y[(-self.pos) % self.f::self.f]             # every f-th sample of the whole stream, across frames
            self.pos += len(x)
        return np.clip(np.round(y), -32768, 32767).astype("<i2").tobytes()


def to_line(pcm24: bytes, rate: int) -> bytes:
    """The agent's voice (24 kHz) as Asterisk's rate: triples averaged for 8 kHz, else interpolated"""
    if rate == 8000:
        x = np.frombuffer(pcm24[:len(pcm24) // 6 * 6], dtype="<i2").astype(np.int32)
        return x.reshape(-1, 3).mean(axis=1).astype("<i2").tobytes()
    return resample(pcm24, OUT_RATE, rate)


def down(pcm: bytes, dst: int) -> bytes:
    """The Echo's 16 kHz as Asterisk's rate: pairs averaged for 8 kHz (a cheap low-pass), else interpolated"""
    if dst == ECHO_RATE or not pcm:
        return pcm
    if dst == 8000:
        x = np.frombuffer(pcm[:len(pcm) & ~3], dtype="<i2").astype(np.int32)
        return ((x[0::2] + x[1::2]) // 2).astype("<i2").tobytes()
    return resample(pcm, ECHO_RATE, dst)


GATE = 0.3                               # what the gaps between words are turned down to (-10 dB)


class Agc:
    """The Echo's voice for the caller, brought up to a level.  hassmic holds its microphone gain through a held stream
    (main.c mic_gain.hold), so a call hears you as quiet as the wake word found you.  Here: speech (well over the room's
    own level) is raised towards target_db (dBFS, RMS) by at most max_db, at once down and slowly up; the gaps between
    words keep the last gain but are not raised, and a soft limiter keeps the peaks inside 16 bits"""

    def __init__(self, target_db: float = -20.0, max_db: float = 30.0):
        self.target = 0.0 if target_db is None else 32768 * 10 ** (target_db / 20)      # None: off
        self.max_gain = 10 ** (max_db / 20)
        self.peak = 0.0                                                # loudest chunk since stats() was read
        self.gate = 1.0                                                 # 1: open (speech), GATE below: the gaps
        self.gain, self.floor = 1.0, 10.0                 # the room's level, found as the quietest of what comes

    def stats(self) -> str:
        peak, self.peak = self.peak, 0.0
        db = lambda v: 20 * math.log10(max(v, 1.0) / 32768)
        return f"mic peak {db(peak):.0f} dBFS (rms {peak:.0f}), room {db(self.floor):.0f} dBFS, gain {20 * math.log10(self.gain):.1f} dB"

    def process(self, pcm: bytes) -> bytes:
        if self.target <= 0 or len(pcm) < 4:
            return pcm
        x = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
        rms = float(np.sqrt(np.mean(x * x))) + 1e-6
        self.peak = max(self.peak, rms)
        self.floor = min(self.floor * 1.002 + 0.01, rms) if rms < self.floor * 4 else self.floor * 1.002 + 0.01
        speech = rms > max(self.floor * 4, 12.0)                      # well over the room's own level
        if speech:
            want = min(self.max_gain, max(1.0, self.target / rms))
            self.gain = want if want < self.gain else self.gain + (want - self.gain) * 0.04    # down at once, up slowly
        goal = 1.0 if speech else GATE
        self.gate += (goal - self.gate) * (0.8 if speech else 0.15)   # opens at once, closes over a few chunks
        y = x * (self.gain * self.gate)
        y = np.tanh(y / 30000.0) * 30000.0 if np.abs(y).max() > 30000 else y      # no hard clipping
        return np.clip(y, -32768, 32767).astype("<i2").tobytes()
