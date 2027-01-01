"""The Echo's Wyoming link: a session that connects again, and the heartbeat that notices a hung link."""
import asyncio, logging, time

from wyoming.client import AsyncTcpClient
from wyoming.event import Event
from wyoming.info import Describe

from core.brain import Brain
from core.serve import _serve

log = logging.getLogger("echo")


async def session(a, brain: Brain):
    async with AsyncTcpClient(a.host, a.port) as client:
        await client.write_event(Describe().event())
        turn = None
        for h in (brain.live, brain.meeting, brain.phone, brain.bt, brain.wake, brain.ring):
            if h:
                h.attach(client)
        brain.last_rx = time.monotonic()
        serve = asyncio.ensure_future(_serve(client, a, brain, turn))
        beat = asyncio.ensure_future(heartbeat(client, brain, serve))
        try:
            try:
                await serve
            except asyncio.CancelledError:
                if beat.done() and not beat.cancelled() and beat.result():
                    raise ConnectionError(beat.result()) from None
                raise
        finally:
            beat.cancel()
            for h in (brain.live, brain.meeting, brain.phone, brain.bt, brain.wake, brain.ring):
                if h:
                    h.detach()
            if brain.status["link"]:
                brain.event("link", "the Echo's link was lost")
            brain.set_state("offline", link=False)


QUIET_S, PONG_S = 20.0, 8.0               # a ping after this long without a word from the Echo; no answer: gone


async def heartbeat(client, brain: Brain, serve: asyncio.Task):
    """A link that only looks alive: when the Echo reboots (or drops off the Wi-Fi) without closing it, nothing reaches
    this side, read_event waits for ever and the Echo, newly up, says "no Home Assistant link" to every wake word
    (radar 2026-11-23: rebooted at 03:34, found at 03:47).  Quiet for QUIET_S: a Wyoming ping (the Echo answers pong);
    nothing back in PONG_S: the serve task is ended and the session connects again.  Returns why, once it gave up"""
    while not serve.done():
        await asyncio.sleep(5)
        if time.monotonic() - brain.last_rx < QUIET_S:
            continue
        sent = time.monotonic()
        try:
            await client.write_event(Event(type="ping"))
        except Exception as e:
            why = f"the Echo's link broke ({type(e).__name__})"
            break
        while time.monotonic() - sent < PONG_S and brain.last_rx < sent:
            await asyncio.sleep(0.25)
        if brain.last_rx < sent:
            why = f"the Echo did not answer a ping in {PONG_S:.0f} s"
            break
    else:
        return None
    log.warning("%s: connecting again", why)
    serve.cancel()
    return why
