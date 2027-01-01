"""Whose voice is it: the assistant can listen to one person only and leave everyone else, the TV included, alone.

Two models, both on the CPU and both local (nothing is sent anywhere):
  * ERes2NetV2 (3D-Speaker, Apache-2.0; models/3dspeaker_speech_eres2netv2_sv_zh-cn_16k-common.onnx, sha256 in LIVE.md)
    turns speech into a voice print; how alike two are says whether it is the same person.
  * VoxLock (models/voxlock/, Apache-2.0) takes one person's voice out of a mix, given 3 s of it.

Measured on this house's recordings (2026-12-23), which made the rules below:
  * Only the spoken part may be compared (`spoken`).  Three quarters of a short command is the room's own quiet, and with it
    a print is the room's: an empty room scored 0.69 as "them", other people in that room nearly as much.
  * A bare likeness is not enough for a second of speech.  Set against how alike other voices are (`COHORT`, made with
    Kokoro's voices, nobody's real one), short commands went from 83-94% known to 97%.
  * The voice print decides, never VoxLock alone: that muted the right person in 2 of 12 mixes and, warmed up first, let
    everybody through.  Speech that is clearly theirs is therefore used as it came.
"""
import logging
import os
import threading
import time
from dataclasses import dataclass

import numpy as np

from core.paths import ROOT

log = logging.getLogger("echo.voice")

RATE = 16000
MODEL = os.path.join(ROOT, "models", "3dspeaker_speech_eres2netv2_sv_zh-cn_16k-common.onnx")
COHORT = os.path.join(ROOT, "models", "speaker-cohort.npz")        # other voices' prints: tools/speaker_cohort.py
ISOLATE_DIR = os.path.join(ROOT, "models", "voxlock")
PROFILE = os.path.join(ROOT, "speaker-profile.npz")          # a voice print is personal data: git-ignored, never sent
MINE = 0.7                # the score (likeness against the other voices') from which it is them
CLEAR = 3.0               # and from which nobody else is in it worth removing
NEAREST = 15              # the other voices a likeness is set against: the most alike ones
FRAME = 320               # 20 ms
WINDOW_S, STEP_S = 2.0, 1.0


def _mel_bank() -> np.ndarray:
    mel = lambda hz: 1127.0 * np.log(1.0 + hz / 700.0)
    e, m = np.linspace(mel(20.0), mel(8000.0), 82), mel(np.arange(257) * RATE / 512)
    w = np.minimum((m - e[:-2, None]) / (e[1:-1] - e[:-2])[:, None], (e[2:, None] - m) / (e[2:] - e[1:-1])[:, None])
    w = np.maximum(0.0, w)
    w[:, 256] = 0.0
    return w.T


_BANK = _mel_bank()
_HAMMING = 0.54 - 0.46 * np.cos(2 * np.pi * np.arange(400) / 399)


def fbank(x: np.ndarray) -> np.ndarray:
    """Kaldi's 80-bin log mel features less their mean, as WeSpeaker was trained on (within 0.0001 of kaldi's own)"""
    f = np.lib.stride_tricks.sliding_window_view(x * 32768.0, 400)[::160].astype(np.float64)
    f = f - f.mean(1, keepdims=True)
    f = np.concatenate([f[:, :1] * 0.03, f[:, 1:] - 0.97 * f[:, :-1]], 1) * _HAMMING
    m = np.log(np.maximum((np.abs(np.fft.rfft(f, 512)) ** 2) @ _BANK, 1.1920929e-07))
    return (m - m.mean(0)).astype(np.float32)


