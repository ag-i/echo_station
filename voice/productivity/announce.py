"""Announcing on the Echo: a timer that is due, or a text sent to it."""
import asyncio, logging

from wyoming.audio import AudioChunk, AudioStart, AudioStop

from core.brain import Brain
from productivity.timers import beeps

log = logging.getLogger("echo")


async def timer_done(client, brain: Brain, words: str):
    """A timer (or an alarm set as a time among the timers) told on the Echo, at the Echo's timer volume"""
    vol = getattr(brain, "alarm_volume", None)
    if vol:
        await vol.up()
    try:
        secs = await announce(client, brain, words)
        await asyncio.sleep((secs or 0) + 0.5)    # what was sent plays for this long: the volume held until then
    finally:
        if vol:
            await vol.down()


async def announce(client, brain: Brain, words: str):
    """Speak on the Echo without a request: three beeps, then the words."""
    if brain.meeting and brain.meeting.active():            # a second audio-start would end the recording's stream
        await brain.meeting.say(words)
        return
    if brain.live and brain.live.active():                  # a second audio-start would end the live run
        await brain.live.say(words)
        return
    if brain.phone and brain.phone.active():                # nor may it end the call's
        await brain.phone.say(words)
        return
    rate, pcm = brain.speak(words) if words else (22050, b"")
    tone = beeps(rate)
    if brain.ring and brain.ring.usable():            # amber while it is said, not the talking pattern
        brain.ring.layer("announce", True, (len(tone) + len(pcm)) / (rate * 2) + 1.0)
        await brain.ring.stream_start(client, rate)
    else:
        await client.write_event(AudioStart(rate=rate, width=2, channels=1).event())
    for block in (tone, pcm):
        for i in range(0, len(block), 2048):
            await client.write_event(AudioChunk(rate=rate, width=2, channels=1,
                                                audio=block[i:i + 2048]).event())
    await client.write_event(AudioStop().event())
    log.info("announced on the Echo: %s", words)
    brain.event("announce", words)
    return (len(tone) + len(pcm)) / (rate * 2)            # seconds it plays for
