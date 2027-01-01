# Live mode

A held-open voice conversation with the Echo: it listens all the time, answers at once in a sentence or two,
looks things up **without going quiet**, remembers you across days, keeps your to-do list, and stops when you are done.

```
Echo mic ─► TurnTaker ─► speech to text ─┬─ a command and nothing else ─► core/actions.py ─► voice ─► Echo
 (-D, 16 kHz)  Smart Turn, barge-in       └─ talk ─► the model (streaming, tools) ─► voice ─► Echo
                                           │ control  → core/actions.py (music, volume, timers, alarms, meeting...)
                                           │ search   → background task → "[search result]" message
                                           │ remember / recall / forget → memory.db
                                           └ end_conversation
```

## Set up the Echo once (done on Echo 2, 2026-11-22)

Live mode holds one audio stream open and needs the Echo's microphone to stay on while it speaks: hassmic must run with
**`-D`**. Without it the greeting plays, then the session ends after 4 s with "Live mode needs the duplex option
switched on in this Echo" (log: `live: no microphone audio ... needs -D`).

1. adb for 30 min: `scripts/adb-wifi.sh <echo-ip>` in echo-dot-assist (or the settings page and the action button).
2. In `/data/local/hassmic/hassmic.conf` (root's file): `PROTO=wyoming`, `ARGS="-D"`; then `adb shell stop hassmic;
   adb shell start hassmic`.
3. A hassmic from 2026-11-22 on (`DEVICE=radar scripts/ota-push.sh <echo-ip>`): it starts a run when the client asks
   (the API and dashboard start), tells the client of the wake word and the action button during a held stream, and
   does Bluetooth over Wyoming. Echo 2 has it.

## Start it

On in `server.py` (off with `--no-live`); it uses the Groq keys of `--stt groq --tts groq` (`.groq_keys` beside
`server.py`; `start-all.sh` starts it that way). A key the log reports as `refused` (`spare`) is skipped each turn;
remove its line from `.groq_keys`.

| Trigger | Say / do |
|---|---|
| Spoken | "Echo, **let's talk**" / "live mode" / "talk to me" |
| About your tasks | "Echo, **plan my day**" / "let's talk about my tasks" / "let's go through my tasks": opens with today's list ([TASKS.md](TASKS.md)) |
| Control API | `curl -X POST 127.0.0.1:4302/live/start` (`/live/stop`, `GET /live`) |
| Second wake word | just say it, e.g. "Ziggy" (below) |
| Dashboard | Now tab, "Start live" |
| The evening review | 21:00 by itself, when tasks are open ([TASKS.md](TASKS.md)) |

**The second wake word** starts without the wake sound (the ring light shows it is listening; the first word plays it as set in
the Echo's settings). It needs our hassmic build of 2026-12-23 or later: two words of the same engine listen at once, the
first starts a normal request, the second live mode. Pick it on the dashboard (Wake word), by voice ("make Ziggy the second
wake word", "remove the second wake word"), or `curl -X POST 127.0.0.1:4302/wake -d '{"second": "ziggy-en-GB"}'`. `--live-wake
<name>` (off by default) makes a word start live mode by its name, also as the only one.

## Stop it

Say "that's all", "goodbye", "we're done", "stop live mode" · or "stop" when it is not talking · or just stop talking
(30 s of quiet, `--live-idle`) · or press the action button · or the dashboard / `POST /live/stop`. "Wait", "hold
on", "quiet" cut a reply but stay live; "stop" right after you cut a reply only stops it.

## What it can do

Answer and chat; **search** the web without going quiet; **remember**, **recall** and **forget**; and keep the to-do
list (add, list, tick off, move, drop tasks, take notes): [TASKS.md](TASKS.md).

**Commands** (since 2026-12-23): music, volume, timers, alarms, where it plays, Bluetooth, ring light, wake words, power and
temperature, the same as after the first wake word (`core/actions.py`). Not phone calls: use the first wake word.
- Said alone ("volume three"), it is done without the model. `actions.sure()` decides, strictly: the matchers themselves
  would take "what should I do next week?" for "next song".
- Said in other words ("it's too loud in here"), the model calls its `control` tool with a plain command. The command's own
  answer is spoken, and anything the model wrote before it is dropped: it guesses ("it is 22 degrees").
- An order ends the session at once, also in the middle of a conversation (`Said.ends`): play, pause, stop, next, volume,
  timers and alarms. While a session is open the Echo plays music 16 dB down. A song that starts on the Echo is not
  announced (`Said.heard`); a timer or the volume is confirmed in a word first. What failed, and questions ("what's
  playing?"), leave it open. Reasons: `music`, `command`.
- "Record this meeting" hands the open stream to the recorder (reason `meeting`, `MeetingRecorder.start(adopt=True)`).
- A sound while the answer is still being thought of only holds it back: words replace it, a noise does not cost it.
- The model answers one request at a time. The memory's graph (`memory/recall.py`) waits while a session is open and gives
  way when one starts. Nothing from the model for 25 s (`MODEL_WAIT_S`) is said, not kept silent.
- While the Echo plays music the session closes after 7 s without anything of use said (`MUSIC_IDLE_S`, reason `quiet`),
  without a word. The Echo's own name said inside a session is not talk: it cuts a reply, and alone it asks for nothing.
- After such a question and nothing else, the session closes after 5 s (`LONE_IDLE_S`), without a goodbye.
- `LiveSession.ask(question, act)` runs `act` only when the next thing said is a yes. Code decides, not the model.

## Listening to one person only (since 2026-12-23)

"Ziggy, **learn my voice**" (or after the first wake word): it asks for three short orders and three bits of free talk, about
a minute, and from then on requests and live mode take only that voice. Others and the TV are ignored, do not cut a reply
and do not keep a session open. "**Listen to everyone**", "**only listen to me**", "**forget my voice**". Meetings and phone calls
hear everybody as before, and anyone can still wake the Echo or stop a ringing alarm with the wake word or the button.

- `voice/speaker.py` says how and why. A clear match is used as it came; an unclear one is taken apart with VoxLock and used
  when what is left is them. Every verdict is in the log (`voice: theirs (5.8, clear, 0.12 s)`) and in `GET :4302/speaker`.
- **It does not know them any more** (a cold): `curl -X POST 127.0.0.1:4302/speaker -d '{"only": false}'`, then learn again.
- Measured on held-out recordings: 97% of short orders and all free talk taken; 2 of 150 made voices and 11 of 40 callers'
  pieces taken too (most of one person whose voice is near), 16 of 20 orders with someone talking over them. It is a
  filter, not a lock: do not let it alone guard anything that matters.
- The room must be cut away before comparing (`spoken`): an empty room scored as "them" when it was not.
- Needs in `models/` (git-ignored): `3dspeaker_speech_eres2netv2_sv_zh-cn_16k-common.onnx` (sha256 eda0bf86...; from
  huggingface.co/csukuangfj/speaker-embedding-models), `voxlock/{enroll,chunk_int8}.onnx` (huggingface.co/arbazsiddiqui/voxlock,
  onnx/v2) and `speaker-cohort.npz` (`tools/speaker_cohort.py`); the packages `voxlock==1.3.1` and `soxr`, installed with
  `--no-deps`. Without them everyone is listened to. The profile, `speaker-profile.npz`, is a voice print: private.

## What it remembers

`memory.db` (SQLite, next to `server.py`, git-ignored, never leaves this machine except what the model is shown):
facts it was told ("Mira's birthday is March 3"), a short summary of each conversation (written after it ends), every
line said, and since 2026-11-22 passages of all of it searchable **by meaning** and a **graph** of the people, projects
and places in your life ([TASKS.md](TASKS.md), "Memory"). The model sees your facts, the last five summaries, the most
linked people and projects and today's tasks at the start; `recall` searches the rest. Say "forget …" to drop a fact,
or use the dashboard's Memory tab. Inspect: `sqlite3 memory.db 'select * from facts'`.

## Search

`search` runs in the background: the model says a few words (or "One second, checking."), you keep talking, the answer
arrives as a message and is spoken when you are quiet. Search goes through the search-api service if
`SEARCH_API_KEY` is set (DuckDuckGo results boiled down by the model, ~3 s), else Groq's own browser tool on gpt-oss
(~3-4 s). Today's date is in its prompt: without it the model answers from what it remembers.

## Knobs (`voice/live.py`)

`BARGE_RMS` / `BARGE_FRAMES` (how loud and long a voice must be to cut a reply: the Echo's own echo must stay under),
the end of speech (`voice/turns.py`: Smart Turn is asked after 200 ms of quiet; `HANGOVER_MS`, 700, only without its model),
`HELD_S` (words wait this long for the rest, when someone goes on talking while they are being recognised), `LEAD_S` (how far ahead of playback
the Echo is fed, 0.12: the barge-in cut), `HIST_MAX`, `OllamaServices.context` (the history is cut to fit it). The log gives
the delay of every turn (`live: first sound 1.9 s after they stopped`); speech to text is nearly all of it. Flags: `--live-llm`, `--live-idle`, `--live-wake`,
`--live-name`, `--memory`.

## Tests

```
.venv/bin/python tests/test_live.py                 # engine on fakes: VAD, pacing, search, barge-in, memory, endings
.venv/bin/python tests/test_live_commands.py        # commands, the control tool, yes and no, the history's size
.venv/bin/python tests/test_speaker.py              # one voice only, and learning it
.venv/bin/python tests/test_actions.py              # every spoken command against what it did before it was moved
.venv/bin/python tests/test_meeting_handover.py     # live mode to a meeting recording, on the real hassmic host build
.venv/bin/python tests/test_live_echo.py            # against the real hassmic host build (-D), LONG=1: 35 s idle
.venv/bin/python tests/smoke_live_groq.py           # the real services, once each (a few API calls)
.venv/bin/python tests/smoke_live_session.py        # a whole spoken conversation on the real services (~25 calls)
```
The hassmic side: `tests/fake_talk_live.py` in the echo-dot-assist repo.
