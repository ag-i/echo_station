#!/usr/bin/env python3
"""Phone calls (phone.py) with a fake Echo link, a fake Asterisk (AudioSocket) and a fake AMI, over real sockets:
  numbers and spoken requests; an incoming call rings the Echo, is answered by the action button, carries audio both
  ways and ends from either side; a refused call when busy; an outgoing call (AMI Originate, then Asterisk connects)
  hung up from the Echo; one that does not answer; a connection that arrives after the call was given up.
Run: .venv/bin/python tests/test_phone.py"""
import asyncio, os, socket, sys, tempfile, types, uuid, json

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import phone
from phone import PhoneHost, frame, read_frame, normalize_number, spoken_digits, AS_UUID, AS_AUDIO, AS_HANGUP


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]


class Echo:
    """The Wyoming client: records what the Echo is sent"""
    def __init__(self): self.events = []; self.on_run = None; self.restart = True
    async def write_event(self, ev):
        self.events.append(ev)
        # the Echo begins the run it was asked for; and, after a button's barge-in, the audio-stop that ends the flush
        # makes it begin one of its own (restart)
        if self.on_run and (ev.type == "run-pipeline" or (ev.type == "audio-stop" and self.restart)):
            asyncio.get_running_loop().call_later(0.05, self.on_run)
    def types(self): return [e.type for e in self.events]
    def audio(self): return b"".join(e.payload for e in self.events if e.type == "audio-chunk")
    def loud(self): return sum(1 for e in self.events if e.type == "audio-chunk" and
                               np.abs(np.frombuffer(e.payload, "<i2")).max() > 3000)


class Brain:
    def __init__(self):
        self.a = types.SimpleNamespace(music=None)
        self.meeting = self.live = self.ring = None
        self.events = []
    def speak(self, text): return 16000, bytes(3200)
    def transcribe(self, turn): return "answer"
    def event(self, kind, text, **d): self.events.append((kind, text))


class FakeAmi:
    """Login, Getvar (CID_<uuid> -> a number), Originate (answers Success, or Failure/Reason 3 when told to)"""
    def __init__(self):
        self.port = free_port(); self.originates = []; self.fail = False; self.server = None
        self.listeners, self.setvars = [], []
    async def start(self):
        self.server = await asyncio.start_server(self.client, "127.0.0.1", self.port)
    async def client(self, r, w):
        w.write(b"Asterisk Call Manager/9.0.0\r\n")
        while True:
            try: m = await phone.ami_read(r)
            except ConnectionError: return
            aid = m.get("ActionID", "")
            if m["Action"] == "Login":
                assert m["Username"] == "echo" and m["Secret"] == "s3cret", m
                w.write(b"Response: Success\r\nMessage: Authentication accepted\r\n\r\n")
            elif m["Action"] == "Events":                              # the service's event watcher
                self.listeners.append(w)
                w.write(b"Response: Success\r\nMessage: Events: On\r\n\r\n")
            elif m["Action"] == "Ping":
                w.write(f"Response: Success\r\nActionID: {aid}\r\nPing: Pong\r\n\r\n".encode())
            elif m["Action"] == "Setvar":                              # global: how the service tells the dialplan
                self.setvars.append((m["Variable"], m["Value"]))
                w.write(f"Response: Success\r\nActionID: {aid}\r\n\r\n".encode())
            elif m["Action"] == "Getvar":
                w.write(f"Response: Success\r\nActionID: {aid}\r\nVariable: {m['Variable']}\r\nValue: +919000012345\r\n\r\n".encode())
            elif m["Action"] == "Originate":
                self.originates.append(m)
                w.write(f"Response: Success\r\nActionID: {aid}\r\nMessage: Originate successfully queued\r\n\r\n".encode())
                if self.fail:
                    await asyncio.sleep(0.2)
                    w.write(f"Event: OriginateResponse\r\nActionID: {aid}\r\nResponse: Failure\r\nReason: 3\r\n\r\n".encode())
                else:
                    w.write(f"Event: OriginateResponse\r\nActionID: {aid}\r\nResponse: Success\r\nReason: 4\r\n\r\n".encode())
            await w.drain()


    def emit(self, event, uid):
        """The dialplan's UserEvent(EchoIncoming|EchoEnded, Uuid: ...)"""
        for w in self.listeners:
            w.write(f"Event: UserEvent\r\nUserEvent: {event}\r\nUuid: {uid}\r\n\r\n".encode())


