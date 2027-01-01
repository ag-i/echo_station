# Meeting mode

Records a meeting through the Echo's microphones into a file, until you stop it. While it records, nothing is
transcribed but the few seconds after each wake word, to hear whether they are a stop. Once it is saved, notes are
made on this PC (transcript, summary, decisions, action items): see "Notes" below.

The wake word is the Echo's own: on this Echo **"Echo"** (Amazon's engine). A word it does not listen for ("Alexa",
"Hey Jarvis") does nothing.

| Do | Say / press |
|---|---|
| Start | "Echo, **start meeting notes**" (or "take meeting notes", "record the meeting", "start recording", "meeting mode") · the dashboard's "Record meeting" |
| Stop | "Echo, **stop recording**" (or "Echo, end the meeting", "that's all") · the **action button** · the dashboard · `curl -X POST 127.0.0.1:4302/meeting/stop` |
| Check | `curl 127.0.0.1:4302/meeting` → `{"active": true, "file": ..., "seconds": ...}`, or the last recording |

On start the Echo pauses any music and says "Recording. To stop, say the wake word, then stop recording. Or press the
action button." Its light shows
the speaking pattern the whole time it records. On stop it says "Saved." and how long the recording ran.
It also stops by itself after 4 hours (`--meeting-max-hours`), when the microphone stops for 5 s, or when the
link to the Echo is lost. In each case the file is kept.

## Files

`voice/recordings/meeting-<date>_<time>.flac` (`--meeting-dir`): 16 kHz mono, lossless, roughly half the 115 MB an hour a WAV takes.
While recording it is a `.wav`, whose header is rewritten every 5 s, so a crash leaves a playable file up to then.
Once the recording ends, the WAV is converted to FLAC and removed only after the FLAC holds every frame. If
conversion fails, the WAV stays.

A wake word that is not followed by a stop (said in passing) leaves the recording running. Those few
seconds are sent to the speech-to-text service (`--stt`, Groq here) to check, and the words show in `server.log`.
"Stop recording", "end the meeting" or "finish the notes" right after the wake word stop it whatever follows. A bare
"stop", "end", "done", "that's all" or "we're done" must be the whole reply (six words at most). Saying the wake word
again while still talking starts the listening over.

## Notes

After each recording, faster-whisper (`--meeting-whisper`, default `small.en`: English only; `small` or
`large-v3-turbo` for other languages, downloaded on first use) writes `<name>.txt`, and the local model (`--llm`)
writes `<name>.notes.md`: title, summary, key points, decisions, action items. The action items also become tasks
([TASKS.md](TASKS.md)), and the meeting goes into the memory. One meeting at a time, a minute or two each; off with
`--no-meeting-notes`. The dashboard's Meetings tab shows them, with Retry for a failed one.

## Needs

- hassmic with **`-D`** in `ARGS` (`/data/local/hassmic/hassmic.conf`), as live mode does. Without it the recording
  ends after 4 s and the Echo says why.
- For the voice and button stops and the dashboard's start: a hassmic from 2026-11-22 on (Echo 2 has it),
  which tells a `-D` client of its wake word (`hassmic-wake`) and buttons (`hassmic-button`) and starts a run when
  asked. An older one records, but stops only through `/meeting/stop`, the length limit or a lost link.

Off with `--no-meeting`. Timers and announcements during a recording are spoken in it, and recorded.

## Tests

```
.venv/bin/python tests/test_meeting.py         # on stand-ins: phrases, file, stops, endings, FLAC, timers
.venv/bin/python tests/test_meeting_echo.py    # against the real hassmic host build (-D); LONG=1: past 30 s
```
