"""Smart Turn v3 (pipecat-ai/smart-turn-v3 on Hugging Face, BSD-2-Clause): has the speaker finished their turn?  Judged
from the sound of the turn (falling intonation, a trailing "and...", "umm", a half sentence), not from the words, so it
can be asked at the first short pause, long before a fixed silence timer would end the turn.

A Whisper-tiny encoder with a linear head, int8 ONNX (models/smart-turn-v3.2-cpu.onnx, 8.7 MB, sha256 2bb02631...).
23 languages, Hindi and English among them.  Input: the whole turn so far at 16 kHz mono, its last 8 s, zeros in front
when it is shorter.  The features are Whisper's 80-bin log-mel spectrogram (WhisperFeatureExtractor(chunk_length=8)
with do_normalize), computed here in numpy so the voice server needs no transformers; tests/test_smart_turn.py holds
them against transformers' own.

    st = SmartTurn()                         # or SmartTurn.load(path) -> None when the file is missing
    p = st.predict(pcm16k_bytes)             # 0..1, the chance the turn is over (0.5 is the model's own cut)
"""
import logging
import os
import time

import numpy as np

from core.paths import ROOT

log = logging.getLogger("echo.turn")

DEFAULT_PATH = os.path.join(ROOT, "models", "smart-turn-v3.2-cpu.onnx")
RATE = 16000
SECONDS = 8
N_FFT, HOP, N_MELS = 400, 160, 80


def _hz_to_mel(f):
    """Slaney's mel scale (librosa's default, Whisper's): linear below 1 kHz, logarithmic above"""
    f = np.asarray(f, dtype=np.float64)
    mel = 3.0 * f / 200.0
    log_region = f >= 1000.0
    return np.where(log_region, 15.0 + np.log(np.maximum(f, 1e-10) / 1000.0) / (np.log(6.4) / 27.0), mel)


def _mel_to_hz(m):
    m = np.asarray(m, dtype=np.float64)
    f = 200.0 * m / 3.0
    return np.where(m >= 15.0, 1000.0 * np.exp(np.log(6.4) / 27.0 * (m - 15.0)), f)


def mel_filters() -> np.ndarray:
    """(201, 80): transformers' mel_filter_bank(201, 80, 0, 8000, 16000, norm="slaney", mel_scale="slaney")"""
    fft_freqs = np.linspace(0, RATE // 2, 1 + N_FFT // 2)
    filter_freqs = _mel_to_hz(np.linspace(_hz_to_mel(0.0), _hz_to_mel(RATE / 2), N_MELS + 2))
    diff = np.diff(filter_freqs)
    slopes = filter_freqs[None, :] - fft_freqs[:, None]
    down = -slopes[:, :-2] / diff[:-1]
    up = slopes[:, 2:] / diff[1:]
    fb = np.maximum(0.0, np.minimum(down, up))
    fb *= 2.0 / (filter_freqs[2:N_MELS + 2] - filter_freqs[:N_MELS])          # Slaney's area normalisation
    return fb


_MEL = mel_filters()
_WINDOW = np.hanning(N_FFT + 1)[:-1]                                           # periodic Hann, as Whisper's


def features(audio: np.ndarray) -> np.ndarray:
    """(1, 80, 800) float32 log-mel features of 8 s of 16 kHz float audio (already padded or cut to 8 s)"""
    x = audio.astype(np.float64)
    x = (x - x.mean()) / np.sqrt(x.var() + 1e-7)                               # do_normalize: zero mean, unit variance
    x = np.pad(x, N_FFT // 2, mode="reflect")                                  # centred frames
    n = 1 + (len(x) - N_FFT) // HOP
    idx = np.arange(N_FFT)[None, :] + HOP * np.arange(n)[:, None]
    spec = np.abs(np.fft.rfft(x[idx] * _WINDOW, n=N_FFT, axis=1)) ** 2        # (frames, 201) power
    mel = np.maximum(1e-10, spec @ _MEL).T                                     # (80, frames)
    logm = np.log10(mel)[:, :-1]                                               # Whisper drops the last frame: 800
    logm = np.maximum(logm, logm.max() - 8.0)
    return ((logm + 4.0) / 4.0).astype(np.float32)[None]


def prepare(pcm16k: bytes) -> np.ndarray:
    """The turn's 16-bit PCM as the model wants it: float, its last 8 s, zeros in front"""
    a = np.frombuffer(pcm16k, dtype="<i2").astype(np.float32) / 32768.0
    need = SECONDS * RATE
    if len(a) > need:
        a = a[-need:]
    elif len(a) < need:
        a = np.concatenate([np.zeros(need - len(a), dtype=np.float32), a])
    return a


class SmartTurn:
    def __init__(self, path: str = DEFAULT_PATH, threads: int = 2):
        import onnxruntime as ort
        so = ort.SessionOptions()
        so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        so.inter_op_num_threads = 1
        so.intra_op_num_threads = threads                     # a call or two at a time: leave the rest of the CPU alone
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.path = path
        self.session = ort.InferenceSession(path, sess_options=so, providers=["CPUExecutionProvider"])
        self.input = self.session.get_inputs()[0].name
        self.last_ms = 0.0

    @classmethod
    def load(cls, path: str | None = DEFAULT_PATH):
        """The model, or None (logged) when it is turned off, missing or does not load"""
        if not path or path == "off":
            return None
        if not os.path.exists(path):
            log.warning("smart turn: no model at %s: turns end after a fixed silence", path)
            return None
        try:
            t = time.monotonic()
            st = cls(path)
            st.predict(b"\0\0" * RATE)                           # the first run is slow: pay it now, not on a call
            log.info("smart turn: %s loaded in %.1f s (one check %.0f ms)", os.path.basename(path),
                     time.monotonic() - t, st.last_ms)
            return st
        except Exception as e:
            log.warning("smart turn: %s did not load (%s): turns end after a fixed silence", path, e)
            return None

    def predict(self, pcm16k: bytes) -> float:
        """The chance (0..1) that the speaker has finished, from their whole turn so far (16 kHz 16-bit mono PCM)"""
        t = time.monotonic()
        out = self.session.run(None, {self.input: features(prepare(pcm16k))})
        self.last_ms = (time.monotonic() - t) * 1000
        return float(np.asarray(out[0]).reshape(-1)[0])