async def asterisk(port, uid):
    """What Asterisk's AudioSocket does: connect, name the call"""
    r, w = await asyncio.open_connection("127.0.0.1", port)
    w.write(frame(AS_UUID, uuid.UUID(uid).bytes)); await w.drain()
    return r, w


def speech(ms=200, amp=9000, rate=8000):
    n = rate * ms // 1000
    return (np.sin(np.arange(n) * 0.3) * amp).astype("<i2").tobytes()


async def until(cond, secs, what):
    end = asyncio.get_running_loop().time() + secs
    while not cond():
        assert asyncio.get_running_loop().time() < end, f"timed out: {what}"
        await asyncio.sleep(0.02)


async def frames_until(r, kind, secs=3.0):
    """Frames from the host until one of this kind (ringback audio goes by)"""
    end = asyncio.get_running_loop().time() + secs
    while True:
        k, p = await asyncio.wait_for(read_frame(r), max(0.1, end - asyncio.get_running_loop().time()))
        if k == kind:
            return p


async def main():
    # --- numbers and phrases
    assert normalize_number("90000 12345") == "+919000012345"
    assert normalize_number("09000012345") == "+919000012345"
    assert normalize_number("+91 90000-12345") == "+919000012345"
    assert normalize_number("919000012345") == "+919000012345"
    assert normalize_number("+14155550123") == "+14155550123"
    assert normalize_number("112") is None and normalize_number("100") is None and normalize_number("1860") is None
    assert spoken_digits("nine zero zero zero zero one two three four five") == "9000012345"
    assert spoken_digits("mom") is None

    # --- the microphone's gain: quiet speech comes up, loud stays, the room is not raised, nothing clips
    rms = lambda b: float(np.sqrt(np.mean(np.frombuffer(b, "<i2").astype(np.float32) ** 2)))
    tone16 = lambda amp, n=1600: (np.sin(np.arange(n) * 0.3) * amp * 1.4142).astype("<i2").tobytes()
    agc = phone.Agc(-20.0, 30.0)
    for _ in range(100): quiet = agc.process(bytes(2 * 1600) if False else tone16(15))      # the room: 15 rms
    assert rms(quiet) < 60, rms(quiet)
    agc = phone.Agc(-20.0, 30.0)
    for _ in range(100): out = agc.process(tone16(300))                                       # a quiet voice
    assert 2000 < rms(out) < 3500, rms(out)                                                    # target 3277
    agc = phone.Agc(-20.0, 30.0)
    for _ in range(60): out = agc.process(tone16(9000))                                       # a loud one
    assert rms(out) < 9500 and np.abs(np.frombuffer(out, "<i2")).max() <= 32767
    agc = phone.Agc(-20.0, 30.0)
    for _ in range(100): agc.process(tone16(300))
    assert rms(agc.process(tone16(12000))) < 20000                                             # not a burst of clipping
    assert phone.Agc(None).process(tone16(300)) == tone16(300)                                 # off
    # the Echo during a call (14:34 log): a voice at rms ~35 over a room at rms ~4 comes up to the target, and the room's
    # own hiss between words is not raised with it
    agc = phone.Agc(-20.0, 45.0)
    for _ in range(40): agc.process(tone16(4))
    for _ in range(100): out = agc.process(tone16(35))
    assert 2500 < rms(out) < 4000, rms(out)
    for _ in range(10): gap = agc.process(tone16(4))
    assert rms(gap) < 4 * 10 ** (39.4 / 20) * 0.5, rms(gap)                                    # gated, below the voice's gain

    tmp = tempfile.mkdtemp()
    cf = os.path.join(tmp, "c.json")
    json.dump({"Mom": "90000 12345", "bad": "12"}, open(cf, "w"))
    ami = FakeAmi(); await ami.start()
    port = free_port()
    cfg = types.SimpleNamespace(listen=("127.0.0.1", port), advertise=f"127.0.0.1:{port}", dial="PJSIP/trunk-endpoint/sip:{number}@sip.example.net",
                                ami=("127.0.0.1", ami.port, "echo", "s3cret"), callerid="Echo <+911140000001>", country="91",
                                contacts=cf, ring_s=2.0, max_min=1.0, allow={"127.0.0.1"})
    brain, echo = Brain(), Echo()
    ph = brain.phone = PhoneHost(brain, cfg, lambda: types.SimpleNamespace(feed=lambda pcm: False, speech_ms=0))
    ph.on_event = brain.event
    ph.attach(echo)
    echo.on_run = ph.wants_run
    await ph.listen()

    assert ph.contacts == {"mom": "+919000012345"}, ph.contacts
    assert ph.request("call mom") == ("call", "+919000012345", "Mom")
    assert ph.request("Echo, call my mom please") == ("call", "+919000012345", "Mom")
    assert ph.request("call 90000 12345") == ("call", "+919000012345", "Mom")
    assert ph.request("call mom")[2] == "Mom", "the name as it is written"
    # after the wake word, said in many ways: what the Echo heard on 2026-11-27 was "Ssar, make a call to admin."
    json.dump({"Mom": "90000 12345", "Admin": "+919000012345", "Dr Rao": "+14155550123"}, open(cf, "w")); ph.load_contacts()
    for said, who in [("Ssar, make a call to admin.", "Admin"), ("Make a call to Mom", "Mom"), ("Alexa, can you please call mom?", "Mom"),
                      ("I want to call Dr Rao", "Dr Rao"), ("Hey Jarvis, place a phone call to my mom now", "Mom"),
                      ("call up admin please", "Admin"), ("Phone mom.", "Mom"), ("ring the admin", "Admin"),
                      ("Make a call to Admen.", "Admin"), ("give me a call to doctor rao", "Dr Rao"), ("Call Admin", "Admin")]:
        r = ph.request(said)
        assert r and r[0] == "call" and r[2] == who, (said, r)
    assert ph.request("Make a call to 90000 12345")[1] == "+919000012345"
    assert ph.request("Ssar, make a call to Priya.") == ("unknown", "priya"), "a clear call to nobody I know: said so, not the model's"
    for said in ("call it a night", "what time is it", "turn the phone off", "turn the ring light blue", "play a song called mom",
                 "what is the call button for", "ring the doorbell", "Hey, how are you"):
        assert ph.request(said) is None, said
    assert ph.request("call it a night") is None and ph.request("what time is it") is None
    assert ph.request("dial nine zero zero zero zero one two three four five")[1] == "+919000012345"

    # --- incoming: rings, answered by the action button, audio both ways, hung up by Asterisk
    uid = str(uuid.uuid4())
    r, w = await asterisk(port, uid)
    await until(lambda: ph.call and ph.call.state == "ringing", 3, "ringing")
    assert ph.call.number == "+919000012345" and ph.call.name == "Mom", ph.call.__dict__
    await until(lambda: "audio-start" in echo.types(), 3, "the stream")
    assert echo.types()[:2] == ["run-pipeline", "audio-start"], echo.types()[:3]   # a run first: the mic streams in one
    await until(lambda: echo.loud() > 0, 3, "ring tone on the Echo")
    ringback = await frames_until(r, AS_AUDIO)                   # the caller hears the ringback
    assert len(ringback) == 320
    w.write(frame(AS_AUDIO, speech(60))); await w.drain()       # before the answer: not played
    await asyncio.sleep(0.1)
    ph.on_mic(bytes(640))                                        # the mic before the answer goes nowhere
    ph.on_button()
    await until(lambda: ph.call.state == "active", 3, "answer")
    t = echo.types()                                             # the button flushed the Echo's playback: a new stream
    assert t.index("audio-stop") < len(t) - 1 and "audio-start" in t[t.index("audio-stop"):], t[:6]
    assert t.count("run-pipeline") == 1, t.count("run-pipeline")  # the Echo restarted by itself: no second request
    n_before = echo.loud()
    ph.playout.clear()
    for _ in range(10):
        w.write(frame(AS_AUDIO, speech(20)))
    await w.drain()
    await until(lambda: echo.loud() > n_before, 3, "the caller's voice on the Echo")
    # the Echo's mic, 16 kHz: arrives at Asterisk as whole 320-byte frames of 8 kHz
    ph.on_mic(speech(100, rate=16000)); ph.on_mic(speech(100, rate=16000) + bytes(6))
    got = b""
    while len(got) < 4 * 320:
        got += await frames_until(r, AS_AUDIO)
    assert np.abs(np.frombuffer(got, "<i2")).max() > 3000, "the Echo's voice reached Asterisk"
    w.write(frame(AS_HANGUP)); await w.drain()
    await until(lambda: ph.call is None, 3, "remote hang up")
    assert echo.types()[-1] == "audio-stop"
    assert ph.last["ended"] == "remote" and ph.last["direction"] == "in", ph.last
    k, _ = await read_frame(r) if False else (None, None)
    w.close()

    ami_getvar = ph.ami.getvar
    # --- the network's calling name (CNAP) for a number that is no contact; contacts win; rubbish is dropped
    assert phone.clean_name("RAHUL SHARMA") == "Rahul Sharma" and phone.clean_name("Priya <b>x</b>") == "Priya bxb"
    assert phone.clean_name("Anonymous") == "" and phone.clean_name("+919000012345") == "" and phone.clean_name("") == ""
    assert len(phone.clean_name("x" * 200)) == 40
    async def cnap(name): return {"CID_": "+919000000009", "CNM_": "RAHUL SHARMA"}[name[:4]]
    ph.ami.getvar = cnap
    r, w = await asterisk(port, str(uuid.uuid4()))
    await until(lambda: ph.call, 3, "ringing, a calling name")
    assert ph.call.name == "Rahul Sharma" and ph.call.number == "+919000000009", ph.call.__dict__
    w.write(frame(AS_HANGUP)); await w.drain(); w.close()
    await until(lambda: ph.call is None, 3, "that call over")
    ph.ami.getvar = ami_getvar
    r, w = await asterisk(port, str(uuid.uuid4()))                      # the fake AMI's number is a contact's: no CNAP asked
    await until(lambda: ph.call, 3, "ringing, a contact")
    assert ph.call.name == "Mom"
    w.write(frame(AS_HANGUP)); await w.drain(); w.close()
    await until(lambda: ph.call is None, 3, "that call over")

    # --- the caller id is our own number (Asterisk passed on the dialled one): nobody is named, no digits read out
    async def own(name): return "+911140000001"
    ph.cfg.callerid = "+911140000001"
    ph.ami.getvar = own
    r, w = await asterisk(port, str(uuid.uuid4()))
    await until(lambda: ph.call, 3, "ringing, caller id our own")
    assert ph.call.number == "" and ph.call.who() == "an unknown number", ph.call.__dict__
    w.write(frame(AS_HANGUP)); await w.drain(); w.close()
    await until(lambda: ph.call is None, 3, "that call over")
    ph.ami.getvar = ami_getvar
    ph.cfg.callerid = "Echo <+911140000001>"

    # --- busy: a second call while one is up is refused (Asterisk is sent a hangup)
    uid = str(uuid.uuid4())
    r, w = await asterisk(port, uid)
    await until(lambda: ph.call, 3, "ringing again")
    r2, w2 = await asterisk(port, str(uuid.uuid4()))
    kind, _ = await frames_until_any(r2)
    assert kind == AS_HANGUP, kind
    w2.close()
    # --- not answered: the ring ends (ring_s), the caller is hung up on, the Echo says so
    await until(lambda: ph.call is None, 4, "missed call")
    assert ph.last["ended"] == "missed"
    assert any("incoming call" in t for _, t in brain.events)
    w.close()

    # --- answered by the button, the Echo does not restart a run by itself: we ask for one
    await asyncio.sleep(0.3)                                    # the last scenario's restart has come by now
    echo.restart = False
    phone.RESTART_WAIT_S = 0.3
    i0 = len(echo.events)
    r, w = await asterisk(port, str(uuid.uuid4()))
    await until(lambda: ph.call and "audio-start" in echo.types()[i0:], 3, "ringing 2")
    n_runs = echo.types().count("run-pipeline")
    ph.on_button()
    await until(lambda: ph.call and ph.call.state == "active", 3, "answered, run asked for")
    assert echo.types().count("run-pipeline") == n_runs + 1, (n_runs, echo.types().count("run-pipeline"), echo.types()[-8:])
    w.write(frame(AS_HANGUP)); await w.drain(); w.close()
    await until(lambda: ph.call is None, 3, "hang up 2")
    echo.restart = True

    # --- decline by voice (wake word, then "answer" is heard: answers; "no" declines)
    brain.transcribe = lambda turn: "no thanks"
    ph.make_turn = lambda: types.SimpleNamespace(feed=lambda pcm: True, speech_ms=900)
    r, w = await asterisk(port, str(uuid.uuid4()))
    await until(lambda: ph.call, 3, "ringing for the voice test")
    ph.on_wake()
    ph.on_mic(bytes(640))
    await until(lambda: ph.call is None, 3, "declined by voice")
    assert ph.last["ended"] == "declined"
    w.close()

    # --- outgoing: AMI Originate, Asterisk connects when answered, hung up from the Echo's button
    echo.events.clear()
    ok, why = await ph.dial("+919000012345")
    assert ok, why
    await until(lambda: ami.originates, 3, "originate")
    o = ami.originates[0]
    assert o["Channel"] == "PJSIP/trunk-endpoint/sip:+919000012345@sip.example.net", o
    assert o["Application"] == "AudioSocket" and o["Data"].endswith(f",127.0.0.1:{port}") and o["Async"] == "true", o
    assert o["CallerID"] == "Echo <+911140000001>", o
    assert (await ph.dial("+919000012345"))[0] is False                  # one call at a time
    r, w = await asterisk(port, o["Data"].split(",")[0])
    await until(lambda: ph.call and ph.call.state == "active", 3, "callee answered")
    assert ph.call.direction == "out"
    ph.on_button()
    k = await frames_until_any(r)
    while k[0] != AS_HANGUP:
        k = await frames_until_any(r)
    await until(lambda: ph.call is None, 3, "hang up from the Echo")
    assert ph.last["ended"] == "button" and echo.types()[-1] == "audio-stop"
    w.close()

    # --- an unanswered call (dialplan Ringing, UserEvent EchoIncoming): the Echo rings, Asterisk answers only when it is
    #     picked up (Setvar ANS_<uuid>=1, then its AudioSocket connects), is told to turn the caller away (=0) otherwise
    await until(lambda: ami.listeners, 3, "the event watcher is connected")
    await asyncio.sleep(0.3)
    ph.cfg.callerid = "Echo <+911140000001>"
    i0 = len(echo.events); uid = str(uuid.uuid4())
    ami.emit("EchoIncoming", uid)
    await until(lambda: ph.call and ph.call.waiting and "audio-start" in echo.types()[i0:], 3, "rings, unanswered")
    assert ph.call.state == "ringing" and ph.call.writer is None and not ami.setvars, ami.setvars
    assert ph.call.name == "Mom" and ph.call.number == "+919000012345"
    ph.on_button()                                                # the action button: the Echo flushes, we reopen, then answer
    await until(lambda: (f"ANS_{uid}", "1") in ami.setvars, 3, "told Asterisk to answer")
    assert ph.call.state == "answering"
    r, w = await asterisk(port, uid)                              # the dialplan answered: its AudioSocket
    await until(lambda: ph.call and ph.call.state == "active", 3, "connected after the answer")
    ph.on_mic(speech(100, rate=16000))
    assert np.abs(np.frombuffer(await frames_until(r, AS_AUDIO), "<i2")).max() > 100
    w.write(frame(AS_HANGUP)); await w.drain(); w.close()
    await until(lambda: ph.call is None, 3, "hang up")
    assert ph.last["ended"] == "remote" and ph.last["direction"] == "in"
    await asyncio.sleep(0.3)

    uid = str(uuid.uuid4()); ami.setvars.clear()                  # declined by voice: the caller is turned away
    ami.emit("EchoIncoming", uid)
    await until(lambda: ph.call and ph.call.waiting and ph.call.state == "ringing", 3, "rings (decline)")
    await asyncio.sleep(0.3)
    ph.on_wake(); ph.on_mic(bytes(640))
    await until(lambda: ph.call is None, 3, "declined")
    assert ph.last["ended"] == "declined" and (f"ANS_{uid}", "0") in ami.setvars, (ph.last, ami.setvars)
    await asyncio.sleep(0.3)

    uid = str(uuid.uuid4()); ami.setvars.clear()                  # nobody picks up: missed, the caller turned away
    ami.emit("EchoIncoming", uid)
    await until(lambda: ph.call is None and ph.last["ended"] == "missed" and ami.setvars, 6, "missed")
    assert (f"ANS_{uid}", "0") in ami.setvars
    r, w = await asterisk(port, uid)                              # a late audio socket is hung up on, never rung for
    assert (await frames_until_any(r))[0] == AS_HANGUP and ph.call is None
    w.close(); await asyncio.sleep(0.3)

    uid = str(uuid.uuid4()); ami.setvars.clear()                  # the caller gives up while it rings
    ami.emit("EchoIncoming", uid)
    await until(lambda: ph.call and ph.call.waiting, 3, "rings (caller gives up)")
    ami.emit("EchoEnded", uid)
    await until(lambda: ph.call is None, 3, "the caller hung up")
    assert ph.last["ended"] == "missed"
    await asyncio.sleep(0.3)

    uid, uid2 = str(uuid.uuid4()), str(uuid.uuid4()); ami.setvars.clear()      # a second call while one rings: turned away
    ami.emit("EchoIncoming", uid)
    await until(lambda: ph.call and ph.call.waiting, 3, "rings (first)")
    ami.emit("EchoIncoming", uid2)
    await until(lambda: (f"ANS_{uid2}", "0") in ami.setvars, 3, "the second refused")
    assert ph.call.uid == uid and ph.call.state == "ringing"
    await asyncio.sleep(0.3)
    ph.on_wake(); ph.on_mic(bytes(640))
    await until(lambda: ph.call is None, 3, "first declined")
    await asyncio.sleep(0.3)

    uid = str(uuid.uuid4()); ami.setvars.clear()                  # answered without the button (voice, dashboard, API)
    ami.emit("EchoIncoming", uid)
    await until(lambda: ph.call and ph.call.waiting and ph.call.state == "ringing", 3, "rings (API answer)")
    task = asyncio.ensure_future(ph.answer())
    await until(lambda: (f"ANS_{uid}", "1") in ami.setvars, 3, "told to answer (API)")
    r, w = await asterisk(port, uid)
    assert await asyncio.wait_for(task, 3) is True and ph.call.state == "active"
    w.write(frame(AS_HANGUP)); await w.drain(); w.close()
    await until(lambda: ph.call is None, 3, "hang up (API)")
    await asyncio.sleep(0.3)

    uid = str(uuid.uuid4()); ami.setvars.clear()                  # answered, but its audio never comes: failed, not stuck
    phone.SOCKET_WAIT_S = 0.5
    ami.emit("EchoIncoming", uid)
    await until(lambda: ph.call and ph.call.waiting and ph.call.state == "ringing", 3, "rings (no socket)")
    assert await asyncio.wait_for(ph.answer(), 3) is False and ph.call is None and ph.last["ended"] == "failed"
    phone.SOCKET_WAIT_S = 8.0
    await asyncio.sleep(0.3)

    # --- the Echo starts no run (busy): a call out fails at once, one coming in is turned away
    await asyncio.sleep(0.3)                                    # restarts the fake Echo still owes have come
    phone.RUN_WAIT_S = 0.3
    echo.on_run = None
    ok, why = await ph.dial("9000012345")
    assert not ok and ph.call is None, (ok, why)
    r, w = await asterisk(port, str(uuid.uuid4()))
    kind, _ = await frames_until_any(r)
    assert kind == AS_HANGUP and ph.call is None
    w.close()
    echo.on_run = ph.wants_run
    phone.RUN_WAIT_S = 6.0
    assert "run-pipeline" in echo.types()

    # --- outgoing, not answered: the Echo says so
    ami.fail = True
    ok, why = await ph.dial("9000012345")
    assert ok
    await until(lambda: ph.call is None, 4, "no answer")
    assert ph.last["ended"] == "no-answer", ph.last
    ami.fail = False

    # --- hung up while it rang: the callee's late answer is turned away, never rung on the Echo
    ok, _ = await ph.dial("9000012345")
    uid = ami.originates[-1]["Data"].split(",")[0]
    await until(lambda: len(ami.originates) == 3, 3, "third originate")
    uid = ami.originates[-1]["Data"].split(",")[0]
    await ph.end("button")
    r, w = await asterisk(port, uid)
    kind, _ = await frames_until_any(r)
    assert kind == AS_HANGUP and ph.call is None
    w.close()

    # --- auto-answer and a call limit: no ring, connected at once, hung up after limit_s
    await asyncio.sleep(0.3)
    ph.cfg.auto_answer, ph.cfg.limit_s = True, 1.0
    i0 = len(echo.events)
    r, w = await asterisk(port, str(uuid.uuid4()))
    await until(lambda: ph.call and ph.call.state == "active", 3, "answered by itself")
    assert echo.loud() == echo.loud() and not any(e.type == "audio-chunk" and np.abs(np.frombuffer(e.payload, "<i2")).max() > 3000
                                                 for e in echo.events[i0:]), "no ring tone on the Echo"
    await until(lambda: ph.call is None, 4, "cut after the limit")
    assert ph.last["ended"] == "limit" and 0.9 <= ph.last["seconds"] < 2.5, ph.last
    k = await frames_until_any(r)
    while k[0] != AS_HANGUP:
        k = await frames_until_any(r)
    w.close()
    ph.cfg.auto_answer, ph.cfg.limit_s = False, 0

    # --- a connection from an address that is not allowed
    ph.cfg.allow = {"10.9.9.9"}
    r, w = await asterisk(port, str(uuid.uuid4()))
    try:
        assert await r.read(10) == b""
    except ConnectionResetError:
        pass                                                    # closed with our id unread: a reset is as refused
    assert ph.call is None
    print("phone: all passed")


async def frames_until_any(r, secs=3.0):
    """The next frame that is not the ringback's audio"""
    end = asyncio.get_running_loop().time() + secs
    while True:
        k, p = await asyncio.wait_for(read_frame(r), max(0.1, end - asyncio.get_running_loop().time()))
        if k != AS_AUDIO or len(p) not in (320,):
            return k, p
        if k == AS_AUDIO:
            continue


asyncio.run(main())
