"""Ringing an alarm: rounds of the tone with the music held, snooze, stop, and the words that say which."""
import asyncio, logging, time

from wyoming.audio import AudioChunk, AudioStart, AudioStop

from core.brain import Brain
from productivity.alarm_tone import (
    ALARM_LEAD_S,
    ALARM_QUIET_STOP_RE,
    ALARM_STOP_RE,
    ALARM_STOP_WORDS_S,
    SNOOZE_RE,
    alarm_tone,
)
from productivity.announce import announce
from productivity.timer_words import say_duration

log = logging.getLogger("echo")


async def music_hold(brain) -> bool:
    """The music paused for an alarm, if it plays; whether it did"""
    if not getattr(brain.a, "music", None):
        return False
    try:
        st = await asyncio.to_thread(brain.music_call_get, "/status")
        if st.get("playing") and not st.get("paused"):
            await asyncio.to_thread(brain.music_call, "/pause", {"on": True})
            log.info("music paused for the alarm")
            return True
    except Exception as e:
        log.warning("music: not paused for the alarm: %s", e)
    return False


async def music_release(brain) -> None:
    try:
        await asyncio.to_thread(brain.music_call, "/pause", {"on": False})
        log.info("music resumed after the alarm")
    except Exception as e:
        log.warning("music: not resumed after the alarm: %s", e)


