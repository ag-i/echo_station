#!/usr/bin/env python3
"""productivity/tasks.py on a fake clock.  Run: .venv/bin/python tests/test_tasks.py"""
import os, shutil, sys, tempfile
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from memory.facts import Memory
from productivity.tasks import Tasks, parse_day, parse_time, say_time

SUN = date(2026, 11, 22)                       # a Sunday


def fresh(d, day=SUN):
    clock = {"d": day}
    t = Tasks(Memory(os.path.join(d, "m.db")), today=lambda: clock["d"])
    return t, clock


def t_parsing(d):
    assert parse_day("tomorrow", SUN) == "2026-11-23" and parse_day("today", SUN) == "2026-11-22"
    assert parse_day("friday", SUN) == "2026-11-27" and parse_day("Sunday", SUN) == "2026-11-22"
    assert parse_day("next sunday", SUN) == "2026-11-29" and parse_day("next week", SUN) == "2026-11-23"
    assert parse_day("in 3 days", SUN) == "2026-11-25" and parse_day("in two weeks", SUN) == "2026-12-06"
    assert parse_day("2026-12-01", SUN) == "2026-12-01" and parse_day("whenever", SUN) is None
    assert parse_time("4 pm") == "16:00" and parse_time("4:30pm") == "16:30" and parse_time("16:05") == "16:05"
    assert parse_time("12 am") == "00:00" and parse_time("noon") == "12:00" and parse_time("25:00") is None
    assert parse_time("soon") is None and say_time("16:00") == "4 pm" and say_time("09:30") == "9:30 am"


def t_add_find_done(d):
    t, _ = fresh(d)
    a = t.add("Call Sam about the budget", due="tomorrow", at="4 pm", person="Sam")
    b = t.add("Buy milk", priority="high")
    c = t.add("Send the budget report", due="today")
    assert a["due_date"] == "2026-11-23" and a["due_time"] == "16:00" and b["priority"] == "high"
    assert t.add("Water plants", at="18:00")["due_date"] == "2026-11-22", "a time alone is today"
    assert [x["id"] for x in t.find("milk")] == [b["id"]]
    assert {x["id"] for x in t.find("the budget one")} == {a["id"], c["id"]}, "a tie gives both"
    assert [x["id"] for x in t.find("sam")] == [a["id"]], "the person counts"
    assert [x["id"] for x in t.find("task 2")] == [b["id"]] and t.find("zebra") == []
    t.done(b["id"])
    assert t.find("milk") == [] and [x["text"] for x in t.done_on()] == ["Buy milk"]
    assert [x["text"] for x in t.open_today()] == ["Water plants", "Send the budget report"], [x["text"] for x in t.open_today()]
    assert [x["text"] for x in t.which("tomorrow")] == ["Call Sam about the budget"]
    up = t.update(c["id"], due="friday", priority="low")
    assert up["due_date"] == "2026-11-27" and up["priority"] == "low"
    try:
        t.add("x", due="someday"); raise AssertionError("a bad day was taken")
    except ValueError:
        pass
    t.drop(a["id"]); assert t.get(a["id"])["status"] == "dropped"


def t_rollover(d):
    t, clock = fresh(d)
    a = t.add("Report", due="today")
    b = t.add("Undated")
    c = t.add("Friday thing", due="friday")
    t.done(t.add("Finished", due="today")["id"])
    clock["d"] = SUN + timedelta(days=2)                    # two days later, nothing done
    assert [x["id"] for x in t.overdue()] == [a["id"]]
    assert t.rollover() == 1 and t.rollover() == 0, "once a day"
    r = t.get(a["id"])
    assert r["due_date"] == "2026-11-24" and r["rolled"] == 1
    assert t.get(b["id"])["due_date"] is None and t.get(c["id"])["due_date"] == "2026-11-27"
    clock["d"] += timedelta(days=1)
    assert t.rollover() == 1 and t.get(a["id"])["rolled"] == 2
    assert "carried over 2 days" in t.line(t.get(a["id"]))
    g = t.greeting()
    assert g.startswith("You have 2 things today, 1 carried over: ") and "Report" in g, g


def t_greeting_empty(d):
    t, _ = fresh(d)
    assert t.greeting().startswith("Nothing pending today. What")
    t.add("Dentist", due="friday", at="10 am")
    assert "Next up: Dentist, Friday." in t.greeting()
    assert t.profile() == "Tasks: nothing open today."


def t_changes_told(d):
    t, _ = fresh(d)
    seen = []
    t.on_change.append(lambda: seen.append(1))
    x = t.add("A"); t.update(x["id"], at="5 pm"); t.done(x["id"])
    assert len(seen) == 3


TESTS = {k[2:]: v for k, v in globals().items() if k.startswith("t_")}
if __name__ == "__main__":
    bad = 0
    for name in sys.argv[1:] or TESTS:
        d = tempfile.mkdtemp()
        try:
            TESTS[name](d); print(f"ok   {name}")
        except Exception as e:
            bad += 1; import traceback; traceback.print_exc(); print(f"FAIL {name}: {e!r}")
        finally:
            shutil.rmtree(d, ignore_errors=True)
    print("PASS" if not bad else f"{bad} failed"); sys.exit(1 if bad else 0)
