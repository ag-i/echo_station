#!/usr/bin/env python3
"""The Echo's link that only looks alive (it rebooted or hung without closing it): server.py's heartbeat pings when
the link is quiet and ends the session when no pong comes, so main() connects again.  Against the real hassmic host
build, frozen with SIGSTOP (its socket stays open, nothing answers), then let go.
Run: .venv/bin/python tests/test_heartbeat.py"""
import asyncio, os, shutil, signal, socket, subprocess, sys, tempfile, time, types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
HOST = os.environ.get("HASSMIC_HOST_BIN", "/opt/echo-dot-assist/build/hassmic-host")
PORT = 16795
import server


def brain():
    b = types.SimpleNamespace(live=None, meeting=None, phone=None, isolator=None, alarms=None, bt=None, wake=None, ring=None, timers=None,
                              a=types.SimpleNamespace(music=None),
                              status={"link": False, "last_reply": None}, events=[])
    b.event = lambda kind, text, **k: b.events.append((kind, text))
    b.set_state = lambda state, idle_after=None, **kw: b.status.update(kw, state=state)
    return b


async def main():
    server.QUIET_S, server.PONG_S = 3.0, 2.0
    tmp = tempfile.mkdtemp(); state = os.path.join(tmp, "state"); os.mkdir(state)
    with open(os.path.join(state, "config"), "w") as f: f.write("even_volume=off\n")
    env = dict(os.environ, HASSMIC_PLAY=os.path.join(tmp, "play"), HASSMIC_STATE=state, HASSMIC_FAKE_LED=os.path.join(tmp, "led"))
    proc = subprocess.Popen([HOST, "-p", str(PORT), "-n", "T", "-P", "wyoming", "-W", "0", "-a", "0", "-z", "0"], env=env,
                            stderr=open(os.path.join(tmp, "log"), "w"), start_new_session=True)
    try:
        end = time.monotonic() + 15
        while True:
            try: socket.create_connection(("127.0.0.1", PORT), 0.2).close(); break
            except OSError:
                assert time.monotonic() < end; time.sleep(0.1)
        a = types.SimpleNamespace(host="127.0.0.1", port=PORT)
        b = brain()
        t = asyncio.ensure_future(server.session(a, b))
        await asyncio.sleep(6)
        assert not t.done(), "an idle link that answers its pings stays"
        assert b.status.get("link"), "linked"
        print("ok   an idle, answering Echo: the session stays (pings answered)")
        os.kill(proc.pid, signal.SIGSTOP)                       # hung: the socket open, nothing answers
        t0 = time.monotonic()
        try:
            await asyncio.wait_for(t, 15)
            raise AssertionError("the session ended without an error")
        except ConnectionError as e:
            took = time.monotonic() - t0
            assert "did not answer a ping" in str(e) and took < 3 + 5 + 2 + 2, (str(e), took)
            print(f"ok   a hung Echo: the session gave up after {took:.1f} s ({e})")
        assert b.status["state"] == "offline" and ("link", "the Echo's link was lost") in b.events
        os.kill(proc.pid, signal.SIGCONT)
        b2 = brain()
        t2 = asyncio.ensure_future(server.session(a, b2))
        for _ in range(50):
            if b2.status.get("link"): break
            await asyncio.sleep(0.1)
        assert b2.status.get("link"), "connected again once it answers"
        print("ok   back: connected again")
        t2.cancel()
        print("PASS")
    finally:
        try: os.kill(proc.pid, signal.SIGCONT)
        except OSError: pass
        proc.terminate(); proc.wait(5); shutil.rmtree(tmp, ignore_errors=True)


asyncio.run(main())
