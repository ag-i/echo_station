#!/usr/bin/env python3
"""Calls to the user that the assistant answers (cfg.screen), and the intercom: a fake Asterisk (AMI + AudioSocket over
real sockets), a fake Echo (Wyoming events; it begins a run when asked), the caller's voice on the line and the user's in
the Echo's microphone, fake speech services that tell the two apart by loudness.

  a contact leaves a message; an emergency is put to the user at once and he takes the call (the line goes on the
  Echo); "can I talk to him?" and the user answers with a message, passed on; nobody answers the intercom; "who is it?",
  "tell him ...", "put him through" said to the Echo in a request of his own; the caller hangs up while the user is asked;
  who is answered (all, unknown, off).

Run: .venv/bin/python tests/test_phone_screen.py"""
import asyncio, json, os, socket, sys, tempfile, time, types, uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from wyoming.audio import AudioChunk
import phone
import communication.phone.intercom as icm
import agents.callagent.dialogue as dlg
from phone import PhoneHost, frame, read_frame, AS_UUID, AS_AUDIO, AS_HANGUP
from memory.store import Store
from voice.live import OUT_RATE

COMPOSED = "This is Echo, AI calling assistant, calling for Alex. He wants you to know it."
RELAY = "Alex says he will call you back in ten minutes. Would you like to pass anything back?"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]


def tone(rate, secs, amp):
    return (np.sin(np.arange(int(rate * secs)) * 0.3) * amp).astype("<i2").tobytes()


LOUD = tone(8000, 0.02, 6000)                     # the caller, 20 ms at 8 kHz
QUIET = (np.sin(np.arange(160) * 0.7) * 8).astype("<i2").tobytes()
USER = tone(16000, 0.02, 14000)                   # the user, into the Echo's microphone, 20 ms at 16 kHz
HUSH = (np.sin(np.arange(320) * 0.7) * 8).astype("<i2").tobytes()


class Echo:
    """The Wyoming link: what it was sent; a run-pipeline begins a run (serve.py then asks the phone wants_run())"""
    def __init__(self): self.events, self.ph, self.loud_until = [], None, 0.0
    async def write_event(self, ev):
        self.events.append(ev)
        if ev.type == "run-pipeline":
            asyncio.get_running_loop().call_later(0.05, self.ph.wants_run)
    def kinds(self): return [e.type for e in self.events]
    def loud_chunks(self, since=0):
        return sum(1 for e in self.events[since:] if e.type == "audio-chunk"
                   and np.abs(np.frombuffer(AudioChunk.from_event(e).audio, "<i2")).max() > 2000)
    async def mic(self):
        """The microphone streams while a call uses the Echo (serve.py hands it to the phone only then)"""
        while True:
            if self.ph.active():
                self.ph.on_mic(USER if time.monotonic() < self.loud_until else HUSH)
            await asyncio.sleep(0.02)
    async def user_says(self, secs=0.5):
        self.loud_until = time.monotonic() + secs
        await asyncio.sleep(secs + 1.0)


class Brain:
    def __init__(self):
        self.a = types.SimpleNamespace(music=None); self.meeting = self.live = self.ring = None
        self.events, self.said, self.status = [], [], {"state": "idle"}
    def speak(self, text): self.said.append(text); return 16000, tone(16000, 0.3, 3000)
    def transcribe(self, turn): return ""
    def event(self, kind, text, **d): self.events.append((kind, text))


class FakeAmi:
    def __init__(self):
        self.port = free_port(); self.setvars = []; self.listeners = []; self.cid = "+919876543210"
    async def start(self): await asyncio.start_server(self.client, "127.0.0.1", self.port)
    async def client(self, r, w):
        w.write(b"Asterisk Call Manager/9.0.0\r\n")
        while True:
            try: m = await phone.ami_read(r)
            except ConnectionError: return
            aid = m.get("ActionID", ""); a = m["Action"]
            if a == "Login": w.write(b"Response: Success\r\n\r\n")
            elif a == "Events": self.listeners.append(w); w.write(b"Response: Success\r\n\r\n")
            elif a == "Setvar":
                self.setvars.append((m["Variable"], m["Value"])); w.write(f"Response: Success\r\nActionID: {aid}\r\n\r\n".encode())
            elif a == "Getvar":
                v = self.cid if m["Variable"].startswith("CID_") else ""
                w.write(f"Response: Success\r\nActionID: {aid}\r\nVariable: {m['Variable']}\r\nValue: {v}\r\n\r\n".encode())
            await w.drain()
    def emit(self, event, uid):
        for w in self.listeners: w.write(f"Event: UserEvent\r\nUserEvent: {event}\r\nUuid: {uid}\r\n\r\n".encode())


