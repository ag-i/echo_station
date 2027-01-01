#!/usr/bin/env python3
"""Commands inside live mode (voice/live.py with core/actions.py): done without the model when that is all that was said, by
the control tool otherwise; one request said in two goes; yes and no; the history cut to the model's context.
Run: .venv/bin/python tests/test_live_commands.py"""
import asyncio, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.actions import Said, sure
from tests.test_live import QUIET, SPEECH, Fake, Rig
from voice import live

COMMANDS = """play Kesariya|Play Tum Hi Ho on the echo.|can you play some deep sleep music?|put on Arijit Singh|pause the music|pause the song
next song|Next.|skip this song|previous song|stop the music|stop playing|resume the music|continue the music|turn off the music
volume 3|volume up|Turn it down.|turn the volume up a bit|set the volume to 45|louder|make it a bit quieter|mute|what's the volume?
set a timer for ten minutes|Timer 30 seconds|cancel the timer|cancel all alarms|how much time is left on my timer?|wake me up at 7 am
set an alarm for 6:30 am|what's my next alarm?|disable my 6 am alarm|radio on|turn off the radio|repeat this song|stop repeating
what song is this?|who sings this song|where is the music playing?|play on the echo|switch it to the echo|move the music to desk station
is the power on?|what's the temperature?|room temperature|server room humidity|make the light ring blue|turn off the light ring
which wake words do I have?|turn on bluetooth|please set a timer for 5 minutes""".replace("\n", "|").split("|")
TALK = """what should I do next week?|let's go on|continue|go on|stop, that's not what I meant|I had to stop working there|next we should talk about money
play a game with me|let's play a quiz|play along with me|what's the temperature in Delhi?|what is the power of love?|who is playing tonight?
I might skip lunch today|can you repeat that?|repeat the last sentence|tell me about the previous president|how loud is a jet engine?
I set an alarm yesterday but it did not ring and then I was late and my boss was quite angry about it|hold on|what time is it?
is it a good idea to pause my studies?|start telling me a story|put yourself in my place|listen to me|what can you do?|how are you?
who won the match yesterday?|change the topic|turn that into a poem|I turned it down|the song was good""".replace("\n", "|").split("|")


def t_sure():
    missed = [t for t in COMMANDS if not sure(t)]
    wrong = [t for t in TALK if sure(t)]
    assert not missed and not wrong, f"not taken as commands: {missed}\n   talk taken as commands: {wrong}"


class House:
    """The commands: what was asked for, and the answers"""

    def __init__(self, secs=0.0):
        self.asked, self.secs = [], secs

    async def __call__(self, text):
        self.asked.append(text)
        await asyncio.sleep(self.secs)
        low = text.lower()
        if "playing" in low:
            return Said("Kesariya, by Arijit Singh.", "music", "what")
        if "play" in low:
            return Said("Playing Kesariya.", "music", "play", heard="box" not in low)
        if "volume" in low:
            return Said("I could not change the volume.", "volume", "step", ok=False)
        if "record" in low:
            return Said("", "meeting", "record")
        if "timer" in low:
            return Said("Timer set for 10 minutes.", "timer", "set")
        if "pause" in low:
            return Said("", "music", "pause")
        return None


class Model(Fake):
    def __init__(self):
        super().__init__()
        self.speech_secs = lambda text: 0.1
        self.think = 0.0                             # seconds before it writes anything
        self.calls = {}                              # words of the user's -> commands the model asks for

    async def llm_stream(self, messages, tools):
        await asyncio.sleep(self.think)
        last = messages[-1]
        want = next((v for k, v in self.calls.items() if last["role"] == "user" and k in last["content"]), None)
        if not want:
            async for x in super().llm_stream(messages, tools):
                yield x
            return
        self.prompts.append(messages)
        if "how cold" in last["content"]:
            yield "text", "The temperature in the room is 22 degrees. "        # before it knows (gemma4 did)
            await asyncio.sleep(0.05)
        for i, c in enumerate(want):
            yield "tool", {"id": f"k{i}", "name": "control", "arguments": json.dumps({"command": c})}


def rig(house=None, **kw):
    r = Rig(Model(), command=house or House(), sure=lambda t: sure(t) or "record" in t, **kw)
    r.start()
    return r


async def t_fast_command_without_the_model():
    r = rig()
    await r.user("what's playing?")
    await r.wait(lambda: r.fake.spoken)
    assert r.fake.spoken == ["Kesariya, by Arijit Singh."] and not r.fake.prompts, (r.fake.spoken, r.fake.prompts)
    await r.user("What time is it?")                 # and the model knows of it afterwards
    await r.wait(lambda: r.fake.prompts)
    assert [m["content"] for m in r.fake.prompts[0][1:]] == ["what's playing?", "Kesariya, by Arijit Singh.", "What time is it?"]
    await r.close()


