"""Start-up: the Brain, the modes and services around it, the control API and dashboard, then the Echo's link for good."""
import asyncio, logging, os

from voice.live_echo import LiveHost, house_commands, music_on
from communication.phone.host import PhoneHost
from agents.meeting import MeetingRecorder
from productivity.notes import Notes
from memory.store import Store
from productivity.alarms import Alarms
from productivity.tasks import Tasks
from memory.recall import Recall
from productivity.planner import Planner
from integrations.bluetooth import Bluetooth
from voice.wakeword import WakeWords
from integrations.ring import Ring
from voice.live_groq import GroqServices
from voice.live_ollama import OllamaServices
from voice.smart_turn import SmartTurn
from voice.speaker import Speaker
from memory.facts import Memory

from core.brain import Brain
from core.cli import build_parser
from core.control import Control
from core.link import session
from core.turn import Turn
from core.paths import ROOT
from productivity import alarm_tone as alarm_tone_module
from productivity.alarm_tone import alarm_tone
from productivity.alarm_volume import AlarmVolume

log = logging.getLogger("echo")


async def main():
    a = build_parser().parse_args()
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")

    brain = Brain(a)
    if a.isolate:
        from voice.isolate import Isolator
        brain.isolator = Isolator(a.isolate_lookahead)
        try:
            await brain.isolator.start()
        except Exception as e:                    # not fatal: the audio passes unchanged, and it is tried again later
            log.warning("voice isolation did not start (%s): the microphone audio is used as it is for now", e)
            await brain.isolator.close()
    if a.no_live:
        pass
    else:
        if a.cloud and brain.groq is not None:
            svc = GroqServices(brain, a)
            log.info("live mode and calls: the language model on Groq (--cloud)")
        else:
            svc = OllamaServices(brain, a)
            log.info("live mode and calls: %s on Ollama (%s), no public AI API", svc.model, a.ollama)
        mem = Memory(a.memory)
        brain.live = LiveHost(svc, mem, a)
        brain.tasks = brain.live.tasks = Tasks(mem)
        moved = brain.tasks.rollover()
        log.info("tasks: %d open today%s", len(brain.tasks.open_today()), f", {moved} rolled over" if moved else "")
        brain.recall = brain.live.recall = Recall(mem, a, tasks=brain.tasks, meeting_dir=os.path.abspath(a.meeting_dir))
        brain.recall.busy = lambda: brain.live.active() or brain.status.get("state") in ("listening", "thinking")
        brain.recall.backfill()
        log.info("memory: search by meaning with %s, a graph by %s", a.embed_model, a.llm)
        log.info("live mode on (say \"let's talk\"%s), memory in %s", f", or \"{a.live_wake}\"" if a.live_wake else "",
                 a.memory)
    brain.store = Store(a.history)
    alarm_tone_module.ALARM_TONE = a.alarm_sound      # alarm_tone() reads it (its fallback: Alexa's)
    try:
        rate, tone = alarm_tone()
        log.info("alarm tone: %s (%.1f s)", os.path.basename(alarm_tone.path), len(tone) / (rate * 2))
    except Exception as e:
        log.error("alarm tone: %s - alarms will be said, not rung", e)
    if not a.no_alarm_volume:
        from echoweb import EchoWeb
        brain.alarm_volume = AlarmVolume(EchoWeb(a.host, key_file=a.echo_web_key), a.alarm_volume_file)
        asyncio.ensure_future(brain.alarm_volume.startup())
    async def alarm_due(words, alarm):                # whichever link is the Echo's now
        if brain.ring_alarm:
            await brain.ring_alarm(words, alarm.get("label") or "")
        else:
            await brain.timers.ring(words)
    brain.alarms = Alarms(a.alarms, ring=alarm_due)
    asyncio.ensure_future(brain.alarms.run())
    log.info("alarms: %d kept in %s", len(brain.alarms.items), a.alarms)
    brain.bt = Bluetooth(brain)
    if a.mqtt:
        from integrations.power import PowerWatch
        host, _, port = a.mqtt.rpartition(":")
        pw = os.environ.get("MQTT_PASS", "")
        if not pw and os.path.exists(a.mqtt_pass_file):
            with open(a.mqtt_pass_file) as f:
                pw = f.read().strip()
        try:
            brain.power = PowerWatch(brain, host, int(port or 1883), a.mqtt_user, pw, alert_after=a.power_alert_after)
            brain.power.start(asyncio.get_running_loop())
        except Exception as e:                    # not fatal: everything else runs without it
            log.error("power and climate (MQTT %s): %s", a.mqtt, e)
            brain.power = None
    brain.wake = WakeWords()
    brain.ring = Ring(brain, enabled=not a.no_ring_lights)
    if brain.live:
        brain.live.ring = brain.ring
    turn_model = SmartTurn.load(a.smart_turn)
    brain.voice = Speaker.load()
    if brain.live:
        brain.live.on_event = brain.event
        brain.live.command, brain.live.sure = house_commands(brain)
        brain.live.music = music_on(brain) if a.music else None
        brain.live.mend = brain.fix_heard
        brain.live.turn_model = turn_model
        brain.live.voice = brain.voice
    if not a.no_meeting:
        brain.meeting = MeetingRecorder(brain, a, Turn)
        brain.meeting.on_event = brain.event
        if brain.live:
            brain.live.meeting = brain.meeting
        log.info("meeting mode on (say \"start meeting notes\"), recordings in %s", os.path.abspath(a.meeting_dir))
        if not a.no_meeting_notes:
            brain.notes = Notes(brain.store, a)
            if brain.recall:
                brain.notes.on_done = brain.recall.meeting_done
            if brain.tasks and not a.no_meeting_tasks:
                brain.notes.on_actions = lambda name, acts: [brain.tasks.add(x["task"], person=x["who"] or None,
                                                                             notes=f"from {name}", source="meeting")
                                                             for x in acts]
            brain.meeting.on_saved = brain.notes.enqueue
            n = brain.notes.requeue(a.meeting_dir)
            log.info("meeting notes on (%s, %s)%s", a.meeting_whisper, a.llm, f": {n} recording(s) queued" if n else "")
    if brain.tasks:
        brain.planner = Planner(brain, brain.tasks, a)
        asyncio.ensure_future(brain.planner.run())
        log.info("planner: %s%s%s", "" if a.no_briefing else f"briefing at {a.briefing_time}, ",
                 "" if a.no_reminders else "reminders at tasks' times, ", "" if a.no_review else f"review at {a.review_time}")
    if a.phone_listen:
        from types import SimpleNamespace
        host, _, port = a.phone_listen.rpartition(":")
        ami = None
        if a.phone_ami:
            ah, _, ap = a.phone_ami.partition(":")
            secret = os.environ.get("PHONE_AMI_SECRET", "")
            if a.phone_ami_secret_file:
                with open(a.phone_ami_secret_file) as f:
                    secret = f.read().strip()
            ami = (ah, int(ap or 5038), a.phone_ami_user, secret)
        brain.phone = PhoneHost(brain, SimpleNamespace(
            listen=(host, int(port)), advertise=a.phone_advertise or a.phone_listen, ami=ami, dial=a.phone_dial,
            callerid=a.phone_callerid, country=a.phone_country, contacts=a.phone_contacts, ring_s=a.phone_ring_s,
            max_min=a.phone_max_min, auto_answer=a.phone_auto_answer, limit_s=a.phone_limit_s, mic_target_db=a.phone_mic_target if a.phone_mic_target <= 0 else None,
            mic_max_db=a.phone_mic_max_db, owner=a.phone_owner, alias=a.phone_alias, assistant=a.live_name,
            ai_max_per_day=a.phone_ai_max_per_day, ai_ttl_h=a.phone_ai_ttl_h, ai_max_s=a.phone_ai_max_s, allow={x.strip() for x in a.phone_allow.split(",") if x.strip()},
            screen=a.phone_screen, intercom=not a.phone_no_intercom,
            turn_model=turn_model, stt_chunks=a.phone_stt_chunks == "on",
            stt_readings=a.phone_stt_readings == "two"), Turn)
        brain.phone.on_event = brain.event
        brain.phone.on_call = lambda rec: brain.store and brain.store.add_call(**rec)
        # The assistant's own calls (callagent.py) talk with live mode's speech services, and tell you how they went on the Echo
        brain.phone.store = brain.store
        brain.phone.ai_svc = brain.live.svc if brain.live else None
        brain.store.ai_recover()
        if a.tts == "kokoro":                 # one voice everywhere: calls speak with Kokoro too (brain.speak)
            log.info("calls: the assistant speaks with kokoro %s (ElevenLabs not used)", a.kokoro_voice)
        elif not a.no_elevenlabs and a.cloud:
            from elevenlabs import ElevenTts, read_keys
            keys = read_keys(a.elevenlabs_keys_file)
            if keys:
                brain.phone.eleven = ElevenTts(keys, a.elevenlabs_voice, a.elevenlabs_model,
                                               state=os.path.join(ROOT, ".elevenlabs_state.json"))
                ready = [x for x in brain.phone.eleven.accounts if x.ok and x.voice]
                log.info("elevenlabs: %d accounts, %d checked with the voice saved (%s, %s) for the assistant's calls",
                         len(keys), len(ready), a.elevenlabs_voice, a.elevenlabs_model)
                if not ready:
                    log.warning("elevenlabs: run `.venv/bin/python elevenlabs.py check` once: it saves the voice on each account")

        async def tell_user(words: str) -> None:
            await brain.timers.ring(words)
        brain.phone.on_report = tell_user
        await brain.phone.listen()
        if brain.phone.ai_svc is not None and a.phone_screen != "off":
            log.info("calls: the assistant answers %s for you%s", "every call" if a.phone_screen == "all" else "numbers that are no contact",
                     "" if a.phone_no_intercom else "; urgent ones are put to you on the Echo (the intercom)")
    if not a.no_dashboard:
        from dashboard import start_dashboard
        start_dashboard(brain, a, asyncio.get_running_loop())
    if a.control_port:
        from http.server import ThreadingHTTPServer
        from threading import Thread
        Control.brain, Control.loop = brain, asyncio.get_running_loop()
        srv = ThreadingHTTPServer(("127.0.0.1", a.control_port), Control)
        Thread(target=srv.serve_forever, daemon=True).start()
        log.info("control API on 127.0.0.1:%d (POST /announce, /timer, /alarm, /live/start, /live/stop, /phone/call|answer|hangup, /meeting/stop; GET /timers, /live, /phone, /meeting)", a.control_port)
    while True:                                  # the Echo restarts (updates, settings): just wait
        try:
            await session(a, brain)
        except (ConnectionError, OSError) as e:
            log.warning("%s: %s - retrying in 3s", type(e).__name__, e)
            await asyncio.sleep(3)