async def alarm_round(client, brain, rate: int, tone: bytes, label: str, stop: asyncio.Event) -> str:
    """One round of the tone, the label said first: "rang out", or why it was stopped"""
    rs = brain.alarm_round_stop = asyncio.Event()
    brain.alarm_ringing = True
    ring_s = brain.a.alarm_ring_s
    try:
        if label:
            r, pcm = brain.speak(f"Your alarm: {label}.")
            await client.write_event(AudioStart(rate=r, width=2, channels=1).event())
            for i in range(0, len(pcm), 2048):
                await client.write_event(AudioChunk(rate=r, width=2, channels=1, audio=pcm[i:i + 2048]).event())
            await client.write_event(AudioStop().event())
        if brain.ring and brain.ring.usable():
            brain.ring.layer("announce", True)
            await brain.ring.stream_start(client, rate)
        else:
            await client.write_event(AudioStart(rate=rate, width=2, channels=1).event())
        step = (rate // 10) * 2                       # 100 ms
        t0, sent, pos = time.monotonic(), 0.0, 0
        while not rs.is_set() and not stop.is_set():
            if ring_s > 0 and time.monotonic() - t0 >= ring_s:
                break
            block = tone[pos:pos + step]
            pos = pos + step if pos + step < len(tone) else 0
            await client.write_event(AudioChunk(rate=rate, width=2, channels=1, audio=block).event())
            sent += len(block) / (rate * 2)
            ahead = sent - (time.monotonic() - t0)
            if ahead > ALARM_LEAD_S:
                try:
                    await asyncio.wait_for(rs.wait(), ahead - ALARM_LEAD_S)
                except asyncio.TimeoutError:
                    pass
        await client.write_event(AudioStop().event())
    finally:
        brain.alarm_ringing = False
        brain.alarm_round_stop = None
        if brain.ring:
            brain.ring.layer("announce", False)
    if stop.is_set():
        brain.alarm_stopped_at = time.monotonic()
        return getattr(stop, "why", "stopped")
    if rs.is_set():
        brain.alarm_stopped_at = time.monotonic()
        return getattr(rs, "why", "stopped")
    return "rang out"


async def ring_alarm(client, brain: Brain, words: str, label: str = ""):
    """An alarm going off: the label said, if it has one, then the alarm tone over and over, in rounds with quiet
    between them, until stopped (or --alarm-give-up-s)."""
    busy = (brain.meeting and brain.meeting.active()) or (brain.live and brain.live.active()) \
        or (brain.phone and brain.phone.active())
    try:
        rate, tone = alarm_tone()
    except Exception as e:
        log.error("alarm tone: %s", e)
        busy = True
    if busy or brain.alarm_stop is not None:      # a recording or live stream would end with a stream of ours: words
        await announce(client, brain, words)
        return
    a = brain.a
    snooze_s, give_up_s = getattr(a, "alarm_snooze_s", 0.0), getattr(a, "alarm_give_up_s", 0.0)
    stop = brain.alarm_stop = asyncio.Event()
    brain.alarm_verdict = None
    brain.event("timer", f"alarm ringing: {words}")
    log.info("alarm ringing: %s", words)
    vol = getattr(brain, "alarm_volume", None)
    t0, why, rounds = time.monotonic(), "rang out", 0
    paused = await music_hold(brain)
    try:
        while not stop.is_set():
            rounds += 1
            if vol:
                await vol.up()
            try:
                got = await alarm_round(client, brain, rate, tone, label, stop)
            finally:
                if vol:
                    await vol.down()
            if stop.is_set():
                break
            if got == "wake word":                # "stop" or "snooze": the words after it say which
                brain.alarm_verdict = asyncio.get_running_loop().create_future()
                try:
                    verdict = await asyncio.wait_for(asyncio.shield(brain.alarm_verdict), ALARM_STOP_WORDS_S)
                except asyncio.TimeoutError:
                    verdict = "off"
                brain.alarm_verdict = None
                if verdict != "snooze":
                    why = "wake word"
                    break
                gap, what = snooze_s or 300.0, "snoozed"
            elif got == "rang out":
                gap, what = snooze_s, "nobody stopped it"
                if gap <= 0:
                    break
            else:
                why = got
                break
            if give_up_s > 0 and time.monotonic() - t0 + gap >= give_up_s:
                why = f"gave up after {say_duration(time.monotonic() - t0)}"
                break
            log.info("alarm: %s - rings again in %s (round %d)", what, say_duration(gap), rounds + 1)
            brain.event("timer", f"alarm {what}: rings again in {say_duration(gap)}")
            try:
                await asyncio.wait_for(stop.wait(), gap)
            except asyncio.TimeoutError:
                pass
        if stop.is_set():
            why = getattr(stop, "why", "stopped")
    finally:
        brain.alarm_stop = None
        brain.alarm_verdict = None
        brain.alarm_ringing = False
        if paused:
            await music_release(brain)
    log.info("alarm off (%s)", why)
    brain.event("timer", f"alarm off ({why})")


def stop_alarm(brain: Brain, why: str) -> bool:
    """On the loop: the ringing alarm, if one rings, stops.  Whether one did.  A wake word only stops the tone (the words
    after it say "stop" or "snooze": alarm_words); between rounds it leaves the alarm to those words.  Anything else
    (the action button, the dashboard) ends the alarm, rounds to come and all."""
    st = brain.alarm_stop
    if st is None or st.is_set():
        return False
    rs = getattr(brain, "alarm_round_stop", None)
    if why == "wake word":
        if rs is None or rs.is_set() or not getattr(brain, "alarm_ringing", False):
            return False
        rs.why = why
        rs.set()
        return True
    st.why = why
    st.set()
    if rs is not None:
        rs.set()
    return True


def alarm_words(brain: Brain, text: str):
    """What was said after a wake word, if it was for the alarm: the reply.  None: a request like any other."""
    t = text.lower()
    fut = getattr(brain, "alarm_verdict", None)
    if fut is not None and not fut.done():        # the wake word just stopped the tone
        if SNOOZE_RE.search(t):
            fut.set_result("snooze")
            return f"Okay, snoozing for {say_duration(getattr(brain.a, 'alarm_snooze_s', 0) or 300)}."
        fut.set_result("off")                     # awake: whatever they said, it is off
        return "Alarm off." if ALARM_STOP_RE.search(t) else None
    st = brain.alarm_stop
    if st is not None and not st.is_set() and not getattr(brain, "alarm_ringing", False):    # quiet between rounds
        if SNOOZE_RE.search(t):
            return "Okay, it is snoozing."
        if ALARM_QUIET_STOP_RE.search(t):
            st.why = "said stop"
            st.set()
            return "Alarm off."
    return None
