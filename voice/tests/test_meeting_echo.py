#!/usr/bin/env python3
"""Meeting mode against the real hassmic (host build, Wyoming, -D) with fake speech services:
  the wake word and "start meeting notes" -> the recording's stream opens, the microphone keeps flowing into the file
  -> the wake word again (hassmic-wake) and "stop recording" -> audio-stop, "Saved", a FLAC
  -> a second recording, ended by the action button (hassmic-button) -> the run the Echo begins after it is answered.
  LONG=1 adds the check that a recording outlives hassmic's 30 s pipeline timeout.
Needs a build/hassmic-host with hassmic-wake / hassmic-button (echo-dot-assist 2026-11-22: make build/hassmic-host).
Run: .venv/bin/python tests/test_meeting_echo.py"""
import asyncio, contextlib, math, os, shutil, signal, socket, subprocess, sys, tempfile, time, types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
HOST = os.environ.get("HASSMIC_HOST_BIN", "/opt/echo-dot-assist/build/hassmic-host")
PORT = 16796

from wyoming.client import AsyncTcpClient
from wyoming.info import Describe

import server
from agents.meeting import MeetingRecorder


def mic_file(path):
    """6 s loop: 2 s of room noise, 1.2 s of loud 'speech', 2.8 s of room noise (16 kHz, s16le)"""
    def seg(secs, amp):
        return b"".join(int(amp * math.sin(i * 0.3)).to_bytes(2, "little", signed=True) for i in range(int(16000 * secs)))
    with open(path, "wb") as f:
        f.write(seg(2.0, 15) + seg(1.2, 6000) + seg(2.8, 15))


@contextlib.contextmanager
def echo():
    tmp = tempfile.mkdtemp()
    state = os.path.join(tmp, "state"); os.mkdir(state)
    with open(os.path.join(state, "config"), "w") as f: f.write("even_volume=off\n")
    cap, play, log = os.path.join(tmp, "cap.raw"), os.path.join(tmp, "play.raw"), os.path.join(tmp, "stderr.log")
    mic_file(cap)
    env = dict(os.environ, HASSMIC_CAP=cap, HASSMIC_PLAY=play, HASSMIC_STATE=state,
               HASSMIC_FAKE_LED=os.path.join(tmp, "led"))
    with open(log, "w") as err:
        proc = subprocess.Popen([HOST, "-p", str(PORT), "-n", "Test Dot", "-P", "wyoming", "-D"], env=env,
                                start_new_session=True, stderr=err)
    try:
        end = time.monotonic() + 20
        while True:
            try: socket.create_connection(("127.0.0.1", PORT), 0.2).close(); break
            except OSError:
                assert time.monotonic() < end and proc.poll() is None, "hassmic-host did not start"
                time.sleep(0.1)
        yield proc, tmp, log
    finally:
        try:
            proc.send_signal(signal.SIGTERM)
            try: proc.wait(timeout=5)
            except subprocess.TimeoutExpired: proc.kill(); proc.wait()
        finally: shutil.rmtree(tmp, ignore_errors=True)


def logged(log, text):
    with open(log) as f:
        return text in f.read()


async def until(cond, secs, what, log=None):
    end = time.monotonic() + secs
    while not cond():
        if time.monotonic() > end:
            if log: print(open(log).read()[-2000:])
            raise AssertionError(f"timed out: {what}")
        await asyncio.sleep(0.05)


class Brain:
    """What server._serve and handle() use of the real one: the words heard, a voice, no music, no live mode"""
    def __init__(self, tmp):
        self.heard, self.spoken = [], []
        self.a = types.SimpleNamespace(music=None, meeting_dir=os.path.join(tmp, "recordings"), meeting_max_hours=4.0)
        self.alarm_stop, self.ring_alarm, self.last_rx = None, None, 0.0
        self.live, self.timers, self.phone, self.isolator, self.alarms, self.bt, self.wake, self.ring, self.voice = (None,) * 9
        self.meeting = MeetingRecorder(self, self.a, server.Turn)

        self.status, self.events = {"last_reply": None}, []

    def set_state(self, state, idle_after=None, **kw):     # server.py's Brain keeps these for the dashboard
        self.status.update(kw, state=state)

    def event(self, kind, text, **detail):
        self.events.append((kind, text))

    def fix_heard(self, text):
        return text

    def transcribe(self, turn):
        return self.heard.pop(0) if self.heard else ""

    def speak(self, text):
        self.spoken.append(text)
        return 24000, b"".join(int(3000 * math.sin(i * 0.2)).to_bytes(2, "little", signed=True) for i in range(4800))


