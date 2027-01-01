"""heardfix.fix: what the recogniser got wrong in the log (2026-11-28/29) and what must stay as heard.
Run: .venv/bin/python tests/test_heardfix.py"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from voice.heardfix import fix

C = ["Admin", "Arjun Mehta", "Nikhil Rao", "Vivek Nair", "Vivek Suresh Das", "Rohan Pillai"]
T = ["Jhol", "Shiv Kripa", "Husn", "Kesariya", "Apna Bana Le"]
CASES = [
    ("Plate झोल", "Play झोल"), ("Pledge helm.", "Play helm."), ("Place 24-hour radio lofi stream.", "Play 24-hour radio lofi stream."),
    ("Sir, plate Kesariya", "Sir, Play Kesariya"),
    ("Call Arju. Tell him hi", "Call Arjun Mehta. Tell him hi"),
    ("Call Arju.", "Call Arjun Mehta."),
    ("Call Nikhil.", "Call Nikhil Rao."),
    ("Call Rohan", "Call Rohan Pillai"),
    ("Call Vivek Naya.", "Call Vivek Nair."),
    ("Call Vivek.", "Call Vivek."),                      # two Viveks: no guess
    ("Call Admin.", "Call Admin."),
    ("Call Emin.", "Call Admin."),
    ("Call Arju and tell him hello", "Call Arjun Mehta and tell him hello"),
    ("Call Mom.", "Call Mom."),                              # nobody close: left as heard
    ("Call it a night", "Call it a night"),
    ("play Kesaria", "play Kesariya"),
    ("play Hello by Adele", "play Hello by Adele"),
    ("place a call to Admin", "place a call to Admin"),     # a real "place"
    ("Place the order please", "Place the order please"),
    ("What is the weather today", "What is the weather today"),
    ("Stop.", "Stop."),
    # "on echo" / "on DeskStation" written in Devanagari (2026-12-11), mended by sound; Hindi titles stay
    ("Play होऊन ऐकू.", "Play on echo."),
    ("Play ऑन इको", "Play on echo"),
    ("play it ऑन द एको", "play it on echo"),
    ("Play ऑन डेस्क स्टेशन", "Play on DeskStation"),
    ("Play तुम ही हो", "Play तुम ही हो"),
    ("Play हो न हो", "Play हो न हो"),
    ("Play होंठों से", "Play होंठों से"),
    ("Play एक लड़की", "Play एक लड़की"),
]
fails = 0
for said, want in CASES:
    got = fix(said, C, T)
    ok = got == want
    fails += not ok
    print("ok  " if ok else "FAIL", repr(said), "->", repr(got), "" if ok else f"(wanted {want!r})")
print("\nall passed" if not fails else f"\n{fails} failed")
sys.exit(1 if fails else 0)