async def t_music_gets_the_speaker():
    r = rig()
    await r.user("play Kesariya")
    assert await asyncio.wait_for(r.task, 5) == "music" and r.stopped
    assert not r.fake.spoken, "the song is the answer"
    r = rig()
    await r.user("play Kesariya on the box")         # not to be heard here: said
    assert await asyncio.wait_for(r.task, 5) == "music" and r.fake.spoken == ["Playing Kesariya."] and r.speech_frames()


async def t_an_order_ends_it():
    for talk_first in (False, True):                 # also in the middle of a conversation
        for order, words in (("pause the music", []), ("set a timer for ten minutes", ["Timer set for 10 minutes."])):
            r = rig()
            if talk_first:
                await r.user("What time is it?")
                await r.wait(lambda: r.fake.spoken and r.s._idle())
            n, t = len(r.fake.spoken), time.monotonic()
            await r.user(order)
            assert await asyncio.wait_for(r.task, 5) == "command" and r.stopped and r.fake.spoken[n:] == words, r.fake.spoken
            assert not words or r.speech_frames(), "the words are heard before it ends"
            assert time.monotonic() - t < 1.5
    r = rig()
    await r.user("volume up")                        # it failed: they may want to say it again
    await r.wait(lambda: r.fake.spoken and r.s._idle())
    assert not r.task.done()
    r.s.searches.add(asyncio.ensure_future(asyncio.sleep(9)))
    await r.user("set a timer for ten minutes")      # an answer they asked for is still on its way
    await r.wait(lambda: len(r.fake.spoken) == 2 and r.s._idle())
    assert not r.task.done()
    await r.close()


async def t_lone_question_closes_soon():
    live.LONE_IDLE_S, old = 0.6, live.LONE_IDLE_S
    try:
        r = rig()
        await r.user("what's playing?")
        assert await asyncio.wait_for(r.task, 4) == "done" and len(r.fake.spoken) == 1, r.fake.spoken
        r = rig()
        await r.user("What time is it?")
        await r.wait(lambda: r.fake.spoken)
        await r.user("what's playing?")
        await r.wait(lambda: len(r.fake.spoken) == 2)
        await asyncio.sleep(1.2)
        assert not r.task.done(), "a conversation does not end because of a question to the house in it"
        await r.close()
    finally:
        live.LONE_IDLE_S = old


async def t_music_is_not_held_down_for_nothing():
    live.MUSIC_IDLE_S, live.MUSIC_LOOK_S, old = 0.8, 0.1, (live.MUSIC_IDLE_S, live.MUSIC_LOOK_S)
    playing = [True]

    async def music():
        return playing[0]
    try:
        r = rig(music=music)                         # "Ziggy" over a song, and nothing after it but its name again
        for words in ("Ziggy.", "जी", "Alexa"):
            r.s.on_wake()
            await r.user(words)
        assert await asyncio.wait_for(r.task, 3) == "quiet" and not r.fake.prompts and not r.fake.spoken, r.fake.spoken
        r = rig(music=music)                         # a talk over music stays while it is one
        for _ in range(3):
            await r.user("What time is it?")
            n = len(r.fake.spoken)
            await r.wait(lambda: r.fake.spoken and r.s._idle())
            await asyncio.sleep(0.4)
            assert not r.task.done()
        assert await asyncio.wait_for(r.task, 3) == "quiet"
        playing[0] = False                           # no music: the usual wait
        r = rig(music=music)
        await asyncio.sleep(1.3)
        assert not r.task.done()
        await r.close()
    finally:
        live.MUSIC_IDLE_S, live.MUSIC_LOOK_S = old


async def t_a_noise_does_not_cost_the_answer():
    r = rig()                                        # the music, or a cough, while the answer is thought of
    r.fake.think = 1.2
    await r.user("What time is it?")
    await r.wait(lambda: r.s.resp and not r.s.resp.done())
    await r.user("")
    await r.wait(lambda: r.fake.spoken, 5)
    await r.wait(lambda: r.speech_frames(), 5)
    assert len(r.fake.prompts) == 1 and not r.s.playout.paused, r.fake.prompts
    await r.wait(r.s._idle, 5)
    n = len(r.fake.prompts)                          # words are another matter: one answer, to all of it
    await r.user("Can you access")
    await r.wait(lambda: r.s.resp and not r.s.resp.done())
    await r.user("my Git server?")
    await r.wait(lambda: len(r.fake.prompts) > n, 5)
    await r.wait(r.s._idle, 5)
    assert [m["content"] for m in r.fake.prompts[-1] if m["role"] == "user"][-2:] == ["Can you access", "my Git server?"]
    assert len(r.fake.prompts) == n + 1 and not r.s.playout.paused
    await r.close()


