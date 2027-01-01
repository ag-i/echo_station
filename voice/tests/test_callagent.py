#!/usr/bin/env python3
"""callagent.py against stand-ins: fake speech services (a scripted model), a scripted person on the line.
Run: .venv/bin/python tests/test_callagent.py"""
import asyncio, json, math, os, sys, time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import callagent
from callagent import Brief, CallAgent, opening, report, system_prompt
from agents.callagent.brief import fallback_message
from voice.live import IN_FRAME, OUT_RATE

LOUD = b"".join(int(6000 * math.sin(i * 0.3)).to_bytes(2, "little", signed=True) for i in range(IN_FRAME // 2))
QUIET = b"".join(int(8 * math.sin(i * 0.7)).to_bytes(2, "little", signed=True) for i in range(IN_FRAME // 2))


def tone(secs):
    return b"".join(int(3000 * math.sin(i * 0.2)).to_bytes(2, "little", signed=True) for i in range(int(OUT_RATE * secs)))


def tool(outcome, summary, **more):
    return ("tool", {"id": "c1", "name": "finish_call", "arguments": json.dumps({"outcome": outcome, "summary": summary, **more})})


def intercom(caller, reason):
    return ("tool", {"id": "c2", "name": "intercom", "arguments": json.dumps({"caller": caller, "reason": reason})})


class Fake:
    """transcribe: what the person says, in order.  llm: the model's answers, in order (lists of text / tool events)"""
    COMPOSED = ("This is Echo, AI calling assistant, calling for Alex. He will be late for the "
                "five o'clock meeting. Would you like me to pass anything back?")
    RELAY = "Alex says he will call you back in ten minutes. Would you like to pass anything back?"
    def __init__(self, heard=(), model=(), compose=None, relay=None):
        self.heard, self.model, self.spoken, self.prompts, self.compose, self.composed = list(heard), list(model), [], [], compose, 0
        self.relay, self.tools = relay, []
    async def transcribe(self, pcm): return self.heard.pop(0) if self.heard else ""
    async def speak(self, text):
        self.spoken.append(text); return tone(0.012 * len(text))
    async def llm_stream(self, messages, tools):
        if not tools and "Over the intercom" in messages[0]["content"]:      # words for what the user said on the intercom
            yield ("text", self.relay or Fake.RELAY)
            return
        if not tools:                                              # the one call that words the message: no tools
            self.composed += 1
            if self.compose == "fail": raise RuntimeError("model down")
            yield ("text", self.compose if self.compose is not None else Fake.COMPOSED)
            return
        self.prompts.append(messages)
        self.tools.append([t["function"]["name"] for t in tools])
        assert self.tools[-1][0] == "finish_call" and set(self.tools[-1]) <= {"finish_call", "intercom"}, self.tools[-1]
        for ev in (self.model.pop(0) if self.model else [("text", "Okay.")]):
            yield ev


class Line:
    """The agent's audio goes here; a person talks into the agent"""
    def __init__(self): self.out = bytearray()
    async def send(self, pcm): self.out += pcm


async def say(agent, secs=0.5):
    """A person talks (loud frames in real time), then is quiet for the hangover"""
    for _ in range(int(secs / 0.02)):
        agent.on_mic(LOUD); await asyncio.sleep(0.02)
    for _ in range(45):
        agent.on_mic(QUIET); await asyncio.sleep(0.02)


async def until(cond, secs, what):
    end = time.monotonic() + secs
    while not cond():
        assert time.monotonic() < end, f"timed out: {what}"
        await asyncio.sleep(0.02)


def brief(**kw):
    return Brief(name="Rahul Sharma", number="+919000000001", instruction="tell him I will be late for the five o'clock meeting", **kw)


def qbrief(**kw):
    """A call with questions to ask: a busy person is not given it in short, the model handles them"""
    return Brief(name="Rahul Sharma", number="+919000000001", instruction="ask him if he is coming to the party tomorrow", **kw)


async def main():
    b = brief()
    assert b.first == "Rahul" and Brief(name="").first == "there" and Brief(name="Admin").first == "Admin"
    assert opening(b) == "Hello Rahul! Are you free for two minutes?"
    cb = brief(mode="callback")
    assert "thanks for calling back" in opening(cb) and "This is Echo, AI calling assistant, calling for Alex." in opening(cb)
    assert "Lex" not in opening(cb) and "also known as" not in fallback_message(b), "Lex is never said"
    p = system_prompt(b)
    for must in ("AI calling assistant", "Alex Morgan", "Lex", "tell him I will be late", "Never claim to be human", "finish_call"):
        assert must.lower() in p.lower(), must
    print("ok   brief, opening and prompt: first name, the owner and his alias, the task, honest about being an AI")

    # --- delivered: greets, "yes" -> introduces itself and delivers, hears the reply, thanks and ends
    f = Fake(heard=["Yes, I'm free", "Okay, tell him thanks, I'll start without him"],
             model=[[("text", "Thank you, I'll tell him. Goodbye."), tool("delivered", "He says thanks and will start without Alex.")]])
    line = Line(); a = CallAgent(f, line.send, b)
    run = asyncio.ensure_future(a.run())
    await until(lambda: f.spoken, 3, "the opening")
    assert f.spoken[0] == "Hello Rahul! Are you free for two minutes?", f.spoken
    await asyncio.sleep(0.8)
    await say(a)
    await until(lambda: len(f.spoken) >= 4, 5, "the introduction and message, in full")
    assert f.composed == 1 and f.prompts == [], "the code gave the message: the model was not asked"
    assert f.spoken[1].startswith("This is Echo, AI calling assistant, calling for Alex."), f.spoken
    assert "five o'clock meeting" in " ".join(f.spoken) and f.spoken[-1].endswith("pass anything back?"), f.spoken
    await asyncio.sleep(1.0)
    assert not run.done(), "the call goes on after the message: the person has not answered yet"
    await say(a)
    r = await asyncio.wait_for(run, 8)
    assert r["outcome"] == "delivered" and r["delivered"] and r["reason"] == "done", r
    assert r["summary"] == "He says thanks and will start without Alex."
    assert [x["who"] for x in r["transcript"]][:3] == ["ai", "them", "ai"] and any("Goodbye" in x["text"] for x in r["transcript"]), r["transcript"]
    assert "HAS BEEN DELIVERED" in f.prompts[0][0]["content"], "after the message the model is told so"
    assert len(line.out) > 0, "the voice went out on the line"
    assert report(b, r) == "I delivered your message to Rahul. He says thanks and will start without Alex."
    print("ok   delivered: greeting, introduction and message said by the code, the reply heard and summed up, goodbye, ended by the agent")

    # --- the call that went wrong on 2026-11-27: "Yes." and a model that ends the call at once as delivered, saying nothing
    f = Fake(heard=["Yes.", "No, that's all, thank you"], model=[[tool("delivered", "nothing")]])
    a = CallAgent(f, Line().send, b); run = asyncio.ensure_future(a.run())
    await asyncio.sleep(1.0); await say(a)
    await until(lambda: len(f.spoken) >= 4, 5, "the message after a plain yes")
    await asyncio.sleep(1.0)
    assert not run.done() and f.composed == 1 and not f.prompts, "a plain 'Yes.' is answered with the message, not with a goodbye"
    await say(a)
    r = await asyncio.wait_for(run, 8)
    assert r["delivered"] and r["outcome"] == "delivered" and f.spoken[-1] == callagent.BYE_FALLBACK
    assert any("five o'clock" in x["text"] for x in r["transcript"] if x["who"] == "ai"), "the message is in the record"
    print("ok   a plain yes gets the message, never a goodbye; the call waits for their reply")

    # --- a model that tries to end the call as delivered before the message was said is refused and the call goes on
    f = Fake(heard=["I'm driving right now", "Okay yes"],
             model=[[tool("delivered", "nothing")], [("text", "I'm an AI assistant calling for Alex. Do you have two minutes?")]])
    a = CallAgent(f, Line().send, qbrief()); run = asyncio.ensure_future(a.run())
    await asyncio.sleep(1.0); await say(a)
    await until(lambda: len(f.prompts) >= 2, 5, "the model is asked again after the refusal")
    assert any(m.get("role") == "tool" and "not been given yet" in m["content"] for m in f.prompts[1]), "it was told why"
    assert "NOT given yet" in f.prompts[0][0]["content"] and "FINISH" not in str(f.prompts)
    await asyncio.sleep(1.2); assert not run.done()
    await say(a)
    await until(lambda: f.composed == 1, 5, "then 'yes' gets the message")
    a.finish("remote"); r = await asyncio.wait_for(run, 3)
    assert r["outcome"] != "delivered" or r["delivered"], r
    print("ok   a premature 'delivered' is refused, the model carries on, 'yes' later gets the message")

    # --- the two calls of 2026-11-27 16:19 and 16:20: "Yes, who is this?" got finish_call(wrong_person) and no word
    for said in ("Yes what happened? Who is this?", "Yes who is this?", "Who is this?"):
        f = Fake(heard=[said], model=[[tool("wrong_person", "Q: Who is this? A: I am an AI assistant")]])
        a = CallAgent(f, Line().send, b); run = asyncio.ensure_future(a.run())
        await asyncio.sleep(1.0); await say(a)
        await until(lambda: len(f.spoken) >= 4, 5, "the message: it begins with who is calling")
        assert f.composed == 1 and f.prompts == [] and f.spoken[1].startswith("This is Echo, AI calling assistant, calling for Alex"), (said, f.spoken)
        a.finish("remote"); r = await asyncio.wait_for(run, 3)
        assert r["outcome"] != "wrong_person", r
    print("ok   'who is this?' (with or without a yes) is answered by the message, which says who is calling")

    # --- the model ends the call with no cause: refused, something is said instead; with cause: allowed
    f = Fake(heard=["I'm driving right now"], model=[[tool("wrong_person", "x")], []])      # then it says nothing at all
    a = CallAgent(f, Line().send, qbrief()); run = asyncio.ensure_future(a.run())
    await asyncio.sleep(1.0); await say(a)
    await until(lambda: any(x.startswith("Sorry, this is Echo, AI calling assistant, calling for Alex") for x in f.spoken), 5, "the clarification")
    await asyncio.sleep(0.5); assert not run.done(), "the call goes on"
    a.finish("remote"); r = await asyncio.wait_for(run, 3); assert r["outcome"] == "other", r
    for said, outcome in [("Sorry, wrong number", "wrong_person"), ("Stop calling me!", "refused"), ("I'm busy, call me back later", "not_free"),
                          ("Who is this? I'm in a meeting", "not_free")]:
        f = Fake(heard=[said], model=[[("text", "Okay, sorry. Goodbye."), tool(outcome, said)]])
        a = CallAgent(f, Line().send, qbrief() if outcome == "not_free" else b); run = asyncio.ensure_future(a.run())
        await asyncio.sleep(1.0); await say(a)
        r = await asyncio.wait_for(run, 8)
        assert r["outcome"] == outcome and not r["delivered"] and f.composed == 0, (said, r)
    print("ok   ending the call before the message needs what the person said (wrong number, stop calling, busy); otherwise refused")

    # --- "hello?" is asked again without the model; a model that cannot word the message: the plain version
    f = Fake(heard=["Hello?", "Hello"], compose="fail")
    a = CallAgent(f, Line().send, b); run = asyncio.ensure_future(a.run())
    await asyncio.sleep(1.0); await say(a)
    await until(lambda: any(x.startswith("Hello Rahul, are you free") for x in f.spoken), 5, "asked again")
    await asyncio.sleep(0.3); await say(a)
    await until(lambda: any("asked me to let you know" in x for x in f.spoken), 5, "a second hello: the message")
    assert f.prompts == [] and len([x for x in f.spoken if x.startswith("Hello Rahul, are you free")]) == 1
    a.finish("remote"); await asyncio.wait_for(run, 3)
    f = Fake(heard=["Yes please go ahead"], compose="fail")
    a = CallAgent(f, Line().send, b); run = asyncio.ensure_future(a.run())
    await asyncio.sleep(1.0); await say(a)
    await until(lambda: any("asked me to let you know" in x for x in f.spoken), 5, "the plain message")
    said = " ".join(f.spoken)
    assert "This is Echo, AI calling assistant, calling for Alex" in said and "I will be late for the five o'clock meeting" in said, said
    a.finish("remote"); await asyncio.wait_for(run, 3)
    print("ok   hello is asked again once, then the message; a model that cannot word it: the instruction itself is said")

    # --- the words that count as agreeing, and the ones that do not
    for text, want in [("Yes.", "yes"), ("Yeah sure, go ahead", "yes"), ("Okay", "yes"), ("I'm free, tell me", "yes"), ("Haan bolo", "yes"),
                       ("Yes, I have two minutes", "yes"), ("Hello?", "greet"), ("Hi", "greet"), ("Hello who is this", "yes"),
                       ("No, I'm busy", "other"), ("Not now, call me later", "other"), ("Who is this?", "yes"), ("What is it about?", "yes"),
                       ("Yes what happened? Who is this?", "yes"), ("Who is this? I'm busy", "other"), ("Who is this? Wrong number", "other"),
                       ("Hmm what", "other"),
                       ("Yes but I'm driving", "other"), ("", "other"), ("Sure what do you want to talk about today then", "other")]:
        assert callagent.classify(text) == want, (text, callagent.classify(text), want)
    print("ok   classify: yes, hello, and everything else (busy, who, questions) goes to the model")
    for text, want, wantq in [("Yes baby.", "deliver", "deliver"), ("What, me, Daddy?", "deliver", "deliver"), ("Hello?", "hello", "hello"),
                              ("Kaun?", "deliver", "deliver"), ("Hmm, what?", "deliver", "deliver"), ("He's not here, I'm his wife", "deliver", "deliver"),
                              ("No", "quick", "model"), ("I'm driving, call me later", "quick", "model"), ("Hold on, let me step out", "wait", "wait"),
                              ("Stop calling me", "model", "model"), ("Sorry, wrong number", "model", "model")]:
        assert callagent.before_message(text, False) == want and callagent.before_message(text, True) == wantq, (text, want, wantq)
    print("ok   before the message: anything but a refusal, a wrong number or a busy person gets it (the contacts are trusted)")

    # --- busy: the message is given in short all the same, and the call ends (2026-12-09: "don't cut the call until the
    # request is processed"); with questions to ask, the model ends it as not free and it waits for a call back
    f = Fake(heard=["Sorry, I'm in a meeting, call me tomorrow"], compose="Alex Morgan says he will be late for the five o'clock meeting. Bye!")
    a = CallAgent(f, Line().send, b); run = asyncio.ensure_future(a.run())
    await asyncio.sleep(1.2); await say(a)
    r = await asyncio.wait_for(run, 8)
    assert r["outcome"] == "delivered" and r["delivered"] and r["quick"] and f.prompts == [], r
    assert f.spoken[1] == "No problem, I'll be quick." and "five o'clock meeting" in " ".join(f.spoken), f.spoken
    assert report(b, r).startswith("Rahul was busy, so I gave your message in short.")
    f = Fake(heard=["Sorry, I'm in a meeting, call me tomorrow"],
             model=[[("text", "No problem, I'll let him know. Goodbye."), tool("not_free", "In a meeting, call tomorrow.")]])
    a = CallAgent(f, Line().send, qbrief()); run = asyncio.ensure_future(a.run())
    await asyncio.sleep(1.2); await say(a)
    r = await asyncio.wait_for(run, 8)
    assert r["outcome"] == "not_free" and not r["delivered"]
    assert "busy" in report(qbrief(), r) and "if they call back" in report(qbrief(), r)
    print("ok   busy: a message is still given in short and the call ends; questions to ask: not free, kept for a callback")

    # --- an answering machine: nothing said at all after the opening, ended at once
    f = Fake(heard=["Please leave a message after the beep"])
    a = CallAgent(f, Line().send, b); run = asyncio.ensure_future(a.run())
    await asyncio.sleep(1.2); await say(a)
    r = await asyncio.wait_for(run, 6)
    assert r["outcome"] == "voicemail" and r["reason"] == "voicemail" and f.prompts == [], (r, f.prompts)
    assert f.spoken == ["Hello Rahul! Are you free for two minutes?"], "no message left on a machine"
    assert "voicemail" in report(b, r)
    print("ok   voicemail: recognised, the message is not left on it")

    # --- silence: "are you still there?", then it hangs up
    f = Fake()
    a = CallAgent(f, Line().send, b, idle_s=0.8); run = asyncio.ensure_future(a.run())
    r = await asyncio.wait_for(run, 8)
    assert r["outcome"] == "no_response" and r["left_anyway"] and "Hello? Are you still there?" in f.spoken, (r, f.spoken)
    assert f.spoken[f.spoken.index("Hello? Are you still there?") + 1].startswith("In case you can hear me"), f.spoken
    assert "said your message anyway" in report(b, r)
    f = Fake(heard=["Yes"])                                    # the message heard, then nothing: delivered, a goodbye
    a = CallAgent(f, Line().send, b, idle_s=0.8); run = asyncio.ensure_future(a.run())
    await asyncio.sleep(1.0); await say(a)
    r = await asyncio.wait_for(run, 10)
    assert r["outcome"] == "delivered" and r["delivered"] and f.spoken[-1] == "Okay, I'll let Alex know. Goodbye!", (r, f.spoken)
    print("ok   silence: asks once, says the message anyway if it was not yet, says goodbye, then ends")

    # --- the person talks over it: the voice is cut
    f = Fake(heard=["Hello?"], model=[[("text", "Hi.")]])
    line = Line(); a = CallAgent(f, line.send, b)
    f.speak = (lambda orig: (lambda text: orig(text)))(f.speak)
    run = asyncio.ensure_future(a.run())
    await until(lambda: len(line.out) > 0, 3, "its opening on the line")
    cut = a.playout.clear
    before = len(a.playout.buf)
    for _ in range(12): a.on_mic(LOUD); await asyncio.sleep(0.02)
    assert a.playout.paused or not a.playout.playing(), "held while they start talking"
    for _ in range(18): a.on_mic(LOUD); await asyncio.sleep(0.02)
    assert len(a.playout.buf) == 0 and not a.playout.paused, "barge-in cut what was queued"
    a.finish("remote"); r = await asyncio.wait_for(run, 3)
    print("ok   barge-in: the person's voice holds what is being said, and cuts it once it is clearly speech")

    # --- hung up on mid-call: what was heard is the summary, outcome other
    f = Fake(heard=["I can't talk long, he knows where the keys are"], model=[[("text", "I'll pass that on.")]])
    a = CallAgent(f, Line().send, b); run = asyncio.ensure_future(a.run())
    await asyncio.sleep(1.0); await say(a)
    await asyncio.sleep(0.5); a.finish("remote")
    r = await asyncio.wait_for(run, 3)
    assert r["outcome"] == "other" and "keys" in r["summary"] and r["reason"] == "remote", r
    print("ok   cut short by the other side: outcome other, what was heard kept")

    # --- a model that ends without a goodbye: one is said
    f = Fake(heard=["Yes", "Fine, bye"], model=[[tool("delivered", "nothing")]])
    a = CallAgent(f, Line().send, b); run = asyncio.ensure_future(a.run())
    await asyncio.sleep(1.0); await say(a)
    await until(lambda: len(f.spoken) >= 4, 5, "the message"); await asyncio.sleep(3.5); await say(a)
    r = await asyncio.wait_for(run, 8)
    assert r["outcome"] == "delivered" and f.spoken[-1] == callagent.BYE_FALLBACK, f.spoken
    assert report(b, r) == "I delivered your message to Rahul. They had nothing to add."
    print("ok   a finish without a goodbye: one is said, never a silent hang-up")

    # --- the longest a call goes
    f = Fake()
    a = CallAgent(f, Line().send, b, max_s=1.2, idle_s=99); run = asyncio.ensure_future(a.run())
    r = await asyncio.wait_for(run, 8)
    assert r["reason"] == "time" and any("have to go" in x for x in f.spoken) and r["left_anyway"], (r, f.spoken)
    assert any("five o'clock" in x for x in f.spoken[1:]), "the message, before the goodbye"
    print("ok   the time limit: the message if it was not yet given, and a polite goodbye")

    # --- a call to the user that the assistant answered: what it is about, a message, the end only after a goodbye
    sb = Brief(name="Rahul Sharma", number="+919000000001", mode="screen", known=True)
    assert opening(sb) == "Hello Rahul! This is Echo, AI calling assistant. How can I help you?"
    ub = Brief(name="", number="+919812345678", mode="screen", known=False)
    assert opening(ub) == "Hello! This is Echo, AI calling assistant. How can I help you?" and "Alex" not in opening(ub)
    assert "not in Alex's contacts" in system_prompt(ub) and "unless the caller asks about him" in system_prompt(sb)
    assert "Lex" in system_prompt(sb) and "Al" in system_prompt(sb), "callers may call him Lex or Al"
    assert "do not ask who they are" in system_prompt(sb) and "speak as a woman" in system_prompt(sb) and "112" in system_prompt(sb)
    from agents.callagent.respond import english
    for bb in (sb, ub, b):
        assert "only English" in system_prompt(bb) and "Hindi" in system_prompt(bb), "English only, whatever they speak"
    assert english("So you are making tea, right?") and not english("हाँ, मैं समझ सकती हूँ") and not english("میں چائے")
    f = Fake(heard=["Tell him the meeting moved to six", "No, that's all, bye"],
             model=[[("text", "Got it. Bye!"), tool("message", "The meeting moved to six.", caller="Rahul")],
                    [("text", "Got it: the meeting moved to six. Anything else?")],
                    [("text", "Thanks Rahul, bye!"), tool("message", "The meeting moved to six.", caller="Rahul")]])
    a = CallAgent(f, Line().send, sb); run = asyncio.ensure_future(a.run())
    await until(lambda: f.spoken, 3, "the opening")
    await asyncio.sleep(0.8); await say(a)
    await until(lambda: len(f.prompts) >= 2, 5, "a finish before a goodbye is refused")
    assert any(m.get("role") == "tool" and "have not finished" in m["content"] for m in f.prompts[1])
    await asyncio.sleep(1.0); assert not run.done(), "the call goes on until they are done"
    await say(a)
    r = await asyncio.wait_for(run, 8)
    assert r["outcome"] == "message" and r["summary"] == "The meeting moved to six." and f.tools[0] == ["finish_call"], (r, f.tools)
    assert report(sb, r) == "Rahul called. The meeting moved to six.", report(sb, r)
    print("ok   a call answered for the user: greets a contact by name, takes the message, ends only after their goodbye")

    # --- an emergency: hold, the user asked at once (not left to the model), he takes the call: the agent leaves the line
    import agents.callagent.dialogue as dlg
    dlg.HOLD_EVERY_S = 0.3
    asked = []
    async def takes_it(info):
        asked.append(info); await asyncio.sleep(2.6); return {"decision": "connect"}
    f = Fake(heard=["This is Ravi, there's been an accident, I need Alex now", "Okay, I'm waiting"])
    a = CallAgent(f, Line().send, ub, on_intercom=takes_it); run = asyncio.ensure_future(a.run())
    await asyncio.sleep(1.0); await say(a)
    await until(lambda: asked, 5, "the intercom")
    assert asked[0]["urgent"] and "accident" in asked[0]["said"] and f.prompts == [], (asked, f.prompts)
    assert "Please hold on, let me get him right away." in f.spoken
    await asyncio.sleep(0.1); await say(a, 0.3)                       # they talk while holding: heard, not answered
    r = await asyncio.wait_for(run, 8)
    assert r["outcome"] == "connected" and r["reason"] == "connected" and a.connected and f.prompts == [], r
    assert any(x in f.spoken for x in ("Thanks for holding, I'm still checking.", "Still checking, please stay on the line.")), f.spoken
    assert f.spoken[-1] == "Thank you for holding. I'm putting you through to him now.", f.spoken
    assert any(x["who"] == "them" and "waiting" in x["text"] for x in r["transcript"]) and report(ub, r) == ""
    print("ok   an emergency: on hold at once, hears that we are still checking, the user takes it, the agent leaves the line")

    # --- "can I talk to him?": the model asks for the intercom; the user answers with a message, which is passed on
    async def says(info):
        asked.append(info); return {"decision": "message", "text": "tell him I'll call back in ten minutes"}
    asked.clear()
    f = Fake(heard=["Can I talk to Alex please?", "Okay thanks, bye"],
             model=[[("text", "Sure, please hold on while I check if he's available."), intercom("Rahul", "Rahul wants to talk to you")],
                    [("text", "Bye Rahul!"), tool("no_message", "nothing", caller="Rahul")]])
    a = CallAgent(f, Line().send, sb, on_intercom=says); run = asyncio.ensure_future(a.run())
    await asyncio.sleep(1.0); await say(a)
    await until(lambda: any("call you back in ten minutes" in x for x in f.spoken), 6, "the user's words passed on")
    assert f.tools[0] == ["finish_call", "intercom"] and asked[0]["reason"] == "Rahul wants to talk to you", (f.tools, asked)
    assert "Thank you for holding." in f.spoken and not a.holding
    await asyncio.sleep(0.5); await say(a)
    r = await asyncio.wait_for(run, 8)
    assert r["owner"] == [{"decision": "message", "text": "tell him I'll call back in ten minutes"}], r["owner"]
    assert "intercom" not in f.tools[-1], "once he answered he is not asked again"
    assert report(sb, r) == "Rahul called, and left no message. I told them what you said: I'll call back in ten minutes.", report(sb, r)
    print("ok   'can I talk to him?': hold, the user's answer passed on in his words, not asked twice, reported")

    # --- someone the user does not know, with nothing urgent, is not put to him
    asked.clear()
    f = Fake(heard=["Hi, I'm calling from XYZ bank about a credit card offer, can I speak to Alex?"],
             model=[[("text", "Please hold on."), intercom("XYZ bank", "a credit card offer")],
                    [("text", "He's not available. Can I take a message?")]])
    a = CallAgent(f, Line().send, ub, on_intercom=says); run = asyncio.ensure_future(a.run())
    await asyncio.sleep(1.0); await say(a)
    await until(lambda: len(f.prompts) >= 2, 5, "the model told no")
    assert any(m.get("role") == "tool" and "only takes urgent calls" in m["content"] for m in f.prompts[1]) and not asked
    a.finish("remote"); await asyncio.wait_for(run, 3)
    print("ok   an unknown caller with nothing urgent is not put to the user: a message instead")
    print("PASS")


asyncio.run(main())
