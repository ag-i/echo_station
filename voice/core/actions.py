"""The spoken commands: what was said is matched to one, it is done, and the words to answer with are given back.

Nothing here speaks or writes to the Echo, so the same commands serve a normal request (core/handle.py, which answers with a
transcript event) and a live conversation (voice/live.py, which speaks in its one open stream).

`command(brain, text)` tries the matchers in order; the order decides who gets an ambiguous phrase.  They are loose, made for
a request after a wake word ("next" anywhere in it skips the song), so a conversation asks `sure(text)` first.
"""
import asyncio, logging, re
from dataclasses import dataclass
from datetime import datetime

from core.music_words import (DESK_NAME, RADIO_OFF_RE, RADIO_ON_RE, REPEAT_OFF_RE, REPEAT_ON_RE, _clean, music_request,
                               output_request, volume_request)
from integrations.bluetooth import bt_request
from integrations.power import power_words
from integrations.ring import ring_request
from productivity.alarms import voice as alarm_voice
from productivity.timer_words import say_duration, timer_request
from voice.wakeword import change_request as wake_change, list_request as wake_list, second_request as wake_second

log = logging.getLogger("echo")


@dataclass
class Said:
    """A command that was done (or could not be): `words` to say, "" when what happened is answer enough"""
    words: str
    kind: str                    # voice, power, ring, wake, music, bluetooth, volume, alarm, timer, meeting
    what: str = ""               # which one of its kind: play, next, pause...
    ok: bool = True
    heard: bool = False          # the song itself is about to be heard on the Echo: a conversation need not say its name

    @property
    def starts_music(self) -> bool:
        """Music should be heard now: a conversation gives the speaker back to it"""
        return self.ok and self.kind == "music" and self.what in ("play", "next", "previous", "resume", "netplay")

    @property
    def ends(self) -> bool:
        """An order, not a question: once done, a conversation is over (what failed leaves it open, to say it again)"""
        return self.ok and self.what in {"music": ("play", "next", "previous", "resume", "netplay", "moved", "pause", "stop"),
                                         "volume": ("set", "step", "mute"),
                                         "timer": ("set", "alarm", "cancel")}.get(self.kind, ())


# Whose voice is listened to (voice/speaker.py).  Whole sentences only: "listen to me" is talk
_VOICE = {"learn": r"(?:learn|remember|recogni[sz]e|save|record|set up|enroll?) my voice(?: again)?",
          "only": r"(?:(?:only|just) listen(?:ing)? to (?:me|my voice)|listen (?:only|just) to (?:me|my voice)|listen to (?:me|my voice) only|"
                  r"ignore (?:everyone|everybody|other people|other voices|others)(?: else)?)",
          "everyone": r"listen to (?:everyone|everybody|anyone|all of us)(?: again)?",
          "forget": r"(?:forget|delete|remove) my voice"}


async def _voice(brain, text: str) -> Said | None:
    low = _clean(text)[1]
    what = next((k for k, r in _VOICE.items() if re.fullmatch(r, low)), None) if brain.voice else None
    if what is None:
        return None
    v = brain.voice
    if what == "learn":
        return Said("", "voice", what, ok=brain.live is not None)          # the asking is a conversation: voice/live.py
    if what == "only" and not v.known:
        return Said("I don't know your voice yet. Say: learn my voice.", "voice", what, ok=False)
    if what == "forget":
        v.forget()
        said = "I have forgotten your voice. I listen to everyone now."
    else:
        v.set_only(what == "only")
        said = "I only listen to you now." if v.only else "I listen to everyone now."
    brain.event("voice", said)
    return Said(said, "voice", what)


def echo_refusal(reason: str | None) -> str:
    """The bridge's reason the Echo cannot play the phone (musicbridge/netplay.py echo_note), said."""
    if reason and "sendspin_unpaired" in reason:
        return "The Echo is refusing the music. Turn on Music Assistant without pairing in the Echo's settings."
    if reason and "another Sendspin server" in reason:
        return "Another music server is holding the Echo, so it cannot play Music Station."
    return "The Echo cannot play your phone right now."


