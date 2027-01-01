#!/usr/bin/env python3
"""The assistant's own calls (phone.py + callagent.py): "call Rahul and tell him ...", the message delivered by a fake
person on a fake Asterisk (AudioSocket + AMI over real sockets) with fake speech services; not answered, kept, and given when
they call back; the user told on the Echo; everything logged.  Run: .venv/bin/python tests/test_phone_ai.py"""
import asyncio, json, math, os, socket, sys, tempfile, time, types, uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
import phone
from phone import PhoneHost, frame, read_frame, AS_UUID, AS_AUDIO, AS_HANGUP
from memory.store import Store
from voice.live import OUT_RATE


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]


class Echo:
    def __init__(self): self.events = []
    async def write_event(self, ev): self.events.append(ev)


class Brain:
    def __init__(self):
        self.a = types.SimpleNamespace(music=None); self.meeting = self.live = self.ring = None; self.events = []
    def speak(self, text): return 16000, bytes(3200)
    def transcribe(self, turn): return ""
    def event(self, kind, text, **d): self.events.append((kind, text))


class FakeAmi:
    def __init__(self):
        self.port = free_port(); self.originates = []; self.setvars = []; self.listeners = []; self.fail = False
        self.cid = "+919000012345"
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
            elif a == "Originate":
                self.originates.append(m)
                w.write(f"Response: Success\r\nActionID: {aid}\r\n\r\n".encode())
                reply = "Failure\r\nReason: 3" if self.fail else "Success\r\nReason: 4"
                await asyncio.sleep(0.15 if self.fail else 0.05)
                w.write(f"Event: OriginateResponse\r\nActionID: {aid}\r\nResponse: {reply}\r\n\r\n".encode())
            await w.drain()
    def emit(self, event, uid):
        for w in self.listeners: w.write(f"Event: UserEvent\r\nUserEvent: {event}\r\nUuid: {uid}\r\n\r\n".encode())


LOUD = (np.sin(np.arange(160) * 0.3) * 6000).astype("<i2").tobytes()          # 20 ms at 8 kHz
QUIET = (np.sin(np.arange(160) * 0.7) * 8).astype("<i2").tobytes()


def tone(secs):
    return (np.sin(np.arange(int(OUT_RATE * secs)) * 0.2) * 3000).astype("<i2").tobytes()


def tool(outcome, summary):
    return ("tool", {"id": "c1", "name": "finish_call", "arguments": json.dumps({"outcome": outcome, "summary": summary})})


class Services:
    """The speech services of live mode, scripted: what the person says (transcribe) and what the model answers"""
    def __init__(self, heard=(), model=()): self.heard, self.model, self.spoken, self.prompts = list(heard), list(model), [], []
    async def transcribe(self, pcm): return self.heard.pop(0) if self.heard else ""
    async def speak(self, text): self.spoken.append(text); return tone(0.012 * len(text))
    async def llm_stream(self, messages, tools):
        if not tools:                                       # the call that words the message
            yield ("text", "This is Echo, AI calling assistant, calling for Alex. He wants you to know it. Would you like me to pass anything back?")
            return
        self.prompts.append(messages)
        for ev in (self.model.pop(0) if self.model else [("text", "Okay.")]): yield ev


async def person(w, secs=0.5):
    """The callee talks into the line, then is quiet"""
    for _ in range(int(secs / 0.02)): w.write(frame(AS_AUDIO, LOUD)); await asyncio.sleep(0.02)
    for _ in range(50): w.write(frame(AS_AUDIO, QUIET)); await asyncio.sleep(0.02)


async def until(cond, secs, what):
    end = asyncio.get_running_loop().time() + secs
    while not cond():
        assert asyncio.get_running_loop().time() < end, f"timed out: {what}"
        await asyncio.sleep(0.02)


async def settled(store, tid, told=None):
    """The call is over once its task is no longer "calling" and the user was told (the bookkeeping follows the hang-up)"""
    await until(lambda: store.ai_get(tid)["status"] != "calling" and (told is None or told), 3, "the task settles")


