"""Meeting mode: the Echo's microphone into a file until someone says "Alexa, stop recording" or presses the action
button.  Nothing of the meeting is transcribed: only the few seconds after each "Alexa", to hear whether they are a stop.

How the microphone stays open for hours: as in live mode (voice/live_echo.py), one audio stream to the Echo held open for the
whole recording, fed digital silence at real time by live.Playout.  With -D in hassmic's ARGS the stream keeps the
microphone streaming (main.c core_tts_begin), and SPEAKING has no 30 s pipeline timeout.  Under -D the Echo leaves a
wake word during that stream to us and, from hassmic 2026-11-22 on (proto_wyoming.c), tells us of it (hassmic-wake) and
of the action button (hassmic-button).  An older hassmic records just the same but ends only by POST /meeting/stop,
the length limit or a lost link.

Files: <dir>/meeting-<date>_<time>.wav while it records (its header written again every few seconds, so a crash
leaves a playable file), turned into .flac once it ends; the WAV goes only when the FLAC holds every frame.
"""
import asyncio
import collections
import contextlib
import logging
import os
import re
import struct
import time
from datetime import datetime

import numpy as np
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.pipeline import PipelineStage, RunPipeline

from voice.live import OUT_RATE, Playout

log = logging.getLogger("echo.meeting")

IN_RATE = 16000                           # the Echo's microphone, 16 kHz mono s16le (proto_wyoming.c audio)
MIC_WAIT_S = 4.0                          # no microphone this long after the start: hassmic lacks -D
MIC_GAP_S = 5.0                           # the microphone stopped mid-recording (hassmic restarted): end, keep the file
PATCH_S = 5.0                             # how often the WAV's sizes are brought up to date
CONFIRM_S = 6.0                           # how long the run after a button stop may take to begin
TRIGGER_WAIT_S = 6.0                      # how long a start from the dashboard waits for the Echo's run
STOP_MAX_WORDS = 6                        # a stop is short: "end of quarter numbers..." after a stray "Alexa" is not one
MIN_SPEECH_MS = 300                       # as core/config.py: less is the wake sound or a cough
FLAC_BLOCK = IN_RATE * 60                 # frames converted at a time: a meeting never sits in memory whole
FLOOR_CHUNKS = 200                        # the room's level is the quietest chunk of about the last 4 s

# The Echo's wake word is its own choice (Amazon's "Alexa", or a microWakeWord such as "Hey Jarvis") and hassmic
# names no other over Wyoming: the words leave it out
START_WORDS = "Recording. To stop, say the wake word, then stop recording. Or press the action button."

# Anchored at the start, the noun right after the verb: "start a timer for the meeting" is a timer, not a recording
MEETING_RE = re.compile(
    r"^\W*(?:(?:alexa|hey|ok|okay|please)\W+)*"
    r"(?:(?:start|begin)\W+(?:taking\W+|recording\W+)?|take\W+|record\W+)"
    r"(?:the\W+|a\W+|my\W+|this\W+|our\W+)?(?:meeting|notes|recording|conversation|call)\b"
    r"|\bmeeting\W+(?:mode|notes|recorder)\b", re.I)
LEAD = r"^\W*(?:(?:alexa|echo|hey|jarvis|ok|okay|please)\W+)*"       # what may come before: the wake word's tail
STOP_RE = re.compile(LEAD + r"(?:stop|end|finish|done)\b"
                     r"|" + LEAD + r"(?:that'?s\W+(?:all|it)|we'?re\W+(?:done|finished))\b", re.I)
# "stop recording" said outright counts whatever follows (people go on talking: "stop recording, Jarvis, stop..."); a
# bare "stop" or "end" only in a short reply, so "end of quarter numbers..." after a stray wake word is not one
STOP_SAID = re.compile(LEAD + r"(?:stop|end|finish)\W+(?:the\W+|this\W+)?(?:recording|meeting|notes)\b", re.I)


def meeting_phrase(text: str) -> bool:
    return bool(MEETING_RE.search(text or ""))


def stop_phrase(text: str) -> bool:
    text = text or ""
    return bool(STOP_SAID.search(text)) or (bool(STOP_RE.search(text)) and len(text.split()) <= STOP_MAX_WORDS)


def say_length(secs: float) -> str:
    m = int(round(secs / 60))
    if m < 1:
        return "less than a minute"
    h, m = divmod(m, 60)
    parts = ([f"{h} hour{'s' if h != 1 else ''}"] if h else []) + ([f"{m} minute{'s' if m != 1 else ''}"] if m else [])
    return " and ".join(parts)