async def t_a_silent_model_is_said():
    old, live.MODEL_WAIT_S = live.MODEL_WAIT_S, 0.4
    try:
        r = rig()
        r.fake.think = 30
        await r.user("What time is it?")
        await r.wait(lambda: live.BUSY in r.fake.spoken, 4)
        await r.wait(r.s._idle, 5)
        await r.user("what's playing?")              # and commands go on working
        await r.wait(lambda: r.fake.spoken[-1] == "Kesariya, by Arijit Singh.", 4)
        await r.close()
    finally:
        live.MODEL_WAIT_S = old


async def t_its_own_name():
    h = House()
    r = rig(h)
    r.s.on_wake()
    await r.user("Ziggy, what's playing?")
    await r.wait(lambda: r.fake.spoken)
    assert h.asked == ["what's playing?"] and not r.fake.prompts, h.asked
    r.s.woken = -99.0
    await r.user("Paris")                            # one word, and no wake word heard: an answer to something
    await r.wait(lambda: r.fake.prompts)
    r.s.on_wake()
    n = len(r.fake.prompts)
    await r.user("जिगी")
    await asyncio.sleep(0.3)
    assert len(r.fake.prompts) == n
    await r.wait(lambda: not r.s.playout.playing())
    r.s.cut_at = -99.0                               # (a stop within 8 s of a cut reply is about that reply)
    r.s.on_wake()
    await r.user("Stop.")                            # "Ziggy, stop" keeps its meaning
    assert await asyncio.wait_for(r.task, 5) == "user"
    for text, left in (("Ziggy play it", "play it"), ("Alexa, Ziggy!", ""), ("जिगी", ""), ("Zigzag lines", "Zigzag lines"), ("Alexander", "Alexander")):
        assert live.NAME_RE.sub("", text) == left, (text, live.NAME_RE.sub("", text))


async def t_control_tool():
    h = House()
    r = rig(h)
    r.fake.calls = {"kitchen": ["set a timer for 10 minutes", "pause the music"], "nonsense": ["fly to the moon"], "song": ["play Kesariya"]}
    await r.user("I put the rice on in the kitchen, ten minutes, and quiet please")
    await r.wait(lambda: r.fake.spoken)
    assert h.asked == ["set a timer for 10 minutes", "pause the music"] and r.fake.spoken == ["Timer set for 10 minutes."]
    assert len(r.fake.prompts) == 1, "what was done is the answer: no second model call"
    assert await asyncio.wait_for(r.task, 5) == "command"
    r = rig(h)
    r.fake.calls = {"nonsense": ["fly to the moon"], "song": ["play Kesariya"]}
    await r.user("some nonsense for you")
    await r.wait(lambda: len(r.fake.prompts) >= 2)
    assert "nothing was done" in r.fake.prompts[-1][-1]["content"], r.fake.prompts[-1][-1]
    await r.user("I'd like that song we heard")
    assert await asyncio.wait_for(r.task, 5) == "music" and h.asked[-1] == "play Kesariya"


async def t_no_guess_before_the_answer():
    r = rig()
    r.fake.speech_secs = lambda text: 0.5
    r.fake.calls = {"how cold": ["set a timer for 10 minutes"]}
    guess, put = [], r.s.playout.put
    r.s.playout.put = lambda pcm: (guess.append(len(pcm)), put(pcm))
    await r.user("how cold is the room")
    await r.wait(lambda: "Timer set for 10 minutes." in r.fake.spoken)
    await asyncio.wait_for(r.task, 5)
    heard = len(r.speech_frames()) * 0.02
    assert heard < 0.75, f"{heard:.2f} s heard: the guess was read out as well"
    assert not any("22 degrees" in (m.get("content") or "") for m in r.s.hist), r.s.hist
    await r.close()