def as_float(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0


def as_pcm(x: np.ndarray) -> bytes:
    return (np.clip(x, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


def spoken(x: np.ndarray) -> tuple[np.ndarray, float]:
    """(from the first loud frame to the last, seconds of loud ones): the quiet around the words is the room, not the voice"""
    f = x[:len(x) // FRAME * FRAME].reshape(-1, FRAME)
    if not len(f):
        return x[:0], 0.0
    r = np.sqrt((f ** 2).mean(1))
    low = float(np.percentile(r, 10)) * 2.5
    on = np.where(r > max(0.0076, min(low, float(np.percentile(r, 90)) * 0.25)))[0]
    if not len(on):
        return x[:0], 0.0
    return f[max(0, on[0] - 8):on[-1] + 8].reshape(-1), float((r > max(0.0076, low)).sum()) * FRAME / RATE


def _unit(v: np.ndarray) -> np.ndarray:
    return v / (np.linalg.norm(v) + 1e-9)


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt((x ** 2).mean() + 1e-12)) if len(x) else 0.0


@dataclass
class Verdict:
    mine: bool
    score: float
    pcm: bytes | None = None     # their voice taken out of a mix: this is what to recognise, not what came in
    why: str = ""


class Speaker:
    """The one person's profile, and whether to listen to them alone (`only`)"""
    MINE = MINE

    def __init__(self, path: str = PROFILE, model: str = MODEL, isolate_dir: str = ISOLATE_DIR,
                 cohort: str = COHORT):
        import onnxruntime as ort
        o = ort.SessionOptions()
        o.intra_op_num_threads = 2
        o.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.net = ort.InferenceSession(model, o, providers=["CPUExecutionProvider"])
        self.input = self.net.get_inputs()[0].name
        self.path, self.isolate_dir = path, isolate_dir
        with np.load(cohort) as z:
            self.others = z["prints"]                        # one row per piece of somebody else's speech
        self.prints = np.zeros((0, self.others.shape[1]), np.float32)        # theirs, one row per sample
        self.sample = np.zeros(0, np.float32)                # their voice, for VoxLock
        self.only = False
        self.isolator, self.no_isolator = None, False
        self.last: list[dict] = []                           # the latest verdicts, for GET /speaker
        self.lock = threading.Lock()
        self._read()

    @classmethod
    def load(cls, path: str = PROFILE) -> "Speaker | None":
        try:
            s = cls(path)
        except Exception as e:                               # no model: everyone is listened to, as before
            log.warning("speaker check off: %s", e)
            return None
        log.info("speaker check: %s", s.describe())
        return s

    # --- the profile --------------------------------------------------------------------------------------------
    @property
    def known(self) -> bool:
        return len(self.prints) > 0

    @property
    def guarding(self) -> bool:
        return self.only and self.known

    def describe(self) -> str:
        if not self.known:
            return "no voice learned yet (say \"learn my voice\"), listening to everyone"
        return f"a voice learned from {len(self.prints)} samples, listening to {'it alone' if self.only else 'everyone'}"

    def _read(self) -> None:
        try:
            with np.load(self.path) as z:
                self.prints, self.sample, self.only = z["prints"], z["sample"], bool(z["only"])
        except FileNotFoundError:
            pass
        except Exception as e:
            log.error("speaker profile %s: %s", self.path, e)

    def _write(self) -> None:
        tmp = self.path + ".tmp"
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
            np.savez(f, sample=self.sample, only=np.array(self.only), prints=self.prints)
        os.replace(tmp, self.path)

    def set_only(self, on: bool) -> None:
        self.only = on
        self._write()

    def forget(self) -> None:
        self.prints, self.sample, self.only = self.prints[:0], np.zeros(0, np.float32), False
        if os.path.exists(self.path):
            os.remove(self.path)

    def learn(self, samples: list[bytes]) -> None:
        """Pieces of one person's speech: replaces the profile, and listens to them alone from now on"""
        said = [spoken(as_float(p))[0] for p in samples]
        self.prints = np.array([self.print(x) for x in said])
        self.sample = np.concatenate(said)[:RATE * 30]
        self.only = True
        self._write()

    def same(self, samples: list[bytes], pcm: bytes) -> bool:
        """While learning: is this the voice of the samples so far?"""
        prints = np.array([self.print(spoken(as_float(p))[0]) for p in samples])
        return self.against(self.print(spoken(as_float(pcm))[0]), prints) >= 0.0

    # --- who is it ----------------------------------------------------------------------------------------------
    def print(self, x: np.ndarray) -> np.ndarray:
        """The voice print of x, which is speech and little else (`spoken`)"""
        if len(x) < RATE * 0.3:
            x = np.resize(x, int(RATE * 0.3))
        return _unit(self.net.run(None, {self.input: fbank(x)[None]})[0][0])

    def against(self, print_: np.ndarray, prints: np.ndarray | None = None) -> float:
        """How much more alike it is to them than other voices are, seen from both sides (0: like the nearest others)"""
        me = _unit((self.prints if prints is None else prints).mean(0))
        s = float(me @ print_)
        a, b = np.sort(self.others @ me)[-NEAREST:], np.sort(self.others @ print_)[-NEAREST:]
        return float((s - a.mean()) / (a.std() + 1e-6) + (s - b.mean()) / (b.std() + 1e-6)) / 2

    def score(self, pcm: bytes) -> tuple[float, float]:
        """(score, seconds of speech).  In a longer piece the best two seconds count too: somebody else may go on after"""
        x, secs = spoken(as_float(pcm))
        if secs < 0.2:
            return -9.0, secs
        best, w = self.against(self.print(x)), int(WINDOW_S * RATE)
        if best < CLEAR and len(x) >= w + STEP_S * RATE:
            for i in range(0, min(len(x) - w, RATE * 4) + 1, int(STEP_S * RATE)):
                best = max(best, self.against(self.print(x[i:i + w])))
        return best, secs

    def judge(self, pcm: bytes) -> Verdict:
        """Is this theirs, and what to recognise.  Blocking"""
        t = time.monotonic()
        try:
            v = self._judge(pcm)
        except Exception as e:                               # never deaf because of a fault in here
            log.error("speaker check failed: %s", e)
            v = Verdict(True, 0.0, why="failed")
        took = time.monotonic() - t
        log.info("voice: %s (%.2f, %s, %.2f s)", "theirs" if v.mine else "someone else", v.score, v.why, took)
        self.last = (self.last + [{"ts": time.time(), "mine": v.mine, "score": round(v.score, 2), "why": v.why}])[-20:]
        return v

    def _judge(self, pcm: bytes) -> Verdict:
        score, secs = self.score(pcm)
        if secs < 0.2:
            return Verdict(False, score, why="no speech")
        if score >= CLEAR:
            return Verdict(True, score, why="clear")
        x = as_float(pcm)
        y = self.isolate(x)
        if y is not None:
            kept, taken = _rms(y) / (_rms(x) + 1e-9), _rms(x - y) / (_rms(x) + 1e-9)
            alone, _ = self.score(as_pcm(y))
            # used only when it took something out, left a voice, and that voice is more like theirs than the mix was
            if kept > 0.25 and taken > 0.35 and alone >= max(MINE, score + 0.2):
                return Verdict(True, alone, as_pcm(y), f"taken out of a mix, {score:.2f} before")
        return Verdict(score >= MINE, score, why=f"{secs:.1f} s of speech")

    def isolate(self, x: np.ndarray) -> np.ndarray | None:
        """Their voice alone, as long as x; None without VoxLock.  A stream of its own each time, not warmed up (see above)"""
        if self.no_isolator or len(self.sample) < RATE * 3:
            return None
        with self.lock:
            if self.isolator is None:
                try:
                    import voxlock
                    self.isolator = voxlock.VoxLock(model_dir=self.isolate_dir, threads=4)
                except Exception as e:
                    log.warning("no voice isolation (%s): a mix is judged as it is", e)
                    self.no_isolator = True
                    return None
            s = self.isolator.stream(self.sample)
            lead = np.zeros(RATE // 4, np.float32)
            y = np.concatenate([s.push(np.concatenate([lead, x])), s.flush()])[len(lead):]
        return np.pad(y, (0, max(0, len(x) - len(y))))[:len(x)]