def resample(pcm: bytes, src: int, dst: int) -> bytes:
    """Mono s16le from src to dst Hz, linearly: piper's 22050 into a stream opened at Orpheus's 24000"""
    if src == dst or not pcm:
        return pcm
    x = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
    n = int(len(x) * dst / src)
    return np.interp(np.arange(n) * (src / dst), np.arange(len(x)), x).astype("<i2").tobytes()


class WavWriter:
    """16 kHz mono s16le WAV whose sizes are written again every PATCH_S, not only at close: a crash or a kill leaves a
    file that plays up to the last patch"""

    def __init__(self, path: str):
        self.path, self.n = path, 0
        self.f = open(path, "wb")
        self.f.write(b"RIFF" + struct.pack("<I", 36) + b"WAVE" +
                     b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, IN_RATE, IN_RATE * 2, 2, 16) +
                     b"data" + struct.pack("<I", 0))
        self.patched = time.monotonic()

    def write(self, pcm: bytes) -> None:
        self.f.write(pcm)
        self.n += len(pcm)
        if time.monotonic() - self.patched >= PATCH_S:
            self.patch()

    def patch(self) -> None:
        end = self.f.tell()
        self.f.seek(4); self.f.write(struct.pack("<I", 36 + self.n))
        self.f.seek(40); self.f.write(struct.pack("<I", self.n))
        self.f.seek(end); self.f.flush()
        self.patched = time.monotonic()

    def close(self) -> None:
        self.patch()
        self.f.close()

    def seconds(self) -> float:
        return self.n / (IN_RATE * 2)


def to_flac(wav: str, flac: str) -> int:
    """The WAV as FLAC beside it, in blocks; the frames written, checked against the FLAC read back (-1: they differ)"""
    import soundfile as sf
    part = flac + ".part"
    n = 0
    with sf.SoundFile(wav) as src, sf.SoundFile(part, "w", samplerate=src.samplerate, channels=src.channels,
                                                 format="FLAC", subtype="PCM_16") as dst:
        for block in src.blocks(blocksize=FLAC_BLOCK, dtype="int16"):
            dst.write(block)
            n += len(block)
    with sf.SoundFile(part) as chk:
        if chk.frames != n:
            return -1
    os.replace(part, flac)
    return n


