#!/usr/bin/env python3
"""Two wake words against the real hassmic (host build, Wyoming, -D): microWakeWord hears the recorded "Alexa" in the
hassmic repo's testdata.  As the second wake word, picked over the link, it starts live mode; as the first, a normal
request, also with --live-wake at its default; and "remove the second wake word" leaves the first.
Needs HASSMIC_HOST_BIN (test_live_echo.py) of 2026-12-23 or later.  Run: .venv/bin/python tests/test_second_wake.py"""
import asyncio, contextlib, glob, os, shutil, signal, socket, subprocess, sys, tempfile, time, types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, HERE)
HOST = os.environ.get("HASSMIC_HOST_BIN", "/opt/echo-dot-assist/build/hassmic-host")
REPO = os.path.dirname(os.path.dirname(HOST))
PORT = 16794

from wyoming.client import AsyncTcpClient
from wyoming.info import Describe

import server
from core.cli import build_parser
from memory.facts import Memory
from test_live import Fake
from voice.live_echo import LiveHost
from voice.wakeword import WakeWords


@contextlib.contextmanager
def echo():
    tmp = tempfile.mkdtemp(); state = os.path.join(tmp, "state")
    models = glob.glob(f"{REPO}/.venv/lib/python3*/site-packages/pymicro_wakeword/models")
    assert models, f"no microWakeWord models in {REPO}/.venv"
    for m in ("alexa", "hey_jarvis"):
        os.makedirs(f"{state}/mww/{m}")
        shutil.copy(f"{models[0]}/{m}.tflite", f"{state}/mww/{m}/model.tflite")
        shutil.copy(f"{models[0]}/{m}.json", f"{state}/mww/{m}/manifest.json")
    with open(f"{state}/config", "w") as f: f.write("even_volume=off\n")
    log = os.path.join(tmp, "stderr.log")
    env = dict(os.environ, HASSMIC_CAP=f"{REPO}/testdata/alexa_espeak.raw", HASSMIC_PLAY=os.path.join(tmp, "play.raw"),
               HASSMIC_STATE=state, HASSMIC_FAKE_LED=os.path.join(tmp, "led"))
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
        try: yield tmp
        except BaseException:
            print(f"hassmic's exit: {proc.poll()}; its log's end:\n" + open(log).read()[-1500:]); raise
    finally:
        proc.send_signal(signal.SIGTERM)
        try: proc.wait(timeout=5)
        except subprocess.TimeoutExpired: proc.kill(); proc.wait()
        shutil.rmtree(tmp, ignore_errors=True)


async def until(cond, secs, what):
    end = time.monotonic() + secs
    while not cond():
        assert time.monotonic() < end, f"timed out: {what}"
        await asyncio.sleep(0.05)


async def session(second):
    args = types.SimpleNamespace(live_wake=build_parser().get_default("live_wake"), live_idle=30.0, live_name="Echo")
    with echo() as tmp:
        host, wake, states = LiveHost(Fake(), Memory(os.path.join(tmp, "m.db")), args), WakeWords(), []
        brain = types.SimpleNamespace(live=host, timers=None, a=args, meeting=None, phone=None, isolator=None, alarms=None,
                                      alarm_stop=None, ring_alarm=None, last_rx=0.0, wake=wake, ring=None, status={})
        brain.set_state = lambda state, idle_after=None, **kw: states.append(state)
        brain.event = lambda kind, text, **k: None
        async with AsyncTcpClient("127.0.0.1", PORT) as client:
            await client.write_event(Describe().event())
            host.attach(client); wake.attach(client)
            task = asyncio.ensure_future(server._serve(client, args, brain, None))
            await asyncio.sleep(0.3)
            first, other = ("hey_jarvis", "Alexa") if second else ("alexa", "Hey Jarvis")
            st = await wake.ask(engine="microwakeword", set=first)
            assert st and st["active"] == first and st["second"] == "", st
            st, said = await wake.choose_second(other)
            assert st["second"] and "starts a live conversation" in said, said
            states.clear()
            await until(lambda: "listening" in states, 20, "\"Alexa\" is heard")
            if second:
                await until(host.active, 5, "the second wake word starts live mode")
                print("ok   \"Alexa\" as the second wake word: live mode")
                host.stop("test"); await until(lambda: not host.active(), 5, "live mode ends")
            else:
                await asyncio.sleep(0.5)
                assert not host.active(), "the first wake word must start a normal request"
                print("ok   \"Alexa\" as the first of two: a normal request")
            st, said = await wake.choose_second("")
            assert st["second"] == "" and st["active"] == first and said.startswith("Done. Only"), said
            print("ok   the second one removed: only", first)
            await asyncio.sleep(0.5); task.cancel()


async def main():
    for second in (True, False): await session(second)
    print("all ok")

asyncio.run(main())