def tool(name, **args):
    return ("tool", {"id": "t" + name, "name": name, "arguments": json.dumps(args)})


class Services:
    """Live mode's speech services, scripted.  transcribe tells the caller (the line) from the user (the Echo) by loudness"""
    def __init__(self, heard=(), user=(), model=(), understand=None):
        self.heard, self.user, self.model, self.understand = list(heard), list(user), list(model), understand
        self.spoken, self.prompts, self.ic_prompts, self.tools = [], [], [], []
    async def transcribe(self, pcm):
        loud = np.abs(np.frombuffer(pcm, "<i2")).max() if pcm else 0
        if loud > 9000:
            return self.user.pop(0) if self.user else ""
        return self.heard.pop(0) if self.heard else ""
    async def speak(self, text):
        self.spoken.append(text); return tone(OUT_RATE, 0.01 * len(text), 3000)
    async def llm_stream(self, messages, tools):
        system = messages[0]["content"]
        if not tools:
            if "Over the intercom" in system:
                yield ("text", RELAY)
            elif "You relay a phone call" in system:
                self.ic_prompts.append(messages); yield ("text", json.dumps(self.understand or {"decision": "unclear"}))
            else:
                yield ("text", COMPOSED)
            return
        self.prompts.append(messages)
        self.tools.append([t["function"]["name"] for t in tools])
        for ev in (self.model.pop(0) if self.model else [("text", "Okay.")]):
            yield ev


class Line:
    """The caller's end of the AudioSocket: what the assistant (or the user, once put through) sends, timed"""
    def __init__(self, r, w): self.r, self.w, self.got, self.task = r, w, [], asyncio.ensure_future(self.read())
    async def read(self):
        try:
            while True:
                k, p = await read_frame(self.r)
                if k == AS_HANGUP: self.got.append((time.monotonic(), -1)); return
                if k == AS_AUDIO: self.got.append((time.monotonic(), int(np.abs(np.frombuffer(p, "<i2")).max())))
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
    def loud_since(self, t): return sum(1 for ts, a in self.got if ts >= t and a > 500)
    async def says(self, secs=0.5):
        for _ in range(int(secs / 0.02)): self.w.write(frame(AS_AUDIO, LOUD)); await asyncio.sleep(0.02)
        for _ in range(50): self.w.write(frame(AS_AUDIO, QUIET)); await asyncio.sleep(0.02)
    async def quiet(self, secs):
        for _ in range(int(secs / 0.02)): self.w.write(frame(AS_AUDIO, QUIET)); await asyncio.sleep(0.02)
    def hang_up(self): self.w.write(frame(AS_HANGUP)); self.w.close()


async def until(cond, secs, what):
    end = asyncio.get_running_loop().time() + secs
    while not cond():
        assert asyncio.get_running_loop().time() < end, f"timed out: {what}"
        await asyncio.sleep(0.02)


