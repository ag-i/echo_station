#!/usr/bin/env python3
"""productivity/alarms.py: making, editing, repeating, ringing and keeping alarms.  Run: .venv/bin/python tests/test_alarms.py"""
import asyncio, os, sys, tempfile
from datetime import datetime, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from productivity.alarms import Alarms, next_ring

clock = [datetime(2026, 11, 25, 6, 0)]            # a Wednesday
said = []


async def ring(words, alarm=None):
    said.append(words)


def check(cond, what):
    assert cond, what
    print("ok  ", what)


async def main():
    d = tempfile.mkdtemp()
    path = os.path.join(d, "alarms.json")
    al = Alarms(path, ring=ring, now=lambda: clock[0])

    check(next_ring("07:00", [], clock[0]) == datetime(2026, 11, 25, 7, 0), "once: later today")
    check(next_ring("05:00", [], clock[0]) == datetime(2026, 11, 26, 5, 0), "once: gone today, so tomorrow")
    check(next_ring("07:00", [5, 6], clock[0]) == datetime(2026, 11, 28, 7, 0), "weekends: Saturday")

    a = al.add("7:00", "Wake up")
    check(a["time"] == "07:00" and a["said"] == "7:00 AM" and a["days"] == [], "added, time tidied")
    w = al.add("06:30", days=["mon", "tue", "wed", "thu", "fri"])
    check(w["days"] == [0, 1, 2, 3, 4] and datetime.fromtimestamp(w["next"]) == datetime(2026, 11, 25, 6, 30), "weekday alarm")

    for bad in ({"time": "25:00"}, {"days": ["xyz"]}, {"time": "nope"}):
        try:
            al.update(a["id"], bad); raise SystemExit(f"FAIL: {bad} taken")
        except ValueError:
            pass
    check(al.update(a["id"], {})["time"] == "07:00", "bad edits refused, the alarm unchanged")
    try:
        al.update("nope", {}); raise SystemExit("FAIL: no such alarm")
    except LookupError:
        pass

    e = al.update(a["id"], {"time": "06:45", "label": "  Gym   time "})
    check(e["time"] == "06:45" and e["label"] == "Gym time"
          and datetime.fromtimestamp(e["next"]) == datetime(2026, 11, 25, 6, 45), "edited: time and label, next moved")
    off = al.update(a["id"], {"enabled": False})
    check(not off["enabled"] and off["next"] is None, "turned off")
    on = al.update(a["id"], {"enabled": True})
    check(on["enabled"] and on["next"], "turned back on")

    clock[0] = datetime(2026, 11, 25, 6, 30, 1)
    await al.tick(); await asyncio.sleep(0.01)
    check(said == ["It is 6:30 AM. Your alarm."], "the weekday alarm rang")
    w2 = next(x for x in al.all() if x["id"] == w["id"])
    check(datetime.fromtimestamp(w2["next"]) == datetime(2026, 11, 26, 6, 30), "and moved to tomorrow")
    await al.tick(); await asyncio.sleep(0.01)
    check(len(said) == 1, "not twice")

    clock[0] = datetime(2026, 11, 25, 6, 45, 2)
    await al.tick(); await asyncio.sleep(0.01)
    check(said[-1] == "It is 6:45 AM. Your alarm: Gym time.", "the one-off rang, with its label")
    check(not next(x for x in al.all() if x["id"] == a["id"])["enabled"], "and turned itself off")

    al2 = Alarms(path, ring=ring, now=lambda: clock[0])
    check(len(al2.all()) == 2, "kept across a restart")

    clock[0] = datetime(2026, 11, 26, 9, 0)        # the server was down at 06:30
    await al2.tick(); await asyncio.sleep(0.01)
    check(len(said) == 2, "more than 10 minutes late: not rung")
    check(datetime.fromtimestamp(next(x for x in al2.all() if x["id"] == w["id"])["next"]) == datetime(2026, 11, 27, 6, 30),
          "but moved on")

    al2.add("20:00")
    check(al2.cancel_once() == 1 and len(al2.all()) == 2, "voice cancel: the one-off goes, repeating and off ones stay")
    al2.delete(a["id"])
    check([x["id"] for x in al2.all()] == [w["id"]], "deleted")
    print("PASS")


asyncio.run(main())
