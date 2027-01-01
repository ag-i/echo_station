#!/usr/bin/env python3
"""Makes models/speaker-cohort.npz: the voice prints of other people that voice/speaker.py sets a likeness against.  They are
Kokoro's voices (the text-to-speech server), so nobody's real voice print is kept, over the quiet of this room, taken
from recording/.  Run once, and again after a change of voice print model:

    .venv/bin/python tools/speaker_cohort.py [kokoro-url]
"""
import glob, os, sys, wave
from concurrent.futures import ThreadPoolExecutor
import httpx, numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from voice import speaker
from voice.live import resample

TEXTS = ("Play some music by Arijit Singh.", "Can you tell me what the weather is like in Delhi today?", "Stop the music.")


def room(n: int = 40) -> list[np.ndarray]:
    """The quiet parts of the newest recordings"""
    out = []
    for p in sorted(glob.glob(os.path.join(speaker.ROOT, "recording", "*.wav")), key=os.path.getmtime)[::-1]:
        with wave.open(p) as w:
            x = speaker.as_float(w.readframes(w.getnframes()))
        f = x[:len(x) // 320 * 320].reshape(-1, 320)
        q = f[np.sqrt((f ** 2).mean(1)) < 0.005].reshape(-1) if len(f) else x[:0]
        if len(q) > 16000:
            out.append(q)
        if len(out) == n:
            break
    return out or [np.random.default_rng(0).normal(0, 1e-3, 32000).astype(np.float32)]


def make(url: str, voices: list[str] | None = None) -> tuple[list[str], list[np.ndarray]]:
    """(voice names, their speech in this room)"""
    if not voices:
        got = httpx.get(url + "/audio/voices", timeout=10).json()["voices"]
        voices = [v["id"] if isinstance(v, dict) else v for v in got]
        voices = [v for v in voices if v[:1] in "abh" and "_" in v]            # English and Hindi speakers

    def one(job):
        r = httpx.post(url + "/audio/speech", timeout=60,
                       json={"model": "kokoro", "voice": job[0], "input": job[1], "response_format": "pcm"})
        return job[0], speaker.as_float(resample(r.content, 24000, 16000)) if r.status_code == 200 else None
    with ThreadPoolExecutor(3) as ex:
        said = [x for x in ex.map(one, [(v, t) for v in voices for t in TEXTS]) if x[1] is not None]
    quiet, out = room(), []
    for n, (_, x) in enumerate(said):
        x = speaker.spoken(x)[0]
        out.append(x * 0.05 / np.sqrt((x ** 2).mean()) + np.resize(quiet[n % len(quiet)], len(x)))
    return [v for v, _ in said], out


def prints(clips: list[np.ndarray]) -> np.ndarray:
    import onnxruntime as ort
    net = ort.InferenceSession(speaker.MODEL, providers=["CPUExecutionProvider"])
    name = net.get_inputs()[0].name
    return np.array([speaker._unit(net.run(None, {name: speaker.fbank(x)[None]})[0][0]) for x in clips])


if __name__ == "__main__":
    names, clips = make((sys.argv[1] if len(sys.argv) > 1 else "http://172.16.99.251:8881/v1").rstrip("/"))
    np.savez(speaker.COHORT, prints=prints(clips), names=np.array(names))
    print(f"{len(clips)} pieces of {len(set(names))} voices in {speaker.COHORT}")
