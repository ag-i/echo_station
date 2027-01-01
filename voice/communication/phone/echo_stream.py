"""The Echo's side of a call: the stream held open to it, and what is said on it."""
import asyncio, logging
import time

from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.pipeline import PipelineStage, RunPipeline

from voice.live import Playout, resample

from communication.phone.audio import Agc
from communication.phone.call import Call
from communication.phone.config import ECHO_RATE, RESTART_WAIT_S, RUN_WAIT_S

log = logging.getLogger("echo.phone")


class EchoStreamMixin:
    """The held-open Wyoming stream to the Echo."""

    # --- the Echo's stream ---------------------------------------------------------------------------------------
    def wants_run(self) -> bool:
        """The run the Echo just began is the one we asked for (server.py _serve): the call's stream goes inside it"""
        if self.run_wait is not None and not self.run_wait.done():
            self.run_wait.set_result(True)
            return True
        return False

    async def _run_first(self) -> None:
        """The Echo streams its microphone only inside a run (a wake word, the button, or a run-pipeline from here): ask
        for one, as live mode's trigger() does, and wait for it to begin"""
        self.run_wait = asyncio.get_running_loop().create_future()
        try:
            await self.client.write_event(RunPipeline(start_stage=PipelineStage.ASR, end_stage=PipelineStage.TTS).event())
            await asyncio.wait_for(asyncio.shield(self.run_wait), RUN_WAIT_S)
        except asyncio.TimeoutError:
            raise RuntimeError("the Echo did not start a run (busy?)") from None
        finally:
            self.run_wait = None

    async def _reopen(self, call: Call) -> None:
        """The action button, while the Echo speaks, is a barge-in: hassmic drops everything it is sent up to the next
        audio-stop and then begins a run of its own (main.c).  So after the button: stop the stream, wait for that run
        (asking for one if it does not come), and open the call's stream anew inside it"""
        for t in self.tasks:
            t.cancel()
        self.tasks = []
        client = self.client
        self.run_wait = asyncio.get_running_loop().create_future()
        try:
            async with self.wlock:                              # never inside a chunk Playout is writing
                await client.write_event(AudioStop().event())
            try:
                await asyncio.wait_for(asyncio.shield(self.run_wait), RESTART_WAIT_S)
            except asyncio.TimeoutError:
                await client.write_event(RunPipeline(start_stage=PipelineStage.ASR, end_stage=PipelineStage.TTS).event())
                await asyncio.wait_for(asyncio.shield(self.run_wait), RUN_WAIT_S)
        except asyncio.TimeoutError:
            raise RuntimeError("the Echo did not start a run after the button") from None
        finally:
            self.run_wait = None
        await self._stream(call)

    async def _open(self, call: Call, in_run: bool = False) -> None:
        if not in_run:
            await self._run_first()
        await self._pause_music()
        await self._stream(call)

    async def _stream(self, call: Call, watch: bool = True) -> asyncio.Task:
        """The call's audio stream on the Echo, inside the run that is going.  watch: it is the call's (its microphone and
        length watched); else the intercom's, which keeps the task it returns"""
        client = self.client
        lock = asyncio.Lock()

        async def write(chunk: bytes) -> None:
            async with lock:
                await client.write_event(AudioChunk(rate=ECHO_RATE, width=2, channels=1, audio=chunk).event())

        ring = getattr(self.brain, "ring", None)
        if ring and ring.usable():
            ring.layer("phone", True)
            await ring.stream_start(client, ECHO_RATE)
        else:
            await client.write_event(AudioStart(rate=ECHO_RATE, width=2, channels=1).event())
        self.sc, self.wlock = client, lock
        self.playout = Playout(write, ECHO_RATE)
        self.started = self.last_mic = time.monotonic()
        self.agc = Agc(getattr(self.cfg, "mic_target_db", -20.0), getattr(self.cfg, "mic_max_db", 45.0))     # each call anew
        self.mic_seen, self.cmd, self.checking = False, None, False
        play = asyncio.ensure_future(self.playout.run())
        play.add_done_callback(lambda t: t.cancelled() or not t.exception() or log.error("phone: the Echo's stream: %r", t.exception()))
        if watch:
            self.tasks = [play, asyncio.ensure_future(self._watch(call))]
        return play

    async def _pause_music(self) -> bool:
        """Pause what plays on the Echo; True if something was paused"""
        if not getattr(self.brain.a, "music", None):
            return False
        try:
            st = await asyncio.to_thread(self.brain.music_call_get, "/status")
            if st.get("playing") and not st.get("paused"):
                await asyncio.to_thread(self.brain.music_call, "/pause", {"on": True})
                log.info("phone: music paused")
                return True
        except Exception as e:
            log.warning("phone: music: %s", e)
        return False

    async def _resume_music(self) -> None:
        try:
            await asyncio.to_thread(self.brain.music_call, "/pause", {"on": False})
            log.info("phone: music resumed")
        except Exception as e:
            log.warning("phone: music: %s", e)

    async def say(self, text: str) -> None:
        """Words on the Echo inside the call's stream (a second audio-start would end it): a timer, an announcement"""
        if not self.playout:
            return
        try:
            rate, pcm = await asyncio.to_thread(self.brain.speak, text)
        except Exception as e:
            log.warning("phone: could not say %r: %s", text, e)
            return
        if self.playout:
            self.playout.put(resample(pcm, rate, ECHO_RATE))
