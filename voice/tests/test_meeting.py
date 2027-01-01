#!/usr/bin/env python3
"""agents/meeting.py against stand-ins: no network, no Echo, no keys.  Run: .venv/bin/python tests/test_meeting.py [name]
The Echo's part is played by hand: microphone frames into on_mic, hassmic-wake / hassmic-button as calls, and every
event the recorder sends kept in a list."""
import asyncio
import math
import os
import shutil
import sys
import tempfile
import time
import types
import wave

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agents import meeting
import server
from agents.meeting import MeetingRecorder, meeting_phrase, resample, say_length, stop_phrase

FRAME = 640                                                   # 20 ms of the Echo's 16 kHz s16le microphone
SPEECH = b"".join(int(6000 * math.sin(i * 0.3)).to_bytes(2, "little", signed=True) for i in range(FRAME // 2))
QUIET = b"".join(int(20 * math.sin(i * 0.7)).to_bytes(2, "little", signed=True) for i in range(FRAME // 2))
KNOBS = {meeting: ("PATCH_S", "MIC_WAIT_S", "MIC_GAP_S", "to_flac"), server: ("NO_SPEECH_S",)}
SAVED = {(m, k): getattr(m, k) for m, ks in KNOBS.items() for k in ks}


class Client:
    def __init__(self):
        self.events = []

    async def write_event(self, ev):
        self.events.append(ev)

    def types(self):
        return [e.type for e in self.events if e.type != "audio-chunk"]


class Brain:
    def __init__(self, heard=(), rate=24000):
        self.heard, self.spoken, self.rate, self.transcribed = list(heard), [], rate, 0
        self.a = types.SimpleNamespace(music=None)

    def speak(self, text):
        self.spoken.append(text)
        return self.rate, b"\1\0" * (self.rate // 10)

    def transcribe(self, turn):
        self.transcribed += 1
        return self.heard.pop(0) if self.heard else ""


def recorder(brain, d, max_h=4.0):
    r = MeetingRecorder(brain, types.SimpleNamespace(meeting_dir=d, meeting_max_hours=max_h), server.Turn)
    c = Client()
    r.attach(c)
    return r, c


async def feed(r, frames, pcm=QUIET):
    for _ in range(frames):
        r.on_mic(pcm)
        await asyncio.sleep(0.002)


async def until(cond, secs=5.0, what="condition"):
    end = time.monotonic() + secs
    while not cond():
        assert time.monotonic() < end, f"timed out waiting for {what}"
        await asyncio.sleep(0.02)


def flac_of(r):
    return r.last["file"][:-4] + ".flac" if r.last["file"].endswith(".wav") else r.last["file"]


async def t_phrases(d):
    for s in ("Start meeting notes.", "Take meeting notes", "Record the meeting.", "Start recording.", "Meeting mode",
              "start taking notes", "Alexa, start the recording", "Begin recording the call", "record this conversation"):
        assert meeting_phrase(s), s
    for s in ("Start a timer for the meeting", "Play some music", "Remind me to take notes", "What's on my calendar?",
              "Let's talk.", "Stop recording", ""):
        assert not meeting_phrase(s), s
    for s in ("Stop recording.", "Stop.", "End the meeting.", "Alexa, stop recording", "That's all.", "We're done.",
              "finish recording", "Okay, stop.", "Stop recording, Jarvis, stop recording, hey Jarvis, please stop it now",
              "Hey Jarvis, end the meeting.", "Jarvis stop."):
        assert stop_phrase(s), s
    for s in ("What time is it?", "Thank you.", "", "End of quarter numbers look good and we should keep going",
              "Remind me to stop", "Don't stop", "Recording is not getting stopped, or you should just press the button",
              "End of quarter numbers: the recording team did well"):
        assert not stop_phrase(s), s
    assert say_length(25) == "less than a minute" and say_length(60) == "1 minute"
    assert say_length(42 * 60) == "42 minutes" and say_length(3900) == "1 hour and 5 minutes"
    assert say_length(7200) == "2 hours"
    assert len(resample(b"\0\0" * 22050, 22050, 24000)) == 24000 * 2


async def t_voice_stop(d):
    """Recorded into a WAV that plays mid-recording; "Alexa, stop recording" ends it, the words after the stream; FLAC"""
    meeting.PATCH_S = 0.05
    brain = Brain(["Stop recording."])
    r, c = recorder(brain, d)
    assert await r.start() and r.active()
    assert c.events[0].type == "audio-start" and c.events[0].data["rate"] == meeting.OUT_RATE
    await feed(r, 100)
    path = r.status()["file"]
    with wave.open(path) as w:                                 # what a crash now would leave
        assert w.getframerate() == 16000 and w.getnchannels() == 1 and w.getnframes() > 50 * 320, w.getnframes()
    r.on_wake()
    await feed(r, 30, SPEECH)
    await feed(r, 60)
    await until(lambda: not r.active(), what="the stop")
    assert brain.transcribed == 1, "only the words after the wake word are transcribed"
    assert brain.spoken[0] == meeting.START_WORDS and brain.spoken[-1].startswith("Saved."), brain.spoken
    t = c.types()
    i = t.index("audio-stop")
    assert t[:1] == ["audio-start"] and t[i + 1:] == ["audio-start", "audio-stop"], t
    assert any(e.type == "audio-chunk" for e in c.events[:len(c.events) // 2]), "the stream was never fed"
    flac = flac_of(r)
    await until(lambda: os.path.exists(flac) and not os.path.exists(path), what="the FLAC")
    import soundfile as sf
    with sf.SoundFile(flac) as f:
        # 100 before the wake word, 30 of speech, 45 of quiet (server.HANGOVER_MS) that end the stop; the rest came after
        assert f.frames == 175 * 320 and f.samplerate == 16000, f.frames
    assert r.status() == {"active": False, "file": flac, "seconds": 3.5, "ended": "voice"}, r.status()


async def t_not_a_stop(d):
    """A wake word followed by something else: still recording, the stop after it works"""
    brain = Brain(["What time is it?"])
    r, c = recorder(brain, d)
    await r.start()
    await feed(r, 20)
    r.on_wake()
    await feed(r, 30, SPEECH)
    await feed(r, 60)
    await until(lambda: brain.transcribed == 1 and not r.checking, what="the check")
    assert r.active(), "not a stop, yet it ended"
    assert "audio-stop" not in c.types()
    r.stop("api")
    await until(lambda: not r.active())
    assert r.last["ended"] == "api"


async def t_wake_again(d):
    """A second wake word while the words after the first are still coming starts the window over"""
    brain = Brain(["Stop recording."])
    r, c = recorder(brain, d)
    await r.start()
    await feed(r, 20)
    r.on_wake()
    await feed(r, 30, SPEECH)                    # talking, no pause yet
    first = r.cmd
    r.on_wake()
    assert r.cmd is not None and r.cmd is not first, "the second wake word was lost"
    await feed(r, 30, SPEECH)
    await feed(r, 60)
    await until(lambda: not r.active(), what="the stop")
    assert brain.transcribed == 1 and r.last["ended"] == "voice"


async def t_nothing_after_wake(d):
    """The wake word and then nothing: nothing transcribed, still recording"""
    server.NO_SPEECH_S = 0.3
    brain = Brain()
    r, c = recorder(brain, d)
    await r.start()
    r.on_wake()
    await feed(r, 40)
    await asyncio.sleep(0.4)
    await feed(r, 5)
    await until(lambda: r.cmd is None and not r.checking, what="the turn")
    assert r.active() and brain.transcribed == 0
    await r.finish("api")


async def t_button(d):
    """The action button: audio-stop, and the words wait for the run the Echo begins after it"""
    brain = Brain()
    r, c = recorder(brain, d)
    await r.start()
    await feed(r, 20)
    r.on_button()
    await until(lambda: not r.active())
    assert c.types()[-1] == "audio-stop", c.types()
    said = r.take_confirm()
    assert said and said.startswith("Saved."), said
    assert r.take_confirm() is None, "the words are for one run only"


async def t_no_mic(d):
    """No microphone (hassmic without -D): it ends and says why; an empty recording leaves no file"""
    meeting.MIC_WAIT_S = 0.3
    brain = Brain()
    r, c = recorder(brain, d)
    await r.start()
    await until(lambda: not r.active(), what="the no-mic end")
    assert r.last["ended"] == "no-mic" and "duplex" in brain.spoken[-1], (r.last, brain.spoken)
    await until(lambda: r.last["file"] is None, what="the empty file gone")
    assert not os.listdir(d), os.listdir(d)


async def t_mic_gap(d):
    meeting.MIC_GAP_S = 0.3
    r, c = recorder(Brain(), d)
    await r.start()
    await feed(r, 10)
    await until(lambda: not r.active(), what="the mic-stopped end")
    assert r.last["ended"] == "mic-stopped"


async def t_max(d):
    r, c = recorder(Brain(), d, max_h=0.4 / 3600)
    await r.start()
    t = time.monotonic()
    while r.active() and time.monotonic() - t < 3:
        await feed(r, 5)
    assert not r.active() and r.last["ended"] == "max", r.last


async def t_link(d):
    """The Echo's link lost: the file is kept, nothing sent"""
    r, c = recorder(Brain(), d)
    await r.start()
    await feed(r, 20)
    n = len(c.events)
    r.detach()
    await until(lambda: not r.active())
    assert "audio-stop" not in [e.type for e in c.events[n:]]
    flac = flac_of(r)
    await until(lambda: os.path.exists(flac), what="the FLAC")


async def t_run(d):
    """A run of the Echo's own under the stream: no audio-stop, which would end that run"""
    r, c = recorder(Brain(), d)
    await r.start()
    await feed(r, 10)
    await r.finish("run")
    assert "audio-stop" not in c.types()


async def t_flac_fails(d):
    def boom(*a):
        raise RuntimeError("no FLAC today")
    meeting.to_flac = boom
    r, c = recorder(Brain(), d)
    await r.start()
    await feed(r, 20)
    await r.finish("api")
    await asyncio.sleep(0.2)
    wav = r.last["file"]
    assert wav.endswith(".wav") and os.path.exists(wav) and not os.path.exists(wav[:-4] + ".flac"), os.listdir(d)


async def t_timer_inside(d):
    """A timer while recording is spoken in the recording's stream, resampled to it: no second audio-start"""
    brain = Brain(rate=22050)
    r, c = recorder(brain, d)
    await r.start()
    await feed(r, 5)
    await r.say("Your tea timer is done.")
    assert c.types() == ["audio-start"], c.types()
    await r.finish("api")


TESTS = {n[2:]: f for n, f in globals().items() if n.startswith("t_")}


async def main():
    names = sys.argv[1:] or list(TESTS)
    bad = 0
    for n in names:
        d = tempfile.mkdtemp()
        t = time.monotonic()
        try:
            await asyncio.wait_for(TESTS[n](d), 20)
            await asyncio.sleep(0.1)                           # the FLAC of the one before, still in its thread
            print(f"ok   {n} ({time.monotonic() - t:.1f}s)")
        except BaseException as e:
            bad += 1
            import traceback
            traceback.print_exc()
            print(f"FAIL {n}: {e!r}")
        finally:
            for (m, k), v in SAVED.items():
                setattr(m, k, v)
            shutil.rmtree(d, ignore_errors=True)
    print("PASS" if not bad else f"{bad} failed")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    asyncio.run(main())
