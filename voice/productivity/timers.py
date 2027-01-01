"""Timers and alarms, kept here and announced on the Echo when they are due."""
import asyncio, logging, time
from datetime import datetime
import numpy as np

from productivity.timer_words import say_duration

log = logging.getLogger("echo")


class Timers:
    """Timers and alarms, kept here and announced on the Echo when they are due.

    Each one is an asyncio task waiting on its deadline: timers on the monotonic clock (immune to
    the wall clock moving), alarms on the wall clock, since that is what "seven in the morning"
    means.  When one is due the Echo is sent three beeps and then the words, through the same
    audio path a reply uses.
    """

    def __init__(self, ring):
        self.ring = ring                     # async fn(words) -> plays on the Echo
        self.items = []                      # [{"kind", "said", "due_at" (monotonic), "task"}]

    def add_seconds(self, secs: float, said: str):
        return self._add("timer", time.monotonic() + secs, said, secs)

    def add_at(self, when: datetime, said: str):
        secs = max(1.0, (when - datetime.now()).total_seconds())
        return self._add("alarm", time.monotonic() + secs, said, secs)

    def _add(self, kind, due, said, secs):
        item = {"kind": kind, "said": said, "due": due, "task": None}
        item["task"] = asyncio.get_running_loop().create_task(self._wait(item, secs))
        self.items.append(item)
        log.info("%s set for %s (in %s)", kind, said, say_duration(secs))
        return item

    async def _wait(self, item, secs):
        try:
            await asyncio.sleep(secs)
        except asyncio.CancelledError:
            return
        self.items = [i for i in self.items if i is not item]
        words = (f"Your {item['said']} timer is done." if item["kind"] == "timer"
                 else f"It is {item['said']}. Your alarm.")
        log.info("%s due: %s", item["kind"], words)
        try:
            await self.ring(words)
        except Exception as e:
            log.error("ringing: %s", e)

    def cancel_all(self) -> int:
        n = 0
        for i in list(self.items):
            if i["task"] and not i["task"].done():
                i["task"].cancel(); n += 1
        self.items.clear()
        return n

    def pending(self):
        now = time.monotonic()
        return [(i["kind"], i["said"], max(0.0, i["due"] - now)) for i in sorted(self.items, key=lambda x: x["due"])]


def beeps(rate: int = 22050, count: int = 3) -> bytes:
    """A plain triple beep, so a timer is heard even if the words are missed."""
    out = bytearray()
    for _ in range(count):
        n = int(rate * 0.18)
        t = np.arange(n, dtype=np.float32) / rate
        tone = 0.35 * np.sin(2 * np.pi * 880 * t)
        edge = np.minimum(1.0, np.minimum(t * 60, (n / rate - t) * 60))     # no clicks
        out += (tone * edge * 32767).astype("<i2").tobytes()
        out += b"\0" * (int(rate * 0.12) * 2)
    return bytes(out)
