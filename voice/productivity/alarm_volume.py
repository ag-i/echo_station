"""The Echo's own Timer volume while an alarm rings: raised for the ring, put back after."""
import asyncio, json, logging, os

log = logging.getLogger("echo")


class AlarmVolume:
    """While an alarm rings (or a timer is told), the Echo plays it at its own Timer volume ("Timers" in the Volume card
    of its settings page) rather than the voice replies'.  What we send goes over the Echo's reply stream, so for that
    long the replies' volume is set to the timers' and put back after, through the page's own API (echoweb.py, approved
    once with the action button).  What it was is written to a file first: a server that died mid-ring puts it back at
    its next start.  Several at once (an alarm and a timer) share one raise."""

    def __init__(self, web, path: str):
        self.web, self.path = web, path
        self.held = 0
        self.lock = asyncio.Lock()
        self.warned = False

    def _restore(self) -> bool:                   # in a thread
        try:
            with open(self.path) as f:
                back = json.load(f)
        except FileNotFoundError:
            return False
        self.web.set(back)
        os.remove(self.path)
        return True

    def _raise(self):                             # in a thread
        from echoweb import kind_now
        self._restore()                           # one left raised (a failed put-back) first, or we would keep it
        s = self.web.settings()
        if not s.get("separate_volumes"):
            return None                           # one volume for everything: nothing of its own to play at
        music = int(s.get("volume", 0))
        want, now = kind_now(s, "timer", music), kind_now(s, "assistant", music)
        if want == now:
            return None
        if s.get("assistant_volume_linked"):      # replies follow the music: moved by their offset, as the page does
            name, to = "assistant_volume_offset", want - music
        else:
            name, to = "assistant_volume", want
        with open(self.path, "w") as f:
            json.dump({name: int(s.get(name, 0))}, f)
        self.web.set({name: to})
        return now, want

    def _say(self, e: Exception) -> None:
        from echoweb import NotApproved
        if isinstance(e, NotApproved):
            if not self.warned:
                log.warning("alarm volume: %s - until then alarms ring at the voice replies' volume", e)
                self.warned = True
        else:
            log.warning("alarm volume: %s", e)

    async def up(self) -> None:
        async with self.lock:
            self.held += 1
            if self.held > 1:
                return
            try:
                got = await asyncio.to_thread(self._raise)
                if got:
                    log.info("alarm volume: voice replies %d -> %d (the Echo's timer volume) meanwhile", *got)
            except Exception as e:
                self._say(e)

    async def down(self) -> None:
        async with self.lock:
            self.held = max(0, self.held - 1)
            if self.held:
                return
            try:
                if await asyncio.to_thread(self._restore):
                    log.info("alarm volume: voice replies back to their own")
            except Exception as e:
                self._say(e)

    async def startup(self) -> None:
        """A volume a crash left raised put back; whether the Echo lets us in, said once"""
        try:
            if await asyncio.to_thread(self._restore):
                log.info("alarm volume: voice replies put back (left raised by the last run)")
            v = await asyncio.to_thread(self.web.volumes)
            log.info("alarm volume: alarms and timers ring at the Echo's timer volume, %d now (music %d, voice replies "
                     "%d%s)", v["timer"], v["music"], v["assistant"], "" if v["separate"] else
                     "; separate volumes are off on the Echo, so all play at one volume")
        except Exception as e:
            self._say(e)
