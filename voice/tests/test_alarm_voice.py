#!/usr/bin/env python3
"""productivity/alarms.py's voice(): what is said about alarms already set, as heard in the log (2026-11-25: "What's my next alarm?",
"Can you disable my 1130 today alarm?" both got "I did not catch how long").  Run: .venv/bin/python tests/test_alarm_voice.py"""
import os, sys, tempfile
from datetime import datetime
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from productivity.alarms import Alarms, voice
import server

NOW = datetime(2026, 11, 25, 21, 38)              # a Wednesday evening, as in the log


def check(cond, what):
    assert cond, what
    print("ok  ", what)


def fresh():
    al = Alarms(os.path.join(tempfile.mkdtemp(), "a.json"), now=lambda: NOW)
    al.add("08:00", days=range(7))
    al.add("23:30", days=range(7))
    return al


al = fresh()
r = voice(al, "What's my next alarm?", NOW)
check(r == "Your next alarm is at 11:30 PM tonight.", f"next alarm: {r}")
r = voice(al, "what alarms do I have", NOW)
check(r == "You have 2 alarms: 11:30 PM every day; 8:00 AM every day.", f"list: {r}")

r = voice(al, "Can you disable my 1130 today alarm?", NOW)
check(r.startswith("Okay, your 11:30 PM alarm will not ring tonight. It rings again at 11:30 PM tomorrow"), f"skip tonight: {r}")
a = al.find(23, 30)[0]
check(a["enabled"] and datetime.fromtimestamp(a["next"]) == datetime(2026, 11, 26, 23, 30), "still on, tomorrow's ring")
check(voice(al, "What's my next alarm?", NOW) == "Your next alarm is at 8:00 AM tomorrow.", "next is now the 8:00")

al = fresh()
r = voice(al, "disable my 11:30 alarm", NOW)
check(r.startswith("Your 11:30 PM alarm is off"), f"disable by time: {r}")
check(not al.find(23, 30)[0]["enabled"], "and it is off")
r = voice(al, "turn my 11 30 alarm back on", NOW)
check(r.startswith("Your 11:30 PM alarm is on, ringing every day; next at 11:30 PM tonight"), f"back on: {r}")
r = voice(al, "turn off my alarm", NOW)
check(r.startswith("Which one?"), f"two on, none named: asks {r}")
r = voice(al, "turn off my next alarm", NOW)
check(r.startswith("Your 11:30 PM alarm is off"), f"the next one: {r}")
r = voice(al, "turn off the 8 am alarm", NOW)
check(r.startswith("Your 8:00 AM alarm is off"), f"hour and am only: {r}")
r = voice(al, "turn off my 7 alarm", NOW)
check(r.startswith("You have no alarm at 7:00 AM. Which one?"), f"no such: {r}")
r = voice(al, "delete the 8 o'clock alarm", NOW)
check(r == "Deleted your 8:00 AM alarm." and len(al.all()) == 1, f"delete: {r}")

check(voice(al, "set an alarm for 7", NOW) is None, "setting one: left to timer_request")
r = voice(fresh(), "skip tomorrow's 8 alarm", NOW)
check(r.startswith("Okay, your 8:00 AM alarm will not ring tomorrow. It rings again at 8:00 AM on Friday"), f"tomorrow's: {r}")
r = voice(fresh(), "skip tomorrow's 11:30 alarm", NOW)
check(r.startswith("Your 11:30 PM alarm still rings tonight: I can only skip its next ring"), f"tomorrow's, tonight first: {r}")
check(voice(al, "set a timer for 5 minutes", NOW) is None, "timers: not alarms")
check(voice(fresh(), "cancel all alarms", NOW).count("is off") == 2, "all of them")
r = voice(fresh(), "skip tonight's alarm", NOW)
check(r.startswith("Okay, your 11:30 PM alarm will not ring tonight"), f"skip, no time: tonight's is the one {r}")

# none of the handlers server.py asks before this one take these
for said in ("What's my next alarm?", "Can you disable my 1130 today alarm?", "turn off my alarm",
             "turn my 8 alarm back on", "delete the 7:30 alarm", "what alarms do I have", "skip tonight's alarm"):
    taken = [n for n, f in (("ring", server.ring_request), ("bluetooth", server.bt_request), ("wake", server.wake_change),
                            ("tasks", server.quick_task_request), ("talk", server.talk_phrase),
                            ("meeting", server.meeting_phrase), ("live", server.live_phrase),
                            ("volume", server.volume_request)) if f(said)]
    check(not taken, f"\"{said}\" reaches the alarms" + (f" (taken by {taken})" if taken else ""))
print("PASS")