async def netplay_on(brain) -> str:
    """POST /netplay on: the phone's music to the Echo.  The bridge answers 503 with a reason when the Echo cannot play
    it; that reason is said.  Raises when there is no reason to say (the bridge or the phone not answering)."""
    try:
        await asyncio.to_thread(brain.music_call, "/netplay", {"on": True})
        return "Playing Music Station on the Echo."
    except Exception as e:
        try:
            reason = e.response.json().get("reason")
        except Exception:
            reason = None
        if not reason or not any(k in reason for k in ("Echo", "echo")):
            raise
        log.info("music: the Echo cannot play the phone: %s", reason)
        return echo_refusal(reason)


def where_words(st: dict, w: dict, what: str) -> str:
    """What plays where, said: DeskStation's music with the Echo one of its players (its song from metadata@v1), or not
    on the Echo (then on its other players, or its own speaker), or a song of the bridge's own on the Echo"""
    name, song = w.get("source") or DESK_NAME, w.get("song")
    named = f"{song['title']}" + (f", by {song['artist']}" if song.get("artist") else "") if song else None
    if w.get("echo_joined") and w.get("echo_linked") is False:
        # chosen on the phone, so the phone sends it to the bridge, but the Echo behind it plays none of it
        return f"{name} is set to play on the Echo, but the Echo is not playing it. " + echo_refusal(w.get("echo_note"))
    if w.get("echo_joined"):
        if w.get("paused_here"):
            return f"{name}'s music is on the Echo, paused."
        return f"{named}, from {name}, on the Echo." if named else f"{name} is playing on the Echo."
    p = st.get("playing") or {}
    if p.get("title"):
        on = f"{p['title']}, by {(p.get('artist') or '').replace(' - Topic', '')}, on the Echo."
        return on if what == "what" else on + f" {name} is not on the Echo."
    return (f"Nothing is playing on the Echo. If {name} is playing, it is on its other players or its own speaker."
            if what == "where" else f"Nothing is playing on the Echo. If {name} is playing, it is elsewhere: say "
                                    "play on the Echo to hear it here.")


async def play_song(brain, query: str, where: str = "echo") -> Said:
    """Asks the bridge for `query` (Music Station plays it, the bridge puts it on the Echo or on DeskStation) and gives
    what came up, in words.  Raises when the bridge cannot."""
    now = await asyncio.to_thread(brain.music_call, "/play", {"query": query, "where": where})
    song = (now or {}).get("playing") or {}
    title, artist = song.get("title") or query, song.get("artist") or ""
    said = f"Playing {title}" + (f", by {artist.replace(' - Topic', '')}" if artist else "")
    if where == "desk":
        said += f" on {DESK_NAME}"
    elif (now or {}).get("moved") is False:                   # played on the box, but the Echo wouldn't take it
        said += ", but the Echo cannot play it yet"
    said += "."
    log.info("music: %s", said)
    return Said(said, "music", "play", heard=where == "echo" and (now or {}).get("moved") is not False)


async def try_song(brain, query: str, where: str = "echo") -> Said:
    """play_song, a failure said instead of raised"""
    try:
        return await play_song(brain, query, where)
    except Exception as e:
        log.error("music: %s", e)
        return Said("Sorry, I could not play that.", "music", "play", ok=False)


async def play_where(brain, dev: str, song) -> Said | None:
    """The phone's stream on the Echo or on DeskStation, or a song asked for on one of them.  None: not handled here (the
    Echo with a Bluetooth speaker in use: "play on the echo" brings the sound back from it, as before)."""
    if dev == "echo" and not song and brain.bt and (brain.bt.status or {}).get("speaker_on"):
        return None
    if song:
        return await try_song(brain, song, where=dev)             # "play X on the echo" / "play X on deskstation"
    try:
        st = await asyncio.to_thread(brain.music_call_get, "/status")
        np = st.get("netplay")
        if dev == "echo":
            if np and st.get("echo_connected") is False:
                # chosen on the phone, but the Echo behind the bridge plays none of it: the bridge dials it again
                # (a setting turned back on takes effect) or says why not
                said = await netplay_on(brain)
            elif np and st.get("paused"):          # joined but silenced here (a pause): let it play again
                await asyncio.to_thread(brain.music_call, "/pause", {"on": False})
                said = "Playing Music Station on the Echo again."
            elif np and np.get("state") not in (None, "playing"):
                said = f"The Echo is joined, but {np.get('group') or DESK_NAME} is not playing. Press play on it."
            elif np:
                said = "Music Station is already playing on the Echo."
            else:
                said = await netplay_on(brain)
        else:
            desk = (np or {}).get("group") or DESK_NAME
            if np:
                await asyncio.to_thread(brain.music_call, "/netplay", {"on": False})
                said = f"Moved to {desk}."
            else:
                said = f"The Echo is not playing Music Station. It plays on {desk}."
    except Exception as e:
        log.warning("play on %s: %s", dev, e)
        said = ("I could not reach Music Station. Is it paired and on?" if dev == "echo"
                else "I could not reach the music player.")
    brain.event("music", f"phone stream to {'the Echo' if dev == 'echo' else DESK_NAME}: {said}")
    log.info("music: phone stream to %s: %s", dev, said)
    return Said(said, "music", "netplay" if dev == "echo" else "moved")


