# Echo voice assistant (no Home Assistant)

Runs on this PC and answers **Echo 2** (172.16.99.114, hassmic over Wyoming with `-D`). The Echo hears its
wake word itself, **"Echo"** (Amazon's engine, the British English model downloaded from Amazon), streams what follows here, and plays
back what this sends.

```
Echo ── Wyoming 16700 ──> server.py ── voice requests, timers, tasks, live mode, meetings, Bluetooth
   └── Sendspin 28928 <── musicbridge/bridge.py (4301) <── resolver (4300, NewPipe: YouTube Music)
                          server.py serves the dashboard (4303) and a loopback API (4302)
```

## Start and restart

`/opt/server/start-all.sh` starts the resolver, the bridge and the voice server in that order, skips what
already runs, and prints the dashboard's address. To restart only the voice server, from this folder:

```
kill $(pgrep -f "^.venv/bin/python server.py 172")
setsid nohup ./run.sh 172.16.99.114 --music http://127.0.0.1:4301 --stt groq --tts groq --stt-language en > server.log 2>&1 < /dev/null &
```

**Speech to text** is Groq's by default (`--stt groq`).  `--stt api` sends each utterance instead to an OpenAI-compatible
HTTP API (`--stt-url`, default the Wispr Flow proxy at `http://172.16.99.200:8899/v1`, its `/openapi.json`; a bearer key
in `.stt_api_key`, mode 600, or env `STT_API_KEY`).  It serves everything that listens in turns: spoken requests, live
mode, the assistant's phone calls, a meeting's stop word.  If the API fails (down, slow, a bad key) that one request goes
to Groq when there is a Groq key, else it fails.  `start-all.sh` uses it when both `stt.args` (the flags) and `.stt_api_key`
exist; delete either to go back to Groq.  That proxy ignores `prompt`, so the spelling hints Groq takes (song names, your
contacts) do nothing with it: contact names are matched loosely instead (PHONE.md).  A meeting's notes still use the local
faster-whisper (hours of audio, over the API's 25 MB, and they stay on this PC).  Test: `tests/test_stt_api.py`.  The
audio of each utterance goes to the API's host (and, for that proxy, on to Wispr): this is not local.  Every
utterance sent is kept in `recording/<id>.wav`, with its text in `recording/recording-metadata.jsonl`.  On phone calls
each piece is asked for twice at once, with the API's own language guess and as English, and the reading that makes
sense is kept (rules first, else gemma4 picks): Wispr left to guess turns Indian English into sound-alike Hindi, and
told "English" it turns Hindi into nonsense (PHONE.md 3c, "Two readings"; `--phone-stt-readings one` turns it off).

**The voice** is Kokoro's `af_nicole(1)+af_aoede(1)`, a mix of two voices (`--tts kokoro`, from `tts.args`; server `--kokoro-url`, default `http://172.16.99.251:8881/v1`). It speaks every reply, announcement, alarm, live-mode turn and the assistant's phone calls (ElevenLabs is not used then). Kokoro's text normalisation is on (units, URLs, emails, phone numbers, caps, symbols; emoji dropped: `Brain.KOKORO_NORMALIZATION`), and `[voice:am_michael]` in a reply switches voice inline. If Kokoro fails, that one reply is spoken by piper. Delete `tts.args` to go back to Groq's Orpheus.

**Voice isolation** (`--isolate`) cleans the Echo's microphone audio before anything else hears it: the turn's voice
detector, every speech to text above, and the meeting, live and phone recordings.  It is Inworld's
[voice-isolator-v1-realtime](https://huggingface.co/inworld/voice-isolator) (Apache-2.0, 58M parameters, about 65 ms
behind at the default look-ahead, on the GPU), run by `isolate_worker.py` in its own venv, `.venv-isolate`, because its
torch brings CUDA 13 libraries that must not mix with the ones faster-whisper loads from `.venv`.  Set it up once:
`uv venv .venv-isolate --python 3.13 && uv pip install --python .venv-isolate/bin/python inworld-voice-isolation scipy numpy`
(the first start downloads the 233 MB model).  `start-all.sh` adds `--isolate` when `.venv-isolate` exists; delete the
folder to switch it off.  `--isolate-lookahead 0|2|4` (10 ms frames) trades delay for cleanliness.  The Echo's 16 kHz
audio is taken to 48 kHz and back, each request starts a fresh stream, and the voice detector's minimum level is lower
meanwhile (`ISOLATED_MIN_SPEECH_RMS` in `core/config.py`) because isolated speech is quieter.  If the worker fails or stalls
over a second, the audio passes unchanged and the worker is tried again a minute later (the log says so).  Test:
`tests/test_isolate.py`.

`setsid` matters: a server started from a shell that later ends goes with it. Its log is `server.log`; the
bridge's `../musicbridge/bridge.log`.

First time only: `.venv/bin/python dashboard.py --set-password` (the dashboard refuses logins until then), and
`ollama pull embeddinggemma` (memory search by meaning).

## What it does, after "Echo"

| Say | What happens | More |
|---|---|---|
| "Play …", "stop", "pause", "next", "volume 5" | music on the Echo (YouTube Music through the bridge) | [API.md](API.md) |
| "Repeat" / "loop this song" / "stop repeating" | loop the song that plays until turned off | |
| "Radio on" / "keep playing similar songs" / "radio off" / "stop after this song" | after the song asked for, keep playing related ones (on by default) | |
| "Set a timer for 10 minutes", "what timers", "cancel the timers" | timers and alarms, kept here | |
| "Add buy milk tomorrow", "what's pending", "I sent the report" | the to-do list, one answer each | [TASKS.md](TASKS.md) |
| "Let's talk", "plan my day" | live mode: a held-open conversation with search, memory and tasks | [LIVE.md](LIVE.md) |
| "Start meeting notes" … "Echo, stop recording" | a meeting recorded to FLAC, notes made afterwards | [MEETING.md](MEETING.md) |
| "Pair my phone", "find a Bluetooth speaker", "play on the speaker" | Bluetooth, without Home Assistant | below |
| "Light ring blue", "music lights", "play design Sunrise", "lights off" | the light ring; it also lights up for recordings, live mode, announcements and alarms | [RING.md](RING.md) |
| anything else | answered by the local model (`--llm`, gemma4:12b) | |

**Changing the wake word:** say "Echo, change the wake word to Computer" (or "use Alexa as the wake word"; "what's
the wake word" lists them), use the dashboard's Wake word card, or `curl -X POST 127.0.0.1:4302/wake -d
'{"word":"Computer"}'`. On Echo 2: Amazon's "Echo", "Computer", "Alexa (en-GB)" and the firmware's "Alexa";
microWakeWord's "Hey Jarvis" (a word of the other engine switches the engine: Amazon's hears best). More of Amazon's
words come from Download from Amazon on the Echo's settings page; one listens at a time. "Echo, stop" cuts a reply or music.

On its own the Echo also speaks a **morning briefing** (08:00), **reminders** at a task's time and an **evening
review** (21:00) ([TASKS.md](TASKS.md)), and says "Connected to …" when a phone or speaker connects.

Everything is also on the **dashboard**, `http://172.16.99.251:4303` from this PC or a phone on the Wi-Fi
([DASHBOARD.md](DASHBOARD.md)), and every control is an HTTP call ([API.md](API.md)).

## Bluetooth

| Say | It does |
|---|---|
| "Pair my phone" / "Bluetooth pairing" | the Echo is discoverable for 2 minutes (blue ring): pick **Echo 2** on the phone, which then plays through the Echo |
| "Find a Bluetooth speaker" | for 1 minute the Echo pairs with the strongest speaker in pairing mode near it, then plays everything on it |
| "Play on the speaker" / "play on the Echo" | switches where sound comes out |
| "Stop pairing" | ends pairing and a speaker search |
| "Bluetooth status" / "what's connected" | what is paired and in use |

Also the dashboard's Bluetooth card and `curl -X POST 127.0.0.1:4302/bluetooth -d '{"do":"pair"}'`. Keep only the
speaker you want in pairing mode: it picks the strongest. Needs hassmic from 2026-11-22 (`hassmic-bt`).

## Alarms

An alarm rings with `sounds/ascension_alarm.wav` ("Alarm Ringtone Music | Ascension", looped; `--alarm-sound` for
another 16-bit mono WAV; Alexa's own tone, `sounds/alexa_alarm.wav`, if it cannot be read). While it rings:

- the music pauses, and carries on where it was once the alarm is off;
- it plays at the Echo's own **Timer volume** (settings page `http://<echo>:28931` → Sound → Volume → Timers; turn off
  "Timers follow the music volume" to give it a number of its own). Timer announcements do too. Needs this server
  approved once on the Echo: `.venv/bin/python echoweb.py <echo-ip> login`, then a short press of the action button.
  Not approved: alarms ring at the voice replies' volume, and the log says so once;
- it keeps ringing until stopped: a round of `--alarm-ring-s` (10 min), `--alarm-snooze-s` (5 min) of quiet, another
  round, and so on, ending by itself only after `--alarm-give-up-s` (2 h; 0: never).

Stop it with "<wake word>, stop", the action button or the dashboard's Stop. "<wake word>, snooze" rings again after
`--alarm-snooze-s`. Between rounds a plain wake word is a request like any other; "stop" or the button end it.

## Sounds it hears

Sound detection runs on the Echo (Amazon's Alexa Guard model, downloaded): smoke or CO alarms, glass breaking, a
baby crying, a dog, snoring, coughing, running water, an appliance beeping. Every one goes into the history (dashboard,
kind "Sounds"); the urgent ones are said out loud ("I heard glass breaking."), each at most every 2 minutes, never
over a recording or a live conversation. Which are said: `--sound-announce` (default
`smoke_or_co_alarm,glass_break,baby_cry,beeping_appliance`; `''` for none). Off on the Echo: `sound_detection=off`.

## Where things are kept (all on this PC)

| File | What |
|---|---|
| `memory.db` | facts, live conversations, tasks, memory passages and graph |
| `history.db` | the dashboard's history, meeting notes status, playlists, logins |
| `recordings/` | meetings: `.flac`, `.txt` transcript, `.notes.md` |
| `.groq_keys`, `.dashboard_pass` | secrets (git-ignored) |

## Where the code is

`server.py`, `phone.py`, `callagent.py` and `dashboard.py` are small entry files now: they start the assistant, and keep the old names
(`import server`, `import phone`) working for the tests and tools.  The code is in packages, in files of a few hundred lines at most:

| Package | What is in it |
|---|---|
| `core/` | the Wyoming link (`link`, `serve`, `clock`), a request's turn (`turn`, `handle`, `speech`, `brain`, `keypool`), the words for music and volume, the control API, the command line (`cli`) and start-up (`main`) |
| `productivity/` | timers and alarms: the words (`timer_words`), `timers`, the alarm tone, its volume, the ringing, announcing |
| `communication/phone/` | phone calls: `host` (PhoneHost) with its parts `contacts`, `incoming`, `echo_stream`, `dial`, `ai_calls`, `call_audio`, `events`; `ami`, `audio` and `words` |
| `agents/` | `callagent/` (the agent that talks on a call: `agent`, `dialogue`, `respond`, `brief`, `classify`, `readings`) and `meeting.py` (the meeting recorder) |
| `voice/` | live conversation (`live`, `live_echo`, `live_groq`), speech to text (`stt`), wake words, `heardfix`, and mic voice isolation (`isolate`) |
| `memory/` | `facts` (what is remembered), `store` (history and sessions), `recall` (by meaning) |
| `productivity/` (more) | `alarms`, `tasks`, `planner`, `quicktask`, `notes` |
| `integrations/` | `bluetooth` and `ring` |
| `dashboard/` | the dashboard's Python (`core`, `web`, `echo_api`, `memory_api`, `meetings_api`, `music_api`) beside its page (`index.html`, `app.js`, `style.css`) |

A class that was too long to read in one file is split into mixins (`PhoneHost(ContactsMixin, IncomingMixin, ...)`): each file
holds the methods of one area, and `host.py` puts them together.  Paths to the keys, sounds and contacts come from
`core/paths.py` (`ROOT`, the folder of `server.py`), not from the file that uses them.  Tests that assign to the old module
(`server.ALARM_STOP_WORDS_S = 1.0`, `phone.SOCKET_WAIT_S = 0.5`) reach the code through `modshim.py`, which sets the name in every file
of that package that has it.  `dashboard.py` only runs the password commands; `echoweb.py`, `elevenlabs.py`, `search_api_client.py` and `isolate_worker.py` stay here as stand-alone tools.

## The Echo's side

hassmic's config is `/data/local/hassmic/hassmic.conf` on the Echo: `PROTO=wyoming`, `ARGS="-D"`. The voice server
sets the Echo's clock and time zone (`hassmic-time`) at each link and every 6 h, as Home Assistant would: without it
the Echo stays at 2010 and its HTTPS (Download from Amazon) fails on every certificate. Updates go from the
echo-dot-assist repo: `DEVICE=radar scripts/ota-push.sh 172.16.99.114`; adb for 30 min: `scripts/adb-wifi.sh
172.16.99.114`. The Echo has dropped off the Wi-Fi, hung and rebooted now and then. The voice server pings it after 20 s of quiet
and connects again when no answer comes within 8 s (a reboot leaves the old link looking open: without the ping the
Echo said "no Home Assistant link" to every wake word until a restart); the bridge dials the Echo again after 30 s without it (its library gave up on an idle link).

## Tests

```
.venv/bin/python tests/test_live.py           # live mode on fakes (and its task tools)
.venv/bin/python tests/test_live_echo.py      # live mode against the real hassmic host build (HASSMIC_HOST_BIN)
.venv/bin/python tests/test_power.py          # power cuts and the server room (MQTT) on a stand-in brain
.venv/bin/python tests/test_meeting.py        # meeting recorder on stand-ins
.venv/bin/python tests/test_meeting_echo.py   # meeting mode against the real hassmic host build
.venv/bin/python tests/test_notes.py          # meeting notes
.venv/bin/python tests/test_tasks.py          # tasks, rollover
.venv/bin/python tests/test_quicktask.py      # one-request tasks
.venv/bin/python tests/test_planner.py        # briefing, reminders, review
.venv/bin/python tests/test_recall.py         # memory by meaning and as a graph
.venv/bin/python tests/test_bluetooth.py      # Bluetooth phrases, answers matched to requests
.venv/bin/python tests/test_heartbeat.py      # a hung Echo noticed and connected again (real hassmic host build)
.venv/bin/python tests/test_isolate.py        # voice isolation worker: sizes kept, voice kept (needs .venv-isolate)
.venv/bin/python tests/test_timers.py         # timer and alarm words
.venv/bin/python tests/test_alarm_ring.py     # an alarm ringing: rounds, snooze, music paused, the timer volume
.venv/bin/python tests/test_ring.py           # light ring phrases, the system's lights by priority
.venv/bin/python tests/test_wakeword.py       # wake word phrases and switching
.venv/bin/python tests/test_dashboard.py      # the dashboard's API
```
