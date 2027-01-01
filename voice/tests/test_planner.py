#!/usr/bin/env python3
"""productivity/planner.py on a fake clock and a stand-in Brain.  Run: .venv/bin/python tests/test_planner.py"""
import asyncio, os, shutil, sys, tempfile, types
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from memory.facts import Memory
from productivity.planner import Planner
from productivity.tasks import Tasks

MON = datetime(2026, 11, 23, 7, 0)


class Timers:
    def __init__(self): self.rung = []
    async def ring(self, words): self.rung.append(words)


class Live:
    def __init__(self, ok=True): self.on, self.ok, self.asked = False, ok, []
    def active(self): return self.on
    async def trigger(self, focus=None, greeting=None): self.asked.append((focus, greeting)); return self.ok


def rig(d, live_ok=True, path="m.db"):
    clock = {"t": MON}
    mem = Memory(os.path.join(d, path))
    tasks = Tasks(mem, today=lambda: clock["t"].date(), now=lambda: clock["t"].timestamp())
    brain = types.SimpleNamespace(status={"link": True, "state": "idle"}, meeting=None, live=Live(live_ok), timers=Timers(),
                                  a=types.SimpleNamespace(music=None), events=[])
    brain.event = lambda kind, text, **k: brain.events.append((kind, text))
    a = types.SimpleNamespace(briefing_time="08:00", review_time="21:00", no_briefing=False, no_review=False, no_reminders=False)
    return Planner(brain, tasks, a, now=lambda: clock["t"]), tasks, brain, clock


def at(clock, h, m=0, days=0):
    clock["t"] = (MON + timedelta(days=days)).replace(hour=h, minute=m)


async def t_briefing(d):
    p, tasks, brain, clock = rig(d)
    clock["t"] = MON - timedelta(days=1)
    tasks.add("Send the report", due="today")                # Sunday's, not done: carried to Monday
    at(clock, 7)
    tasks.add("Call Sam", at="10 am")
    await p.tick(); assert brain.timers.rung == [], "not before its time"
    at(clock, 8, 1)
    brain.status["state"] = "speaking"
    await p.tick(); assert brain.timers.rung == [], "not over a reply"
    brain.status["state"] = "idle"
    await p.tick()
    assert len(brain.timers.rung) == 1, brain.timers.rung
    w = brain.timers.rung[0]
    assert w.startswith("Good morning. You have 2 things to do today, 1 carried over from before: Send the report") \
        and "Call Sam at 10 am" in w, w
    await p.tick(); assert len(brain.timers.rung) == 1, "once a day"
    p2, *_ = rig(d)                                           # a restart: still once
    p2.tasks, p2.brain, p2._now = tasks, brain, p._now
    await p2.tick(); assert len(brain.timers.rung) == 1


async def t_no_briefing_late_or_empty(d):
    p, tasks, brain, clock = rig(d)
    at(clock, 8, 30)
    await p.tick(); assert brain.timers.rung == [], "nothing due: no briefing"
    tasks.add("Late thing")
    at(clock, 11, 0, days=1)
    await p.tick(); assert brain.timers.rung == [], "the server started after the window"


async def t_reminders(d):
    p, tasks, brain, clock = rig(d)
    p.a.no_briefing = True
    tasks.add("Call Sam", due="today", at="16:00", person="Sam")
    tasks.add("Pay rent", due="today", at="16:00")
    at(clock, 15, 59); await p.tick(); assert brain.timers.rung == []
    at(clock, 16, 0)
    brain.meeting = types.SimpleNamespace(active=lambda: True)
    await p.tick(); assert brain.timers.rung == [], "not during a recording"
    brain.meeting = None
    at(clock, 16, 5); await p.tick()
    assert brain.timers.rung == ["Reminder: Call Sam.", "Reminder: Pay rent."], brain.timers.rung
    await p.tick(); assert len(brain.timers.rung) == 2
    t = tasks.find("rent")[0]; tasks.update(t["id"], at="17:00")       # moved: reminded again at its new time
    at(clock, 17, 0); await p.tick()
    assert brain.timers.rung[-1] == "Reminder: Pay rent." and len(brain.timers.rung) == 3
    at(clock, 18, 0); tasks.add("Missed", due="today", at="17:30")
    await p.tick(); assert len(brain.timers.rung) == 3, "half an hour late is too late"
    assert p.next_reminder() is None or p.next_reminder()["text"] != "Missed"


async def t_review(d):
    p, tasks, brain, clock = rig(d)
    p.a.no_briefing = True
    tasks.done(tasks.add("Gym")["id"])
    tasks.add("Send the report"); tasks.add("Book flights")
    at(clock, 21, 2)
    brain.live.on = True
    await p.tick(); assert brain.live.asked == [], "not during live mode"
    brain.live.on = False
    await p.tick()
    focus, greeting = brain.live.asked[0]
    assert focus == "review" and greeting.startswith("Good evening. You finished 1 thing today. 2 still open: ") \
        and "First, Send the report: done, move it, or drop it?" in greeting, greeting
    await p.tick(); assert len(brain.live.asked) == 1


async def t_review_without_live(d):
    p, tasks, brain, clock = rig(d, live_ok=False)
    p.a.no_briefing = True
    tasks.add("Send the report")
    at(clock, 21, 0); await p.tick()
    assert brain.timers.rung == ["Good evening. Nothing was ticked off today. 1 still open, they move to tomorrow: Send the report."], brain.timers.rung


async def t_review_all_done(d):
    p, tasks, brain, clock = rig(d)
    p.a.no_briefing = True
    tasks.done(tasks.add("Gym")["id"])
    at(clock, 21, 0); await p.tick()
    assert brain.live.asked == [] and "nothing is left for tomorrow" in brain.timers.rung[0]


async def t_no_review_without_tasks(d):
    p, tasks, brain, clock = rig(d)
    at(clock, 21, 0); await p.tick()
    assert brain.timers.rung == [] and brain.live.asked == []


async def t_midnight_rollover(d):
    p, tasks, brain, clock = rig(d)
    p.a.no_briefing = p.a.no_review = True
    tasks.add("Report", due="today")
    await p.tick()
    at(clock, 0, 1, days=1); await p.tick()
    assert tasks.get(1)["due_date"] == "2026-11-24" and tasks.get(1)["rolled"] == 1


async def t_offline(d):
    p, tasks, brain, clock = rig(d)
    tasks.add("A", due="today", at="8:00")
    brain.status["link"] = False
    at(clock, 8, 0); await p.tick()
    assert brain.timers.rung == []
    brain.status["link"] = True
    at(clock, 8, 10); await p.tick()
    assert len(brain.timers.rung) == 2 and brain.timers.rung[0] == "Reminder: A." \
        and brain.timers.rung[1].startswith("Good morning. You have 1 thing"), brain.timers.rung


TESTS = {k[2:]: v for k, v in globals().items() if k.startswith("t_")}
if __name__ == "__main__":
    bad = 0
    for name in sys.argv[1:] or TESTS:
        d = tempfile.mkdtemp()
        try:
            asyncio.run(TESTS[name](d)); print(f"ok   {name}")
        except Exception as e:
            bad += 1; import traceback; traceback.print_exc(); print(f"FAIL {name}: {e!r}")
        finally:
            shutil.rmtree(d, ignore_errors=True)
    print("PASS" if not bad else f"{bad} failed"); sys.exit(1 if bad else 0)
