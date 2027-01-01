#!/usr/bin/env python3
"""integrations/power.py: the phrases, and what is said on a power cut, a blip, the battery falling, the power coming back,
the monitor's last will, on a stand-in brain (no broker).  Run: .venv/bin/python tests/test_power.py"""
import asyncio, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from integrations import power as P
from integrations.power import PowerWatch, power_words

PHRASES = {"what's the temperature": "temperature", "what is the temperature in the server room": "temperature",
           "how hot is it": "temperature", "what's the humidity": "humidity", "how humid is it": "humidity",
           "temperature and humidity": "both", "how is the server room": "both", "server room climate": "both",
           "is the power on": "power", "is there power": "power", "power status": "power", "is the power back": "power",
           "has the electricity gone": "power", "light gone": "power", "are we on ups": None,
           "is the electricity back": "power", "is the power on now": "power"}
NOT_POWER = ("what's the weather", "temperature outside", "set the oven temperature to 200", "lights off",
             "light ring blue", "add follow ups to my list", "play power by kanye", "pair my phone", "what's pending")


class Timers:
    def __init__(self):
        self.said = []

    async def ring(self, words):
        self.said.append(words)


class Brain:
    def __init__(self):
        self.timers, self.events = Timers(), []

    def event(self, kind, text, **_):
        self.events.append((kind, text))


def state(mains=1, pct=99, runtime=0, online=1, charging=0):
    return {"mains": mains, "online": online, "batt_pct": pct, "runtime_s": runtime, "charging": charging, "outages": 318}


async def main():
    bad = []
    for text, want in PHRASES.items():
        if want is None:
            continue
        if power_words(text) != want:
            bad.append(f"{text!r}: {power_words(text)!r}, wanted {want!r}")
    for text in NOT_POWER:
        if power_words(text) is not None:
            bad.append(f"{text!r} should not be a power question: {power_words(text)!r}")

    b = Brain()
    w = PowerWatch(b, "x", 1, "u", "p", alert_after=0.3)
    asyncio.ensure_future(w._tick())
    w.on_power(state())
    await asyncio.sleep(0.05)
    assert b.timers.said == [], b.timers.said
    assert w.power_said() == "The power is on.", w.power_said()

    # a blip: off and back within the hold, nothing said
    w.on_power(state(mains=0)); await asyncio.sleep(0.1); w.on_power(state()); await asyncio.sleep(0.5)
    assert b.timers.said == [], b.timers.said

    # a cut: said once after the hold (by the tick, with no more messages), then the return; no battery talk
    w.on_power(state(mains=0, pct=60, runtime=1800)); await asyncio.sleep(0.6)
    w.on_power(state(mains=0, pct=18, runtime=500)); await asyncio.sleep(0.05)
    assert b.timers.said == ["Power cut."], b.timers.said
    assert w.power_said() == "The power is out, for under a minute now.", w.power_said()
    w.on_power(state(mains=1, pct=9, charging=1)); await asyncio.sleep(0.05)
    assert b.timers.said == ["Power cut.", "Power is back. It was down for under a minute."], b.timers.said

    # the monitor's last will, once, and its return
    w.on_power(state(online=0)); w.on_power(state(online=0)); w.on_power(state()); await asyncio.sleep(0.05)
    assert b.timers.said[2:] == ["The power monitor has gone offline.", "The power monitor is back online."], b.timers.said

    # the climate
    assert w.climate_said() == "I have no reading from the server room sensor."
    w._message("sensors/server_room/climate", b'{"temperature":23.4,"humidity":52.6}')
    w._message("sensors/server_room/status", b"online")
    assert w.climate_said() == "The server room is at 23.4 degrees and 53 percent humidity.", w.climate_said()
    assert w.climate_said("temperature") == "The server room is at 23.4 degrees."
    assert w.climate_said("humidity") == "The server room is at 53 percent humidity."
    w.climate_at = time.time() - 3600
    assert "60 minutes old" in w.climate_said() and "offline" in w.climate_said(), w.climate_said()
    w._message("power/power/state", b"not json")              # logged, not raised

    # no link to the Echo yet: logged, not raised
    b.timers = None
    w.on_power(state(online=0))

    if bad:
        print("FAIL\n  " + "\n  ".join(bad))
        sys.exit(1)
    print(f"ok: {len(PHRASES) + len(NOT_POWER)} phrases, cut / blip / return / last will, climate")


if __name__ == "__main__":
    asyncio.run(main())