# --- the matchers, each: a command of its kind done, or None ---------------------------------------------------------
async def _power(brain, text: str) -> Said | None:
    """"Is the power on?", "what's the temperature", "server room humidity": from the MQTT values (integrations/power.py)"""
    pq = power_words(text) if brain.power else None
    if not pq:
        return None
    said = brain.power.power_said() if pq == "power" else brain.power.climate_said(pq)
    log.info('power: "%s" -> "%s"', text, said)
    return Said(said, "power", pq)


async def _ring(brain, text: str) -> Said | None:
    rr = ring_request(text) if brain.ring else None
    if not rr:
        return None
    _, said = await brain.ring.choose(*rr)
    brain.event("ring", f"{rr[0]} {rr[1] or ''}: {said}".replace("  ", " "))
    log.info("ring: %s %s -> %s", rr[0], rr[1] or "", said)
    return Said(said, "ring", rr[0])


async def _wake(brain, text: str) -> Said | None:
    if not brain.wake:
        return None
    second = wake_second(text)                               # first: wake_change would take it for the only one
    word = wake_change(text) if second is None else None
    if second is not None:
        _, said = await brain.wake.choose_second(second)
    elif word:
        _, said = await brain.wake.choose(word)
    elif wake_list(text):
        said = brain.wake.spoken_list(await brain.wake.ask())
    else:
        return None
    brain.event("wake word", said)
    log.info("wake word: %s", said)
    return Said(said, "wake")


async def _where(brain, text: str) -> Said | None:
    out = output_request(text) if brain.a.music else None
    return await play_where(brain, *out) if out else None


async def _bluetooth(brain, text: str) -> Said | None:
    bt = bt_request(text) if brain.bt else None
    if not bt:
        return None
    st = await brain.bt.command(bt)
    said = brain.bt.spoken(bt, st)
    brain.event("bluetooth", f"{bt}: {said}")
    log.info("bluetooth: %s -> %s", bt, said)
    return Said(said, "bluetooth", bt)


async def _volume(brain, text: str) -> Said | None:
    vol = volume_request(text) if brain.a.music else None
    if not vol:
        return None
    what, value = vol
    try:
        if what == "ask":
            now = (await asyncio.to_thread(brain.music_call_get, "/status")).get("volume")
            said = f"The volume is {round((now or 0) / 10)} out of ten." if now is not None else "I could not read the volume."
        elif what == "mute":
            await asyncio.to_thread(brain.music_call, "/volume", {"mute": value})
            said = "" if value else "Unmuted."
        else:
            r = await asyncio.to_thread(brain.music_call, "/volume", {"delta" if what == "step" else "percent": value})
            said = f"Volume {round(r.get('volume', 0) / 10)}."
    except Exception as e:
        log.error("volume: %s", e)
        return Said("I could not change the volume.", "volume", what, ok=False)
    log.info("volume: %s %s -> %s", what, value, said or "muted")
    return Said(said, "volume", what)


async def _alarm(brain, text: str) -> Said | None:
    """"What's my next alarm", "disable my 11:30 alarm" (productivity/alarms.py)"""
    said = alarm_voice(brain.alarms, text) if brain.alarms else None
    if not said:
        return None
    log.info('alarms: "%s" -> "%s"', text, said)
    return Said(said, "alarm")