async def main():
    tmp = tempfile.mkdtemp()
    cf = os.path.join(tmp, "c.json")
    json.dump({"Rahul Sharma": "98765 43210", "Mom": "90000 12345"}, open(cf, "w"))
    ami = FakeAmi(); await ami.start(); port = free_port()
    cfg = types.SimpleNamespace(listen=("127.0.0.1", port), advertise=f"127.0.0.1:{port}", dial="PJSIP/t/sip:{number}@x",
                                ami=("127.0.0.1", ami.port, "echo", "s"), callerid="+911140000001", country="91", contacts=cf,
                                ring_s=3.0, max_min=2.0, allow={"127.0.0.1"}, owner="Alex Morgan", alias="Lex",
                                assistant="Echo", ai_max_s=40.0, ai_max_per_day=50, screen="all", intercom=True)
    brain, echo = Brain(), Echo()
    ph = brain.phone = echo.ph = PhoneHost(brain, cfg, lambda: None)
    ph.attach(echo)
    store = ph.store = Store(os.path.join(tmp, "h.db"))
    told = []
    async def on_report(words): told.append(words)
    ph.on_report, ph.on_call, ph.on_event = on_report, (lambda rec: store.add_call(**rec)), brain.event
    await ph.listen()
    await until(lambda: ami.listeners, 3, "the AMI events connection")
    mic = asyncio.ensure_future(echo.mic())
    dlg.HOLD_EVERY_S = 1.0

    async def ring(cid, svc):
        """A call comes in: the dialplan holds it, the assistant answers, its AudioSocket connects; the agent's opening said"""
        ami.cid, ph.ai_svc = cid, svc
        uid = str(uuid.uuid4()); ami.setvars.clear()
        ami.emit("EchoIncoming", uid)
        await until(lambda: (f"ANS_{uid}", "1") in ami.setvars, 3, "answered by the assistant")
        r, w = await asyncio.open_connection("127.0.0.1", port)
        w.write(frame(AS_UUID, uuid.UUID(uid).bytes)); await w.drain()
        line = Line(r, w)
        await until(lambda: ph.call and ph.call.agent and svc.spoken, 3, "the agent on the line")
        await until(lambda: not ph.call.agent.playout.playing(), 6, "its opening said")
        return line, ph.call

    async def over(call):
        await until(lambda: ph.call is None, 10, "the call over")
        await until(lambda: store.ai_get(call.ai_id)["status"] != "screening", 3, "its record settled")
        await asyncio.sleep(0.2)
        return store.ai_get(call.ai_id)

    # --- 1. a contact: the assistant answers (the Echo does not ring), takes the message, the user is told afterwards
    svc = Services(heard=["Tell him the meeting moved to six", "No, that's all, bye"],
                   model=[[("text", "Got it: the meeting moved to six. Anything else?")],
                          [("text", "Thanks Rahul, bye!"), tool("finish_call", outcome="message", caller="Rahul", summary="The meeting moved to six.")]])
    line, call = await ring("+919876543210", svc)
    assert call.screen and call.known and call.direction == "in" and not ph.active() and echo.events == [], echo.kinds()
    assert svc.spoken[0] == "Hello Rahul! This is Echo, AI calling assistant. How can I help you?" and line.loud_since(0) > 3
    st = ph.status(); assert st["ai"] and st["screen"] and not st["patched"] and not st["intercom"], st
    await line.says(); await until(lambda: len(svc.prompts) >= 1, 5, "the model answers")
    await asyncio.sleep(1.2); await line.says()
    t = await over(call)
    assert t["via"] == "screen" and t["status"] == "answered" and t["outcome"] == "message" and t["summary"] == "The meeting moved to six.", t
    assert told == ["Rahul called. The meeting moved to six."] and echo.events == [], (told, echo.kinds())
    c = store.calls()[0]
    assert c["direction"] == "in" and c["ai"] and c["answered"] and c["ai_status"] == "answered" and not c["ai_instruction"], c
    assert store.ai_last_for("+919876543210") is None, "an answered call is not a message to send again"
    print("ok   a contact calls: the assistant answers, the Echo does not ring, the message is taken and told; logged")

    # --- 2. an emergency from a number nobody knows: on hold at once, the user asked on the Echo, he takes the call
    told.clear()
    svc = Services(heard=["This is Ravi, Alex's car had an accident near the office"], user=["Yes, put him through"])
    line, call = await ring("+919811111111", svc)
    assert not call.known and svc.spoken[0] == "Hello! This is Echo, AI calling assistant. How can I help you?"
    await line.says()
    await until(lambda: ph.ic is not None and "run-pipeline" in echo.kinds(), 5, "the intercom asks the Echo for a run")
    await until(lambda: any("put them through" in x for x in brain.said), 5, "the user told who and why")
    q = next(x for x in brain.said if "put them through" in x)
    assert "urgent call from someone from a number ending in 1 1 1 1" in q and "accident" in q, q
    assert "Please hold on, let me get him right away." in svc.spoken and not svc.prompts, "not left to the model"
    assert ph.active() and ph.status()["intercom"] and ph.status()["holding"] and "audio-start" in echo.kinds()
    await until(lambda: ph.playout and not ph.playout.playing(), 6, "the question said")
    assert echo.loud_chunks() > 20, "the chime and the question reach the Echo"
    await echo.user_says()
    await until(lambda: ph.call and ph.call.patched, 8, "put through")
    assert svc.spoken[-1] == "Thank you for holding. I'm putting you through to him now.", svc.spoken
    assert ph.call.agent is None and ph.active() and ph.status()["patched"] and ph.ic is None
    n, t0 = len(echo.events), time.monotonic()
    await line.says(0.6)
    assert echo.loud_chunks(n) > 5, "the caller is heard on the Echo"
    await echo.user_says(0.6)
    assert line.loud_since(t0) > 5, "the user is heard on the line"
    assert echo.kinds().count("run-pipeline") == 1, "one stream: the intercom's became the call's"
    line.hang_up()
    t = await over(call)
    assert t["status"] == "connected" and t["outcome"] == "connected" and told == [], (t, told)
    assert echo.kinds()[-1] == "audio-stop" or "audio-stop" in echo.kinds()[n:]
    assert any(x["who"] == "note" and "on the Echo" in x["text"] for x in t["transcript"]), t["transcript"]
    print("ok   an emergency: on hold at once, asked on the Echo (chime, who, why), 'put him through': the call is on the Echo")

    # --- 3. a contact asks to talk to him: the model holds and asks; the user answers with a message, passed on
    told.clear(); echo.events.clear(); brain.said.clear()
    svc = Services(heard=["Can I talk to Alex please?", "Okay thanks, bye"], user=["Tell him I'll call back in ten minutes"],
                   model=[[("text", "Sure, please hold on while I check if he's available."), tool("intercom", caller="Rahul", reason="Rahul wants to talk to you")],
                          [("text", "Bye Rahul!"), tool("finish_call", outcome="no_message", caller="Rahul", summary="nothing")]])
    line, call = await ring("+919876543210", svc)
    await line.says()
    await until(lambda: any("put them through" in x for x in brain.said), 6, "the user asked")
    assert any("Rahul is on the phone and wants to talk to you" in x for x in brain.said), brain.said
    await until(lambda: ph.playout and not ph.playout.playing(), 6, "the question said")
    await echo.user_says()
    await until(lambda: any(RELAY.split(".")[0] in x for x in svc.spoken), 6, "his words passed on")
    await until(lambda: ph.ic is None and not ph.active(), 5, "the intercom closed")
    assert "Okay, I'll tell them." in brain.said and echo.kinds()[-1] == "audio-stop", (brain.said, echo.kinds()[-3:])
    assert "Thank you for holding." in svc.spoken
    await asyncio.sleep(0.8); await line.says()
    t = await over(call)
    assert t["status"] == "answered" and t["outcome"] == "no_message", t
    assert told == ["Rahul called, and left no message. I told them what you said: I'll call back in ten minutes."], told
    print("ok   'can I talk to him?': hold, the user asked, his message passed on in his words, the Echo let go, reported")

    # --- 4. nobody answers the intercom: the caller is told, a message is taken, the user told it was urgent
    told.clear(); echo.events.clear(); brain.said.clear()
    icm.IC_LISTEN_S = 1.0
    svc = Services(heard=["It's an emergency, please get Alex"], model=[])
    line, call = await ring("+919876543210", svc)
    await line.says()
    await until(lambda: any("couldn't reach him" in x for x in svc.spoken), 12, "no answer on the Echo")
    assert any("is holding. Should I put them through?" in x for x in brain.said), "asked twice"
    assert "I'll take a message." in brain.said and echo.kinds()[-1] == "audio-stop" and ph.ic is None
    said = next(x for x in svc.spoken if "couldn't reach" in x)
    assert "112" in said and "take a message" in said, said
    line.hang_up()
    t = await over(call)
    assert told and told[0].startswith("Rahul called") and "you did not answer on the Echo" in told[0], told
    icm.IC_LISTEN_S = 12.0
    print("ok   no answer on the intercom: asked twice, the caller told (112 when it is an emergency), a message taken")

    # --- 5. what the user tells the Echo in a request of his own: who is it, tell him ..., put him through
    told.clear(); echo.events.clear(); brain.said.clear()
    svc = Services(heard=["Hi, it's about the party tomorrow"], model=[[("text", "Sure, what about the party?")]])
    line, call = await ring("+919876543210", svc)
    await line.says(); await until(lambda: svc.prompts, 5, "the model answers")
    assert ph.screen_request("Alexa, what's the weather") is None and ph.screen_request("call mom") is None
    assert ph.screen_request("who is calling?") == ("who",)
    w = await ph.screen_voice(("who",))
    assert w.startswith("Rahul Sharma is on the line. They said: Hi, it's about the party tomorrow"), w
    req = ph.screen_request("Alexa, tell him I'm on my way")
    assert req == ("message", "tell him I'm on my way"), req
    assert await ph.screen_voice(req) == "Okay, I'll tell Rahul."
    # the fake model's words are about something else: not said; his own words are ("Alex says: I'm on my way.")
    await until(lambda: any("on my way" in x for x in svc.spoken), 5, "passed on")
    assert not any(RELAY.split(".")[0] in x for x in svc.spoken), svc.spoken
    assert ph.screen_request("put him through") == ("connect",)
    assert await ph.screen_voice(("connect",)) is None, "the stream carries the run on: nothing to say"
    await until(lambda: ph.call and ph.call.patched, 8, "put through")
    assert "run-pipeline" not in echo.kinds(), "inside the user's own run: no other asked for"
    assert ph.screen_request("put him through") is None, "it is his call now"
    ph.stop("button")
    t = await over(call)
    assert t["status"] == "connected" and told == [], (t, told)
    print("ok   said to the Echo during the call: 'who is it?', 'tell him ...' (passed on), 'put him through' (on the Echo)")

    # --- 6. the caller hangs up while the user is being asked: the Echo says so and lets go
    told.clear(); echo.events.clear(); brain.said.clear()
    svc = Services(heard=["There's an emergency at home"])
    line, call = await ring("+919876543210", svc)
    await line.says()
    await until(lambda: any("put them through" in x for x in brain.said), 6, "the user asked")
    line.hang_up()
    t = await over(call)
    assert ph.ic is None and not ph.active() and "Sorry, Rahul Sharma hung up." in brain.said, brain.said
    assert "audio-stop" in echo.kinds()
    print("ok   the caller hangs up while the user is asked: the Echo says so and lets go")

    # --- 7. the Echo began a run of its own under the intercom: the call goes on, a message is taken
    told.clear(); echo.events.clear(); brain.said.clear()
    svc = Services(heard=["It's urgent, I need to talk to him"])
    line, call = await ring("+919876543210", svc)
    await line.says()
    await until(lambda: ph.ic is not None and any("put them through" in x for x in brain.said), 6, "the user asked")
    ph.stop("run")
    await until(lambda: any("couldn't reach him" in x for x in svc.spoken), 6, "a message instead")
    assert ph.call is call and ph.ic is None and not ph.active()
    line.hang_up(); await over(call)
    print("ok   a run of the Echo's own under the intercom: the call goes on with a message taken, the Echo is the user's again")

    # --- 8. who is answered: screen=unknown lets a contact ring the Echo; off rings for everyone; no speech services: rings
    cfg.screen = "unknown"
    assert ph.screens("+919876543210") is False and ph.screens("+919811111111") is True and ph.screens("") is True
    cfg.screen = "off"
    assert ph.screens("+919811111111") is False
    cfg.screen = "all"; svc_keep, ph.ai_svc = ph.ai_svc, None
    assert ph.screens("+919811111111") is False, "without live mode's speech services the Echo rings"
    ph.ai_svc = svc_keep
    cfg.intercom = False
    svc = Services(heard=["It's an emergency"], model=[[("text", "I'll pass it on to him right away. Anything else?")]])
    line, call = await ring("+919876543210", svc)
    assert call.agent.on_intercom is None
    await line.says(); await until(lambda: svc.prompts, 5, "the model")
    assert ph.ic is None and svc.tools == [["finish_call"]] and "run-pipeline" not in echo.kinds()[-5:], svc.tools
    line.hang_up(); await over(call)
    cfg.intercom = True
    print("ok   screen all / unknown / off; no speech services: the Echo rings; the intercom can be switched off")

    mic.cancel()
    print("PASS")


asyncio.run(main())
