"""Spoken numbers, durations and clock times, and the words that set a timer or an alarm."""
import re
from datetime import datetime, timedelta


# Timers and alarms.  The Echo's own timers come from Home Assistant (proto_esphome.c) and Wyoming
# carries no timer events at all, so they are kept here and announced by sending audio to the Echo:
# proto_wyoming.c passes "audio-start" straight to core_tts_begin, with no pipeline needed.


UNITS = {"second": 1, "seconds": 1, "sec": 1, "secs": 1,
         "minute": 60, "minutes": 60, "min": 60, "mins": 60,
         "hour": 3600, "hours": 3600, "hr": 3600, "hrs": 3600}
WORD_NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
            "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
            "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty-five": 45,
            "fifty": 50, "sixty": 60, "half": 0.5, "quarter": 0.25}


def spoken_number(w: str):
    w = w.strip().lower()
    if w.isdigit():
        return float(w)
    return WORD_NUM.get(w)


def parse_duration(text: str):
    """Seconds from "10 minutes", "an hour and a half", "2 min 30 sec"; None if there is none."""
    total, found = 0.0, False
    low0 = text.lower()
    m = re.search(r"([a-z0-9\-]+)\s+and\s+a\s+half\s+(seconds?|secs?|minutes?|mins?|hours?|hrs?)", low0)
    if m and (n := spoken_number(m.group(1))) is not None:
        u = UNITS[m.group(2)]
        return n * u + u / 2
    if re.search(r"half an hour", low0):
        return 1800.0
    if re.search(r"an?\s+hour\s+and\s+a\s+half", low0):
        return 5400.0
    for num, unit in re.findall(r"([a-z0-9\-]+)\s+(seconds?|secs?|minutes?|mins?|hours?|hrs?)", low0):
        n = spoken_number(num)
        if n is None:
            continue
        total += n * UNITS[unit]
        found = True
    return total if found and total > 0 else None


def parse_clock(text: str, now: datetime):
    """The next datetime matching "at 7", "for 7:30 pm", "at 18:45", "for 12.15 a.m."; None if there is none.

    Speech to text writes times its own ways: "12.15", "12:15", "7 30"; "a.m.", "am", "a m".  Without am or pm a time of
    1 to 12 is whichever of the two comes next ("at 7" said at 19:00 is 7 the next morning, at 06:00 this morning):
    taking it as morning set "for 12.15" to noon when it was meant for a quarter past midnight (seen 2026-11-23)."""
    m = re.search(r"\b(?:at|for|till|until|to)\s+(\d{1,2})(?:[:.](\d{2})|\s(\d{2})(?!\s*(?:min|sec|hour)))?\s*"
                  r"(a\.?\s?m\.?|p\.?\s?m\.?|o'?clock|in the (?:morning|afternoon|evening)|at night|tonight)?",
                  text.lower())
    if not m:
        return None
    hour, minute = int(m.group(1)), int(m.group(2) or m.group(3) or 0)
    ampm = (m.group(4) or "").replace(".", "").replace(" ", "")
    pm = ampm.startswith("p") or ampm in ("intheafternoon", "intheevening", "atnight", "tonight")
    am = ampm.startswith("a") or ampm == "inthemorning"
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        return None
    if hour == 12 and re.search(r"\bnoon\b|\bmidday\b", text.lower()):
        pm = True
    elif hour == 12 and re.search(r"\bmidnight\b", text.lower()):
        am = True
    if pm and hour < 12:
        hour += 12
    elif am and hour == 12:
        hour = 0
    def next_at(h):
        w = now.replace(hour=h, minute=minute, second=0, microsecond=0)
        return w + timedelta(days=1) if w <= now else w
    if not (am or pm) and 1 <= hour <= 12:               # the sooner of the two
        return min(next_at(hour % 12), next_at(hour % 12 + 12))
    return next_at(hour)


def say_duration(secs: float) -> str:
    secs = int(round(secs))
    h, m, sec = secs // 3600, (secs % 3600) // 60, secs % 60
    bits = [f"{h} hour" + ("s" if h != 1 else "") if h else "",
            f"{m} minute" + ("s" if m != 1 else "") if m else "",
            f"{sec} second" + ("s" if sec != 1 else "") if sec and not h else ""]
    said = ", ".join(b for b in bits if b)
    return said or "no time"


def timer_request(text: str, now: datetime):
    """("set", seconds|datetime, spoken) / ("cancel", …) / ("list", …) / None."""
    t = text.strip().strip(".!?").lower()
    if re.search(r"\b(cancel|stop|delete|turn off)\b.*\b(timer|alarm)s?\b", t):
        return ("cancel", None, None)
    if re.search(r"(timer|alarm)s?", t) and re.search(
            r"how long|how much time|how many|what timers|what alarms|any timers|any alarms|"
            r"do i have|is there a|left on", t):
        return ("list", None, None)
    if not re.search(r"\b(timer|alarm|remind me|wake me)\b", t):
        return None
    secs = parse_duration(t)
    if secs:
        return ("set", secs, say_duration(secs))
    when = parse_clock(t, now)
    if when:
        return ("set", when, when.strftime("%I:%M %p").lstrip("0"))
    return ("unclear", None, None)