async def _timer(brain, text: str) -> Said | None:
    when = timer_request(text, datetime.now())
    if not when:
        return None
    what, value, said = when
    if what == "cancel":
        n = brain.timers.cancel_all()
        if brain.alarms and re.search(r"\balarms?\b", text.lower()):
            n += brain.alarms.cancel_once()
        s = "s" if n != 1 else ""
        return Said(f"Cancelled {n} timer{s} and alarm{s}." if n else "Nothing was set.", "timer", what)
    if what == "list":
        left = brain.timers.pending() + ([("alarm", said_, secs) for said_, secs in brain.alarms.pending()] if brain.alarms else [])
        if not left:
            return Said("You have no timers or alarms set.", "timer", what)
        bits = [f"a {k} with {say_duration(secs)} left" for k, _, secs in sorted(left, key=lambda x: x[2])]
        return Said("You have " + ", and ".join(bits) + ".", "timer", what)
    if what == "unclear":
        return Said("I did not catch how long. Try: set a timer for ten minutes.", "timer", what, ok=False)
    if isinstance(value, datetime):
        if brain.alarms:                                     # kept, and editable on the dashboard
            brain.alarms.add(value.strftime("%H:%M"))
            brain.event("timer", f"alarm set for {said}")
        else:
            brain.timers.add_at(value, said)
        return Said(f"Alarm set for {said}.", "timer", "alarm")
    brain.timers.add_seconds(value, said)
    return Said(f"Timer set for {said}.", "timer", "set")


async def _switch(brain, what: str, on: bool, words: str) -> Said:
    """Radio or repeat, on or off"""
    try:
        await asyncio.to_thread(brain.music_call, f"/{what}", {"on": on})
        said, ok = words, True
    except Exception as e:
        log.error("%s: %s", what, e)
        said, ok = "I could not reach the music player.", False
    brain.event("music", f"{what} {'on' if on else 'off'}")
    return Said(said, "music", what, ok)


async def _radio(brain, text: str) -> Said | None:
    low = text.lower()
    on = (True if RADIO_ON_RE.search(low) else False if RADIO_OFF_RE.search(low) else None) if brain.a.music else None
    if on is None:
        return None
    return await _switch(brain, "radio", on, "Radio on: after each song I'll keep playing similar ones." if on
                         else "Radio off: I'll stop after the song you ask for.")


async def _repeat(brain, text: str) -> Said | None:
    low = text.lower()
    on = (False if REPEAT_OFF_RE.search(low) else True if REPEAT_ON_RE.search(low) else None) \
        if brain.a.music and not (music_request(text) or ("",))[0] == "play" else None
    if on is None:
        return None
    return await _switch(brain, "repeat", on, "Repeat on: I'll play this song again and again." if on else "Repeat off.")


async def _music(brain, text: str) -> Said | None:
    music = music_request(text) if brain.a.music else None
    if not music:
        return None
    what, query = music
    if what == "play":
        return await try_song(brain, query)
    said, ok = "", True                                      # "": the Echo's own sound, or the music, is answer enough
    try:
        if what == "stop":
            await asyncio.to_thread(brain.music_call, "/stop", None)
        elif what == "next":
            r = await asyncio.to_thread(brain.music_call, "/next", None)
            # DeskStation's music skips on DeskStation, through Prism's remote: say so when that is not paired
            if not r.get("ok", True) and "reason" in r:
                said, ok = "I cannot skip DeskStation's songs yet. Pair Music Station first.", False
        elif what == "previous":
            r = await asyncio.to_thread(brain.music_call, "/previous", None)
            if not r.get("ok"):
                said, ok = ("I cannot go back on DeskStation yet. Pair Music Station first." if "reason" in r
                            else "There is nothing before this."), False
        elif what == "pause":
            await asyncio.to_thread(brain.music_call, "/pause", {"on": True})
        elif what == "resume":
            r = await asyncio.to_thread(brain.music_call, "/pause", {"on": False})
            if not r.get("ok"):
                said, ok = "There is nothing to carry on with.", False
        elif what == "netplay":                              # the phone's network play, on the Echo (bridge_netplay.py)
            try:
                said = await netplay_on(brain)
                ok = said.startswith("Playing")
                if ok:
                    said = "Playing from Music Station."
            except Exception as e:
                log.warning("network play: %s", e)
                said, ok = "I could not reach Music Station. Is it paired and on?", False
            brain.event("music", "network play from Music Station")
        else:                                                # what, where
            st = await asyncio.to_thread(brain.music_call_get, "/status")
            p = st.get("playing") or {}
            if st.get("netplay") or what == "where" or not p.get("title"):
                said = where_words(st, await asyncio.to_thread(brain.music_call_get, "/netplay"), what)
            else:
                said = f"{p['title']}, by {(p.get('artist') or '').replace(' - Topic', '')}."
    except Exception as e:
        log.error("music: %s", e)
        return Said("Sorry, I could not play that.", "music", what, ok=False)
    log.info("music: %s%s", what, f": {said}" if said else "")
    return Said(said, "music", what, ok)


