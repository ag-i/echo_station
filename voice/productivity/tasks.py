"""Tasks: what to do, by voice (live mode's tools), from meetings (their action items) or from the dashboard.

In memory.db beside the rest of what the assistant remembers, through Memory's connection and lock.  A task is open,
done or dropped; it may have a day (due_date) and a time (due_time, for a reminder).  Open tasks whose day has passed
roll over to today, once a day: `rolled` counts how many days a task has been carried, so the briefing can say so.

Dates and times reach here as the model or the page writes them: ISO ("2026-11-23", "16:30") or the words people
use ("tomorrow", "friday", "4 pm"); parse_day / parse_time turn either into ISO, or refuse.
"""
import logging
import re
import time
from datetime import date, datetime, timedelta

log = logging.getLogger("echo.tasks")

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY, text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
    due_date TEXT, due_time TEXT, priority TEXT NOT NULL DEFAULT 'normal', project TEXT, person TEXT, notes TEXT,
    source TEXT NOT NULL DEFAULT 'voice', created REAL NOT NULL, done_at REAL, rolled INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS tasks_open ON tasks(status, due_date);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
PRIORITIES = ("high", "normal", "low")
WORD = re.compile(r"[a-z0-9']{3,}")
STOP = {"the", "and", "for", "with", "task", "tasks", "one", "that", "this", "about", "thing", "please", "todo", "mark",
        "done", "finished", "complete", "completed", "drop", "remove", "delete", "move", "change", "set", "from", "into"}


def parse_day(s, today: date) -> str | None:
    """'2026-11-23', 'today', 'tomorrow', 'friday', 'next friday', 'next week', 'in 3 days' -> ISO; None if not a day"""
    s = (s or "").strip().lower().rstrip(".")
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10]).isoformat()
    except ValueError:
        pass
    if s in ("today", "tonight", "this evening", "this morning", "now"):
        return today.isoformat()
    if s in ("tomorrow", "tmrw"):
        return (today + timedelta(days=1)).isoformat()
    if s in ("day after tomorrow", "the day after tomorrow"):
        return (today + timedelta(days=2)).isoformat()
    if s == "next week":
        return (today + timedelta(days=7 - today.weekday())).isoformat()       # its Monday
    m = re.fullmatch(r"in (\d+|a|one|two|three|four|five|six|seven) (day|days|week|weeks)", s)
    if m:
        n = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}.get(m.group(1))
        n = int(m.group(1)) if n is None else n
        return (today + timedelta(days=n * (7 if m.group(2).startswith("week") else 1))).isoformat()
    m = re.fullmatch(r"(next |this |on )?(mon|tue|wed|thu|fri|sat|sun)[a-z]*", s)
    if m:
        want = [d[:3] for d in DAYS].index(m.group(2))
        ahead = (want - today.weekday()) % 7
        if m.group(1) == "next " and ahead == 0:
            ahead = 7
        return (today + timedelta(days=ahead)).isoformat()
    return None


def parse_time(s) -> str | None:
    """'16:30', '4 pm', '4:30pm', 'noon', '9' (taken as given, 09:00) -> 'HH:MM'; None if not a time"""
    s = (s or "").strip().lower().replace(".", "")
    if not s:
        return None
    if s in ("noon", "midday"):
        return "12:00"
    if s == "midnight":
        return "00:00"
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?(?::\d{2})?\s*(am|pm|a m|p m)?", s)
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").replace(" ", "")
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    if h > 23 or mi > 59:
        return None
    return f"{h:02d}:{mi:02d}"


def say_day(iso: str | None, today: date) -> str:
    if not iso:
        return "no day"
    d = date.fromisoformat(iso)
    n = (d - today).days
    if n == 0:
        return "today"
    if n == 1:
        return "tomorrow"
    if n == -1:
        return "yesterday"
    if 1 < n < 7:
        return DAYS[d.weekday()].title()
    return d.strftime("%a %d %b")


