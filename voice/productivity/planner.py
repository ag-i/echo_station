"""The Echo speaking up about tasks without being asked: a morning briefing, a reminder at a task's time, an evening
review that goes through what is left (live mode, focus "review").  And the midnight rollover.

A tick every TICK_S rather than timers: a restart, a clock change or a task moved just before its time need nothing
of their own.  Each has a window: the briefing within BRIEF_WINDOW of its time, so starting the server at noon does
not brief; the review within REVIEW_WINDOW; a reminder within REMIND_WINDOW of its time.  What was done is kept in
memory.db's meta (productivity/tasks.py), so a restart does not say it twice.  While the Echo is busy (recording a meeting, in live
mode, mid-request, its link down) a tick does nothing and the next one tries again, inside the window.
"""
import asyncio
import logging
from datetime import datetime, timedelta

from productivity.tasks import say_time

log = logging.getLogger("echo.planner")

TICK_S = 15.0
BRIEF_WINDOW = timedelta(hours=2)
REVIEW_WINDOW = timedelta(minutes=90)
REMIND_WINDOW = timedelta(minutes=15)


def hhmm(s: str):
    h, m = (int(x) for x in s.split(":"))
    return h, m


class Planner:
    def __init__(self, brain, tasks, args, now=None):
        self.brain, self.tasks, self.a = brain, tasks, args
        self._now = now or datetime.now
        self.last_day = None
        self.said: list[tuple[str, str]] = []              # (kind, words): what it said, newest last (tests, the page)

    # --- what was done, across restarts --------------------------------------------------------------------------
    def _done(self, key: str) -> bool:
        with self.tasks.lock:
            return bool(self.tasks.db.execute("SELECT 1 FROM meta WHERE key = ?", (key,)).fetchone())

    def _mark(self, key: str) -> None:
        with self.tasks.lock:
            self.tasks.db.execute("INSERT OR REPLACE INTO meta VALUES (?, '1')", (key,))
            self.tasks.db.commit()

    # --- is now a good moment ------------------------------------------------------------------------------------
    def busy(self, listening: bool = False) -> str | None:
        """Why not now, or None.  listening: the review opens the microphone, so music playing counts too"""
        b = self.brain
        if not b.status.get("link"):
            return "the Echo is not linked"
        if b.meeting and b.meeting.active():
            return "a meeting is being recorded"
        if b.live and b.live.active():
            return "live mode is on"
        if b.status.get("state") in ("listening", "thinking", "speaking"):
            return "it is answering a request"
        if listening and b.a.music:
            try:
                st = b.music_call_get("/status")
                if st.get("playing") and not st.get("paused"):
                    return "music is playing"
            except Exception:
                pass
        return None

    async def _say(self, kind: str, words: str) -> None:
        self.said.append((kind, words))
        self.brain.event("task", f"{kind}: {words}")
        await self.brain.timers.ring(words)

    # --- the ticks -----------------------------------------------------------------------------------------------
    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception as e:
                log.warning("planner: %s", e)
            await asyncio.sleep(TICK_S)

    async def tick(self) -> None:
        now = self._now()
        day = now.date().isoformat()
        if day != self.last_day:
            moved = await asyncio.to_thread(self.tasks.rollover)
            if moved:
                log.info("planner: %d task%s rolled over to today", moved, "" if moved == 1 else "s")
            self.last_day = day
        if not self.a.no_reminders:
            await self._reminders(now)
        if not self.a.no_briefing:
            await self._briefing(now)
        if not self.a.no_review:
            await self._review(now)

    def _at(self, now: datetime, s: str) -> datetime:
        h, m = hhmm(s)
        return now.replace(hour=h, minute=m, second=0, microsecond=0)

    async def _briefing(self, now: datetime) -> None:
        at = self._at(now, self.a.briefing_time)
        key = f"briefed {now.date()}"
        if not (at <= now < at + BRIEF_WINDOW) or self._done(key):
            return
        if (why := self.busy()):
            return log.debug("planner: briefing waits: %s", why)
        self._mark(key)
        today = self.tasks.open_today()
        if not today:
            log.info("planner: nothing due today, no briefing")
            return
        carried = [t for t in today if t["rolled"]]
        n = len(today)
        words = f"Good morning. You have {n} thing{'s' if n != 1 else ''} to do today"
        if carried:
            words += (f", {len(carried)} carried over from before: " + self.tasks.spoken_list(carried, 3)
                      + (". Also: " + self.tasks.spoken_list([t for t in today if not t["rolled"]], 4)
                         if len(carried) < n else ""))
        else:
            words += ": " + self.tasks.spoken_list(today)
        await self._say("briefing", words + ".")

    async def _reminders(self, now: datetime) -> None:
        for t in self.tasks.timed():
            due = datetime.fromisoformat(f"{t['due_date']}T{t['due_time']}")
            key = f"reminded {t['id']} {t['due_date']} {t['due_time']}"
            if not (due <= now < due + REMIND_WINDOW) or self._done(key):
                continue
            if (why := self.busy()):
                log.debug("planner: reminder waits: %s", why)
                return
            self._mark(key)
            await self._say("reminder", f"Reminder: {t['text']}" + (f", with {t['person']}" if t["person"] and
                                                                     t["person"].lower() not in t["text"].lower() else "") + ".")

    async def _review(self, now: datetime) -> None:
        at = self._at(now, self.a.review_time)
        key = f"reviewed {now.date()}"
        if not (at <= now < at + REVIEW_WINDOW) or self._done(key):
            return
        if (why := self.busy(listening=True)):
            return log.debug("planner: review waits: %s", why)
        self._mark(key)
        done = self.tasks.done_on(now.date())
        left = self.tasks.open_today()
        if not done and not left:
            log.info("planner: no tasks today, no review")
            return
        d = f"You finished {len(done)} thing{'s' if len(done) != 1 else ''} today" if done else "Nothing was ticked off today"
        if not left:
            await self._say("review", f"Good evening. {d}, and nothing is left for tomorrow. Well done.")
            return
        first = left[0]["text"]
        greeting = (f"Good evening. {d}. {len(left)} still open: {self.tasks.spoken_list(left, 3)}. "
                    f"Let's go through them. First, {first}: done, move it, or drop it?")
        live = self.brain.live
        if live is not None and await live.trigger(focus="review", greeting=greeting):
            self.said.append(("review", greeting))
            self.brain.event("task", "review: " + greeting)
            log.info("planner: evening review, %d open", len(left))
            return
        await self._say("review", f"Good evening. {d}. {len(left)} still open, they move to tomorrow: "
                                  f"{self.tasks.spoken_list(left, 4)}.")

    def next_reminder(self) -> dict | None:
        now = self._now()
        best = None
        for t in self.tasks.timed():
            due = datetime.fromisoformat(f"{t['due_date']}T{t['due_time']}")
            if due >= now - REMIND_WINDOW and (best is None or due < best[0]):
                best = (due, t)
        if not best:
            return None
        return {"id": best[1]["id"], "text": best[1]["text"], "at": best[0].isoformat(timespec="minutes"),
                "said": f"{best[1]['due_date']} {say_time(best[1]['due_time'])}"}