# The order is part of what they mean.  Between the two halves a normal request asks whether live mode is wanted (handle.py)
FIRST = (_voice, _power, _ring, _wake, _where, _bluetooth)
THEN = (_volume, _alarm, _timer, _radio, _repeat, _music)


async def command(brain, text: str, steps=FIRST + THEN) -> Said | None:
    """The first of `steps` that knows what was said does it.  None: not a command"""
    for step in steps:
        said = await step(brain, text)
        if said is not None:
            return said
    return None


# --- in a conversation -------------------------------------------------------------------------------------------------
# A command whole and by itself.  "What should I do next week?", "let's go on", "stop, that's not what I meant" are talk,
# though a matcher above would take each for a music command; the model reads those, and it can still ask for a command
_THING = r"(?:the |this |that |my |to the |a )*(?:song|songs|music|track|one|playback|it)"
_SURE = re.compile("|".join((
    r"play (?!(?:a |an |the |some |another )?(?:game|games|quiz|role|trivia|with|along|chess|a part)\b)\S.*",
    r"put on \S.*", r"stream \S.*",
    rf"(?:next|skip|previous|pause|resume|stop|unpause|continue|repeat|loop|change)(?: playing)? {_THING}(?: again)?",
    r"next|skip|skip it|previous|resume|unpause|play|stop playing|stop repeating|turn (?:it|the music) off|turn off (?:it|the music)|go back a song",
    r"(?:radio|autoplay|repeat|loop) (?:on|off)", r"turn (?:on|off) (?:the )?(?:radio|autoplay|repeat|loop)",
    r"(?:volume|sound)(?: \S+){0,4}", r"(?:turn|set|put|make|increase|decrease|raise|lower|reduce) .{0,20}\b(?:volume|sound)\b.*",
    r"turn (?:it |the music |that )?(?:up|down)(?: .*)?", r"(?:make it )?(?:a bit |a little |much )?(?:louder|quieter)",
    r"(?:un)?mute(?: .*)?", r"what(?:'s| is) (?:the |my )?(?:volume|next alarm|playing|this song|the song|that song).*",
    r"(?:what|which) song is (?:this|that|it|playing).*", r"who (?:sings|is singing) (?:this|that|it).*", r"name of (?:this|the) song",
    r"where(?:'s| is) .{0,20}\b(?:music|song|it)\b.{0,12}\bplaying.*",
    r"(?:set|start|add|make|give me|create|cancel|stop|delete|clear|disable|enable|skip|turn off|turn on) .{0,30}\b(?:timers?|alarms?)\b.*",
    r"(?:timer|alarm) \S.*", r"wake me (?:up )?(?:at|in|after) .*", r"(?:do i have|what|how much time|how long).{0,20}\b(?:timers?|alarms?)\b.*",
    r"(?:switch|move|send|transfer|cast|reset|restore) .*", r"(?:turn|switch) (?:on|off) .{0,8}bluetooth", r"(?:pair|connect|disconnect) .*",
    r"(?:turn|set|make|change|switch) .{0,14}\b(?:ring|lights?)\b.*", r".{0,40}\bwake words?\b.*",
    r"(?:is|has) the (?:power|electricity|current)\b.{0,20}",
    r"what(?:'s| is) the (?:room |server room |indoor |inside )?(?:temperature|humidity)(?: (?:here|inside|in (?:the|this|my) (?:server )?room))?",
    r"(?:room |server room )?(?:temperature|humidity)",
)), re.I)


def sure(text: str) -> bool:
    """Whether what was said in a conversation is a command and nothing else, so it can be done without the model"""
    _, low = _clean(text)
    return 0 < len(low.split()) <= 14 and bool(_SURE.fullmatch(low) or any(re.fullmatch(r, low) for r in _VOICE.values()))
