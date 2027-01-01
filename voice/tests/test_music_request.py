"""music_request: what was said -> the music command, including what the recogniser actually wrote
(voice/server.log, 2026-11-23).  Run: .venv/bin/python tests/test_music_request.py"""
import os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from server import music_request, PLAY_REPLY_RE
from core.music_words import output_request

CASES = [
    # heard as written in the log, once failing
    ("Sir play Dil di tu Rani by Jiggy Gil", ("play", "Dil di tu Rani by Jiggy Gil")),
    ("Sir, play Dil di tu Rani by Jaigo Gill.", ("play", "Dil di tu Rani by Jaigo Gill")),
    ("the play set fire to the ring", ("play", "set fire to the ring")),
    ("The play set fire to the rain.", ("play", "set fire to the rain")),
    ("Alexa, play set fire to the rain. Alexa.", ("play", "set fire to the rain")),
    # worked before, still must
    ("Play Set Fire to the Rain", ("play", "Set Fire to the Rain")),
    ("Play Om Namah Shivaya by Krishna Das.", ("play", "Om Namah Shivaya by Krishna Das")),
    ("can you please play the song hello by adele", ("play", "hello by adele")),
    ("Stop. Stop. Stop. Music.", ("stop", None)),
    ("Sir, stop.", ("stop", None)),
    ("keep playing", ("resume", None)),
    ("Keep playing.", ("resume", None)),
    ("next song", ("next", None)),
    ("what song is this", ("what", None)),
    # where it plays
    ("where is the music playing", ("where", None)),
    ("where is it playing?", ("where", None)),
    ("is desk station playing", ("where", None)),
    ("which speaker is it playing on", ("where", None)),
    # network play: what the phone plays, on the Echo
    ("play from my phone", ("netplay", None)),
    ("Alexa, play music from my phone.", ("netplay", None)),
    ("connect to my phone", ("netplay", None)),
    ("network play", ("netplay", None)),
    ("stop playing from my phone", ("stop", None)),
    ("play phone by sean kingston", ("play", "phone by sean kingston")),
    # not music: left to the language model
    ("Thank you.", None),
    ("what is the weather today", None),
    ("This is set fire to the rain.", None),       # no "play" at all: the LLM's PLAY: reply covers it
]

# where the phone's stream plays: the Echo or DeskStation (the desk system); a song asked for on one of them
OUTPUTS = [
    ("play on the echo", ("echo", None)),
    ("Alexa, play it on the Echo.", ("echo", None)),
    ("play my phone on echo", ("echo", None)),
    ("play music from my phone on the echo", ("echo", None)),
    ("switch to the echo", ("echo", None)),
    ("move it back to the echo please", ("echo", None)),
    ("play on DeskStation", ("desk", None)),
    ("Play on desk station.", ("desk", None)),
    ("switch to my system", ("desk", None)),
    ("move the music to my computer", ("desk", None)),
    ("play it on my PC", ("desk", None)),
    ("send it to dex station", ("desk", None)),
    ("Play on that station.", ("desk", None)),           # heard 2026-12-08: played "Moorgate Station" before
    ("play on death station", ("desk", None)),
    ("play on this station", ("desk", None)),
    ("play on desk-station", ("desk", None)),
    ("play on the radio station", None),
    ("play Tum Hi Ho on the Echo", ("echo", "Tum Hi Ho")),
    ("play the song Kesariya on deskstation", ("desk", "Kesariya")),
    # not where to play: left as they were
    ("play on the speaker", None),
    ("play tum hi ho", None),
    ("play from my phone", None),
    ("switch tum hi ho to echo", None),
]
for said, want in OUTPUTS:
    got = output_request(said)
    ok = got == want
    print(("ok  " if ok else "FAIL"), repr(said), "->", got, "" if ok else f"(wanted {want})")
    if not ok:
        CASES.append((said, "__fail__"))      # counted below

fails = 0
for said, want in CASES:
    if want == "__fail__":
        fails += 1; continue
    got = music_request(said)
    ok = got == want
    fails += not ok
    print(("ok  " if ok else "FAIL"), repr(said), "->", got, "" if ok else f"(wanted {want})")

for reply, want in [("PLAY: set fire to the rain", "set fire to the rain"), ("play: Dil Di Tu Rani\n", "Dil Di Tu Rani"),
                    ("I am not sure what you mean.", None)]:
    m = PLAY_REPLY_RE.match(reply)
    got = m.group(1) if m else None
    ok = got == want
    fails += not ok
    print(("ok  " if ok else "FAIL"), "llm", repr(reply), "->", got)

print(f"\n{fails} failed" if fails else "\nall passed")
sys.exit(1 if fails else 0)