async def t_said_in_two_goes():
    h = House()
    r = rig(h)
    slow = asyncio.Event()

    async def transcribe(pcm):
        words = r.fake.heard.pop(0) if r.fake.heard else ""
        if words == "set a timer":
            await slow.wait()
        return words
    r.fake.transcribe = transcribe
    await r.user("set a timer")
    r.fake.heard.append("for ten minutes")
    for _ in range(20):
        r.s.on_mic(SPEECH); await asyncio.sleep(0)
    slow.set()                                       # the first words arrive while the rest is being said
    await asyncio.sleep(0.05)
    for _ in range(20):
        r.s.on_mic(SPEECH); await asyncio.sleep(0)
    for _ in range(45):
        r.s.on_mic(QUIET); await asyncio.sleep(0)
    await r.wait(lambda: r.fake.spoken)
    assert h.asked == ["set a timer for ten minutes"], h.asked
    await asyncio.wait_for(r.task, 5)
    r = rig(h)
    # a noise after the words, not the rest of them: they count as they are
    r.fake.transcribe = Fake.transcribe.__get__(r.fake)
    r.s.held, r.s.held_at = ["pause the music"], time.monotonic()
    r.s._on_turn_event(("noise",))
    await r.wait(lambda: h.asked[-1] == "pause the music")
    await asyncio.wait_for(r.task, 5)
    r = rig(h)
    # a TV that never stops: after a while they count as they are too
    live.HELD_S, old = 0.3, live.HELD_S
    r.s.held, r.s.held_at, r.s.user_talking = ["set a timer"], time.monotonic(), True
    await r.wait(lambda: h.asked[-1] == "set a timer")
    live.HELD_S = old
    await r.close()


async def t_yes_and_no():
    done = []

    async def act():
        done.append(1)
        return "Started."
    r = rig()
    for word, want in (("No.", 0), ("Yes, go ahead.", 1), ("Yes.", 1)):
        if word != "Yes.":                           # the third is a yes to nothing: a yes counts once
            await r.s.ask("Shall I?", act)
            await r.wait(lambda: not r.s.playout.playing())
        n = len(r.fake.spoken)
        await r.user(word)
        await r.wait(lambda: len(r.fake.spoken) > n)
        assert len(done) == want, (word, done)
    await r.s.ask("Shall I?", act)
    await r.wait(lambda: not r.s.playout.playing())
    await r.user("What time is it?")                 # something else: the question is off
    await r.wait(lambda: "It is about noon." in r.fake.spoken)
    await r.user("Yes.")
    await r.wait(lambda: r.fake.spoken[-1] == "Sure thing.")
    assert len(done) == 1
    r.s.confirm = (act, time.monotonic() - 1)        # too late
    n = len(r.fake.spoken)
    await r.user("Yes.")
    await r.wait(lambda: len(r.fake.spoken) > n)
    assert len(done) == 1
    # nor can a search's result say it
    await r.s.ask("Shall I?", act)
    r.s.q.put_nowait(("note", "x", "yes"))
    await r.wait(lambda: not r.s.notes and r.s.q.empty() and r.s._idle(), 5)
    assert len(done) == 1
    await r.close()


async def t_failures_are_said():
    r = rig()

    async def deaf(pcm):
        raise RuntimeError("503")
    r.fake.transcribe = deaf
    await r.user("hello")
    await r.wait(lambda: r.fake.spoken)
    assert r.fake.spoken == [live.DEAF]
    await r.close()
    live.SLOW_S, old = 0.3, live.SLOW_S
    try:
        r = rig(House(secs=0.5))
        await r.user("play Kesariya")
        assert await asyncio.wait_for(r.task, 5) == "music"
        assert len(r.fake.spoken) == 1 and r.fake.spoken[0] in live.SLOW, r.fake.spoken
    finally:
        live.SLOW_S = old


def t_fit():
    hist = [{"role": "user", "content": f"message {i} " + "word " * 100} for i in range(40)]
    got = live.fit("s" * 4000, hist, [], 4096)
    assert got and got[-1] is hist[-1] and len(got) < 40
    assert sum(live.tokens(m["content"]) for m in got) + 1000 + live.SPARE_TOKENS <= 4096
    assert live.fit("s", hist, [], None) == hist
    huge = [{"role": "user", "content": "word " * 9000}]
    assert live.fit("s", huge, [], 4096) == huge, "what was just said always goes"
    calls = [{"role": "assistant", "content": "x" * 11000, "tool_calls": [{}]}, {"role": "tool", "content": "y"}, {"role": "user", "content": "z"}]
    assert [m["role"] for m in live.fit("s", calls, [], 2048)] == ["user"], "no answer of a tool without its call"


async def main():
    t0 = time.monotonic()
    tests = {k[2:]: v for k, v in globals().items() if k.startswith("t_")}

    async def one(name, fn):
        r = fn()
        if asyncio.iscoroutine(r):
            await r
        print("ok  ", name)
    for name, fn in tests.items():
        await one(name, fn)
    print(f"PASS ({time.monotonic() - t0:.0f} s)")


if __name__ == "__main__":
    asyncio.run(main())
