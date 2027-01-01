#!/usr/bin/env python3
"""core/actions.py: every spoken command does the same thing and says the same words as before it was moved out of
core/handle.py (tests/actions_golden.json was recorded from the old code, 2026-12-23), whichever wake word it came after.
Run: .venv/bin/python tests/test_actions.py            (--record <file> writes what the code does now)"""
import asyncio, json, os, sys, tempfile, types
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import core.handle as handle
from core.config import MIN_SPEECH_MS
from productivity.alarms import Alarms

GOLDEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "actions_golden.json")

PHRASES = [
    "is the power on?", "what's the temperature?", "server room humidity",
    "make the light ring blue", "turn off the light ring", "change the wake word to Alexa",
    "make Ziggy the second wake word", "remove the second wake word", "which wake words do I have?",
    "play on the echo", "play on desk station", "play Tum Hi Ho on the echo", "play Kesariya on deskstation", "reset the music",
    "turn on bluetooth", "disconnect bluetooth", "pair a phone with bluetooth",
    "volume 3", "volume up", "turn it down", "mute", "unmute", "what's the volume?", "set the volume to 45",
    "what's my next alarm?", "disable my 6 am alarm", "set an alarm for 6:30 am", "wake me up at 7 am",
    "set a timer for ten minutes", "timer 30 seconds", "set a timer", "how much time is left on my timer?", "cancel the timer",
    "cancel all alarms", "turn on the radio", "radio off", "repeat this song", "stop repeating",
    "stop the music", "next song", "previous song", "pause", "pause the music", "resume the music", "continue",
    "play from my phone", "what song is this?", "where is the music playing?", "play Kesariya", "can you play some deep sleep music?",
    "stop", "never mind", "what is the capital of France?", "I would love to hear Shape of You",
    "what should I do next week?",
]
FAILS = ["volume up", "play Kesariya", "play on the echo", "play on desk station", "radio on", "repeat this song", "next song",
         "play from my phone", "where is the music playing?", "what's the volume?"]


class World:
    """A brain with stand-ins: what was asked of each part goes to `did`, what the Echo would say to `said`"""

    def __init__(self, down=False, joined=True):
        self.did, self.said, self.down, self.joined = [], [], down, joined
        self.tmp = tempfile.mkdtemp()
        al = Alarms(os.path.join(self.tmp, "alarms.json"))
        did = self.did

        class T:
            def add_seconds(self, v, said): did.append(["timer", v, said])
            def add_at(self, v, said): did.append(["timer at", said])
            def cancel_all(self): did.append(["cancel timers"]); return 2
            def pending(self): return [("timer", "ten minutes", 90)]

        async def choose_ring(*a): did.append(["ring", *a]); return {}, "Ring said."
        async def choose(w): did.append(["wake", w]); return {}, "Wake said."
        async def second(w): did.append(["second", w]); return {}, "Second said."
        async def ask(): return {}
        async def bt(c): did.append(["bt", c]); return {}
        async def answer(text):
            did.append(["llm", text])
            return "PLAY: Shape of You" if "Shape of You" in text else "An answer."

        self.brain = types.SimpleNamespace(
            a=types.SimpleNamespace(music="http://bridge"), isolator=None, phone=None, meeting=None, live=None, voice=None,
            transcribe=lambda turn: turn.text, fix_heard=lambda t: t, set_state=lambda *a, **k: None,
            event=lambda *a, **k: did.append(["event", *a]), status={"last_reply": ""}, alarm=None, alarm_task=None, ringing=None,
            power=types.SimpleNamespace(power_said=lambda: "Power said.", climate_said=lambda q: f"Climate {q}."),
            ring=types.SimpleNamespace(choose=choose_ring),
            wake=types.SimpleNamespace(choose=choose, choose_second=second, ask=ask, spoken_list=lambda x: "Words said."),
            bt=types.SimpleNamespace(command=bt, spoken=lambda c, st: f"Bluetooth {c}.", status={}),
            alarms=al, timers=T(), music_call=self.post, music_call_get=self.get, answer=answer)

    def post(self, path, body):
        self.did.append(["POST", path, body])
        if self.down:
            raise RuntimeError("bridge down")
        if path == "/play":
            return {"playing": {"title": body["query"].title(), "artist": "Someone - Topic"}}
        return {"ok": True, "volume": 40}

    def get(self, path):
        if self.down:
            raise RuntimeError("bridge down")
        if path == "/netplay":
            return {"source": "DeskStation", "echo_joined": self.joined, "song": {"title": "Tum Hi Ho", "artist": "Arijit Singh"}}
        return {"volume": 30, "playing": None, "paused": False,
                "netplay": {"group": "DeskStation", "state": "playing"} if self.joined else None}


async def run(phrase, **kw):
    w = World(**kw)

    async def reply(client, brain, text, words):
        w.said.append(words)

    handle.send_reply = reply
    if "alarm_words" in vars(handle):
        handle.alarm_words = lambda brain, text: None
    await handle.handle(None, w.brain, types.SimpleNamespace(speech_ms=MIN_SPEECH_MS + 500, seconds=lambda: 1.0, text=phrase))
    return {"did": json.loads(json.dumps(w.did, default=str)), "said": w.said}


async def everything():
    out = {}
    for p in PHRASES:
        out[p] = await run(p)
    out["not joined: play on the echo"] = await run("play on the echo", joined=False)
    for p in FAILS:
        out["bridge down: " + p] = await run(p, down=True)
    return out


async def main():
    now = await everything()
    if "--record" in sys.argv:
        with open(sys.argv[sys.argv.index("--record") + 1], "w") as f:
            json.dump(now, f, indent=1, ensure_ascii=False)
        return print(len(now), "phrases recorded")
    with open(GOLDEN) as f:
        old = json.load(f)
    bad = [k for k in old if old[k] != now.get(k)]
    for k in bad:
        print("DIFFERS", repr(k), "\n   before", old[k], "\n   now   ", now.get(k))
    assert not bad, f"{len(bad)} of {len(old)} differ"
    print(f"ok   {len(old)} phrases do and say what they did before the move")


if __name__ == "__main__":
    asyncio.run(main())
