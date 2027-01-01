"""The command line."""
import argparse, os

from productivity.alarm_tone import ALARM_TONE

from core.paths import ROOT


def build_parser():
    p = argparse.ArgumentParser(description="Voice assistant for a hassmic Echo, without Home Assistant")
    p.add_argument("host", help="the Echo's IP address")
    p.add_argument("--port", type=int, default=16700, help="its Wyoming port (default: %(default)s)")
    p.add_argument("--whisper", default="small.en", help="faster-whisper model (default: %(default)s)")
    p.add_argument("--device", default="cuda", help="cuda or cpu (default: %(default)s)")
    p.add_argument("--compute-type", default="int8_float16", help="default: %(default)s (cpu: int8)")
    p.add_argument("--models", default="./models", help="where whisper models are kept")
    p.add_argument("--voice", default="./voices/en_US-amy-medium.onnx", help="piper voice (.onnx)")
    p.add_argument("--llm", default="gemma4:12b", help="ollama model (default: %(default)s)")
    p.add_argument("--ollama", default="http://172.16.99.251:11434", help="ollama address (the language model and memory embeddings)")
    p.add_argument("--llm-timeout", type=float, default=60.0)
    p.add_argument("--keep-alive", default="24h", help="how long ollama keeps the model in VRAM (a reload costs 4-7 s, so keep it long)")
    p.add_argument("--music", default=None, metavar="URL",
                   help="the music bridge, e.g. http://127.0.0.1:4301: then \"play ...\" and \"stop\""
                        " play and stop music on the Echo instead of reaching the language model")
    p.add_argument("--music-timeout", type=float, default=90.0)
    p.add_argument("--stt", choices=("local", "groq", "api"), default="local",
                   help="recogniser: faster-whisper here, Groq's API, or an OpenAI-compatible HTTP API (--stt-url; "
                        "falls back to Groq when there is a Groq key)")
    p.add_argument("--stt-url", default="http://172.16.99.200:8899/v1", help="the API's base URL for --stt api (POST <url>/audio/transcriptions)")
    p.add_argument("--stt-key-file", default="./.stt_api_key", help="the API's bearer key for --stt api (or env STT_API_KEY)")
    p.add_argument("--stt-timeout", type=float, default=15.0, help="seconds an --stt api request may take")
    p.add_argument("--stt-model", default="whisper-large-v3-turbo",
                   help="Groq model: whisper-large-v3-turbo (fast) or whisper-large-v3 (better)")
    p.add_argument("--stt-language", default=None,
                   help="ISO-639-1 hint, e.g. en; left out, Groq detects the language")
    p.add_argument("--tts", choices=("piper", "groq", "kokoro"), default="piper",
                   help="voice: piper here, Groq's Orpheus, or a Kokoro server (piper stays the fallback)")
    p.add_argument("--kokoro-url", default="http://172.16.99.251:8881/v1",
                   help="Kokoro-FastAPI's OpenAI-compatible base URL, for --tts kokoro")
    p.add_argument("--kokoro-voice", default="af_nicole", help="Kokoro voice, e.g. af_nicole, af_heart, am_michael")
    p.add_argument("--kokoro-speed", type=float, default=1.0)
    p.add_argument("--kokoro-timeout", type=float, default=15.0)
    p.add_argument("--tts-model", default="canopylabs/orpheus-v1-english")
    p.add_argument("--tts-voice", default="troy", help="orpheus voice, e.g. troy, hannah, austin")
    p.add_argument("--groq-key", default=None, help="else GROQ_API_KEY or the key file")
    p.add_argument("--groq-key-file", default=os.path.join(ROOT, ".groq_key"))
    p.add_argument("--groq-keys-file", default=os.path.join(ROOT, ".groq_keys"),
                   help="one key per line, '<key> <label>': used round robin, a rate-limited key "
                        "set aside for a minute")
    p.add_argument("--groq-timeout", type=float, default=30.0)
    p.add_argument("--control-port", type=int, default=4302,
                   help="loopback API for announcements and timers (0 turns it off)")
    p.add_argument("--no-live", action="store_true", help="no live conversation mode")
    p.add_argument("--phone-listen", default="", metavar="HOST:PORT",
                   help="phone calls: where Asterisk's AudioSocket connects (e.g. 192.168.10.203:4010); off when empty. "
                        "Anyone who can reach it can ring the Echo: bind to the one interface Asterisk uses (PHONE.md)")
    p.add_argument("--phone-allow", default="", help="comma-separated addresses that may connect to --phone-listen "
                   "(default: every one that can reach it)")
    p.add_argument("--phone-advertise", default="", metavar="HOST:PORT",
                   help="the address Asterisk should connect to for calls out (default: --phone-listen)")
    p.add_argument("--phone-ami", default="", metavar="HOST[:PORT]", help="Asterisk's manager interface, for calls out "
                   "and for the caller's number (port 5038)")
    p.add_argument("--phone-ami-user", default="echo", help="the AMI user")
    p.add_argument("--phone-ami-secret-file", default="", help="a file holding the AMI secret (or env PHONE_AMI_SECRET)")
    p.add_argument("--phone-dial", default="PJSIP/trunk-endpoint/sip:{number}@sip.example.net",
                   help="the channel for a call out, {number} being E.164 with its +")
    p.add_argument("--phone-callerid", default="Echo", help="the caller id for calls out")
    p.add_argument("--phone-country", default="91", help="the country code a 10-digit number gets")
    p.add_argument("--phone-contacts", default=os.path.join(ROOT, "phone_contacts.json"),
                   help="a JSON file of name -> number, for \"call mom\"")
    p.add_argument("--phone-mic-target", type=float, default=-20.0, metavar="DBFS",
                   help="the level the Echo's voice is brought up to for the caller (RMS, dBFS); a positive number: off")
    p.add_argument("--phone-mic-max-db", type=float, default=45.0, help="the most gain that takes")
    p.add_argument("--elevenlabs-keys-file", default="./.elevenlabs_keys", help="ElevenLabs keys, one a line, used in rotation: "
                   "the assistant's voice on its phone calls only (elevenlabs.py check saves the voice on each account)")
    p.add_argument("--elevenlabs-voice", default="9SsFrOutdZkCkU5hIoQm", help="the voice id")
    p.add_argument("--elevenlabs-model", default="eleven_flash_v2_5", help="the model (flash v2.5: the fast one)")
    p.add_argument("--no-elevenlabs", action="store_true", help="the assistant's calls use the usual voice")
    p.add_argument("--phone-owner", default="Alex Morgan", help="whom the assistant calls on behalf of, in its own calls (PHONE.md)")
    p.add_argument("--phone-alias", default="Lex", help="what that person is also known as")
    p.add_argument("--phone-ai-max-per-day", type=int, default=20, help="the most calls the assistant starts for you in a day")
    p.add_argument("--phone-ai-ttl-h", type=float, default=48.0, help="how long a message waits for a call back")
    p.add_argument("--phone-ai-max-s", type=float, default=240.0, help="the longest an assistant call goes")
    p.add_argument("--phone-screen", choices=("all", "unknown", "off"), default="all",
                   help="who the assistant answers for you, instead of the Echo ringing: every call (all), numbers that are "
                        "not contacts (unknown), or nobody (off).  Needs live mode's speech services (PHONE.md)")
    p.add_argument("--phone-no-intercom", action="store_true",
                   help="never ask you on the Echo about a call the assistant is on (urgent calls, 'can I talk to him?'): "
                        "it takes a message instead")
    p.add_argument("--smart-turn", default=os.path.join(ROOT, "models", "smart-turn-v3.2-cpu.onnx"),
                   help="Smart Turn v3 ONNX model: on a call, the person's turn ends when they sound finished, at their "
                        "first short pause ('off': after a fixed 600 ms of quiet)")
    p.add_argument("--phone-stt-chunks", choices=("on", "off"), default="on",
                   help="on a call, send the person's speech to speech-to-text in pieces at their pauses while they "
                        "talk, so the words are back soon after they finish (off: the whole turn once it ends)")
    p.add_argument("--phone-stt-readings", choices=("two", "one"), default="two",
                   help="on a call, ask the speech-to-text API for two readings of each piece at once, its own language "
                        "guess and English, and keep the one that makes sense (Wispr writes Indian English as Hindi and "
                        "Hindi, told it is English, as nonsense); one: its own guess only")
    p.add_argument("--phone-auto-answer", action="store_true",
                   help="an incoming call is answered at once: the Echo does not ring, nobody presses anything")
    p.add_argument("--phone-limit-s", type=float, default=0.0, help="hang up this many seconds after a call connects (0: no limit)")
    p.add_argument("--phone-ring-s", type=float, default=30.0, help="how long a call rings, in and out")
    p.add_argument("--phone-max-min", type=float, default=120.0, help="the longest a call may last")
    p.add_argument("--cloud", action="store_true",
                   help="use Groq (a public API) for live mode and the assistant's calls, and as the speech-to-text "
                        "fallback, and ElevenLabs for calls.  Default: none of it; the model is --llm on Ollama")
    p.add_argument("--live-llm", default="auto", help="the chat model for live mode and calls: with --cloud a Groq model "
                   "(auto: the first of a list that the keys have); without, an Ollama model (auto: --llm)")
    p.add_argument("--live-idle", type=float, default=30.0, help="seconds of quiet that end a live session")
    p.add_argument("--live-wake", default="", help="a wake word whose name contains this starts live mode "
                   "directly, also as the only one; default none: the Echo's second wake word does (wakeword.py)")
    p.add_argument("--live-name", default="Echo", help="what the assistant is called in live mode")
    p.add_argument("--memory", default="./memory.db", help="the assistant's memory (facts, conversations)")
    p.add_argument("--isolate", action="store_true",
                   help="isolate the voice in the Echo's microphone audio (Inworld voice-isolator-v1-realtime, ~65 ms, GPU) "
                        "before the voice detector, the recogniser and any recording; needs .venv-isolate (see voice/isolate.py)")
    p.add_argument("--isolate-lookahead", type=int, choices=(0, 2, 4), default=2,
                   help="10 ms frames of look-ahead: more is cleaner and slower (default: %(default)s = 20 ms)")
    p.add_argument("--no-meeting", action="store_true", help="no meeting recording mode")
    p.add_argument("--meeting-dir", default="./recordings", help="where meeting recordings are saved")
    p.add_argument("--meeting-max-hours", type=float, default=4.0, help="a recording ends by itself after this long")
    p.add_argument("--no-meeting-notes", action="store_true", help="no transcript and notes after each meeting")
    p.add_argument("--no-meeting-tasks", action="store_true", help="a meeting's action items do not become tasks")
    p.add_argument("--embed-model", default="embeddinggemma", help="ollama model for memory search by meaning")
    p.add_argument("--mqtt", default=None, metavar="HOST:PORT",
                   help="the MQTT broker with the UPS's power/power/state and the server room's climate: power cuts are"
                        " said on the Echo, and \"what's the temperature\" / \"is the power on\" answered (default: off)")
    p.add_argument("--mqtt-user", default="mqttuser")
    p.add_argument("--mqtt-pass-file", default="./.mqtt_pass", help="the broker's password (or env MQTT_PASS)")
    p.add_argument("--power-alert-after", type=float, default=5.0,
                   help="seconds the mains must stay off before a power cut is said (the sense flickers)")
    p.add_argument("--no-ring-lights", action="store_true",
                   help="no lights of this system's own on the ring (recording, live mode, announcements, alarms)")
    p.add_argument("--sound-announce", default="smoke_or_co_alarm,glass_break,baby_cry,beeping_appliance",
                   help="sounds the Echo detects that are said out loud (all go into the history); '' for none")
    p.add_argument("--briefing-time", default="08:00", help="the morning briefing of today's tasks (HH:MM)")
    p.add_argument("--review-time", default="21:00", help="the evening review of what is left (HH:MM)")
    p.add_argument("--no-briefing", action="store_true")
    p.add_argument("--no-review", action="store_true")
    p.add_argument("--no-reminders", action="store_true", help="no announcement at a task's time")
    p.add_argument("--meeting-whisper", default="small.en", help="faster-whisper model for meeting transcripts")
    p.add_argument("--alarm-ring-s", type=float, default=600.0,
                   help="one round of an alarm's tone, unless stopped (wake word + stop, the action button); 0: one "
                        "round until stopped")
    p.add_argument("--alarm-snooze-s", type=float, default=300.0,
                   help="quiet after a round nobody stopped (or \"snooze\"), then it rings again; 0: one round only")
    p.add_argument("--alarm-give-up-s", type=float, default=7200.0,
                   help="an alarm nobody stops ends after this long in all (0: never)")
    p.add_argument("--alarm-sound", default=ALARM_TONE, help="the alarm's tone: a 16-bit mono WAV, looped")
    p.add_argument("--no-alarm-volume", action="store_true",
                   help="alarms and timers at the voice replies' volume, not the Echo's timer volume")
    p.add_argument("--echo-web-key", default="./.echo_web_key",
                   help="our key for the Echo's settings page (echoweb.py <ip> login, then its action button)")
    p.add_argument("--alarm-volume-file", default="./.alarm_volume_restore.json",
                   help="the voice replies' volume while an alarm holds it at the timers', to put it back")
    p.add_argument("--alarms", default="./alarms.json", help="alarms, kept across restarts (set by voice or the dashboard)")
    p.add_argument("--history", default="./history.db", help="the dashboard's history, notes status and playlists")
    p.add_argument("--no-dashboard", action="store_true", help="no dashboard page")
    p.add_argument("--dashboard-host", default="0.0.0.0", help="where the dashboard listens (default: all addresses)")
    p.add_argument("--dashboard-port", type=int, default=4303)
    p.add_argument("--dashboard-pass", default="./.dashboard_pass", help="the password file (dashboard.py --set-password)")
    p.add_argument("--resolver", default="http://127.0.0.1:4300", help="the song resolver, for search and playlists")
    p.add_argument("-v", "--verbose", action="store_true")
    return p
