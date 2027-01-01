#!/usr/bin/env python3
"""Listening to one person only (voice/speaker.py): in live mode and in a normal request, and learning a voice by talking.
The voices are stand-ins (their loudness tells who it is); the real models get one check of their own when they are there.
Run: .venv/bin/python tests/test_speaker.py"""
import asyncio, math, os, stat, sys, tempfile, time, types
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from core import actions, handle
from core.config import MIN_SPEECH_MS
from tests.test_live import QUIET, SPEECH, Rig
from tests.test_live_commands import House, Model
from voice import live, speaker
from voice.live import IN_FRAME, IN_RATE

TV = b"".join(int(3000 * math.sin(i * 0.3)).to_bytes(2, "little", signed=True) for i in range(IN_FRAME // 2))
LOUD_TV = b"".join(int(4200 * math.sin(i * 0.3)).to_bytes(2, "little", signed=True) for i in range(IN_FRAME // 2))


class Voice:
    """Speaker with ears that go by loudness: 6000 is them, less is somebody else, both in one piece is a mix"""
    MINE = speaker.MINE

    def __init__(self, known=True):
        self.known, self.only, self.learned, self.judged = known, known, None, []

    @property
    def guarding(self):
        return self.known and self.only

    def _share(self, pcm):
        x = np.abs(np.frombuffer(pcm, "<i2")).reshape(-1, IN_FRAME // 2).max(1)
        return (x > 5000).sum(), ((x > 1000) & (x <= 5000)).sum()

    def score(self, pcm):
        me, tv = self._share(pcm)
        return (5.0 if me > tv else -3.0), (me + tv) / 50

    def judge(self, pcm):
        me, tv = self._share(pcm)
        self.judged.append((me, tv))
        return speaker.Verdict(me > 10, 5.0 if me > tv else 1.0, b"alone" if me > 10 and tv > 10 else None)

    def same(self, samples, pcm):
        return self._share(pcm)[0] > 0

    def learn(self, samples):
        self.learned, self.known, self.only = samples, True, True

    def set_only(self, on):
        self.only = on

    def forget(self):
        self.known = self.only = False


class Home(House):
    async def __call__(self, text):
        return actions.Said("", "voice", "learn") if "learn" in text else await super().__call__(text)


def rig(voice=None, **kw):
    r = Rig(Model(), command=Home(), sure=lambda t: actions.sure(t), voice=voice or Voice(), **kw)
    r.start()
    return r


async def say(r, frame, ms, quiet=900):
    for _ in range(ms // 20):
        r.s.on_mic(frame); await asyncio.sleep(0.001)
    for _ in range(quiet // 20):
        r.s.on_mic(QUIET); await asyncio.sleep(0.001)


async def t_only_them():
    r = rig()
    r.fake.heard = ["What time is it?"]
    was = r.s.activity
    await say(r, TV, 1500)
    await r.wait(lambda: r.s.voice.judged)
    await asyncio.sleep(0.1)
    assert not r.fake.prompts and not r.fake.spoken and r.s.activity == was, "a TV is no reason to answer or to stay open"
    r.fake.heard = ["What time is it?"]
    await say(r, SPEECH, 800)
    await r.wait(lambda: r.fake.spoken)
    assert r.fake.spoken == ["It is about noon."]
    await r.close()
    r = rig(Voice(known=False))                          # nobody learned: everyone, as before
    r.fake.heard = ["What time is it?"]
    await say(r, TV, 800)
    await r.wait(lambda: r.fake.spoken)
    await r.close()


async def t_only_they_cut_a_reply():
    r = rig()
    r.fake.speech_secs = lambda text: 3.0
    await r.user("What time is it?")
    await r.wait(lambda: r.s.playout.playing())
    await say(r, LOUD_TV, 1400)
    assert r.s.playout.buf, "the TV cut the reply"
    r.fake.heard = [""]
    await say(r, SPEECH, 1400, quiet=0)
    assert not r.s.playout.buf, "they could not cut it"
    await r.close()


async def t_a_tv_does_not_keep_their_turn_open():
    r = rig()
    r.fake.heard = ["What time", "is it?"] + ["blah"] * 9
    for _ in range(50):
        r.s.on_mic(SPEECH); await asyncio.sleep(0.001)
    for _ in range(400):                                 # 8 s of TV right after, no pause in it
        r.s.on_mic(TV); await asyncio.sleep(0.005)
        if r.fake.prompts or r.s.voice.judged:
            break
    assert r.s.voice.judged, "still waiting for the TV to be quiet"
    await r.close()


async def t_a_mix_is_taken_apart():
    r = rig()
    got = []

    async def transcribe(pcm):
        got.append(pcm)
        return "what's playing?" if pcm == b"alone" else "the news at what's playing nine"
    r.fake.transcribe = transcribe
    for i in range(60):
        r.s.on_mic(SPEECH if i % 2 else TV); await asyncio.sleep(0.001)
    await say(r, QUIET, 0)
    await r.wait(lambda: r.fake.spoken)
    assert r.fake.spoken == ["Kesariya, by Arijit Singh."] and b"alone" in got, (r.fake.spoken, len(got))
    await r.close()


async def t_learning():
    v = Voice(known=False)
    r = rig(v)
    await r.user("learn my voice")
    await r.wait(lambda: r.fake.spoken)
    assert r.fake.spoken == [live.LEARN[0][0]] and not r.fake.prompts
    for n, (ask, secs) in enumerate(live.LEARN):
        if n == 3:
            await answer(r, SPEECH, 700)                 # too short
            assert r.fake.spoken[-1].startswith("A little more"), r.fake.spoken[-1]
        if n == 4:
            await answer(r, LOUD_TV, 2600)               # not them
            assert "somebody else" in r.fake.spoken[-1], r.fake.spoken[-1]
        await answer(r, SPEECH, int(secs * 1000) + 600)
    assert await asyncio.wait_for(r.task, 5) == "command" and len(v.learned) == len(live.LEARN) and v.guarding
    assert r.fake.spoken[-1].startswith("Done.") and not r.fake.prompts
    v = Voice(known=False)
    r = rig(v)
    await r.user("learn my voice")
    await r.wait(lambda: r.fake.spoken)
    r.fake.heard = ["Stop."]
    await answer(r, SPEECH, 900)
    assert "not changed" in r.fake.spoken[-1] and r.s.learning is None and not v.known
    await r.close()


async def answer(r, frame, ms):
    await r.wait(lambda: not r.s.playout.playing(), 8)
    n = len(r.fake.spoken)
    await say(r, frame, ms)
    await r.wait(lambda: len(r.fake.spoken) > n)


async def t_the_spoken_commands():
    v = Voice()
    b = types.SimpleNamespace(voice=v, live=object(), event=lambda *a: None)
    ask = lambda t: actions.command(b, t, (actions._voice,))
    assert (await ask("Listen to everyone.")).words == "I listen to everyone now." and not v.guarding
    assert (await ask("Only listen to me")).words == "I only listen to you now." and v.guarding
    assert (await ask("please learn my voice")).what == "learn"
    assert "forgotten" in (await ask("forget my voice")).words and not v.known
    assert not (await ask("only listen to me")).ok
    for talk in ("listen to me", "I listen to everyone's problems", "do you know my voice?", "learn my name"):
        assert await ask(talk) is None and not actions.sure(talk), talk
    b.voice = None
    assert await ask("only listen to me") is None


async def t_a_normal_request():
    sent, heard, replies = [], [], []

    async def write(ev):
        sent.append(ev.type)

    async def reply(client, brain, text, words):
        replies.append((text, words))
    b = types.SimpleNamespace(voice=Voice(), transcribe=lambda t: heard.append(bytes(t.pcm)) or "stop", fix_heard=lambda t: t, live=None,
                              set_state=lambda *a, **k: None, phone=None, meeting=None, tasks=None, timers=None, alarms=None, event=lambda *a: None)
    old = handle.send_reply, handle.alarm_words, handle.actions.command
    handle.send_reply, handle.alarm_words = reply, lambda brain, text: "Stopped."
    try:
        for pcm, want in ((TV * 40, 0), (SPEECH * 40, 1), ((SPEECH + TV) * 30, 2)):
            turn = types.SimpleNamespace(speech_ms=MIN_SPEECH_MS + 500, seconds=lambda: 1.0, pcm=bytearray(pcm))
            await handle.handle(types.SimpleNamespace(write_event=write), b, turn)
            assert len(replies) == want, (want, replies)
        assert sent == ["stt-no-text-recognized"] and heard[-1] == b"alone"
    finally:
        handle.send_reply, handle.alarm_words, handle.actions.command = old


def t_the_real_models():
    if not (os.path.exists(speaker.MODEL) and os.path.exists(speaker.COHORT)):
        print("     (no models here: skipped)"); return
    path = os.path.join(tempfile.mkdtemp(), "p.npz")
    s = speaker.Speaker(path)
    assert not s.known and not s.guarding

    def buzz(hz, secs, seed):                            # two "throats": a pulse train through two resonances
        n = int(IN_RATE * secs); t = np.arange(n) / IN_RATE; rng = np.random.default_rng(seed)
        x = np.sign(np.sin(2 * np.pi * hz * t * (1 + 0.02 * np.sin(5 * t)))) * (0.6 + 0.4 * np.sin(9 * t))
        x = x + 0.5 * np.sin(2 * np.pi * hz * 5 * t) + rng.normal(0, 0.05, n)
        return speaker.as_pcm(np.concatenate([np.zeros(8000), x * 0.05, np.zeros(16000)]).astype(np.float32))
    s.learn([buzz(110, 1.5, i) for i in range(5)])
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    again = speaker.Speaker(path)
    assert again.guarding and len(again.prints) == 5
    a, b = again.score(buzz(110, 1.2, 9))[0], again.score(buzz(260, 1.2, 9))[0]
    assert a > speaker.MINE and a > b + 1, (a, b)
    x, secs = speaker.spoken(speaker.as_float(buzz(110, 1.0, 1)))
    assert 0.9 < secs < 1.1 and len(x) / IN_RATE < 1.5, "the quiet around the words is not theirs"
    assert again.judge(bytes(32000)).mine is False
    again.net = None
    assert again.judge(buzz(260, 1, 1)).mine, "a fault in the check must not make it deaf"
    again.forget()
    assert not os.path.exists(path) and not again.guarding


async def main():
    t0 = time.monotonic()
    for name, fn in [(k[2:], v) for k, v in globals().items() if k.startswith("t_") and k[2:3].isalpha()]:
        r = fn()
        if asyncio.iscoroutine(r):
            await r
        print("ok  ", name)
    print(f"PASS ({time.monotonic() - t0:.0f} s)")


if __name__ == "__main__":
    asyncio.run(main())
