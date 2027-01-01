"""Voice isolation worker: Inworld's voice-isolator-v1-realtime (https://huggingface.co/inworld/voice-isolator).

Runs under .venv-isolate (torch lives there, apart from the voice venv's CUDA libraries for faster-whisper) and is
started by voice/isolate.py.  Protocol on stdin/stdout, both ways: a little-endian uint32 byte count, then that many bytes of
16 kHz mono 16-bit PCM.  A count of 0 in means "a new request": the stream starts afresh.  Every chunk in is answered
with a chunk of the same size, delayed by the model's latency, so the caller needs no bookkeeping.
"""
import os, struct, sys

import numpy as np
import torch
from scipy.signal import firwin, lfilter
from inworld import voice_isolation

LOOKAHEAD = int(sys.argv[1]) if len(sys.argv) > 1 else 2          # 10 ms frames: 0, 2 or 4
DEVICE = sys.argv[2] if len(sys.argv) > 2 else None
UP = 3                                                            # 16 kHz <-> the model's 48 kHz
FIR = firwin(97, 7600 / 24000).astype(np.float64)                 # below the 8 kHz Nyquist of the 16 kHz side


class Chain:
    """One request's state: 16 kHz in -> 48 kHz -> model -> 16 kHz out, chunk by chunk."""

    def __init__(self, model):
        self.session = model.stream()
        self.up_zi = np.zeros(len(FIR) - 1)
        self.down_zi = np.zeros(len(FIR) - 1)
        self.phase = 0                                            # which 48 kHz sample the decimation is on
        self.out = np.zeros(0, np.float32)
        self.primed = False
        self.delay = 0

    def run(self, pcm: bytes) -> bytes:
        n = len(pcm) // 2
        x = np.frombuffer(pcm, dtype="<i2").astype(np.float64) / 32768.0
        stuffed = np.zeros(n * UP)
        stuffed[::UP] = x * UP
        hi, self.up_zi = lfilter(FIR, 1.0, stuffed, zi=self.up_zi)
        got = self.session.push(torch.from_numpy(hi.astype(np.float32)))
        got = np.asarray(got.cpu() if hasattr(got, "cpu") else got, dtype=np.float64).reshape(-1)
        if len(got):
            low, self.down_zi = lfilter(FIR, 1.0, got, zi=self.down_zi)
            take = low[(-self.phase) % UP::UP]
            self.phase = (self.phase + len(low)) % UP
        else:                                                     # nothing final yet: the model's delay
            take = np.zeros(0)
        if not self.primed:                                       # the model's delay, as silence first, so the sizes match
            self.primed = True
            self.delay = max(0, n - len(take)) if len(take) < n else 0
            self.out = np.zeros(self.delay, np.float32)
        self.out = np.concatenate([self.out, take.astype(np.float32)])
        if len(self.out) < n:                                     # the model fell behind: pad rather than shorten
            self.out = np.concatenate([self.out, np.zeros(n - len(self.out), np.float32)])
        y, self.out = self.out[:n], self.out[n:]
        return (np.clip(y, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


def read_exact(f, n):
    b = bytearray()
    while len(b) < n:
        c = f.read(n - len(b))
        if not c:
            raise EOFError
        b += c
    return bytes(b)


def main():
    stdout = os.fdopen(os.dup(1), "wb")                           # the protocol; whatever a library prints goes to stderr
    os.dup2(2, 1)
    kw = {"device": DEVICE} if DEVICE else {}
    model = voice_isolation.VoiceIsolator("inworld/voice-isolator", mode="streaming", lookahead_frames=LOOKAHEAD, **kw)
    chain = Chain(model)
    chain.run(b"\0" * 640)                                        # warm up (CUDA kernels), then start clean
    chain = Chain(model)
    print("worker: lookahead", LOOKAHEAD, "latency", chain.session.latency_seconds, file=sys.stderr, flush=True)
    stdin = sys.stdin.buffer
    stdout.write(b"READY\n"); stdout.flush()
    while True:
        try:
            (size,) = struct.unpack("<I", read_exact(stdin, 4))
            if size == 0:
                chain = Chain(model)
                stdout.write(struct.pack("<I", 0)); stdout.flush()
                continue
            data = read_exact(stdin, size)
        except EOFError:
            return
        out = chain.run(data)
        stdout.write(struct.pack("<I", len(out)) + out); stdout.flush()


if __name__ == "__main__":
    main()