async def audio_of(r, secs):
    """What the assistant sent on the line meanwhile: bytes that are not silence"""
    loud, end = 0, asyncio.get_running_loop().time() + secs
    while asyncio.get_running_loop().time() < end:
        try: k, p = await asyncio.wait_for(read_frame(r), 0.3)
        except asyncio.TimeoutError: continue
        if k == AS_AUDIO and np.abs(np.frombuffer(p, "<i2")).max() > 500: loud += 1
        elif k == AS_HANGUP: break
    return loud


async def main():
    tmp = tempfile.mkdtemp()
    cf = os.path.join(tmp, "c.json")
    json.dump({"Rahul Sharma": "98765 43210", "Mom": "90000 12345", "Dr Rao": "+14155550123", "Admin": "90000 00077"}, open(cf, "w"))
    ami = FakeAmi(); await ami.start(); port = free_port()
    cfg = types.SimpleNamespace(listen=("127.0.0.1", port), advertise=f"127.0.0.1:{port}", dial="PJSIP/t/sip:{number}@x", ami=("127.0.0.1", ami.port, "echo", "s"),
                                callerid="+911140000001", country="91", contacts=cf, ring_s=2.0, max_min=1.0, allow={"127.0.0.1"},
                                owner="Alex Morgan", alias="Lex", assistant="Echo", ai_max_s=30.0, ai_max_per_day=50)
    brain, echo = Brain(), Echo()
    ph = brain.phone = PhoneHost(brain, cfg, lambda: None)
    ph.attach(echo)
    store = ph.store = Store(os.path.join(tmp, "h.db"))
    told = []
    async def on_report(words): told.append(words)
    ph.on_report = on_report
    ph.on_call = lambda rec: store.add_call(**rec)
    ph.on_event = brain.event
    await ph.listen()
    phone.AI_MIN_GAP_S = 0.0

    # --- parsing: a call with something to say
    for said, who, what in [
            ("Call Rahul and tell him I will be late for the meeting", "Rahul Sharma", "tell him I will be late for the meeting"),
            ("Ssar, make a call to Rahul and tell him the meeting is at five.", "Rahul Sharma", "tell him the meeting is at five"),
            ("call mom to say happy birthday", "Mom", "say happy birthday"),
            ("Phone Dr Rao then ask him if he is free tomorrow please", "Dr Rao", "ask him if he is free tomorrow"),
            ("Hey Jarvis, call up my mom and let her know I reached", "Mom", "let her know I reached"),
            ("call 98765 43210 and tell him hello", "Rahul Sharma", "tell him hello")]:
        r = ph.request(said)
        assert r and r[0] == "ai" and r[2] == who and r[3] == what, (said, r)
    # what the Echo really heard on 2026-11-27: "Admin" written as "Aur Main"
    r = ph.request("Sih, call Aur Main and tell him that this test is work, what's your answer. Ask two or three questions.")
    assert r and r[0] == "ai" and r[1] == "+919000000077" and r[2] == "Admin" and r[3].startswith("tell him that this test"), r
    assert ph.request("call Admen and say hi")[2] == "Admin" and ph.request("call Rahool and tell him hi")[2] == "Rahul Sharma"
    assert "Did you mean Rahul Sharma" in ph.unknown_words("rahool sharmaa x"), ph.unknown_words("rahool sharmaa x")
    w = ph.unknown_words("priya")
    assert w.startswith("I don't have priya in your contacts. You have ") and "Admin" in w, w
    json.dump({"Rahul Sharma": "98765 43210", "Rahul Verma": "98765 43211", "Admin": "90000 00077"}, open(cf, "w")); ph.load_contacts()
    assert ph.request("call Rahul and tell him hi") == ("unknown", "rahul"), "two Rahuls: not guessed"
    assert ph.unknown_words("rahul") == "You have 2 contacts called rahul: Rahul Sharma and Rahul Verma. Say the whole request again with the full name.", ph.unknown_words("rahul")
    assert ph.request("call Rahul Verma and tell him hi")[2] == "Rahul Verma"
    json.dump({"Rahul Sharma": "98765 43210", "Mom": "90000 12345", "Dr Rao": "+14155550123", "Admin": "90000 00077"}, open(cf, "w")); ph.load_contacts()
    assert "Admin" in ph.contact_hint() and "Rahul" in ph.contact_hint() and ph.contact_hint().startswith("Contacts:")
    assert ph.request("call up it a night and tell me a joke") is None and ph.request("call me and tell me the time") is None
    assert ph.request("Call Rahul")[0] == "call" and ph.request("call mom please")[0] == "call"
    # "Did you call Arjun?" is asked about a call: answered from the calls kept, never a new one (2026-12-09: it rang him)
    assert ph.request("Did you call Rahool?") is None and ph.request("Alexa, have you call Rahul?") is None
    assert ph.request("Can you call Rahul?")[0] == "call", "a polite request is still one"
    assert ph.call_status("Did you call Rahul?") == "No, I haven't called Rahul with a message lately."
    tid = store.ai_add("+919876543210", "Rahul Sharma", "tell him hi")
    store.ai_update(tid, status="delivered", report="I delivered your message to Rahul. He says thanks.", last_attempt=time.time())
    st = ph.call_status("Did you call Rahool?")
    assert st.startswith("Yes, at ") and st.endswith(". I delivered your message to Rahul. He says thanks."), st
    assert ph.call_status("what did Rahul say?") == "I delivered your message to Rahul. He says thanks."
    assert ph.call_status("Call Rahul") is None and ph.call_status("did you call Priya") is None
    store._run("DELETE FROM ai_calls WHERE id = ?", (tid,))
    assert ph.request("make a call to Priya and tell her hi") == ("unknown", "priya")
    assert ph.request("call it a night and tell me a joke") is None
    print("ok   parsing: who to call and what to say, in many ways; plain calls and unknown names as before")

    # "call him again and ask the same questions" means the message he was last given
    store.ai_update(store.ai_add("+919876543210", "Rahul Sharma", "ask him how he is and what he is doing"), status="delivered")
    got = []
    async def spy(number, name="", instruction="", task_id=None): got.append((number, name, instruction)); return True, ""
    real = ph.dial_ai; ph.dial_ai = spy
    assert ph.request("call Rahul again and ask him the same questions")[3] == "ask him the same questions"
    await ph.voice(ph.request("call Rahul again and ask him the same questions"))
    await ph.voice(ph.request("call Rahul and tell him I will be late again"))
    ph.dial_ai = real
    assert got[0][2] == "ask him how he is and what he is doing", got
    assert got[1][2] == "tell him I will be late again", "'again' alone is not 'the same'"
    assert ph.request("call Admin to give him the message that it works, and get me his feedback")[3].startswith("give him the message that it works")
    print("ok   'the same questions' reuses the last message for that person; 'give him the message' is a message")

    # no AI without the speech services
    assert (await ph.dial_ai("9876543210", "Rahul Sharma", "tell him hi"))[0] is False
    ph.ai_svc = Services()
    assert ph.ai_ready() == ""

    # --- a call out: the person picks up, is free, hears the message, replies; the user is told; all logged
    svc = ph.ai_svc = Services(heard=["Yes, go ahead", "Sure, tell him I'll bring the files"],
        model=[[("text", "Thank you, I'll tell him. Goodbye."), tool("delivered", "He will bring the files.")]])
    ok, why = await ph.dial_ai("9876543210", "Rahul Sharma", "tell him I will be late for the meeting")
    assert ok, why
    assert (await ph.dial_ai("9876543210", "Rahul Sharma", "x"))[1] == "I am on a call already."
    await until(lambda: ami.originates, 3, "originate")
    o = ami.originates[0]
    assert o["Channel"] == "PJSIP/t/sip:+919876543210@x" and o["Application"] == "AudioSocket", o
    tid = ph.call.ai_id
    t = store.ai_get(tid)
    assert t["status"] == "calling" and t["attempts"] == 1 and t["instruction"] == "tell him I will be late for the meeting", t
    assert ph.active() is False and ph.status()["ai"] is True, "the Echo is not in use"
    r, w = await asyncio.open_connection("127.0.0.1", port)
    w.write(frame(AS_UUID, uuid.UUID(o["Data"].split(",")[0]).bytes)); await w.drain()
    await until(lambda: ph.call and ph.call.state == "active" and ph.call.agent, 3, "connected")
    assert await audio_of(r, 1.6) > 3 and svc.spoken[0] == "Hello Rahul! Are you free for two minutes?", svc.spoken
    await person(w); await until(lambda: len(svc.spoken) >= 3, 5, "the message")
    assert any("This is Echo, AI calling assistant, calling for Alex" in x for x in svc.spoken), svc.spoken
    await asyncio.sleep(1.5); await person(w)
    await until(lambda: ph.call is None, 8, "the assistant hangs up")
    await settled(store, tid, told)
    t = store.ai_get(tid)
    assert t["status"] == "delivered" and t["outcome"] == "delivered" and t["summary"] == "He will bring the files.", t
    assert [x["who"] for x in t["transcript"]][:3] == ["ai", "them", "ai"] and t["delivered_at"], t["transcript"]
    assert told == ["I delivered your message to Rahul. He will bring the files."], told
    calls = store.calls()
    assert calls[0]["ai"] and calls[0]["ai_id"] == tid and calls[0]["answered"] and calls[0]["ai_status"] == "delivered", calls[0]
    assert echo.events == [], "the Echo was never used during the call"
    assert any("AI call" in text for _, text in brain.events)
    print("ok   a call out: greets by first name, delivers, hears the reply, hangs up; the user told; logged; the Echo untouched")
    w.close(); await asyncio.sleep(0.3)

    # --- not answered: kept, the user told; they call back: the assistant answers and delivers it; the user told
    told.clear(); ami.originates.clear(); ami.fail = True
    ok, _ = await ph.dial_ai("9876543210", "Rahul Sharma", "tell him the keys are with the guard")
    assert ok
    tid2 = ph.call.ai_id
    await until(lambda: ph.call is None, 4, "no answer")
    await settled(store, tid2, told)
    t = store.ai_get(tid2)
    assert t["status"] == "waiting" and t["outcome"] == "no_answer", t
    assert told == ["Rahul didn't pick up. I'll deliver your message if they call back."], told
    ami.fail = False
    svc = ph.ai_svc = Services(heard=["Yes, go ahead", "Okay, thanks"],
        model=[[("text", "Goodbye."), tool("delivered", "Okay, thanks.")]])
    ph.ai_svc = svc
    told.clear(); ami.cid = "09876543210"; ami.setvars.clear()
    uid = str(uuid.uuid4())
    ami.emit("EchoIncoming", uid)                                       # the dialplan holds it unanswered; the assistant answers
    await until(lambda: (f"ANS_{uid}", "1") in ami.setvars, 3, "answered without ringing the Echo")
    assert echo.events == [], "the Echo did not ring for a callback about a message"
    r, w = await asyncio.open_connection("127.0.0.1", port)
    w.write(frame(AS_UUID, uuid.UUID(uid).bytes)); await w.drain()
    await until(lambda: ph.call and ph.call.agent and ph.call.state == "active", 3, "callback connected")
    assert ph.call.callback and ph.call.direction == "in"
    assert await audio_of(r, 1.6) > 3
    assert "thanks for calling back" in svc.spoken[0] and "This is Echo, AI calling assistant, calling for Alex." in svc.spoken[0], svc.spoken[0]
    await person(w); await asyncio.sleep(1.0); await person(w)
    await until(lambda: ph.call is None, 8, "callback done")
    await settled(store, tid2, told)
    t = store.ai_get(tid2)
    assert t["status"] == "delivered" and t["via"] == "callback" and t["attempts"] == 2, t
    assert told and told[0].startswith("I delivered your message to Rahul"), told
    c = store.calls()[0]
    assert c["direction"] == "in" and c["ai"] and c["ai_id"] == tid2
    print("ok   not answered: kept and told; a call back: the assistant answers, delivers, the user told; the Echo did not ring")
    w.close(); await asyncio.sleep(0.3)

    # --- the same callback with a dialplan that answers first (a socket with no event before it)
    ami.fail = True; ok, _ = await ph.dial_ai("9876543210", "Rahul Sharma", "tell him hello"); await until(lambda: ph.call is None, 4, "no answer 2")
    ami.fail = False
    svc = ph.ai_svc = Services(heard=["yes", "okay bye"], model=[[("text", "Goodbye."), tool("delivered", "nothing")]])
    told.clear(); r, w = await asyncio.open_connection("127.0.0.1", port)
    w.write(frame(AS_UUID, uuid.uuid4().bytes)); await w.drain()
    await until(lambda: ph.call and ph.call.agent, 3, "legacy callback")
    await asyncio.sleep(1.4); await person(w)
    await until(lambda: len(svc.spoken) >= 3, 5, "the message"); await asyncio.sleep(2.5); await person(w)
    await until(lambda: ph.call is None, 8, "legacy callback done")
    await until(lambda: told, 3, "told")
    assert told and "delivered" in told[0] and echo.events == []
    print("ok   a call back with an answer-first dialplan works the same")
    w.close(); await asyncio.sleep(0.3)

    # --- a number with no message waiting is an ordinary call: the Echo rings
    ami.cid = "+919000000009"
    uid = str(uuid.uuid4()); ami.emit("EchoIncoming", uid)
    await until(lambda: ph.call and ph.call.waiting and not ph.call.ai_id, 3, "an ordinary call")
    await ph.end("declined"); await asyncio.sleep(0.3)
    ami.cid = "09876543210"

    # --- the other side hangs up during the call: kept for a callback, what was heard is summed up
    told.clear()
    svc = ph.ai_svc = Services(heard=["I can't talk, the keys are with the guard"], model=[[("text", "Understood.")]])
    n0 = len(ami.originates)
    ok, _ = await ph.dial_ai("9876543210", "Rahul Sharma", "tell him to call me")
    await until(lambda: len(ami.originates) > n0, 3, "originate")
    r, w = await asyncio.open_connection("127.0.0.1", port)
    w.write(frame(AS_UUID, uuid.UUID(ami.originates[-1]["Data"].split(",")[0]).bytes)); await w.drain()
    await until(lambda: ph.call and ph.call.agent, 3, "connected")
    await asyncio.sleep(0.9); await person(w); await asyncio.sleep(0.4)
    w.write(frame(AS_HANGUP)); await w.drain(); w.close()
    await until(lambda: ph.call is None, 4, "hung up on")
    await until(lambda: told, 3, "told")
    t = store.ai_get(store.calls()[0]["ai_id"])
    assert t["status"] == "waiting" and t["outcome"] == "other" and "keys" in t["summary"], t
    assert told and "may not have been delivered" in told[0], told
    print("ok   hung up on mid-call: kept for a callback, what was heard summed up")

    # --- the user hangs up the assistant's call from the dashboard
    await asyncio.sleep(0.3)
    ph.ai_svc = Services()
    ok, _ = await ph.dial_ai("9876543210", "Rahul Sharma", "x2", task_id=store.calls()[0]["ai_id"])
    assert ok; ph.stop("dashboard"); await until(lambda: ph.call is None, 3, "ended by the user")
    assert store.ai_get(store.calls()[0]["ai_id"])["status"] == "waiting"

    # --- limits: a cap of new messages a day; a message is tried only so often
    ph.ai_svc = Services()
    cfg.ai_max_per_day = len(store.ai_list())                           # as many as today's already
    assert "limit" in (await ph.dial_ai("9876543210", "Rahul Sharma", "one more"))[1]
    phone.AI_MIN_GAP_S = 3600
    tid_w = store.ai_list(open_only=True)[0]["id"]
    assert (await ph.dial_ai("9876543210", "", "", task_id=tid_w))[1] == "I tried a moment ago. Give it a minute."
    phone.AI_MIN_GAP_S = 0.0
    store.ai_update(tid_w, attempts=5)
    assert "already tried" in (await ph.dial_ai("9876543210", "", "", task_id=tid_w))[1]
    assert (await ph.dial_ai("9876543210", "", "", task_id=999))[1] == "That message is not waiting any more."
    print("ok   limits: a daily cap, a minimum gap between tries, a cap on tries, only a waiting message")

    # --- the Echo cannot be told (offline): the report waits, and is given when it is back
    told.clear(); ph.detach()
    await ph._announce("Rahul was busy.")
    assert told == [] and ph.unannounced == ["Rahul was busy."]
    ph.attach(echo); await ph._drain_reports()
    assert told == ["Rahul was busy."] and ph.unannounced == []
    print("ok   a report for an Echo that is offline is kept and given when it is back")
    print("PASS")


asyncio.run(main())
