#!/usr/bin/env python3
"""Live mode hands its open stream to a meeting recording, against the real hassmic (host build, Wyoming, -D): "record this
meeting" in a conversation starts the recording with no new run and no gap in the microphone, and a stop ends it.
Needs HASSMIC_HOST_BIN (test_live_echo.py).  Run: .venv/bin/python tests/test_meeting_handover.py"""
import asyncio, contextlib, math, os, shutil, signal, socket, subprocess, sys, tempfile, time, types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, HERE)
HOST = os.environ.get("HASSMIC_HOST_BIN", "/opt/echo-dot-assist/build/hassmic-host")
PORT = 16793

from wyoming.client import AsyncTcpClient
from wyoming.info import Describe
from wyoming.satellite import RunSatellite

import server
from agents.meeting import MeetingRecorder
from voice.live_echo import LiveHost, house_commands
from memory.facts import Memory
from test_live import Fake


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
        yield proc, play, log
    finally:
        try:
            proc.send_signal(signal.SIGTERM)
            try: proc.wait(timeout=5)
            except subprocess.TimeoutExpired: proc.kill(); proc.wait()
        finally: shutil.rmtree(tmp, ignore_errors=True)


def logged(log, text):
    with open(log) as f:
        return text in f.read()


async def until(cond, secs, what):
    end = time.monotonic() + secs
    while not cond():
        assert time.monotonic() < end, f"timed out: {what}"
        await asyncio.sleep(0.05)


async def main():
    args = types.SimpleNamespace(live_wake="alexa", live_idle=30.0, live_name="Echo", music=None, meeting_max_hours=4.0)
    with echo() as (proc, play, log):
        tmp = os.path.dirname(play)
        args.meeting_dir = os.path.join(tmp, "recordings")
        fake = Fake()
        host = LiveHost(fake, Memory(os.path.join(tmp, "m.db")), args)
        brain = types.SimpleNamespace(live=host, timers=None, a=args, phone=None, isolator=None, alarms=None, alarm_stop=None,
                                      ring_alarm=None, last_rx=0.0, bt=None, wake=None, ring=None, power=None, status={"last_reply": None})
        brain.set_state = lambda state, idle_after=None, **kw: brain.status.update(kw, state=state)
        brain.event = lambda kind, text, **k: None
        brain.speak = lambda text: (22050, b"\1\0" * 4000)
        brain.transcribe = lambda turn: ""
        brain.meeting = host.meeting = MeetingRecorder(brain, args, server.Turn)
        host.command, host.sure = house_commands(brain)
        async with AsyncTcpClient("127.0.0.1", PORT) as client:
            await client.write_event(Describe().event())
            host.attach(client); brain.meeting.attach(client)
            task = asyncio.ensure_future(server._serve(client, args, brain, None))
            await asyncio.sleep(0.5)
            proc.send_signal(signal.SIGUSR1)                         # the wake word
            await until(host.active, 5, "live mode starts")
            fake.heard.append("record this meeting")
            await until(brain.meeting.active, 15, "the recording takes over")
            await until(lambda: not host.active(), 3, "the live session is gone")
            print("ok   \"record this meeting\" in live mode: recording")
            await asyncio.sleep(2.5)
            assert brain.meeting.active() and brain.meeting.mic_seen, "the microphone reaches the recording"
            assert brain.meeting.wav.seconds() > 1.5, brain.meeting.wav.seconds()
            assert not logged(log, "pipeline timeout") and brain.status.get("state") == "listening"
            print(f"ok   the same run goes on: {brain.meeting.wav.seconds():.1f} s of microphone in the file")
            await brain.meeting.finish("api")
            await until(lambda: any(f.endswith(".flac") for f in os.listdir(args.meeting_dir)), 5, "the recording is saved")
            print("ok   stopped and saved")
            await asyncio.sleep(0.8)
            args.live_wake = "alexa"
            proc.send_signal(signal.SIGUSR1)
            await until(host.active, 5, "the Echo is idle again and takes the wake word")
            print("ok   and the next wake word works")
            host.stop("test"); await asyncio.sleep(0.5); task.cancel()
    print("all ok")


asyncio.run(main())