async def main():
    long = bool(os.environ.get("LONG"))
    with echo() as (proc, tmp, log):
        brain = Brain(tmp)
        m = brain.meeting
        async with AsyncTcpClient("127.0.0.1", PORT) as client:
            await client.write_event(Describe().event())
            m.attach(client)
            task = asyncio.ensure_future(server._serve(client, brain.a, brain, None))
            await asyncio.sleep(0.5)

            brain.heard.append("Start meeting notes.")
            proc.send_signal(signal.SIGUSR1)                             # "Alexa, start meeting notes"
            await until(m.active, 15, "the request starts a recording", log)
            path = m.status()["file"]
            await asyncio.sleep(3.0)
            secs = m.status()["seconds"]
            assert m.mic_seen and secs >= 2.5, f"the microphone did not keep flowing into the file ({secs} s)"
            print(f"ok   'start meeting notes' -> recording, {secs} s in the file after 3 s")

            if long:
                await asyncio.sleep(35)
                assert m.active() and not logged(log, "pipeline timeout"), "a recording must outlive 30 s"
                print(f"ok   still recording after {m.status()['seconds']} s (no pipeline timeout)")

            brain.heard.append("What time is it?")                     # a stray "Alexa": not a stop
            proc.send_signal(signal.SIGUSR1)
            await until(lambda: not brain.heard and not m.checking and m.cmd is None, 15, "the words after it heard", log)
            assert m.active(), "a wake word that was not a stop ended the recording"
            assert logged(log, "left to the client (-D)")
            print("ok   a wake word followed by something else: still recording")

            brain.heard.append("Stop recording.")
            proc.send_signal(signal.SIGUSR1)                             # "Alexa, stop recording"
            await until(lambda: not m.active(), 15, "'stop recording' ends it", log)
            assert m.last["ended"] == "voice", m.last
            flac = path[:-4] + ".flac"
            await until(lambda: os.path.exists(flac) and not os.path.exists(path), 10, "the FLAC")
            await until(lambda: brain.spoken[-1:] and brain.spoken[-1].startswith("Saved."), 5, "'Saved' said")
            import soundfile as sf
            with sf.SoundFile(flac) as f:
                assert f.frames > 3 * 16000, f.frames
                print(f"ok   'stop recording' -> audio-stop, '{brain.spoken[-1]}', {f.frames / 16000:.1f} s in {os.path.basename(flac)}")
            await asyncio.sleep(1.0)
            assert not logged(log, "pipeline timeout")

            brain.heard.append("Record the meeting.")
            proc.send_signal(signal.SIGUSR1)
            await until(m.active, 15, "a second recording", log)
            await asyncio.sleep(2.0)
            n = len(brain.spoken)
            proc.send_signal(signal.SIGUSR2)                             # the action button
            await until(lambda: not m.active(), 5, "the button ends it", log)
            assert m.last["ended"] == "button", m.last
            await until(lambda: logged(log, "barge-in"), 2, "hassmic cut the stream")
            await until(lambda: any(s.startswith("Saved.") for s in brain.spoken[n:]), 8,
                        "the run after the button answered with 'Saved'", log)
            await until(lambda: os.path.exists(m.last["file"]) and m.last["file"].endswith(".flac"), 10, "the FLAC")
            print(f"ok   the action button -> audio-stop, the Echo's next run answered '{brain.spoken[-1]}'")
            await asyncio.sleep(1.0)
            assert not m.active() and not logged(log, "pipeline timeout")

            assert await m.trigger()                                     # the dashboard's "Record meeting"
            await until(m.active, 6, "the client's run-pipeline starts a recording", log)
            assert logged(log, "client: run started on its request")
            await asyncio.sleep(1.5)
            await m.finish("dashboard")
            assert m.last["ended"] == "dashboard" and m.last["seconds"] >= 1.0, m.last
            print("ok   trigger() from the dashboard: the Echo starts a run, it becomes the recording")
            task.cancel()
    print("all ok")


asyncio.run(main())
