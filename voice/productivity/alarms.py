"""Alarms: a time of day, a label, the days it repeats on (none: once), on or off.  Kept in alarms.json, so a restart
or the Echo's link dropping loses none; set by voice ("set an alarm for 7") or made and edited on the dashboard.

A tick every TICK_S, like productivity/planner.py, rather than one sleep per alarm: an edit, a restart or the clock moving need
nothing of their own.  Each alarm keeps the next time it rings ("next", epoch seconds).  Once that has passed it rings,
if it is not more than LATE_S late (the server was down at the time: an alarm an hour late is no use), and then moves
on to the next day it repeats on, or turns itself off if it rang once.  The dashboard runs in its own threads, the tick
on the asyncio loop: everything here goes through one lock.
"""
import asyncio
import json
import re
import logging
import os
import threading
import time
import uuid
from datetime import datetime, timedelta

log = logging.getLogger("echo.alarms")

TICK_S = 1.0
LATE_S = 600.0
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")       # datetime.weekday() order


def parse_hhmm(s: str) -> tuple[int, int]:
    h, m = (int(x) for x in str(s).strip().split(":"))
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError(f"no such time: {s}")
    return h, m


def say_hhmm(s: str) -> str:
    h, m = parse_hhmm(s)
    return datetime(2000, 1, 1, h, m).strftime("%I:%M %p").lstrip("0")


def next_ring(at: str, days: list[int], now: datetime) -> datetime:
    """The first time after now that at (HH:MM) falls on one of days (weekday numbers; none: any day)."""
    h, m = parse_hhmm(at)
    for add in range(8):
        d = (now + timedelta(days=add)).replace(hour=h, minute=m, second=0, microsecond=0)
        if d > now and (not days or d.weekday() in days):
            return d
    raise ValueError("no day to ring on")


def clean_days(days) -> list[int]:
    out = set()
    for d in days or []:
        if isinstance(d, str) and d[:3].lower() in DAYS:
            out.add(DAYS.index(d[:3].lower()))
        elif isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 6:
            out.add(d)
        else:
            raise ValueError(f"no such day: {d}")
    return sorted(out)


