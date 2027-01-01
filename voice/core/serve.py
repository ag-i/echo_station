"""Serving one connection to the Echo: its events (wake word, microphone audio, buttons, sounds) routed to the modes and turns."""
import asyncio, logging, time

from wyoming.info import Info
from wyoming.satellite import RunSatellite
from wyoming.audio import AudioChunk
from wyoming.pipeline import RunPipeline
from wyoming.snd import Played

from core.brain import Brain
from core.clock import keep_time
from core.config import ISOLATED_MIN_SPEECH_RMS, MIN_SPEECH_RMS
from core.handle import handle
from core.reply import send_reply, speak_plain
from core.sounds import sound_heard
from core.turn import Turn
from productivity.alarm_ring import ring_alarm, stop_alarm
from productivity.announce import timer_done
from productivity.timers import Timers

log = logging.getLogger("echo")


async def _serve(client, a, brain: Brain, turn):
    while True:
        ev = await client.read_event()
        brain.last_rx = time.monotonic()
        if ev is None:
            raise ConnectionError("the Echo closed the connection")

        if Info.is_type(ev.type):
            info = Info.from_event(ev)
            sat = info.satellite
            log.info("connected to %s (hassmic %s), wake words: %s%s", sat.name, sat.version,
                     ", ".join(sat.active_wake_words or []) or "set on the Echo",
                     ", own end of request" if sat.has_vad else "")
            brain.set_state("idle", link=True, echo=sat.name, hassmic=sat.version)
            clock_task = asyncio.ensure_future(keep_time(client))
            clock_task.add_done_callback(lambda t: t.cancelled() or t.exception())
            brain.event("link", f"connected to {sat.name} (hassmic {sat.version})")
            brain.timers = Timers(lambda words: timer_done(client, brain, words))
            brain.ring_alarm = lambda words, label: ring_alarm(client, brain, words, label)
            await client.write_event(RunSatellite().event())

        elif RunPipeline.is_type(ev.type):
            rp = RunPipeline.from_event(ev)
            second = bool((ev.data or {}).get("hassmic_second"))     # which of two wake words (proto_wyoming.c start)
            log.info("wake word %s%s -> listening", rp.wake_word_name or "(button)", " (second)" if second else "")
            if brain.isolator:
                await brain.isolator.reset()
            stop_alarm(brain, "wake word")
            m = brain.meeting
            said = m.take_confirm() if m else None
            if said:                                  # the run the button's barge-in began once the recording stopped
                turn = None
                await send_reply(client, brain, "", said)
                continue
            if m and m.active():
                await m.finish("run")                 # a run under the recording's stream: the Echo moved on without us
            brain.set_state("listening")
            if m and m.wants_run():                   # the dashboard's "start recording"
                turn = None
                await m.start()
            elif brain.phone and brain.phone.wants_run():
                turn = None                           # the run a call asked for: its stream follows (phone.py)
            elif brain.live and brain.live.active():
                brain.live.stop("run")                # a run began under a live stream: the Echo moved on without us
                turn = None
            elif brain.phone and brain.phone.active():
                brain.phone.stop("run")               # likewise under a call
                turn = None
            elif brain.live and brain.live.wants_run(rp.wake_word_name, second):
                turn = None
                await brain.live.start(None)          # no greeting: they may be talking already
            else:
                turn = Turn(ISOLATED_MIN_SPEECH_RMS if brain.isolator else MIN_SPEECH_RMS)

        elif AudioChunk.is_type(ev.type):
            audio = AudioChunk.from_event(ev).audio
            if brain.isolator:                    # first of all: what the VAD, the recogniser and the recordings get
                audio = await brain.isolator.process(audio)
            if brain.meeting and brain.meeting.active():
                brain.meeting.on_mic(audio)
                continue
            if brain.live and brain.live.active():
                brain.live.on_mic(audio)
                continue
            if brain.phone and brain.phone.active():
                brain.phone.on_mic(audio)
                continue
            if turn is None:
                continue
            if turn.feed(audio):
                done, turn = turn, None
                await handle(client, brain, done)

        elif ev.type == "voice-stopped":          # the Echo's own end of request, if switched on
            if turn is not None:
                done, turn = turn, None
                await handle(client, brain, done)

        elif ev.type == "hassmic-bt-status":       # the Echo's answer to hassmic-bt (proto_wyoming.c)
            if brain.bt:
                brain.bt.on_status(ev.data)

        elif ev.type == "hassmic-bt-device":       # a phone or speaker came or went: say so, as Home Assistant would
            if brain.bt:
                words = brain.bt.on_device(ev.data)
                brain.event("bluetooth", words)
                log.info("bluetooth: %s", words)
                busy = (brain.meeting and brain.meeting.active()) or (brain.live and brain.live.active()) \
                    or (brain.phone and brain.phone.active()) or brain.status.get("state") in ("listening", "thinking", "speaking")
                if not busy:
                    asyncio.ensure_future(speak_plain(client, brain, words))

        elif ev.type == "hassmic-ring-status":     # the answer to hassmic-ring (proto_wyoming.c)
            if brain.ring:
                brain.ring.on_status(ev.data)

        elif ev.type == "hassmic-wake-words":      # the answer to hassmic-wake-word (proto_wyoming.c)
            if brain.wake:
                brain.wake.on_words(ev.data)

        elif ev.type == "hassmic-sound":           # sound detection on the Echo heard something (proto_wyoming.c)
            asyncio.ensure_future(sound_heard(client, brain, str((ev.data or {}).get("event") or "")))

        elif ev.type == "hassmic-wake":           # -D: the Echo heard its wake word and left it to us (proto_wyoming.c)
            stop_alarm(brain, "wake word")
            if brain.meeting and brain.meeting.active():
                brain.meeting.on_wake()
            elif brain.live and brain.live.active():
                brain.live.on_wake()
            elif brain.phone and brain.phone.active():
                brain.phone.on_wake()

        elif ev.type == "hassmic-button":         # -D: a button; the action button also cut the stream (proto_wyoming.c)
            if (ev.data or {}).get("event") != "action":
                continue
            if stop_alarm(brain, "action button"):
                continue
            if brain.meeting and brain.meeting.active():
                brain.meeting.on_button()             # its audio-stop is what lets the Echo's restarted run begin
            elif brain.live and brain.live.active():
                log.info("live: the action button")
                brain.live.stop("button")             # its audio-stop is what lets the Echo's restarted run begin
            elif brain.phone and brain.phone.active():
                brain.phone.on_button()               # answers a ringing call, ends one that is going

        elif Played.is_type(ev.type):
            log.debug("played")

        elif ev.type == "error":
            log.warning("the Echo reports: %s", ev.data)
