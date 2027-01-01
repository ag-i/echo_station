#!/usr/bin/env python3
"""Turn-taking on calls: Smart Turn v3 (voice/smart_turn.py), the turn detector that sends speech in pieces
(voice/turns.py), and talking over the call agent (held, then dropped or resumed).
Run: .venv/bin/python tests/test_turns.py"""
import asyncio, math, os, sys, time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from voice.live import IN_FRAME, OUT_RATE
from voice import smart_turn
from voice.smart_turn import SmartTurn
from voice.turns import Turn, TurnTaker
from callagent import Brief, CallAgent

LOUD = b"".join(int(6000 * math.sin(i * 0.3)).to_bytes(2, "little", signed=True) for i in range(IN_FRAME // 2))
QUIET = b"".join(int(8 * math.sin(i * 0.7)).to_bytes(2, "little", signed=True) for i in range(IN_FRAME // 2))


def golden_signal() -> bytes:
    """2 s of a voiced sweep and 200 ms of silence; its reference values were computed with transformers'
    WhisperFeatureExtractor(chunk_length=8) and the same ONNX model (2026-12-09)"""
    t = np.arange(int(2.0 * 16000)) / 16000
    ph = 2 * np.pi * np.cumsum(120 + 50 * t) / 16000
    x = sum(np.sin(k * ph) / k for k in range(1, 8)) * (0.3 + 0.7 * np.abs(np.sin(np.pi * t * 1.5)))
    x = np.concatenate([x, np.zeros(3200)])
    return (x / np.abs(x).max() * 9000).astype("<i2").tobytes()


# transformers 2026 WhisperFeatureExtractor(chunk_length=8) on golden_signal(), and the model's answer to it
REF = {"p": 0.007809102535247803, "fsum": -2822.750732421875, "f10_700": 1.4398951530456543, "f40_790": -0.1979973316192627}


class FakeModel:
    """Smart Turn stand-in: answers from a list (the last one repeats), optionally slowly"""
    def __init__(self, answers, delay=0.0):
        self.answers, self.delay, self.calls = list(answers), delay, []
    def predict(self, pcm):
        self.calls.append(len(pcm))
        if self.delay:
            time.sleep(self.delay)
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


class Stt:
    """Speech-to-text stand-in: piece n is heard as words[n]; records when each piece was sent"""
    def __init__(self, words=("one", "two", "three", "four"), delay=0.05):
        self.words, self.delay, self.sent = list(words), delay, []
    async def transcribe(self, pcm):
        n = len(self.sent)
        self.sent.append((time.monotonic(), len(pcm)))
        await asyncio.sleep(self.delay)
        return self.words[n]


async def feed(tt, frames, kind):
    for _ in range(frames):
        tt.feed(LOUD if kind == "loud" else QUIET, False)
        await asyncio.sleep(0.002)                     # let Smart Turn's checks (threads) come back


def taker(model, stt, **kw):
    events = []
    tt = TurnTaker(events.append, stt.transcribe, model, **kw)
    return tt, events


async def turns_tests():
    # --- Smart Turn itself: the features against transformers' own, then the model's answer
    ref = REF
    assert smart_turn.mel_filters().shape == (201, 80)
    feats = smart_turn.features(smart_turn.prepare(golden_signal()))
    assert feats.shape == (1, 80, 800), feats.shape
    assert abs(float(feats.sum()) - ref["fsum"]) < 0.05, (float(feats.sum()), ref["fsum"])
    assert abs(float(feats[0, 10, 700]) - ref["f10_700"]) < 1e-4 and abs(float(feats[0, 40, 790]) - ref["f40_790"]) < 1e-4
    st = SmartTurn.load()
    assert st is not None, "models/smart-turn-v3.2-cpu.onnx did not load"
    p = st.predict(golden_signal())
    assert abs(p - ref["p"]) < 1e-3, (p, ref["p"])
    assert SmartTurn.load("off") is None and SmartTurn.load("/nonexistent.onnx") is None
    print(f"ok   smart turn: features match transformers' WhisperFeatureExtractor, same answer ({p:.4f}), "
          f"{st.last_ms:.0f} ms a check")

    # --- finished: the turn ends at the first short pause, not after a fixed silence
    m, stt = FakeModel([0.9]), Stt()
    tt, ev = taker(m, stt)
    await feed(tt, 60, "loud")                        # 1.2 s of speech
    assert ev == [("start",)], ev
    await feed(tt, 15, "quiet")                       # 300 ms of quiet
    turns = [e[1] for e in ev if e[0] == "turn"]
    assert len(turns) == 1 and turns[0].why == "model" and turns[0].p == 0.9, (ev, turns and turns[0].why)
    assert len(m.calls) == 1 and await turns[0].text() == "one" and len(stt.sent) == 1
    print("ok   finished (smart turn says so): the turn ends after 200 ms of quiet, its speech already sent")

    # --- not finished: asked again, then the turn ends after the longer wait
    m, stt = FakeModel([0.1]), Stt()
    tt, ev = taker(m, stt)
    await feed(tt, 60, "loud"); await feed(tt, 40, "quiet")       # 0.8 s of quiet: not yet
    assert not [e for e in ev if e[0] == "turn"] and len(m.calls) == 2, (ev, m.calls)
    await feed(tt, 15, "quiet")                       # past 1 s
    turns = [e[1] for e in ev if e[0] == "turn"]
    assert len(turns) == 1 and turns[0].why == "wait", ev
    assert len(stt.sent) == 1, "the piece went at the first pause, not again at the end"
    print("ok   not finished (\"I want to talk to...\"): asked at 200 and 600 ms, the turn ends at 1 s")

    # --- no model: the old fixed silence
    stt = Stt()
    tt, ev = taker(None, stt, chunked=False)
    await feed(tt, 40, "loud"); await feed(tt, 25, "quiet")
    assert not [e for e in ev if e[0] == "turn"]
    await feed(tt, 10, "quiet")
    turns = [e[1] for e in ev if e[0] == "turn"]
    assert len(turns) == 1 and turns[0].why == "silence" and len(stt.sent) == 1, ev
    print("ok   no model: the turn ends after 600 ms of quiet, one request for it (as before)")

    # --- in pieces: each stretch of speech goes at its pause, while they go on talking; the words join in order
    m, stt = FakeModel([0.2, 0.2, 0.95]), Stt(words=("I want to talk", "to Alex about", "the meeting"), delay=0.3)
    tt, ev = taker(m, stt)
    await feed(tt, 60, "loud"); await feed(tt, 12, "quiet")     # pause 1: not finished
    t1 = len(stt.sent)
    await feed(tt, 60, "loud"); await feed(tt, 12, "quiet")     # pause 2: not finished
    await feed(tt, 30, "loud"); await feed(tt, 15, "quiet")     # pause 3: finished
    turns = [e[1] for e in ev if e[0] == "turn"]
    assert t1 == 1 and len(turns) == 1 and len(turns[0].parts) == 3, (t1, ev)
    t0 = time.monotonic(); words = await turns[0].text()
    assert words == "I want to talk to Alex about the meeting", words
    assert time.monotonic() - t0 < 0.35, "the earlier pieces were back already"
    assert stt.sent[0][1] < stt.sent[1][1] + IN_FRAME * 20, "a piece is the speech since the last one, not all of it"
    print("ok   in pieces: sent at each pause while they talk, joined in order; at the end only the last is waited for")

    # --- a short stretch is kept for the next piece, not sent alone
    m, stt = FakeModel([0.2, 0.9]), Stt(words=("hello there",))
    tt, ev = taker(m, stt)
    await feed(tt, 25, "loud"); await feed(tt, 12, "quiet")     # 500 ms of speech: under CHUNK_MS
    assert not stt.sent
    await feed(tt, 20, "loud"); await feed(tt, 15, "quiet")
    turns = [e[1] for e in ev if e[0] == "turn"]
    assert len(turns) == 1 and len(stt.sent) == 1 and await turns[0].text() == "hello there"
    print("ok   a short stretch (\"hello\") waits for the next instead of going alone")

    # --- they go on talking while Smart Turn is still thinking: its "finished" is ignored
    m, stt = FakeModel([0.9], delay=0.15), Stt()
    tt, ev = taker(m, stt)
    await feed(tt, 60, "loud"); await feed(tt, 11, "quiet")
    tt.feed(LOUD, False)                              # talking again before the answer is back
    for _ in range(20):
        tt.feed(LOUD, False); await asyncio.sleep(0.01)
    assert not [e for e in ev if e[0] == "turn"], ev
    await feed(tt, 15, "quiet"); await asyncio.sleep(0.3); await feed(tt, 2, "quiet")
    turns = [e[1] for e in ev if e[0] == "turn"]
    assert len(turns) == 1, ev
    print("ok   talking again while the model thinks: the turn goes on, and ends at the next pause")

    # --- a knock: noise, nothing sent
    stt = Stt()
    tt, ev = taker(FakeModel([0.9]), stt)
    await feed(tt, 8, "loud"); await feed(tt, 40, "quiet")
    assert ev == [("start",), ("noise",)] and not stt.sent, ev
    print("ok   a knock: noise, nothing sent to speech-to-text")


# --- the call agent: talked over -------------------------------------------------------------------------------------
class Svc:
    def __init__(self, heard, model=(), stt_s=0.05):
        self.heard, self.model, self.spoken, self.prompts, self.stt_s = list(heard), list(model), [], [], stt_s
    async def transcribe(self, pcm):
        await asyncio.sleep(self.stt_s)
        return self.heard.pop(0) if self.heard else ""
    async def speak(self, text):
        self.spoken.append(text)
        return b"".join(int(3000 * math.sin(i * 0.2)).to_bytes(2, "little", signed=True) for i in range(int(OUT_RATE * 0.08 * len(text.split()))))
    async def llm_stream(self, messages, tools):
        self.prompts.append(messages)
        for ev in (self.model.pop(0) if self.model else [("text", "Okay.")]):
            yield ev


class Line:
    def __init__(self): self.out = bytearray()
    async def send(self, pcm): self.out += pcm


async def until(cond, secs, what):
    end = time.monotonic() + secs
    while not cond():
        assert time.monotonic() < end, f"timed out: {what}"
        await asyncio.sleep(0.02)


async def talk(a, loud_frames, quiet_frames=20):
    for _ in range(loud_frames):
        a.on_mic(LOUD); await asyncio.sleep(0.02)
    for _ in range(quiet_frames):
        a.on_mic(QUIET); await asyncio.sleep(0.02)


def brief():
    return Brief(name="Rahul Sharma", number="+919000000001", instruction="", mode="screen")


async def agent_tests():
    # --- "mm-hmm" over the greeting: the voice holds, then goes on from where it was; no answer to it
    svc = Svc(heard=["Mm-hmm."])
    a = CallAgent(svc, Line().send, brief(), turn_model=FakeModel([0.9]), chunked=True)
    run = asyncio.ensure_future(a.run())
    await until(lambda: len(a.playout.buf) > OUT_RATE, 3, "the greeting queued")
    await talk(a, 18, 0)                              # 360 ms over it
    assert a.playout.paused and a.barge, "held while they talk"
    held = len(a.playout.buf)
    await talk(a, 0, 20)                              # quiet: a short one
    assert not a.playout.paused and len(a.playout.buf) > 0.5 * held, "resumed with what was left (not dropped)"
    await asyncio.sleep(0.3)
    assert not svc.prompts and a.transcript[-1]["text"] == "Mm-hmm." and a.heard == 0, (svc.prompts, a.transcript)
    a.finish("remote"); await asyncio.wait_for(run, 3)
    print("ok   \"mm-hmm\" over the assistant: its voice holds, then carries on where it stopped; not answered")

    # --- talking over it for real: what it was saying is dropped at 500 ms, and they are answered
    svc = Svc(heard=["Sorry, who is this?"], model=[[("text", "This is Echo, Alex's assistant.")]])
    a = CallAgent(svc, Line().send, brief(), turn_model=FakeModel([0.9]), chunked=True)
    run = asyncio.ensure_future(a.run())
    await until(lambda: len(a.playout.buf) > OUT_RATE, 3, "the greeting queued")
    await talk(a, 30, 0)                              # 600 ms over it
    assert not a.barge and not a.playout.paused and len(a.playout.buf) == 0, "dropped"
    await talk(a, 0, 15)
    await until(lambda: svc.prompts, 3, "the model answers them")
    assert svc.prompts[-1][-1] == {"role": "user", "content": "Sorry, who is this?"}
    a.finish("remote"); await asyncio.wait_for(run, 3)
    print("ok   talking over it: dropped once it is clearly speech, and what they said is answered")

    # --- a short "no" over it: held, then stopped once the words are in, and answered
    svc = Svc(heard=["No."], model=[[("text", "Alright.")]])
    a = CallAgent(svc, Line().send, brief(), turn_model=FakeModel([0.9]), chunked=True)
    run = asyncio.ensure_future(a.run())
    await until(lambda: len(a.playout.buf) > OUT_RATE, 3, "the greeting queued")
    await talk(a, 15, 15)
    await until(lambda: svc.prompts, 3, "the model answers the no")
    assert "Alright." in svc.spoken
    a.finish("remote"); await asyncio.wait_for(run, 3)
    print("ok   a quick \"no\" over it: it stops once the word is heard, and answers")

    # --- a pause between sentences: the first is not answered over the second; one answer for both
    svc = Svc(heard=["Hi, this is Rahul.", "I wanted to talk about the meeting."], model=[[("text", "Sure Rahul.")]], stt_s=0.4)
    a = CallAgent(svc, Line().send, brief(), turn_model=FakeModel([0.9]), chunked=True)
    run = asyncio.ensure_future(a.run())
    await until(lambda: not a.playout.playing() and a.transcript, 8, "the greeting said")
    await talk(a, 40, 12)                             # "Hi, this is Rahul." and a short pause: Smart Turn says finished
    await talk(a, 50, 20)                             # ... and they go on
    await until(lambda: svc.prompts, 3, "an answer")
    await asyncio.sleep(0.5)
    users = [m["content"] for m in svc.prompts[0] if m["role"] == "user"]
    assert len(svc.prompts) == 1 and users[-2:] == ["Hi, this is Rahul.", "I wanted to talk about the meeting."], svc.prompts
    a.finish("remote"); await asyncio.wait_for(run, 3)
    print("ok   a pause between sentences: not answered over the next one; one answer to both")

    # --- ... and when what came next was nothing (a noise heard as no words): the first is answered after all
    svc = Svc(heard=["Hi, this is Rahul.", ""], model=[[("text", "Hello Rahul.")]], stt_s=0.4)
    a = CallAgent(svc, Line().send, brief(), turn_model=FakeModel([0.9]), chunked=True)
    run = asyncio.ensure_future(a.run())
    await until(lambda: not a.playout.playing() and a.transcript, 8, "the greeting said")
    await talk(a, 40, 12); await talk(a, 20, 20)
    await until(lambda: svc.prompts, 3, "the owed answer")
    assert [m["content"] for m in svc.prompts[0] if m["role"] == "user"][-1] == "Hi, this is Rahul."
    a.finish("remote"); await asyncio.wait_for(run, 3)
    print("ok   ... and if what followed had no words, the first is answered after all")

    # --- the answer is ready while they talk again: held, never spoken over them, dropped once it is clearly speech
    svc = Svc(heard=["Hello?", "Is Alex there?"], model=[[("text", "Hi! This is Echo, his assistant.")], [("text", "He is busy.")]],
              stt_s=0.3)
    a = CallAgent(svc, Line().send, brief(), turn_model=FakeModel([0.9]), chunked=True)
    run = asyncio.ensure_future(a.run())
    await until(lambda: not a.playout.playing() and a.transcript, 8, "the greeting said")
    await talk(a, 30, 12)                             # "Hello?" (answered...)
    for _ in range(4): a.on_mic(LOUD); await asyncio.sleep(0.02)   # ... they start again just as the answer is ready
    await until(lambda: any("his assistant" in x for x in svc.spoken), 3, "the first answer worded")
    await asyncio.sleep(0.1)
    sent_before = a.playout.paused and len(a.playout.buf) > 0
    await talk(a, 30, 20)
    assert sent_before, "the answer waited while they were talking"
    await until(lambda: len(svc.prompts) == 2, 3, "the second turn answered")
    a.finish("remote"); await asyncio.wait_for(run, 3)
    print("ok   an answer ready while they talk again: held, never over them")

    # --- a long message, then quiet: "are you still there?" only once they had time to answer (2026-12-09: it came the
    # moment an 18 s message ended, the quiet counted from their "yes" before it)
    svc = Svc(heard=[])
    a = CallAgent(svc, Line().send, brief(), idle_s=1.5)
    run = asyncio.ensure_future(a.run())
    await until(lambda: a.playout.playing(), 3, "the greeting")
    a.playout.put(bytes(OUT_RATE * 2 * 2))           # two more seconds of speech
    for _ in range(60):
        a.on_mic(QUIET); await asyncio.sleep(0.02)
        if not a.playout.playing():
            break
    ended = time.monotonic()
    await until(lambda: "Hello? Are you still there?" in svc.spoken, 4, "the prompt")
    assert time.monotonic() - ended >= 1.2, time.monotonic() - ended
    a.finish("remote"); await asyncio.wait_for(run, 3)
    print("ok   \"are you still there?\" counts the quiet from when it stopped talking, not from their last words")


def audio_tests():
    from communication.phone.audio import Rate
    t = np.arange(8000) / 8000
    x = (8000 * np.sin(2 * np.pi * 1000 * t)).astype("<i2").tobytes()
    r = Rate(8000, 16000)
    framed = b"".join(r(x[i:i + 320]) for i in range(0, len(x), 320))
    assert framed == Rate(8000, 16000)(x) and len(framed) == 2 * len(x), "20 ms frames join as one stream"
    a = np.frombuffer(framed, "<i2").astype(float)[400:]
    S = np.abs(np.fft.rfft(a * np.hanning(len(a)))) ** 2
    f = np.fft.rfftfreq(len(a), 1 / 16000)
    junk = 10 * np.log10(S[np.abs(f - 1000) > 30].sum() / S[np.abs(f - 1000) <= 30].sum())
    assert junk < -60, junk
    d = Rate(24000, 8000)
    y = b"".join(d(bytes(960)) for _ in range(5))
    assert len(y) == 5 * 320, len(y)
    print(f"ok   call audio: the 8 kHz line converted with a real filter across frames ({junk:.0f} dB of artefacts)")


async def main():
    audio_tests()
    await turns_tests()
    await agent_tests()
    print("all turn-taking tests passed")


if __name__ == "__main__":
    asyncio.run(main())
