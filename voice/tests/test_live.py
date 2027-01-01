#!/usr/bin/env python3
"""voice/live.py against stand-ins: no network, no Echo, no keys.  Run: .venv/bin/python tests/test_live.py [name]
Each test builds a session on fake services and plays the Echo's part (microphone frames in, audio frames out)."""
import asyncio
import json
import math
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from voice import live
from voice.live import IN_FRAME, OUT_RATE, LiveSession, Playout, Splitter, Vad, live_phrase, task_phrase
from productivity.tasks import Tasks
from memory.facts import Memory

SPEECH = b"".join(int(6000 * math.sin(i * 0.3)).to_bytes(2, "little", signed=True) for i in range(IN_FRAME // 2))
QUIET = b"".join(int(20 * math.sin(i * 0.7)).to_bytes(2, "little", signed=True) for i in range(IN_FRAME // 2))
ECHO = b"".join(int(900 * math.sin(i * 0.3)).to_bytes(2, "little", signed=True) for i in range(IN_FRAME // 2))   # leftovers


def tone(secs):
    n = int(OUT_RATE * secs)
    return b"".join(int(3000 * math.sin(i * 0.2)).to_bytes(2, "little", signed=True) for i in range(n))


class Fake:
    """Services.  `heard` is what speech to text will say, in order; `script` answers the model."""

    def __init__(self):
        self.heard, self.spoken, self.prompts, self.briefs = [], [], [], []
        self.brief_secs, self.search_done_at = 0.6, None
        self.speech_secs = lambda text: 0.05 * len(text)
        self.silent_end = False
        self.silent_tool = False                       # the model calls search without a word first (gpt-oss does)

    async def transcribe(self, pcm):
        return self.heard.pop(0) if self.heard else ""

    async def speak(self, text):
        self.spoken.append(text)
        return tone(self.speech_secs(text))

    async def llm_stream(self, messages, tools):
        self.prompts.append(messages)
        last = messages[-1]
        text, call = "", None
        if last["role"] == "tool":
            text = "Got it." if "saved" in last["content"] else ""
        else:
            c = last["content"].lower()
            if c.startswith("[search result"):
                text = "The Reds won two to one."
            elif "who won" in c:
                text, call = ("" if self.silent_tool else "Let me check that for you. "), ("search", {"query": "who won"})
            elif "what time" in c:
                text = "It is about noon."
            elif "my name is" in c:
                call = ("remember", {"fact": "The user's name is Sam"})
            elif "tell me a story" in c:
                text = " ".join(f"This is sentence number {i} of a rather long story." for i in range(12))
            elif "end it" in c:
                text, call = ("" if self.silent_end else "Okay, goodbye! "), ("end_conversation", {})
            else:
                text = "Sure thing."
        for i in range(0, len(text), 12):
            yield "text", text[i:i + 12]
            await asyncio.sleep(0)
        if call:
            yield "tool", {"id": f"c{len(self.prompts)}", "name": call[0], "arguments": json.dumps(call[1])}

    async def brief(self, query):
        self.briefs.append(query)
        await asyncio.sleep(self.brief_secs)
        self.search_done_at = time.monotonic()
        return "The Reds beat the Blues two to one."

    async def summarise(self, transcript):
        return "They talked about the match."


class Rig:
    def __init__(self, fake=None, **kw):
        self.fake = fake or Fake()
        self.tmp = tempfile.mkdtemp()
        self.mem = Memory(os.path.join(self.tmp, "m.db"))
        self.sent, self.stopped = [], False
        kw.setdefault("mic_wait_s", 60)
        self.s = LiveSession(self.fake, self.mem, self.send, self.stop, name="Echo", **kw)
        self.task = None

    async def send(self, b):
        self.sent.append((time.monotonic(), b))

    async def stop(self):
        self.stopped = True

    def start(self, greeting=None):
        self.task = asyncio.ensure_future(self.s.run(greeting))

    async def user(self, text, speech_ms=800):
        """The user says text: speech frames, then the silence that ends the utterance."""
        self.fake.heard.append(text)
        for _ in range(speech_ms // 20):
            self.s.on_mic(SPEECH); await asyncio.sleep(0)
        for _ in range(900 // 20):
            self.s.on_mic(QUIET); await asyncio.sleep(0)

    async def wait(self, cond, secs=3.0):
        end = time.monotonic() + secs
        while not cond():
            if time.monotonic() > end:
                raise AssertionError("timed out waiting for condition")
            self.s.on_mic(QUIET)
            await asyncio.sleep(0.02)

    def speech_frames(self, since=0.0):
        return [t for t, b in self.sent if t >= since and any(b)]

    async def close(self):
        self.s.finish("test")
        await asyncio.wait_for(self.task, 3)


# --- units ---------------------------------------------------------------------------------------------------------
async def t_vad():
    v = Vad()
    ev = []
    for _ in range(10):
        ev += v.feed(QUIET, False)
    assert ev == [], ev
    for _ in range(30):
        ev += v.feed(SPEECH, False)
    assert ev == [("start",)], ev
    for _ in range(40):
        ev += v.feed(QUIET, False)
    kinds = [e[0] for e in ev]
    assert kinds == ["start", "utterance"], kinds
    # utterance includes the pre-roll and the speech: more than the speech alone
    assert len(ev[1][1]) >= 30 * IN_FRAME, len(ev[1][1])


async def t_vad_playing():
    v = Vad()
    for _ in range(10):
        v.feed(QUIET, False)
    ev = []
    for _ in range(100):                                   # the Echo's own reply leaking back: never a barge-in
        ev += v.feed(ECHO, True)
    assert ev == [], "echo residue counted as speech while playing"
    for _ in range(4):                                     # too short a burst
        ev += v.feed(SPEECH, True)
    for _ in range(3):
        ev += v.feed(QUIET, True)
    assert ev == [], ev
    for _ in range(10):
        ev += v.feed(SPEECH, True)
    assert ev == [("start",)], "a person talking over the reply must cut it"


async def t_splitter():
    s = Splitter()
    out = []
    for tok in ["Hello the", "re. How are", " you doing today? I am", " fine"]:
        out += s.feed(tok)
    out += s.flush()
    assert out == ["Hello there.", "How are you doing today?", "I am fine"], out
    s = Splitter()
    assert s.feed("Ok. ") == [] and s.flush() == ["Ok."]           # a fragment waits for its neighbour
    assert Splitter().feed("**Bold** see https://x.io/a now. ") == ["Bold see now."]
    assert live.clean("Mark\u202fCarney is PM.【1†L4-L9】") == "Mark Carney is PM."


async def t_playout():
    sent = []

    async def w(b): sent.append((time.monotonic(), b))
    p = Playout(w)
    task = asyncio.ensure_future(p.run())
    await asyncio.sleep(0.5)
    assert not any(any(b) for _, b in sent), "silence only while there is nothing to say"
    n0 = len(sent)
    assert 20 <= n0 <= 34, f"{n0} frames in 0.5 s: paced at 20 ms plus the 120 ms lead"
    p.put(tone(2.0))
    await asyncio.sleep(0.3)
    assert p.playing()
    dropped = p.clear()
    assert dropped > 30000, dropped                       # most of the 2 s was still here, not in the Echo's queue
    assert 0 < len([1 for _, b in sent if any(b)]) <= 20, "no more than ~0.3 s was sent ahead"
    await asyncio.sleep(0.5)
    assert not p.playing()
    task.cancel()


# --- sessions ------------------------------------------------------------------------------------------------------
async def t_chat():
    r = Rig(); r.start()
    await r.user("what time is it")
    await r.wait(lambda: r.speech_frames())
    assert r.fake.spoken == ["It is about noon."], r.fake.spoken
    assert [m["role"] for m in r.s.hist][-2:] == ["user", "assistant"]
    await r.close()
    assert r.stopped and r.s.reason == "test"


async def t_search_does_not_hold_speech():
    r = Rig(); r.start()
    t0 = time.monotonic()
    await r.user("who won the match")
    await r.wait(lambda: r.speech_frames())
    first = r.speech_frames()[0]
    assert r.fake.search_done_at is None, "the search was still running when the first words were said"
    assert r.fake.spoken[0].startswith("Let me check"), r.fake.spoken
    # the user keeps talking while it runs: answered at once, not queued behind the search
    await r.wait(lambda: not r.s.playout.playing())
    await r.user("what time is it")
    await r.wait(lambda: "It is about noon." in r.fake.spoken)
    await r.wait(lambda: any("Reds won" in s for s in r.fake.spoken), 5)
    assert r.fake.briefs == ["who won"]
    assert r.fake.search_done_at is not None and r.speech_frames()[-1] > r.fake.search_done_at, \
        "the result is spoken after the search finishes"
    # history stays well formed: every tool call answered
    ids = {tc["id"] for m in r.s.hist if m.get("tool_calls") for tc in m["tool_calls"]}
    assert ids == {m["tool_call_id"] for m in r.s.hist if m["role"] == "tool"}
    await r.close()


async def t_silent_search_gets_an_ack():
    f = Fake(); f.silent_tool = True
    r = Rig(f); r.start()
    await r.user("who won the match")
    await r.wait(lambda: r.speech_frames())
    assert f.spoken and f.spoken[0] in live.ACKS, f.spoken
    assert f.search_done_at is None, "the ack came before the search finished"
    assert len(f.prompts) == 1, "one model call before the result: no second round just for an acknowledgement"
    await r.wait(lambda: any("Reds won" in s for s in f.spoken), 5)
    ids = {tc["id"] for m in r.s.hist if m.get("tool_calls") for tc in m["tool_calls"]}
    assert ids == {m["tool_call_id"] for m in r.s.hist if m["role"] == "tool"}
    await r.close()


async def t_barge_in():
    r = Rig(); r.start()
    await r.user("tell me a story")
    await r.wait(lambda: r.speech_frames())
    await asyncio.sleep(0.3)
    assert r.s.playout.playing()
    at = time.monotonic()
    for _ in range(12):                                    # a person talks over it
        r.s.on_mic(SPEECH); await asyncio.sleep(0.02)
    assert not r.s.playout.buf, "the reply's queue was emptied"
    n = len(r.speech_frames(at))
    for _ in range(10):                                    # ... and goes on, long enough to be an utterance
        r.s.on_mic(SPEECH); await asyncio.sleep(0.02)
    await asyncio.sleep(0.5)
    assert len(r.speech_frames(at)) - n <= 1, "no speech sent after the cut"
    assert r.s.resp.cancelled() or r.s.resp.done()
    # the history keeps what was said before the cut, and the conversation goes on
    assert r.s.hist[-1]["role"] == "assistant" and "sentence number" in r.s.hist[-1]["content"]
    r.fake.heard.append("what time is it")
    for _ in range(40):
        r.s.on_mic(QUIET); await asyncio.sleep(0)
    await r.wait(lambda: "It is about noon." in r.fake.spoken)
    await r.close()


async def t_stop_words():
    r = Rig(); r.start()
    await r.user("tell me a story")
    await r.wait(lambda: r.speech_frames())
    await asyncio.sleep(0.2)
    r.fake.heard.append("stop")                            # "stop" that cut a reply: only that, still live
    for _ in range(22):
        r.s.on_mic(SPEECH); await asyncio.sleep(0.02)
    for _ in range(45):
        r.s.on_mic(QUIET); await asyncio.sleep(0)
    await asyncio.sleep(0.3)
    assert r.s.reason == "" and not r.task.done()
    await r.wait(lambda: r.s.playout.playing() is False)
    await r.user("stop")                                    # "stop" in quiet: the end
    await asyncio.wait_for(r.task, 5)
    assert r.s.reason == "user" and r.stopped


async def t_end_phrase():
    r = Rig(); r.start()
    await r.user("okay that's all")
    await asyncio.wait_for(r.task, 5)
    assert r.s.reason == "user" and r.stopped
    assert r.fake.prompts == [], "no model call for a plain goodbye"
    assert r.speech_frames(), "a goodbye was said"


async def t_end_by_model():
    r = Rig(); r.start()
    await r.user("please end it")
    await asyncio.wait_for(r.task, 5)
    assert r.s.reason == "model" and r.stopped
    assert r.fake.spoken[0].startswith("Okay, goodbye"), r.fake.spoken
    f = Fake(); f.silent_end = True                       # the model ends it with no goodbye of its own: one is said
    r = Rig(f); r.start()
    await r.user("please end it")
    await asyncio.wait_for(r.task, 5)
    assert r.s.reason == "model" and f.spoken and f.spoken[0] in live.BYES, f.spoken


async def t_idle_and_no_mic():
    r = Rig(idle_s=0.6); r.start()
    await r.user("what time is it")
    await asyncio.wait_for(r.task, 6)
    assert r.s.reason == "idle", r.s.reason
    r2 = Rig(mic_wait_s=0.5); r2.start()                   # a hassmic without -D: no microphone at all
    await asyncio.wait_for(r2.task, 3)
    assert r2.s.reason == "no-mic" and r2.stopped and r2.fake.spoken and "duplex" in r2.fake.spoken[0]


async def t_memory():
    r = Rig(); r.start()
    await r.user("my name is Sam")
    await r.wait(lambda: r.mem.facts())
    assert r.mem.facts() == ["The user's name is Sam"]
    await r.wait(lambda: "Got it." in r.fake.spoken)
    await r.user("what time is it")
    await r.wait(lambda: "It is about noon." in r.fake.spoken)
    await r.close()
    await asyncio.sleep(0.3)                                # the summary is written after the run has ended
    # a new session, same file: the model's prompt carries the fact and the last conversation
    fake2 = Fake()
    s2 = LiveSession(fake2, r.mem, r.send, r.stop, mic_wait_s=60)
    t = asyncio.ensure_future(s2.run())
    r2 = Rig.__new__(Rig); r2.s, r2.fake = s2, fake2
    await Rig.user(r2, "what time is it")
    await asyncio.sleep(0.3)
    system = fake2.prompts[0][0]["content"]
    assert "The user's name is Sam" in system and "talked about the match" in system, system
    assert r.mem.recall("what was my name")[0] == "Fact: The user's name is Sam", r.mem.recall("what was my name")
    assert any("my name is Sam" in x for x in r.mem.recall("name Sam"))
    assert r.mem.forget("name is Sam") == 1 and r.mem.facts() == []
    s2.finish("test"); await asyncio.wait_for(t, 3)


class TaskFake(Fake):
    """A model that only does tasks: each request is one tool call, each tool result read back as the reply"""
    CALLS = {"add call sam": ("add_task", {"text": "Call Sam", "due": "tomorrow", "time": "4 pm", "person": "Sam"}),
             "add the budget": ("add_task", {"text": "Send the budget"}),
             "add budget review": ("add_task", {"text": "Budget review"}),
             "budget is done": ("complete_task", {"which": "budget"}),
             "the review is done": ("complete_task", {"which": "budget review"}),
             "move sam to friday": ("update_task", {"which": "sam", "due": "friday"}),
             "what's left": ("list_tasks", {"which": "today"}),
             "note the door code": ("add_note", {"text": "door code 4512", "about": "office"})}

    async def llm_stream(self, messages, tools):
        self.prompts.append(messages)
        self.tools = [t["function"]["name"] for t in tools]
        last = messages[-1]
        if last["role"] == "tool":
            self.results.append(last["content"])
            yield "text", "Okay."
            return
        call = self.CALLS.get(last["content"].lower().strip(" ."))
        if call:
            yield "tool", {"id": f"c{len(self.prompts)}", "name": call[0], "arguments": json.dumps(call[1])}
        else:
            yield "text", "Sure."


async def t_tasks():
    """The to-do list by voice: add (with a day and a time), ambiguous matches asked about, done, moved, listed, notes"""
    fake = TaskFake(); fake.results = []
    r = Rig(fake)
    r.s.tasks = tasks = Tasks(r.mem)
    r.s.focus = "tasks"
    r.start()
    async def say(text, n):
        await r.user(text)
        await r.wait(lambda: len(fake.results) >= n)
    await say("add call sam", 1)
    assert fake.results[0].startswith("added: [1] Call Sam, tomorrow at 4 pm, with Sam"), fake.results
    assert "add_task" in fake.tools and "complete_task" in fake.tools
    system = fake.prompts[0][0]["content"]
    assert "to-do list" in system and "about their tasks for today" in system and "Tasks: nothing open today." in system
    await say("add the budget", 2); await say("add budget review", 3)
    await say("budget is done", 4)
    assert fake.results[3].startswith("several match, ask which one:") and "Budget review" in fake.results[3], fake.results[3]
    await say("the review is done", 5)
    assert fake.results[4] == "done: Budget review. 1 left today.", fake.results[4]
    await say("move sam to friday", 6)
    assert "Friday" in fake.results[5] or "Fri" in fake.results[5], fake.results[5]
    await say("what's left", 7)
    assert fake.results[6] == "[2] Send the budget", fake.results[6]
    await say("note the door code", 8)
    assert fake.results[7] == "noted" and any("door code 4512" in f and "about office" in f for f in r.mem.facts())
    assert "[2] Send the budget" in fake.prompts[-1][0]["content"], "today's tasks are in the prompt"
    await r.close()


async def t_no_tasks_no_tools():
    fake = TaskFake(); fake.results = []
    r = Rig(fake); r.start()
    await r.user("hello")
    await r.wait(lambda: fake.prompts)
    assert "add_task" not in fake.tools and "to-do list" not in fake.prompts[0][0]["content"]
    await r.close()


async def t_phrases():
    for s in ("let's talk what to do", "What's the status?", "what to do buddy", "What's pending", "plan my day",
              "what are my tasks", "my to-do list", "what's on today", "what's left", "what should I do today",
              "Hey Jarvis, what's the plan"):
        assert task_phrase(s), s
    for s in ("let's talk", "play some music", "what time is it", "set a timer for ten minutes", "what's the weather"):
        assert not task_phrase(s), s
    assert live_phrase("let's talk") and live_phrase("Alexa, live mode") and live_phrase("start live mode")
    assert not live_phrase("what is the weather like when we talk about it later this evening please")
    assert not live_phrase("play some music")


TESTS = {k[2:]: v for k, v in sorted(globals().items()) if k.startswith("t_")}


async def main():
    if os.environ.get("LOG"):
        import logging; logging.basicConfig(level=logging.DEBUG, format="%(relativeCreated)6d %(name)s %(message)s")
    names = sys.argv[1:] or list(TESTS)
    bad = 0
    for n in names:
        t = time.monotonic()
        try:
            await asyncio.wait_for(TESTS[n](), 30)
            print(f"ok   {n} ({time.monotonic() - t:.1f}s)")
        except BaseException as e:
            bad += 1
            import traceback
            print(f"FAIL {n}: {type(e).__name__}: {e}")
            traceback.print_exc()
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    asyncio.run(main())