class Alarms:
    def __init__(self, path: str, ring=None, now=None):
        self.path = path
        self.ring = ring                       # async fn(words, alarm): rings it on the Echo
        self._now = now or datetime.now
        self.lock = threading.Lock()
        self.items: list[dict] = []
        self._load()

    # --- the file ------------------------------------------------------------------------------------------------
    def _load(self) -> None:
        try:
            with open(self.path) as f:
                self.items = json.load(f).get("alarms", [])
        except FileNotFoundError:
            self.items = []
        except Exception as e:
            log.error("alarms: %s unreadable (%s): starting empty, the file kept as .bad", self.path, e)
            os.replace(self.path, self.path + ".bad")
            self.items = []

    def _save(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"alarms": self.items}, f, indent=1)
        os.replace(tmp, self.path)

    # --- what the dashboard and the voice see --------------------------------------------------------------------
    def _view(self, a: dict) -> dict:
        return dict(a, said=say_hhmm(a["time"]), day_names=[DAYS[d] for d in a["days"]])

    def all(self) -> list[dict]:
        with self.lock:
            return [self._view(a) for a in sorted(self.items, key=lambda a: (not a["enabled"], a["next"] or 0, a["time"]))]

    def _fields(self, a: dict, d: dict) -> None:
        if "time" in d:
            h, m = parse_hhmm(d["time"])
            a["time"] = f"{h:02d}:{m:02d}"
        if "label" in d:
            a["label"] = " ".join(str(d["label"] or "").split())[:60]
        if "days" in d:
            a["days"] = clean_days(d["days"])
        if "enabled" in d:
            a["enabled"] = bool(d["enabled"])
        a["next"] = next_ring(a["time"], a["days"], self._now()).timestamp() if a["enabled"] else None

    def add(self, time_: str, label: str = "", days=(), enabled: bool = True) -> dict:
        a = {"id": uuid.uuid4().hex[:8], "time": "00:00", "label": "", "days": [], "enabled": True, "next": None,
             "created": time.time()}
        self._fields(a, {"time": time_, "label": label, "days": list(days), "enabled": enabled})
        with self.lock:
            self.items.append(a)
            self._save()
        log.info("alarm %s set for %s%s", a["id"], a["time"], f" ({a['label']})" if a["label"] else "")
        return self._view(a)

    def update(self, aid: str, d: dict) -> dict:
        with self.lock:
            a = next((x for x in self.items if x["id"] == aid), None)
            if a is None:
                raise LookupError("no such alarm")
            b = dict(a)
            self._fields(b, d)                  # all checked before any of it is kept
            a.update(b)
            self._save()
            return self._view(a)

    def delete(self, aid: str) -> None:
        with self.lock:
            n = len(self.items)
            self.items = [x for x in self.items if x["id"] != aid]
            if len(self.items) == n:
                raise LookupError("no such alarm")
            self._save()

    def skip(self, aid: str) -> dict:
        """The next ring of a repeating alarm left out ("not tonight"); it rings again on its next day after that"""
        with self.lock:
            a = next((x for x in self.items if x["id"] == aid), None)
            if a is None:
                raise LookupError("no such alarm")
            if not a["days"] or not a["enabled"] or not a["next"]:
                raise ValueError("only a repeating alarm that is on can skip a day")
            a["next"] = next_ring(a["time"], a["days"], datetime.fromtimestamp(a["next"])).timestamp()
            self._save()
            return self._view(a)

    def find(self, hour: int | None = None, minute: int | None = None, ampm: str = "") -> list[dict]:
        """Alarms at a time said ("11:30": 11:30 or 23:30 unless am/pm was said; no minute: any minute of that hour),
        the ones that are on and ring soonest first"""
        out = []
        for a in self.all():
            h, m = parse_hhmm(a["time"])
            if hour is not None:
                if ampm == "am" and not (h % 12 == hour % 12 and h < 12):
                    continue
                if ampm == "pm" and not (h % 12 == hour % 12 and h >= 12):
                    continue
                if not ampm and h % 12 != hour % 12 and h != hour:
                    continue
            if minute is not None and m != minute:
                continue
            out.append(a)
        return out

    def cancel_once(self) -> int:
        """Voice's "cancel the alarm": the ones that ring once go; repeating ones are left for the dashboard."""
        with self.lock:
            n = len(self.items)
            self.items = [x for x in self.items if x["days"] or not x["enabled"]]
            if len(self.items) != n:
                self._save()
            return n - len(self.items)

    def pending(self) -> list[tuple[str, float]]:
        """(what it is, seconds until it rings) of the ones that are on, soonest first"""
        now = time.time()
        with self.lock:
            on = sorted((a for a in self.items if a["enabled"] and a["next"]), key=lambda a: a["next"])
            return [(a["label"] or say_hhmm(a["time"]), max(0.0, a["next"] - now)) for a in on]

    # --- ringing -------------------------------------------------------------------------------------------------
    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception as e:
                log.warning("alarms: %s", e)
            await asyncio.sleep(TICK_S)

    async def tick(self) -> list[dict]:
        now = self._now()
        due, changed = [], False
        with self.lock:
            for a in self.items:
                if not a["enabled"] or not a["next"] or a["next"] > now.timestamp():
                    continue
                changed = True
                late = now.timestamp() - a["next"]
                if late <= LATE_S:
                    due.append(dict(a))
                else:
                    log.warning("alarm %s for %s missed by %d min (the server was not running)", a["id"], a["time"], late // 60)
                if a["days"]:
                    a["next"] = next_ring(a["time"], a["days"], now).timestamp()
                else:
                    a["enabled"], a["next"] = False, None
            if changed:
                self._save()
        for a in due:                    # each on its own: a ring lasts until it is stopped, the ticks go on
            words = f"It is {say_hhmm(a['time'])}. Your alarm" + (f": {a['label']}." if a["label"] else ".")
            log.info("alarm %s due: %s", a["id"], words)
            if self.ring:
                asyncio.get_running_loop().create_task(self._ring(words, a))
        return due

    async def _ring(self, words: str, a: dict) -> None:
        try:
            await self.ring(words, a)
        except Exception as e:
            log.error("ringing alarm: %s", e)


# --- what is said about alarms already set -----------------------------------------------------------------------------
# "What's my next alarm", "what alarms do I have", "disable my 11:30 alarm", "skip tonight's alarm", "turn my 8 alarm back
# on", "delete the 7:30 alarm".  Setting one ("set an alarm for 7") stays productivity/timer_words.py's timer_request.  Speech to text
# writes 11:30 as "1130", "11 30", "11.30" or "11:30".


ABOUT_RE = re.compile(r"\balarms?\b")
SET_RE = re.compile(r"\b(set|make|create|add|new|wake me)\b")
TIME_RE = re.compile(r"\b(\d{1,2})(?:[:.]?(\d{2})|\s(\d{2}))?\s*(a\.?\s?m\b\.?|p\.?\s?m\b\.?)?(?=\W|$)")
OFF_RE = re.compile(r"\b(skip|disable|turn (it )?off|turn off|switch off|cancel|stop|deactivate|don'?t (ring|wake)|no alarm)\b")
DELETE_RE = re.compile(r"\b(delete|remove|get rid of|clear)\b")
ON_RE = re.compile(r"\b(enable|turn (it )?on|turn on|switch on|activate|turn .* back on|re-?enable)\b")
SKIP_RE = re.compile(r"\b(skip|today|tonight|this (morning|evening|afternoon|time)|just once|only once)\b")
NEXT_RE = re.compile(r"\bnext\b|\bwhen\b|\bwhat time\b|\bwhat'?s my alarm\b|\bis my alarm\b")
LIST_RE = re.compile(r"\b(what|which|any|list|how many|do i have|tell me)\b")


def said_time(text: str):
    """(hour, minute or None, "am"/"pm"/"") of the first time in text, or None"""
    m = TIME_RE.search(text)
    if not m:
        return None
    h, mi = int(m.group(1)), m.group(2) or m.group(3)
    ampm = (m.group(4) or "").replace(".", "").replace(" ", "").lower()[:2]
    if not 0 <= h <= 23 or (mi and int(mi) > 59):
        return None
    return h, int(mi) if mi else None, ampm


def when_said(ts: float, now: datetime) -> str:
    d = datetime.fromtimestamp(ts)
    hm = d.strftime("%I:%M %p").lstrip("0")
    if d.date() == now.date():
        return f"{hm} tonight" if d.hour >= 18 else f"{hm} today"
    if d.date() == (now + timedelta(days=1)).date():
        return f"{hm} tomorrow"
    return f"{hm} on {d.strftime('%A')}"


def repeats_said(a: dict) -> str:
    k = ",".join(map(str, a["days"]))
    return {"": "once", "0,1,2,3,4,5,6": "every day", "0,1,2,3,4": "on weekdays", "5,6": "at weekends"}.get(
        k, "on " + ", ".join(datetime(2026, 11, 23 + d).strftime("%A") for d in a["days"]))


def voice(al: "Alarms", text: str, now: datetime | None = None) -> str | None:
    """The reply to something said about alarms already set, done; None: not that (core/handle.py goes on)"""
    t = text.strip().strip(".!?").lower()
    if not ABOUT_RE.search(t) or (SET_RE.search(t) and not (OFF_RE.search(t) or ON_RE.search(t) or DELETE_RE.search(t))):
        return None
    now = now or datetime.now()
    tm = said_time(t)
    picked = al.find(*tm) if tm else al.all()
    on = [a for a in picked if a["enabled"] and a["next"]]
    everyone = al.all()

    def which() -> str:
        return "Which one? You have alarms at " + ", ".join(a["said"] for a in everyone[:-1]) + \
            (" and " if len(everyone) > 1 else "") + everyone[-1]["said"] + "."

    if DELETE_RE.search(t) or OFF_RE.search(t) or ON_RE.search(t):
        if not everyone:
            return "You have no alarms set."
        if tm and not picked:
            return f"You have no alarm at {say_hhmm(f'{tm[0]:02d}:{tm[1] or 0:02d}')}. " + which()
        want_on = bool(ON_RE.search(t)) and not OFF_RE.search(t)
        pool = picked if tm else (on if not want_on else [a for a in everyone if not a["enabled"]]) or everyone
        if not tm and len(pool) > 1 and "next" in t:
            pool = pool[:1]                                    # "turn off my next alarm": the soonest one
        day = (now.date() if re.search(r"\b(today|tonight|this (morning|afternoon|evening))\b", t)
               else (now + timedelta(days=1)).date() if "tomorrow" in t else None)
        if not tm and len(pool) > 1 and day:                   # "skip tonight's alarm": the one that rings then
            then = [a for a in pool if a["next"] and datetime.fromtimestamp(a["next"]).date() == day
                    and ("tonight" not in t or datetime.fromtimestamp(a["next"]).hour >= 18)]
            pool = then or pool
        if not tm and len(pool) > 1 and not re.search(r"\ball\b", t):
            return which()
        done = []
        for a in pool:
            if DELETE_RE.search(t):
                al.delete(a["id"]); done.append(f"Deleted your {a['said']} alarm")
            elif want_on:
                b = al.update(a["id"], {"enabled": True})
                done.append(f"Your {a['said']} alarm is on, ringing {repeats_said(b)}; next at {when_said(b['next'], now)}")
            elif "tomorrow" in t and a["days"] and a["enabled"] and a["next"] and \
                    datetime.fromtimestamp(a["next"]).date() == now.date():
                done.append(f"Your {a['said']} alarm still rings {when_said(a['next'], now).split(' ', 2)[-1]}: "
                            f"I can only skip its next ring. Ask me after it has rung, or turn it off")
            elif (SKIP_RE.search(t) or "tomorrow" in t) and a["days"] and a["enabled"] and a["next"]:
                skipped = when_said(a["next"], now)
                b = al.skip(a["id"])
                done.append(f"Okay, your {a['said']} alarm will not ring {skipped.split(' ', 2)[-1]}. "
                            f"It rings again at {when_said(b['next'], now)}")
            elif not a["enabled"]:
                done.append(f"Your {a['said']} alarm was already off")
            else:
                al.update(a["id"], {"enabled": False})
                done.append(f"Your {a['said']} alarm is off" + (". Turn it back on any time" if a["days"] else ""))
        return ". ".join(done) + "."

    if NEXT_RE.search(t) and not re.search(r"\b(alarms|how many|list)\b", t):
        if not on:
            return "You have no alarm set." if not tm else "You have no alarm at that time that is on."
        a = on[0]
        return f"Your next alarm is at {when_said(a['next'], now)}" + (f", {a['label']}" if a["label"] else "") + "."

    if LIST_RE.search(t):
        if not everyone:
            return "You have no alarms set."
        bits = [f"{a['said']} {repeats_said(a)}" + ("" if a["enabled"] else ", off") for a in everyone]
        return f"You have {len(bits)} alarm{'s' if len(bits) != 1 else ''}: " + "; ".join(bits) + "."
    return None
