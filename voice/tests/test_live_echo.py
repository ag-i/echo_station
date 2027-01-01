#!/usr/bin/env python3
"""Live mode against the real hassmic (host build, Wyoming, -D) with fake speech services:
  the wake word starts a session -> the greeting plays, the microphone keeps flowing while the audio stream stays open
  -> a spoken request is answered -> "that's all" ends it, audio-stop ends the Echo's run, the wake word works again.
  LONG=1 adds the check that an idle session outlives hassmic's 30 s pipeline timeout.
Needs build/hassmic-host in the hassmic repo (make build/hassmic-host).  Run: .venv/bin/python tests/test_live_echo.py"""
import asyncio, contextlib, math, os, shutil, signal, socket, subprocess, sys, tempfile, time, types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, HERE)
HOST = os.environ.get("HASSMIC_HOST_BIN", "/opt/echo-dot-assist/build/hassmic-host")
PORT = 16797

from wyoming.client import AsyncTcpClient
from wyoming.info import Describe
from wyoming.satellite import RunSatellite

import server
from voice.live_echo import LiveHost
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
    long = bool(os.environ.get("LONG"))
    args = types.SimpleNamespace(live_wake="alexa", live_idle=90.0 if long else 30.0, live_name="Echo")
    with echo() as (proc, play, log):
        tmp = os.path.dirname(play)
        fake = Fake()
        mem = Memory(os.path.join(tmp, "m.db"))
        host = LiveHost(fake, mem, args)
        brain = types.SimpleNamespace(live=host, timers=None, a=args, meeting=None, phone=None, isolator=None, alarms=None, alarm_stop=None, ring_alarm=None, last_rx=0.0, bt=None,
                                      wake=None, ring=None, status={"last_reply": None}, events=[])
        brain.set_state = lambda state, idle_after=None, **kw: brain.status.update(kw, state=state)
        brain.event = lambda kind, text, **k: brain.events.append((kind, text))
        async with AsyncTcpClient("127.0.0.1", PORT) as client:
            await client.write_event(Describe().event())
            host.attach(client)
            task = asyncio.ensure_future(server._serve(client, args, brain, None))
            await asyncio.sleep(0.5)

            proc.send_signal(signal.SIGUSR1)                         # the wake word
            await until(host.active, 5, "the wake word starts live mode")
            await until(lambda: os.path.exists(play) and os.path.getsize(play) > 20000, 5, "the greeting is played")
            print("ok   wake word -> live session, greeting played", os.path.getsize(play), "bytes")

            fake.heard += ["what time is it"] + ([] if long else ["okay that's all"])
            await until(lambda: "It is about noon." in fake.spoken, 15, "a spoken request is answered")
            assert host.session.mic_seen, "the microphone reached the session"
            print("ok   mic flows while the audio stream is open; request answered:", fake.spoken)

            if long:
                await asyncio.sleep(35)
                if not host.active() or logged(log, "pipeline timeout"):
                    print("session reason:", host.session and host.session.reason); print(open(log).read()[-1500:])
                assert host.active() and not logged(log, "pipeline timeout"), "an idle session must outlive 30 s"
                print("ok   session still up after 35 s idle (no pipeline timeout)")
                fake.heard.append("okay that's all")

            await until(lambda: not host.active(), 15, "'that's all' ends the session")
            assert host.mem.facts() == [] and not logged(log, "pipeline timeout")
            await asyncio.sleep(0.5)
            print("ok   session ended by voice, audio-stop ended the run")

            assert await host.trigger()                              # the control API's way: no wake word
            await until(host.active, 5, "run-pipeline from the client starts live mode")
            print("ok   trigger(): the Echo started a run on the client's run-pipeline and live mode took it")
            await asyncio.sleep(1.0)
            args.live_wake = "jarvis"        # the host build's runs all say "alexa": from here the button's run is a normal one
            proc.send_signal(signal.SIGUSR2)                         # the action button
            try:
                await until(lambda: not host.active(), 5, "the button ends the session")
            except AssertionError:
                print(open(log).read()[-1200:]); raise
            await until(lambda: logged(log, "barge-in"), 2, "hassmic cut the stream")
            await asyncio.sleep(1.0)
            assert not host.active() and not logged(log, "pipeline timeout")
            print("ok   the action button ended the session, and the Echo's run restarted for a normal request")
            host.stop("test")
            await asyncio.sleep(1.0)                                  # summaries are written after the run ends
            task.cancel()
    print("all ok")


asyncio.run(main())