class MeetingRecorder:
    def __init__(self, brain, args, make_turn):
        self.brain, self.a, self.make_turn = brain, args, make_turn
        self.dir = args.meeting_dir
        self.max_s = args.meeting_max_hours * 3600
        self.client = None                       # the Echo's link now
        self.sc = None                           # the link the recording's stream is on
        self.wav: WavWriter | None = None
        self.playout: Playout | None = None
        self.wlock: asyncio.Lock | None = None   # one writer at a time on the stream: Playout, audio-stop
        self.tasks: list[asyncio.Task] = []
        self.cmd = None                          # the Turn after a wake word: is it a stop?
        self.levels = collections.deque(maxlen=FLOOR_CHUNKS)   # RMS of the recent microphone chunks
        self.checking = False
        self.confirm = None                      # (words, until): for the run the Echo begins after a button stop
        self.started = self.last_mic = 0.0
        self.mic_seen = False
        self.last = None                         # what the last recording came to, for GET /meeting
        self.pending_until = 0.0                 # a start asked for (trigger): the Echo's next run is a recording
        self.on_saved = None                     # fn(flac path): the notes (productivity/notes.py)
        self.on_event = None                     # fn(kind, text, **detail): the history (memory/store.py)

    # --- the Echo's link -----------------------------------------------------------------------------------------
    def attach(self, client) -> None:
        self.client = client

    def detach(self) -> None:
        self.client = None
        if self.active():
            asyncio.ensure_future(self.finish("link"))

    # --- state ---------------------------------------------------------------------------------------------------
    def active(self) -> bool:
        return self.wav is not None

    def status(self) -> dict:
        if self.wav:
            return {"active": True, "file": self.wav.path, "seconds": round(self.wav.seconds(), 1)}
        return {"active": False, **(self.last or {})}

    def take_confirm(self) -> str | None:
        """The words for the run the Echo just began, if it is the one after a button stop"""
        c, self.confirm = self.confirm, None
        return c[0] if c and time.monotonic() < c[1] else None

    def _event(self, text: str, **detail) -> None:
        if self.on_event:
            self.on_event("meeting", text, **detail)

    # --- start ---------------------------------------------------------------------------------------------------
    async def trigger(self) -> bool:
        """Start from the dashboard: ask the Echo for a run (hassmic 2026-11-22 starts one when idle); it becomes the
        recording when it begins (wants_run)"""
        if self.client is None or self.active():
            return False
        self.pending_until = time.monotonic() + TRIGGER_WAIT_S
        await self.client.write_event(RunPipeline(start_stage=PipelineStage.ASR, end_stage=PipelineStage.TTS).event())
        return True

    def wants_run(self) -> bool:
        if not self.active() and time.monotonic() < self.pending_until:
            self.pending_until = 0.0
            return True
        return False

    async def start(self, adopt: bool = False) -> bool:
        """adopt: in the stream a live session leaves open (voice/live_echo.py).  An audio-start in it would end the run"""
        client = self.client
        if client is None or self.active():
            return False
        os.makedirs(self.dir, exist_ok=True)
        path = os.path.join(self.dir, datetime.now().strftime("meeting-%Y-%m-%d_%H-%M-%S.wav"))
        if not adopt:                                   # an open stream must not wait: the music goes quiet right after
            await self._pause_music()
        lock = asyncio.Lock()

        async def write(chunk: bytes) -> None:
            async with lock:
                await client.write_event(AudioChunk(rate=OUT_RATE, width=2, channels=1, audio=chunk).event())

        # The stream first: it puts the Echo in SPEAKING, mic still on (-D), before the words are even made.  With the
        # ring drawn from here (integrations/ring.py), the recording's own light instead of the talking pattern for its whole length
        ring = getattr(self.brain, "ring", None)
        if ring and ring.usable():
            ring.layer("meeting", True)
            if not adopt:
                await ring.stream_start(client, OUT_RATE)
        elif not adopt:
            await client.write_event(AudioStart(rate=OUT_RATE, width=2, channels=1).event())
        self.sc, self.wlock, self.wav = client, lock, WavWriter(path)
        self.playout = Playout(write, OUT_RATE)
        self.started = self.last_mic = time.monotonic()
        self.mic_seen, self.cmd, self.checking, self.confirm = False, None, False, None
        self.levels.clear()
        self.tasks = [asyncio.ensure_future(self.playout.run()), asyncio.ensure_future(self._watch()),
                      asyncio.ensure_future(self.say(START_WORDS))]
        if adopt:
            self.tasks.append(asyncio.ensure_future(self._pause_music()))
        log.info("meeting: recording to %s%s", path, " (from live mode)" if adopt else "")
        self.pending_until = 0.0
        self._event("recording started", file=os.path.basename(path))
        return True

    async def _pause_music(self) -> None:
        if not self.brain.a.music:
            return
        try:
            st = await asyncio.to_thread(self.brain.music_call_get, "/status")
            if st.get("playing") and not st.get("paused"):
                await asyncio.to_thread(self.brain.music_call, "/pause", {"on": True})
                log.info("meeting: music paused")
        except Exception as e:
            log.warning("meeting: music: %s", e)

    async def say(self, text: str) -> None:
        """Spoken in the recording's stream (a second audio-start would end it): its own words, timers, announcements"""
        if not self.playout:
            return
        try:
            rate, pcm = await asyncio.to_thread(self.brain.speak, text)
        except Exception as e:
            log.warning("meeting: could not say %r: %s", text, e)
            return
        if self.playout:
            self.playout.put(resample(pcm, rate, OUT_RATE))

    # --- in ------------------------------------------------------------------------------------------------------
    def on_mic(self, pcm: bytes) -> None:
        if not self.wav:
            return
        self.wav.write(pcm)
        self.last_mic, self.mic_seen = time.monotonic(), True
        if len(pcm) >= 2:
            x = np.frombuffer(pcm[:len(pcm) & ~1], dtype="<i2").astype(np.float32)
            self.levels.append(float(np.sqrt(np.mean(x * x))))
        if self.cmd is not None and self.cmd.feed(pcm):
            turn, self.cmd = self.cmd, None
            self.checking = True
            self.tasks.append(asyncio.ensure_future(self._check(turn)))

    def on_wake(self) -> None:
        """The Echo heard its wake word (hassmic-wake): what follows may be a stop, and only that is transcribed"""
        if self.active() and not self.checking:
            # A wake word while the words after the last one are still coming: said again to start over (radar
            # 2026-11-22: "Hey Jarvis, recording is not getting stopped... Hey Jarvis" the second was lost)
            log.info("meeting: wake word, listening for a stop%s", " (again)" if self.cmd is not None else "")
            self.cmd = self.make_turn()
            # The Turn learns the room from its own first frames, but these open with the words (the meeting's stream
            # has no lead-in of zeros, as a run's has): its floor would be the speech, and nothing over it.  The
            # meeting's own quiet moments say what the room sounds like
            quiet = [v for v in self.levels if v > 1.0]
            if quiet:
                self.cmd.floor = min(quiet)

    def on_button(self) -> None:
        if self.active():
            log.info("meeting: the action button")
            asyncio.ensure_future(self.finish("button"))

    def stop(self, why: str) -> None:
        if self.active():
            asyncio.ensure_future(self.finish(why))

    async def _check(self, turn) -> None:
        try:
            if turn.speech_ms < MIN_SPEECH_MS:
                log.info("meeting: nothing said after the wake word, still recording")
                return
            text = await asyncio.to_thread(self.brain.transcribe, turn)
        except Exception as e:
            log.error("meeting: speech to text: %s, still recording", e)
            return
        finally:
            self.checking = False
        if stop_phrase(text):
            log.info('meeting: heard "%s"', text)
            await self.finish("voice")
        else:
            log.info('meeting: heard "%s" after the wake word, not a stop: still recording', text)

    async def _watch(self) -> None:
        while self.wav:
            await asyncio.sleep(0.25)
            now = time.monotonic()
            if not self.mic_seen and now - self.started > MIC_WAIT_S:
                log.error("meeting: no microphone audio after %.1f s: hassmic needs -D (duplex) in its ARGS", MIC_WAIT_S)
                return await self.finish("no-mic")
            if self.mic_seen and now - self.last_mic > MIC_GAP_S:
                log.warning("meeting: the microphone stopped %.0f s ago", now - self.last_mic)
                return await self.finish("mic-stopped")
            if now - self.started > self.max_s:
                return await self.finish("max")

    # --- end -----------------------------------------------------------------------------------------------------
    async def finish(self, why: str) -> None:
        wav = self.wav
        if wav is None:
            return
        self.wav, self.cmd = None, None                 # active() is False from here: the mic goes back to server.py
        if getattr(self.brain, "ring", None):
            self.brain.ring.layer("meeting", False)
        me = asyncio.current_task()
        for t in self.tasks:
            if t is not me:
                t.cancel()
        self.tasks, self.playout = [], None
        secs = wav.seconds()
        wav.close()
        said = f"Saved. {say_length(secs)}." if why != "no-mic" else \
            "Meeting mode needs the duplex option switched on in this Echo."
        client, self.sc = self.sc, None
        # link: gone.  run: the Echo began a run of its own and listens; an audio-stop now would end that run
        if why not in ("link", "run") and client is not None:
            try:
                async with self.wlock:                  # never inside a chunk Playout is writing
                    await client.write_event(AudioStop().event())
                if why == "button":
                    # The button's barge-in: the Echo begins a run once this audio-stop lands; that run gets the words
                    self.confirm = (said, time.monotonic() + CONFIRM_S)
                else:
                    await self._speak_alone(client, said)
            except Exception as e:
                log.warning("meeting: the Echo's link: %s", e)
        log.info("meeting: ended (%s) after %s, %s", why, say_length(secs), wav.path)
        self.last = {"file": wav.path, "seconds": round(secs, 1), "ended": why}
        self._event(f"recording ended ({why}) after {say_length(secs)}", file=os.path.basename(wav.path)[:-4] + ".flac",
                    seconds=round(secs, 1), ended=why)
        asyncio.ensure_future(self._compress(wav.path, wav.n // 2))

    async def _speak_alone(self, client, words: str) -> None:
        """After the recording's audio-stop, as an announcement: inside the stream it could fall into the flush that
        "Alexa, stop" sets on the Echo (main.c stop_word), which only that audio-stop ends"""
        rate, pcm = await asyncio.to_thread(self.brain.speak, words)
        await client.write_event(AudioStart(rate=rate, width=2, channels=1).event())
        for i in range(0, len(pcm), 2048):
            await client.write_event(AudioChunk(rate=rate, width=2, channels=1, audio=pcm[i:i + 2048]).event())
        await client.write_event(AudioStop().event())

    async def _compress(self, wav: str, frames: int) -> None:
        if frames <= 0:
            os.unlink(wav)
            log.info("meeting: nothing was recorded")
            self.last["file"] = None
            return
        flac = wav[:-4] + ".flac"
        try:
            n = await asyncio.to_thread(to_flac, wav, flac)
        except Exception as e:
            n = -1
            log.error("meeting: FLAC: %s", e)
        if n == frames:
            os.unlink(wav)
            log.info("meeting: saved %s (%s, %.1f MB)", flac, say_length(frames / IN_RATE), os.path.getsize(flac) / 1e6)
            if self.last and self.last.get("file") == wav:
                self.last["file"] = flac
            if self.on_saved:
                try:
                    self.on_saved(flac)
                except Exception as e:
                    log.error("meeting: notes: %s", e)
        else:
            with contextlib.suppress(OSError):
                os.unlink(flac + ".part")
            log.warning("meeting: FLAC came out wrong (%d frames), kept %s", n, wav)
