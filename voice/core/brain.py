"""The Brain: recogniser, language model and voice, loaded once before the Echo is contacted."""
import asyncio, logging, os, time
import numpy as np
import httpx

from core.config import HISTORY_IDLE_S, HISTORY_TURNS, SYSTEM_PROMPT
from core.keypool import KeyPool
from core.speech import SpeechMixin
from productivity.timers import Timers

log = logging.getLogger("echo")


class Brain(SpeechMixin):
    """Recogniser, language model and voice.  Loaded once, before the Echo is contacted."""

    isolator = None                       # isolate.Isolator with --isolate, started in main()

    def __init__(self, a):
        from piper import PiperVoice

        self.groq = None
        # Groq: needed for its speech or voice when asked for (--stt groq, --tts groq); with --cloud also, when there are
        # keys, for --stt api's fallback and live mode.  Without (the default, 2026-12-09 "no public api") nothing goes there
        if a.stt == "groq" or a.tts == "groq" or (getattr(a, "cloud", False) and a.stt == "api" and self._keys(a)):
            entries = self._keys(a)
            if not entries:
                raise SystemExit(f"Groq needs a key: --groq-key, GROQ_API_KEY, {a.groq_keys_file} "
                                 f"or {a.groq_key_file}")
            self.groq = KeyPool(entries, a.groq_timeout)
            log.info("groq: %d key%s (%s), stt=%s tts=%s", len(self.groq),
                     "" if len(self.groq) == 1 else "s",
                     ", ".join(l for l, _ in self.groq.clients),
                     a.stt_model if a.stt == "groq" else "local",
                     f"{a.tts_model}/{a.tts_voice}" if a.tts == "groq" else a.tts)
        if a.tts == "kokoro":
            log.info("tts: kokoro %s at %s (piper as fallback)", a.kokoro_voice, a.kokoro_url)

        self.api_stt = None
        if a.stt == "api":
            from voice.stt import ApiStt
            key = os.environ.get("STT_API_KEY", "")
            if not key:
                try:
                    with open(a.stt_key_file) as f:
                        key = f.read().strip()
                except OSError:
                    pass
            if not key:
                raise SystemExit(f"--stt api needs the API's key: env STT_API_KEY or the file {a.stt_key_file}")
            self.api_stt = ApiStt(a.stt_url, key, a.stt_language, a.stt_timeout)
            log.info("stt: %s%s", a.stt_url, f", falling back to Groq ({a.stt_model})" if self.groq else
                     ", no fallback (Groq only with --cloud)" if not getattr(a, "cloud", False) else ", no fallback (no Groq key)")

        self.stt = None
        if a.stt == "local":                     # the GPU model is only loaded when it is used
            from faster_whisper import WhisperModel
            t = time.monotonic()
            self.stt = WhisperModel(a.whisper, device=a.device, compute_type=a.compute_type,
                                    download_root=a.models)
            log.info("whisper %s on %s in %.1fs", a.whisper, a.device, time.monotonic() - t)
        t = time.monotonic()
        self.voice = PiperVoice.load(a.voice)
        log.info("piper %s (%d Hz) in %.1fs", a.voice.rsplit("/", 1)[-1],
                 self.voice.config.sample_rate, time.monotonic() - t)
        self.a = a
        self.timers = Timers(lambda words: asyncio.sleep(0))      # replaced once the Echo is linked
        self.alarms = None                                        # alarms.Alarms (alarms.json), set in main()
        self.ring_alarm = None                                    # async fn(words, label): Alexa's tone, once linked
        self.alarm_stop = None                                    # asyncio.Event while an alarm rings (its rounds too)
        self.alarm_round_stop = None                              # asyncio.Event while its tone sounds
        self.alarm_ringing = False                                # the tone sounds now (not the quiet between rounds)
        self.alarm_verdict = None                                 # a wake word cut the tone: "snooze" or "off" to come
        self.alarm_stopped_at = 0.0
        self.alarm_volume = None                                  # AlarmVolume: the Echo's timer volume, set in main()
        self.history: list[dict] = []
        self.last_turn = 0.0
        self.voice = None                                         # voice.speaker.Speaker: whose voice is listened to
        self.live = None                                          # LiveHost, set in main() when live mode is on
        self.phone = None                                         # phone.PhoneHost (--phone-listen): Asterisk calls
        self.meeting = None                                       # MeetingRecorder, set in main() unless --no-meeting
        self.store = None                                         # store.Store (history.db), set in main()
        self.notes = None                                         # notes.Notes, set in main() unless --no-meeting-notes
        self.tasks = None                                         # tasks.Tasks (memory.db), with live mode
        self.recall = None                                        # recall.Recall: memory by meaning and as a graph
        self.planner = None                                       # planner.Planner: briefing, reminders, review
        self.bt = None                                            # bluetooth.Bluetooth: pairing, the speaker
        self.power = None                                         # power.PowerWatch: power cuts and the server room, from MQTT
        self.wake = None                                          # wakeword.WakeWords: the Echo's wake word, picked here
        self.ring = None                                          # ring.Ring: the light ring, the system's lights
        self.status = {"link": False, "echo": None, "hassmic": None, "state": "offline",
                       "last_heard": None, "last_reply": None, "since": time.time()}
        self._idle_at = None

    def event(self, kind: str, text: str, **detail) -> None:
        """Into the history the dashboard shows (memory/store.py); nothing without one"""
        if self.store:
            self.store.add_event(kind, text, **detail)

    def set_state(self, state: str, idle_after: float | None = None, **kw) -> None:
        """What the Echo is doing, as far as this side knows: idle, listening, thinking, speaking, offline"""
        self.status.update(kw, state=state, since=time.time())
        if self._idle_at:
            self._idle_at.cancel(); self._idle_at = None
        if idle_after is not None:
            self._idle_at = asyncio.get_running_loop().call_later(idle_after, lambda: self.set_state("idle"))

    @staticmethod
    def _keys(a):
        """[(key, label)]: the pool file, then a single key from the flag, env or one-key file."""
        out = []
        try:
            with open(os.path.expanduser(a.groq_keys_file)) as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    parts = line.split()
                    out.append((parts[0], parts[1] if len(parts) > 1 else f"key{len(out) + 1}"))
        except OSError:
            pass
        if out:
            return out
        one = a.groq_key or os.environ.get("GROQ_API_KEY")
        if not one:
            try:
                with open(os.path.expanduser(a.groq_key_file)) as f:
                    one = f.read().strip()
            except OSError:
                one = None
        return [(one, "single")] if one else []

    def music_call(self, path: str, body):
        r = httpx.post(f"{self.a.music}{path}", json=body or {}, timeout=self.a.music_timeout)
        r.raise_for_status()
        return r.json()

    def music_call_get(self, path: str):
        r = httpx.get(f"{self.a.music}{path}", timeout=10)
        r.raise_for_status()
        return r.json()

    HINT_HEAD = "Song names:"

    async def answer(self, text: str) -> str:
        if time.monotonic() - self.last_turn > HISTORY_IDLE_S:
            self.history.clear()
        self.last_turn = time.monotonic()
        # The model has no clock, and "how long until..." is a common thing to ask a speaker.
        now = time.strftime("%A %d %B %Y, %H:%M")
        msgs = [{"role": "system", "content": f"{SYSTEM_PROMPT}\nRight now it is {now} local time."},
                *self.history, {"role": "user", "content": text}]
        # keep_alive: ollama drops an idle model (default 5 min), and loading the 12B again costs 4-7 s on
        # the first question of the day.  Warm it answers in about a second (measured, RTX 4060 Ti).
        body = {"model": self.a.llm, "messages": msgs, "stream": False, "think": False,
                "keep_alive": self.a.keep_alive,
                "options": {"temperature": 0.3, "num_predict": 120}}
        async with httpx.AsyncClient(timeout=self.a.llm_timeout) as c:
            r = await c.post(f"{self.a.ollama}/api/chat", json=body)
            r.raise_for_status()
            reply = (r.json().get("message", {}).get("content") or "").strip()
        self.history += [{"role": "user", "content": text}, {"role": "assistant", "content": reply}]
        del self.history[:-2 * HISTORY_TURNS]
        return reply

    # Kokoro-FastAPI: its text normalisation on, so "10KB", "5:30", URLs, emails and phone numbers are said in words,
    # and emoji are dropped rather than read out.  allow_voice_tags lets a reply switch voice inline: "[voice:am_michael]".
    KOKORO_NORMALIZATION = {"normalize": True, "unit_normalization": True, "url_normalization": True,
                            "email_normalization": True, "optional_pluralization_normalization": True,
                            "phone_normalization": True, "caps_normalization": True,
                            "replace_remaining_symbols": True, "remove_emoji": True}

    def speak_kokoro(self, text: str) -> tuple[int, bytes]:
        a = self.a
        r = httpx.post(f"{a.kokoro_url.rstrip('/')}/audio/speech", timeout=a.kokoro_timeout, json={
            "model": "kokoro", "voice": a.kokoro_voice, "input": text, "speed": a.kokoro_speed,
            "response_format": "wav", "stream": False, "allow_voice_tags": True,
            "normalization_options": self.KOKORO_NORMALIZATION})
        r.raise_for_status()
        rate, ch, pcm = self._wav_pcm(r.content)
        if ch == 2:                                          # the Echo takes mono
            pcm = np.frombuffer(pcm, dtype="<i2").reshape(-1, 2).mean(1).astype("<i2").tobytes()
        return rate, pcm

    def speak(self, text: str) -> tuple[int, bytes]:
        if self.a.tts == "kokoro":
            try:
                return self.speak_kokoro(text)
            except Exception as e:                           # a reply in piper beats silence
                log.warning("kokoro tts: %s - piper for this one", e)
        if self.a.tts == "groq":
            try:
                r = self.groq.call("tts", lambda c: c.audio.speech.create(
                    model=self.a.tts_model, voice=self.a.tts_voice, input=text,
                    response_format="wav"))
                rate, ch, pcm = self._wav_pcm(r.read())
                if ch == 2:                                  # the Echo takes mono
                    pcm = np.frombuffer(pcm, dtype="<i2").reshape(-1, 2).mean(1) \
                            .astype("<i2").tobytes()
                return rate, pcm
            except Exception as e:                           # a reply in piper beats silence
                log.warning("groq tts: %s - piper for this one", e)
        rate, out = self.voice.config.sample_rate, bytearray()
        for chunk in self.voice.synthesize(text):
            rate = chunk.sample_rate
            out += chunk.audio_int16_bytes
        return rate, bytes(out)
