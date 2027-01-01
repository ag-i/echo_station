"""The Echo side of live mode: starts a LiveSession on the Wyoming link, feeds it the microphone, ends it.

Three ways in, all ending at LiveHost.start():
  * a spoken phrase ("let's talk", "live mode") in a normal turn: core/handle.py handle() asks live_phrase();
  * the control API (POST /live/start): trigger() sends the Echo a run-pipeline, the standard Wyoming remote trigger
    (hassmic advertises supports_trigger), and the run that comes back is taken for the session;
  * the Echo's second wake word (wakeword.py): the run-pipeline says that it was the one heard (hassmic_second), or a
    word named by --live-wake (its wake_word_name).
The last two need a hassmic that tells the wake word's name and obeys run-pipeline (devices' PLAN.md: "Live mode").
"""
import asyncio
import logging
import time

from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.pipeline import PipelineStage, RunPipeline

from voice.live import OUT_RATE, LiveSession

log = logging.getLogger("echo.live")

TRIGGER_WAIT_S = 6.0                      # how long a trigger waits for the Echo's run to start


def house_commands(brain):
    """(command, sure) for a session: core/actions.py's commands, and "record this meeting", which takes the session's
    stream over (LiveHost._run)"""
    from agents.meeting import meeting_phrase
    from core import actions

    async def command(text: str):
        if brain.meeting and meeting_phrase(text):
            return actions.Said("", "meeting", "record")
        return await actions.command(brain, text)

    def sure(text: str) -> bool:
        return actions.sure(text) or bool(brain.meeting and len(text.split()) <= 10 and meeting_phrase(text))

    return command, sure


def music_on(brain):
    """async fn() -> whether the Echo plays music now (the bridge's /status), for a session: it holds it down"""
    async def on() -> bool:
        st = await asyncio.to_thread(brain.music_call_get, "/status")
        return bool(st.get("playing")) and not st.get("paused")
    return on


