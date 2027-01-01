"""Voice isolation of the Echo's microphone audio, before anything else hears it (the turn's voice detector, the
recogniser, the meeting / live / phone recordings).

Inworld's voice-isolator-v1-realtime (https://huggingface.co/inworld/voice-isolator) runs in isolate_worker.py under its
own venv (.venv-isolate: torch with its CUDA 13 libraries, which must stay apart from faster-whisper's).  This is the
client: 16 kHz mono PCM chunks go in, the same number of bytes of isolated voice come out, about 65 ms later.  If the
worker dies or stalls the audio passes through unchanged and the worker is started again after a while.
"""
import asyncio, logging, os, struct, time

log = logging.getLogger("isolate")
from core.paths import ROOT as HERE
PY = os.path.join(HERE, ".venv-isolate", "bin", "python")
WORKER = os.path.join(HERE, "isolate_worker.py")
CHUNK_TIMEOUT_S = 1.0
RETRY_S = 60.0


class Isolator:
    def __init__(self, lookahead: int = 2, device: str = ""):
        self.args = [PY, WORKER, str(lookahead)] + ([device] if device else [])
        self.proc = None
        self.lock = asyncio.Lock()
        self.down_until = 0.0
        self.fresh = True                 # no audio since the last reset

    async def start(self):
        """Loads the model (first run downloads it).  Raises if the worker cannot run."""
        if not os.path.exists(PY):
            raise RuntimeError(f"{PY} missing: uv venv .venv-isolate && uv pip install --python .venv-isolate/bin/python inworld-voice-isolation scipy numpy")
        self.proc = await asyncio.create_subprocess_exec(
            *self.args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=None)
        line = await asyncio.wait_for(self.proc.stdout.readline(), 600)
        if line.strip() != b"READY":
            raise RuntimeError("voice isolation worker did not start")
        log.info("voice isolation ready")

    async def _stop(self):
        p, self.proc = self.proc, None
        if p and p.returncode is None:
            p.kill()
            await p.wait()

    async def _call(self, data: bytes) -> bytes:
        self.proc.stdin.write(struct.pack("<I", len(data)) + data)
        await self.proc.stdin.drain()
        (n,) = struct.unpack("<I", await self.proc.stdout.readexactly(4))
        return await self.proc.stdout.readexactly(n)

    async def reset(self):
        """A new request: the stream begins afresh."""
        if self.proc is None or self.fresh:
            return
        async with self.lock:
            try:
                await asyncio.wait_for(self._call(b""), CHUNK_TIMEOUT_S)
                self.fresh = True
            except Exception as e:
                log.warning("reset failed (%s)", e)
                await self._stop()

    async def process(self, audio: bytes) -> bytes:
        if not audio:
            return audio
        if self.proc is None:
            if time.monotonic() < self.down_until:
                return audio
            try:
                await self.start()
            except Exception as e:
                log.warning("voice isolation is off for %ds: %s", RETRY_S, e)
                self.down_until = time.monotonic() + RETRY_S
                await self._stop()
                return audio
        async with self.lock:
            try:
                out = await asyncio.wait_for(self._call(audio[:len(audio) // 2 * 2]), CHUNK_TIMEOUT_S)
                self.fresh = False
                return out + audio[len(out):]          # an odd trailing byte, if any, as it came
            except Exception as e:
                log.warning("voice isolation failed (%r): audio passes unchanged for %ds", e, RETRY_S)
                self.down_until = time.monotonic() + RETRY_S
                await self._stop()
                return audio

    async def close(self):
        await self._stop()
