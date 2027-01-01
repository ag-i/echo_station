"""Voice isolation: the worker answers every chunk with as many bytes, and keeps the voice while the noise goes.
Needs .venv-isolate and a GPU or a patient CPU.  Run: .venv/bin/python tests/test_isolate.py"""
import asyncio, glob, os, sys, wave
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from voice.isolate import Isolator


async def main():
    iso = Isolator()
    await iso.start()
    rng = np.random.default_rng(1)
    rate = 16000
    t = np.arange(rate * 3) / rate
    voice = 6000 * np.sin(2 * np.pi * 180 * t) * (np.sin(2 * np.pi * 3 * t) > 0)       # not speech, but a reason to react
    hiss = rng.normal(0, 1500, len(t))
    pcm = np.clip(voice + hiss, -32768, 32767).astype("<i2").tobytes()
    out = b"".join([await iso.process(pcm[i:i + 640]) for i in range(0, len(pcm), 640)])
    assert len(out) == len(pcm), (len(out), len(pcm))
    await iso.reset()
    # the odd-sized chunk keeps its length too
    assert len(await iso.process(b"\0" * 321)) == 321
    wavs = sorted(glob.glob(os.path.join(os.path.dirname(HERE), "recording", "*.wav")))[:1]
    for f in wavs:
        w = wave.open(f)
        raw = w.readframes(w.getnframes())
        out = b"".join([await iso.process(raw[i:i + 640]) for i in range(0, len(raw), 640)])
        a, b = (np.frombuffer(x, "<i2").astype(float) for x in (raw, out))
        assert len(a) == len(b) and b.std() > 0.02 * a.std(), "the voice went with the noise"
        quiet = np.percentile(np.abs(b), 50) <= np.percentile(np.abs(a), 50)
        assert quiet, "the background did not get quieter"
    await iso.close()
    print("ok")

asyncio.run(main())