class LiveHost:
    def __init__(self, svc, memory, args):
        self.svc, self.mem, self.a = svc, memory, args
        self.client = None
        self.session: LiveSession | None = None
        self.task: asyncio.Task | None = None
        self.pending_until = 0.0
        self.name = args.live_name
        self.on_event = None                    # fn(kind, text, **detail): the history (memory/store.py)
        self.tasks = None                       # tasks.Tasks: the to-do list's tools in every session
        self.recall = None                      # recall.Recall: memory by meaning and by who is linked to what
        self.pending = None                     # (focus, greeting) for the run a trigger() asked for
        self.ring = None                        # ring.Ring: live mode's own light instead of the talking pattern
        self.command = self.sure = self.mend = None     # the house's commands (house_commands below), for every session
        self.meeting = None                     # agents.meeting.MeetingRecorder: takes a session's stream over
        self.music = None                       # async fn() -> bool, whether music plays (music_on above)
        self.voice = None                       # voice.speaker.Speaker: whose voice is listened to
        self.turn_model = None                  # voice.smart_turn.SmartTurn: when someone has finished talking

    # --- the Echo's link -----------------------------------------------------------------------------------------
    def attach(self, client) -> None:
        self.client = client

    def detach(self) -> None:
        self.client = None
        self.stop("link")

    # --- state ---------------------------------------------------------------------------------------------------
    def active(self) -> bool:
        return self.session is not None

    def wants_run(self, wake_word: str | None, second: bool = False) -> bool:
        """Whether a run the Echo just began is a live session's: asked for by trigger(), the second wake word, or the live
        one by its name."""
        if self.active():
            return False
        if second or time.monotonic() < self.pending_until:
            return True
        want = (self.a.live_wake or "").lower().replace("_", " ").replace("-", " ").strip()
        got = (wake_word or "").lower().replace("_", " ").replace("-", " ")
        return bool(want) and want in got

    # --- in ------------------------------------------------------------------------------------------------------
    def on_mic(self, pcm: bytes) -> None:
        if self.session:
            self.session.on_mic(pcm)

    def on_wake(self) -> None:
        if self.session:
            self.session.on_wake()

    def stop(self, why: str) -> None:
        if self.session:
            self.session.finish(why)

    async def say(self, text: str) -> None:
        """A timer or announcement while live: spoken in the session's stream (a second audio-start would end the run)."""
        if self.session:
            await self.session.announce(text)

    async def trigger(self, focus: str | None = None, greeting: str | None = None) -> bool:
        """Ask the Echo to start listening, as Home Assistant would; the session starts when its run does."""
        if self.client is None:
            return False
        if self.active():
            return True
        self.pending_until = time.monotonic() + TRIGGER_WAIT_S
        self.pending = (focus, greeting)
        await self.client.write_event(RunPipeline(start_stage=PipelineStage.ASR, end_stage=PipelineStage.TTS).event())
        asyncio.get_running_loop().call_later(TRIGGER_WAIT_S + 0.2, self._trigger_unanswered)
        return True

    def _trigger_unanswered(self) -> None:
        if self.pending_until and time.monotonic() >= self.pending_until and not self.active():
            self.pending_until = 0.0
            log.warning("live: the Echo did not start a run when asked: its hassmic does not take run-pipeline yet")

    # --- start ---------------------------------------------------------------------------------------------------
    async def start(self, greeting: str | None = "I'm listening.", focus: str | None = None,
                    learn: bool = False) -> bool:
        """greeting None (the wake word): nothing is said, so "Ziggy, play..." in one breath is heard from its first word
        (while the Echo speaks only a loud voice counts).  The light says it is listening"""
        client = self.client
        if client is None or self.active():
            return False
        if self.pending and time.monotonic() < self.pending_until:     # the run a trigger asked for: its own focus
            focus, greeting = self.pending[0] or focus, self.pending[1] or greeting
        self.pending_until, self.pending = 0.0, None
        lock = asyncio.Lock()

        async def send_audio(pcm: bytes) -> None:
            async with lock:
                await client.write_event(AudioChunk(rate=OUT_RATE, width=2, channels=1, audio=pcm).event())

        async def send_stop() -> None:
            async with lock:
                await client.write_event(AudioStop().event())

        # One audio stream for the whole session: it keeps the Echo in SPEAKING, which -D leaves the microphone on
        # in and which has no 30 s pipeline timeout.  Its first byte of audio is the greeting.
        if self.ring and self.ring.usable():
            self.ring.layer("live", True)
            await self.ring.stream_start(client, OUT_RATE)
        else:
            await client.write_event(AudioStart(rate=OUT_RATE, width=2, channels=1).event())
        self.session = LiveSession(self.svc, self.mem, send_audio, send_stop, name=self.name,
                                   idle_s=self.a.live_idle, tasks=self.tasks, recall=self.recall, focus=focus,
                                   command=self.command, sure=self.sure, mend=self.mend, turn_model=self.turn_model,
                                   voice=self.voice, music=self.music)
        if learn:
            greeting = self.session.learn()
        log.info("live: started")
        if self.on_event:
            self.on_event("live", "live session started" + (f" ({focus})" if focus else ""))
        self.task = asyncio.ensure_future(self._run(self.session, greeting, send_stop))
        return True

    async def _run(self, session: LiveSession, greeting: str | None, send_stop) -> None:
        why = "failed"
        try:
            why = await session.run(greeting) or "ended"
            if why == "meeting" and not (self.meeting and await self.meeting.start(adopt=True)):
                await send_stop()                       # nobody took the stream over: the Echo's run ends here
        except Exception:
            log.exception("live: the session failed")
        finally:
            if self.ring:
                self.ring.layer("live", False)
            if self.on_event:
                self.on_event("live", f"live session ended ({why})")
            if self.recall and session.ep:
                self.recall.episode_ended(session.ep)
            if self.session is session:
                self.session = None
