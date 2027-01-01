#!/usr/bin/env python3
"""server.py's ring_alarm: the alarm tone looped on the Echo in rounds until a stop, the label said first, the music
paused meanwhile and the Echo's timer volume held for it (AlarmVolume); "snooze" and rounds nobody stopped ring again
after a quiet spell; words instead while a recording or live mode streams.  Against a stand-in Echo link, music bridge
and settings page.  Run: .venv/bin/python tests/test_alarm_ring.py"""
import asyncio, json, os, sys, tempfile, time, types
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server
from server import ring_alarm, stop_alarm, alarm_tone, alarm_words, AlarmVolume, timer_done
from echoweb import NotApproved, kind_now

server.ALARM_STOP_WORDS_S = 1.0           # a wake word with no words after it: off this soon (20 s on the Echo)


class Link:
    def __init__(self):
        self.events = []

    async def write_event(self, ev):
        self.events.append((time.monotonic(), ev.type, len(ev.payload or b"")))

    def starts(self):
        return sum(1 for _, t, _ in self.events if t == "audio-start")


class Music:
    def __init__(self, playing=True):
        self.playing, self.paused, self.calls = playing, False, []

    def get(self, path):
        return {"playing": {"title": "Pawansut"} if self.playing else None, "paused": self.paused}

    def post(self, path, body):
        self.calls.append((path, body))
        self.paused = bool(body.get("on"))
        return {"ok": True}


class Web:
    """The Echo's settings page: only what AlarmVolume uses"""
    def __init__(self, approved=True, **s):
        self.approved = approved
        self.s = {"volume": 30, "separate_volumes": 1, "assistant_volume_linked": 0, "assistant_volume": 30,
                  "assistant_volume_offset": 0, "timer_volume_linked": 0, "timer_volume": 80, "timer_volume_offset": 0,
                  **s}
        self.sets = []

    def settings(self):
        if not self.approved:
            raise NotApproved("not approved")
        return dict(self.s)

    def set(self, values):
        if not self.approved:
            raise NotApproved("not approved")
        self.sets.append(dict(values))
        self.s.update(values)
        return len(values)

    def volumes(self):
        m = self.s["volume"]
        return {"separate": bool(self.s["separate_volumes"]), "music": m,
                **{k: kind_now(self.s, k, m) for k in ("assistant", "timer", "sounds", "call")}}


def brain(ring_s=60.0, snooze_s=0.0, give_up_s=0.0, busy=False, music=None, web=None):
    said = []
    b = types.SimpleNamespace(meeting=None, phone=None, live=types.SimpleNamespace(active=lambda: busy), ring=None,
                              alarm_stop=None, alarm_stopped_at=0.0, alarm_round_stop=None, alarm_ringing=False,
                              alarm_verdict=None,
                              a=types.SimpleNamespace(alarm_ring_s=ring_s, alarm_snooze_s=snooze_s,
                                                      alarm_give_up_s=give_up_s, music="http://bridge" if music else None),
                              event=lambda *x, **k: None, speak=lambda w: (said.append(w), (22050, b"\0\0" * 2205))[1])
    if music:
        b.music_call_get, b.music_call = music.get, music.post
    b.alarm_volume = AlarmVolume(web, tempfile.mktemp(suffix=".json")) if web else None
    b.said = said
    return b


def check(cond, what):
    assert cond, what
    print("ok  ", what)


async def until(cond, secs=5.0):
    t = time.monotonic()
    while not cond():
        assert time.monotonic() - t < secs, "timed out"
        await asyncio.sleep(0.02)


