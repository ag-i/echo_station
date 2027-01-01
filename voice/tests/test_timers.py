#!/usr/bin/env python3
"""server.py's timer and alarm words.  Run: .venv/bin/python tests/test_timers.py"""
import os, sys
from datetime import datetime
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from server import timer_request

EVE = datetime(2026, 11, 22, 23, 50)        # when "12.15 a.m." was asked
MORNING = datetime(2026, 11, 23, 6, 0)
CASES = [
    (EVE, "Sir, set a timer for 12.15 a.m.", "12:15 AM", 23),
    (EVE, "set an alarm for 12:15 am", "12:15 AM", 23),
    (EVE, "set an alarm for 12 15 a m", "12:15 AM", 23),
    (EVE, "set a timer for 12.15", "12:15 AM", 23),        # no am/pm: the next one, a quarter past midnight
    (EVE, "wake me at 7", "07:00 AM", 23),
    (MORNING, "set an alarm for 7", "07:00 AM", 23),
    (MORNING, "set an alarm for 7.30 pm", "07:30 PM", 23),
    (MORNING, "set an alarm for 6 in the evening", "06:00 PM", 23),
    (MORNING, "set an alarm for 18:45", "06:45 PM", 23),
    (MORNING, "set an alarm at 12 noon", "12:00 PM", 23),
    (EVE, "set an alarm at 12 noon", "12:00 PM", 23),
    (MORNING, "set an alarm for 12 midnight", "12:00 AM", 23),
]
for now, text, said, day in CASES:
    kind, when, spoken = timer_request(text, now)
    assert kind == "set" and isinstance(when, datetime), (text, kind, when)
    assert when.strftime("%I:%M %p") == said, (text, when)
    assert when > now and (when - now).total_seconds() < 86400, (text, when)
assert timer_request("set a timer for 10 minutes", EVE)[1] == 600
assert timer_request("set a timer for 1 hour 30 minutes", EVE)[1] == 5400
assert timer_request("set a timer for 5 30 minutes", EVE)[0] == "set"
print("ok   alarms: dots, spaces, a.m. spelt any way, the next of the two without am/pm; durations as before\nPASS")