def say_time(hhmm: str | None) -> str:
    if not hhmm:
        return ""
    h, m = map(int, hhmm.split(":"))
    ap = "am" if h < 12 else "pm"
    h12 = h % 12 or 12
    return f"{h12}{':%02d' % m if m else ''} {ap}"


class Tasks:
    def __init__(self, mem, today=None, now=None):
        self.db, self.lock = mem.db, mem.lock
        self._today = today or date.today
        self._now = now or time.time
        self.on_change: list = []                   # fns(): the planner's reminders, the memory's index
        with self.lock:
            self.db.executescript(SCHEMA)
            self.db.commit()

    def today(self) -> date:
        return self._today()

    def _rows(self, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    def _write(self, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
        for fn in self.on_change:
            try:
                fn()
            except Exception:
                pass
        return cur

    # --- in ------------------------------------------------------------------------------------------------------
    def add(self, text, due=None, at=None, priority=None, person=None, project=None, notes=None, source="voice") -> dict:
        text = " ".join(str(text or "").split())[:300]
        if not text:
            raise ValueError("a task needs words")
        day = parse_day(due, self.today()) if due else None
        if due and not day:
            raise ValueError(f"not a day: {due!r}")
        tm = parse_time(at) if at else None
        if at and not tm:
            raise ValueError(f"not a time: {at!r}")
        if tm and not day:
            day = self.today().isoformat()          # "at 4" alone means today
        pr = (priority or "normal").lower()
        pr = pr if pr in PRIORITIES else "normal"
        cur = self._write("INSERT INTO tasks(text, due_date, due_time, priority, person, project, notes, source, created) "
                          "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                          (text, day, tm, pr, (person or None), (project or None), (notes or None), source, self._now()))
        return self.get(cur.lastrowid)

    def get(self, tid: int) -> dict | None:
        r = self._rows("SELECT * FROM tasks WHERE id = ?", (int(tid),))
        return r[0] if r else None

    def update(self, tid: int, **f) -> dict:
        t = self.get(tid)
        if not t:
            raise LookupError("no such task")
        sets, args = [], []
        if f.get("text"):
            sets.append("text = ?"); args.append(" ".join(str(f["text"]).split())[:300])
        if "due" in f:
            day = parse_day(f["due"], self.today()) if f["due"] else None
            if f["due"] and not day:
                raise ValueError(f"not a day: {f['due']!r}")
            sets.append("due_date = ?"); args.append(day)
        if "at" in f:
            tm = parse_time(f["at"]) if f["at"] else None
            if f["at"] and not tm:
                raise ValueError(f"not a time: {f['at']!r}")
            sets.append("due_time = ?"); args.append(tm)
            if tm and not t["due_date"] and "due" not in f:
                sets.append("due_date = ?"); args.append(self.today().isoformat())
        for k in ("person", "project", "notes"):
            if k in f:
                sets.append(f"{k} = ?"); args.append(f[k] or None)
        if f.get("priority") in PRIORITIES:
            sets.append("priority = ?"); args.append(f["priority"])
        if f.get("status") in ("open", "done", "dropped"):
            sets.append("status = ?"); args.append(f["status"])
            sets.append("done_at = ?"); args.append(self._now() if f["status"] == "done" else None)
        if sets:
            self._write(f"UPDATE tasks SET {', '.join(sets)} WHERE id = ?", (*args, int(tid)))
        return self.get(tid)

    def done(self, tid: int) -> dict:
        return self.update(tid, status="done")

    def drop(self, tid: int) -> dict:
        return self.update(tid, status="dropped")

    def delete(self, tid: int) -> None:
        self._write("DELETE FROM tasks WHERE id = ?", (int(tid),))

    # --- finding one by the words used -------------------------------------------------------------------------
    def find(self, which, status="open") -> list[dict]:
        """The task meant: by id ("3", "task 3"), else the open tasks sharing most words with it (person and project
        count).  One when one is best, several when they tie, none when nothing shares a word"""
        which = str(which or "").strip()
        m = re.fullmatch(r"(?:task\s*|#)?(\d+)", which.lower())
        if m:
            t = self.get(int(m.group(1)))
            return [t] if t else []
        words = [w for w in WORD.findall(which.lower()) if w not in STOP]
        if not words:
            return []
        pool = self._rows("SELECT * FROM tasks WHERE status = ? ORDER BY id", (status,)) if status else \
            self._rows("SELECT * FROM tasks ORDER BY id")
        scored = []
        for t in pool:
            hay = " ".join(str(t[k] or "") for k in ("text", "person", "project")).lower()
            have = set(WORD.findall(hay))
            n = sum(1 for w in words if w in have or any(h.startswith(w[:5]) for h in have if len(w) >= 5))
            if n:
                scored.append((n, t))
        if not scored:
            return []
        best = max(n for n, _ in scored)
        return [t for n, t in scored if n == best]

    # --- lists ---------------------------------------------------------------------------------------------------
    def open_today(self) -> list[dict]:
        """What is on for today: open, due today or before (not rolled yet), or with no day at all"""
        return self._rows("SELECT * FROM tasks WHERE status = 'open' AND (due_date IS NULL OR due_date <= ?) "
                          "ORDER BY due_date IS NULL, due_time IS NULL, due_time, "
                          "CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END, id",
                          (self.today().isoformat(),))

    def upcoming(self, days: int = 7) -> list[dict]:
        t = self.today()
        return self._rows("SELECT * FROM tasks WHERE status = 'open' AND due_date > ? AND due_date <= ? "
                          "ORDER BY due_date, due_time IS NULL, due_time, id",
                          (t.isoformat(), (t + timedelta(days=days)).isoformat()))

    def overdue(self) -> list[dict]:
        return self._rows("SELECT * FROM tasks WHERE status = 'open' AND due_date < ? ORDER BY due_date, id",
                          (self.today().isoformat(),))

    def done_on(self, day: date | None = None) -> list[dict]:
        d = day or self.today()
        start = datetime(d.year, d.month, d.day).timestamp()
        return self._rows("SELECT * FROM tasks WHERE status = 'done' AND done_at >= ? AND done_at < ? ORDER BY done_at",
                          (start, start + 86400))

    def all(self, status: str | None = None, limit: int = 500) -> list[dict]:
        if status:
            return self._rows("SELECT * FROM tasks WHERE status = ? ORDER BY id DESC LIMIT ?", (status, limit))
        return self._rows("SELECT * FROM tasks ORDER BY id DESC LIMIT ?", (limit,))

    def timed(self) -> list[dict]:
        """Open tasks with a day and a time: the reminders"""
        return self._rows("SELECT * FROM tasks WHERE status = 'open' AND due_date IS NOT NULL AND due_time IS NOT NULL")

    def which(self, name: str) -> list[dict]:
        name = (name or "today").lower()
        if name in ("today", "pending", "now", "open"):
            return self.open_today()
        if name == "tomorrow":
            d = (self.today() + timedelta(days=1)).isoformat()
            return self._rows("SELECT * FROM tasks WHERE status = 'open' AND due_date = ? ORDER BY due_time IS NULL, due_time, id", (d,))
        if name in ("week", "upcoming", "later"):
            return self.upcoming(7)
        if name == "overdue":
            return self.overdue()
        if name in ("done", "done_today", "finished"):
            return self.done_on()
        if name == "all":
            return self.all("open")
        return self.open_today()

    # --- rollover ------------------------------------------------------------------------------------------------
    def rollover(self) -> int:
        """Open tasks whose day has passed move to today, once a day; how many moved"""
        today = self.today().isoformat()
        with self.lock:
            row = self.db.execute("SELECT value FROM meta WHERE key = 'rolled_on'").fetchone()
            if row and row[0] == today:
                return 0
            cur = self.db.execute("UPDATE tasks SET due_date = ?, rolled = rolled + 1 WHERE status = 'open' "
                                  "AND due_date IS NOT NULL AND due_date < ?", (today, today))
            self.db.execute("INSERT INTO meta VALUES ('rolled_on', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                            (today,))
            self.db.commit()
        if cur.rowcount:
            for fn in self.on_change:
                try:
                    fn()
                except Exception:
                    pass
        return cur.rowcount

    # --- words for speech ----------------------------------------------------------------------------------------
    def line(self, t: dict) -> str:
        """One task as the model and the speaker see it"""
        bits = [f"[{t['id']}] {t['text']}"]
        if t["due_date"]:
            bits.append(say_day(t["due_date"], self.today()) + (" at " + say_time(t["due_time"]) if t["due_time"] else ""))
        if t["priority"] != "normal":
            bits.append(t["priority"] + " priority")
        if t.get("person"):
            bits.append("with " + t["person"])
        if t["rolled"]:
            bits.append(f"carried over {t['rolled']} day{'s' if t['rolled'] != 1 else ''}")
        if t["status"] != "open":
            bits.append(t["status"])
        return ", ".join(bits)

    def spoken_list(self, tasks: list[dict], most: int = 5) -> str:
        """'call Sam at 4 pm, the budget, and 2 more' for the speaker"""
        names = [t["text"] + (f" at {say_time(t['due_time'])}" if t["due_time"] else "") for t in tasks[:most]]
        if len(tasks) > most:
            names.append(f"{len(tasks) - most} more")
        if len(names) > 1:
            return ", ".join(names[:-1]) + ", and " + names[-1]
        return names[0] if names else ""

    def greeting(self) -> str:
        """What a "what's pending" session opens with: today's list, read out, not made up"""
        self.rollover()
        today = self.open_today()
        if not today:
            up = self.upcoming(7)
            return ("Nothing pending today. " + (f"Next up: {up[0]['text']}, {say_day(up[0]['due_date'], self.today())}. "
                                                 if up else "") + "What do you want to add?")
        carried = [t for t in today if t["rolled"]]
        n = len(today)
        s = f"You have {n} thing{'s' if n != 1 else ''} today"
        s += f", {len(carried)} carried over" if carried else ""
        return s + f": {self.spoken_list(today)}. Where do you want to start?"

    def profile(self) -> str:
        """For the model's prompt: today's open tasks, a line each"""
        today = self.open_today()
        if not today:
            return "Tasks: nothing open today."
        return "Tasks open today (id in brackets; use the tools to change them):\n" + "\n".join(self.line(t) for t in today[:25])


def run_tool(t, mem, name: str, args: dict) -> str:
    """One of voice/live.py's TASK_TOOLS, done: what the model is told back (live mode and one-shot requests)"""
    if name == "add_task":
        got = t.add(args.get("text"), due=args.get("due") or None, at=args.get("time") or None,
                    priority=args.get("priority") or None, person=args.get("person") or None)
        log.info('task added "%s"', got["text"])
        return "added: " + t.line(got)
    if name == "list_tasks":
        which = str(args.get("which") or "today")
        rows = t.which(which)
        return "\n".join(t.line(x) for x in rows) if rows else f"no tasks ({which})"
    if name == "add_note":
        text = " ".join(str(args.get("text") or "").split())
        if not text:
            return "error: no note"
        about = str(args.get("about") or "").strip()
        mem.remember(f"Note{f' about {about}' if about else ''} ({datetime.now():%d %b}): {text}")
        log.info('live: note "%s"', text)
        return "noted"
    matches = t.find(args.get("which"))
    if not matches:
        return "no open task matches that; list_tasks shows them"
    if len(matches) > 1:
        return "several match, ask which one:\n" + "\n".join(t.line(x) for x in matches[:5])
    one = matches[0]
    if name == "complete_task":
        t.done(one["id"])
        left = len(t.open_today())
        log.info('task done "%s"', one["text"])
        return f"done: {one['text']}. {left} left today."
    if name == "drop_task":
        t.drop(one["id"])
        log.info('task dropped "%s"', one["text"])
        return f"dropped: {one['text']}"
    fields = {k2: args[k1] for k1, k2 in (("due", "due"), ("time", "at"), ("text", "text"), ("priority", "priority"))
              if args.get(k1)}
    got = t.update(one["id"], **fields)
    log.info('task changed "%s"', got["text"])
    return "changed: " + t.line(got)