async def main():
    rate, tone = alarm_tone()
    check(rate == 48000 and len(tone) / (rate * 2) > 20 and os.path.basename(alarm_tone.path) == "alarm.wav",
          "the alarm tone loads (48 kHz, 24 s)")

    # --- a wake word cuts the tone; "stop" after it ends the alarm; the music comes back ---------------------------
    music, web = Music(), Web()
    b, link = brain(snooze_s=1.0, music=music, web=web), Link()
    task = asyncio.ensure_future(ring_alarm(link, b, "It is 7:00 AM. Your alarm: Gym.", "Gym"))
    await asyncio.sleep(2.5)
    check(b.alarm_stop is not None and b.alarm_ringing, "ringing")
    check(music.calls == [("/pause", {"on": True})], "the music paused for it")
    check(web.sets == [{"assistant_volume": 80}] and os.path.exists(b.alarm_volume.path),
          "the Echo's voice replies raised to its timer volume (80), the old one kept on file")
    tone_bytes = sum(n for _, t, n in link.events if t == "audio-chunk")
    check(tone_bytes / (rate * 2) < 2.5 + 1.5, "sent about real time, not all at once")
    t = time.monotonic()
    check(stop_alarm(b, "wake word"), "the wake word stops the tone")
    await until(lambda: not b.alarm_ringing)
    check(time.monotonic() - t < 0.5 and link.events[-1][1] == "audio-stop", "at once, its stream ended")
    check(web.sets[-1] == {"assistant_volume": 30} and not os.path.exists(b.alarm_volume.path), "the volume put back")
    check(b.alarm_stop is not None and not task.done(), "the alarm waits for the words after the wake word")
    check(alarm_words(b, "Alexa stop.") == "Alarm off.", "\"stop\": Alarm off.")
    await asyncio.wait_for(task, 2)
    check(music.calls[-1] == ("/pause", {"on": False}), "the music resumed after it")
    check(b.said == ["Your alarm: Gym."], "the label said first")
    check(b.alarm_stop is None and b.alarm_stopped_at > 0, "stop time kept")
    check(not stop_alarm(b, "again"), "nothing left to stop")
    check(alarm_words(b, "stop") is None, "a later \"stop\" is the music's again")

    # --- "snooze": quiet, then it rings again; the action button ends it --------------------------------------------
    b, link = brain(snooze_s=1.0), Link()
    task = asyncio.ensure_future(ring_alarm(link, b, "It is 7:00 AM. Your alarm.", ""))
    await asyncio.sleep(0.5)
    stop_alarm(b, "wake word")
    await until(lambda: b.alarm_verdict is not None)
    check(alarm_words(b, "snooze").startswith("Okay, snoozing"), "\"snooze\": snoozing")
    await asyncio.sleep(0.3)
    check(not b.alarm_ringing and b.alarm_stop is not None, "quiet while it snoozes")
    check(not stop_alarm(b, "wake word"), "a wake word meanwhile leaves it to the words")
    check(alarm_words(b, "what time is it") is None, "a request meanwhile is a request")
    await until(lambda: b.alarm_ringing, 3)
    check(link.starts() == 2, "it rings again after the snooze")
    check(stop_alarm(b, "action button"), "the action button")
    await asyncio.wait_for(task, 1)
    check(b.alarm_stop is None, "ends it, no rounds to come")

    # --- nobody stops it: it rings again after the quiet, until it gives up -----------------------------------------
    b, link = brain(ring_s=1.0, snooze_s=0.5, give_up_s=3.5), Link()
    t = time.monotonic()
    await asyncio.wait_for(ring_alarm(link, b, "It is 7:00 AM. Your alarm.", ""), 8)
    rounds = link.starts()
    check(rounds >= 2 and time.monotonic() - t < 4.5, f"rang {rounds} rounds with quiet between, then gave up")

    # --- between rounds: "stop" ends it ---------------------------------------------------------------------------
    b, link = brain(ring_s=0.5, snooze_s=5.0), Link()
    task = asyncio.ensure_future(ring_alarm(link, b, "It is 7:00 AM. Your alarm.", ""))
    await until(lambda: b.alarm_stop is not None and not b.alarm_ringing and link.starts() == 1, 3)
    check(alarm_words(b, "turn off the light") is None, "between rounds, a request with \"off\" goes on as one")
    check(alarm_words(b, "Alexa, stop.") == "Alarm off.", "between rounds, \"stop\" ends it")
    await asyncio.wait_for(task, 1)

    # --- a wake word and then something else: awake, off, the request goes on --------------------------------------
    b, link = brain(snooze_s=1.0), Link()
    task = asyncio.ensure_future(ring_alarm(link, b, "It is 7:00 AM. Your alarm.", ""))
    await asyncio.sleep(0.3)
    stop_alarm(b, "wake word")
    await until(lambda: b.alarm_verdict is not None)
    check(alarm_words(b, "what's the weather") is None, "another request after the wake word: handled as a request")
    await asyncio.wait_for(task, 1)
    check(link.starts() == 1, "and the alarm is off")

    # --- a wake word and no words: off after ALARM_STOP_WORDS_S -----------------------------------------------------
    b, link = brain(snooze_s=1.0), Link()
    task = asyncio.ensure_future(ring_alarm(link, b, "It is 7:00 AM. Your alarm.", ""))
    await asyncio.sleep(0.3)
    stop_alarm(b, "wake word")
    await asyncio.wait_for(task, 3)
    check(link.starts() == 1, "a wake word with no words after it: off")

    # --- one round only (--alarm-snooze-s 0), no music playing: none touched -------------------------------------------
    music = Music(playing=False)
    b, link = brain(ring_s=7.0, music=music), Link()
    await ring_alarm(link, b, "It is 7:00 AM. Your alarm.", "")
    secs = sum(n for _, t, n in link.events if t == "audio-chunk") / (rate * 2)
    check(6.9 < secs < 8.5 and b.said == [], f"looped, rang out by itself ({secs:.1f} s), no label no words")
    check(music.calls == [], "no music playing: nothing paused or resumed")

    # --- the volume: replies that follow the music move by their offset; nothing to do when they match ----------------
    web = Web(assistant_volume_linked=1, assistant_volume_offset=5, timer_volume=70)
    v = AlarmVolume(web, tempfile.mktemp(suffix=".json"))
    await v.up(); await v.up()
    check(web.sets == [{"assistant_volume_offset": 40}], "linked replies: offset 5 -> 40 (music 30 + 40 = 70), once")
    await v.down()
    check(len(web.sets) == 1, "held while one still rings")
    await v.down()
    check(web.sets[-1] == {"assistant_volume_offset": 5}, "then put back")
    web = Web(timer_volume_linked=1, timer_volume_offset=0)          # timers follow the music: 30, as the replies
    v = AlarmVolume(web, tempfile.mktemp(suffix=".json"))
    await v.up(); await v.down()
    check(web.sets == [], "timer volume as the replies': nothing changed")
    web = Web(separate_volumes=0)
    v = AlarmVolume(web, tempfile.mktemp(suffix=".json"))
    await v.up(); await v.down()
    check(web.sets == [], "one volume for everything: nothing changed")

    # --- not approved: rings anyway, said once ---------------------------------------------------------------------
    web = Web(approved=False)
    b, link = brain(ring_s=0.5, web=web), Link()
    await ring_alarm(link, b, "It is 7:00 AM. Your alarm.", "")
    await ring_alarm(link, b, "It is 7:00 AM. Your alarm.", "")
    check(link.starts() == 2 and b.alarm_volume.warned, "not approved on the Echo: rings at the replies' volume")

    # --- left raised by a crash: put back at the start ------------------------------------------------------------
    web = Web(assistant_volume=80)
    path = tempfile.mktemp(suffix=".json")
    with open(path, "w") as f:
        json.dump({"assistant_volume": 25}, f)
    await AlarmVolume(web, path).startup()
    check(web.s["assistant_volume"] == 25 and not os.path.exists(path), "a volume a crash left raised is put back")

    # --- a timer: told at the timer volume, held while it plays -----------------------------------------------------
    web = Web()
    b, link = brain(web=web), Link()
    async def fake_announce(c, br, words):
        br.said.append(words)
        return 0.3
    real_announce, server.announce = server.announce, fake_announce
    t = time.monotonic()
    await timer_done(link, b, "Your 5 minutes timer is done.")
    check(web.sets == [{"assistant_volume": 80}, {"assistant_volume": 30}] and time.monotonic() - t >= 0.8,
          "a timer told at the timer volume, held until it has played")

    b, link = brain(busy=True), Link()
    called = []
    async def fake_announce2(c, br, words): called.append(words)
    server.announce = fake_announce2
    await ring_alarm(link, b, "It is 7:00 AM. Your alarm.", "")
    check(called == ["It is 7:00 AM. Your alarm."] and not link.events, "live mode on: said, not rung")
    server.announce = real_announce
    print("PASS")


asyncio.run(main())
