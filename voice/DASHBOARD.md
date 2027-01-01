# Dashboard

One page to watch and control the Echo, from this PC or a phone on the same Wi-Fi:
`http://<this PC's address>:4303` (here `http://172.16.99.251:4303`). The voice server (`server.py`) serves it. The
loopback API on 4302 stays as it was, for scripts.

Every button is an API call too: [API.md](API.md).

## Set up once

```
cd voice && .venv/bin/python dashboard.py --set-password     # at least 8 characters; takes effect at once
```

Changing the password logs every browser out. `dashboard.py --logout-all` does that alone.

## What it has

| Tab | What |
|---|---|
| **Now** | The Echo: connected or not, what it is doing (idle, listening, thinking, speaking, live, recording), last words heard and said, its version, a link to its own settings page. Today's task count and the next reminder. Start/stop live mode and a meeting recording, announce something, timers. **Alarms**: add, edit (time, label, repeat: once, every day, weekdays, weekends or any days), switch on/off, delete; kept in `alarms.json` across restarts, and "set an alarm for 7" by voice lands here too. An alarm rings with Alexa's own alarm tone (`sounds/alexa_alarm.wav`, from the firmware) until "Alexa, stop", the action button or **Stop the alarm** here (10 min at most, `--alarm-ring-s`). **Bluetooth**: pair a phone, find a speaker, play on the speaker or the Echo, stop; what is paired and what connected lately. **Wake word**: engine and word. **Light ring**: live on/off, colour, effect (the music ones too), brightness, off, and Play for each design ([RING.md](RING.md)). The player: what plays with its cover and progress, play/pause, next, previous, stop, volume, radio, play a song, add it to a playlist, up next. |
| **Calls** | Phone calls ([PHONE.md](PHONE.md); off without `--phone-listen`). **Phone**: what the call is doing now (calling, ringing on the Echo, connected with its time) with Answer and Hang up (Decline while it rings), and a box to call a name or a number (the contact names complete as you type; a 10-digit number gets +91). **Contacts**: add, edit, delete, and Call; kept in `phone_contacts.json`, the file "Echo, call mom" reads, so a change here works by voice at once. **Call history**: every call that rang, newest first: who (the contact's name, else the number), how long, and how it ended (the other side hung up, no answer, declined, not answered, time limit ...); by All, Incoming, Outgoing or Missed; Call back, Save a number as a contact, delete one or Clear. Kept in `history.db`. Calls also show in **History** as "Calls". **The assistant's own calls** ([PHONE.md](PHONE.md), section 3): **Ask the assistant to call** (a name or number and what to tell them: it greets them, asks if they have two minutes, says it is an AI calling for you, gives the message, and tells you on the Echo how it went); **Messages waiting** (not picked up: kept for a call back, with Call again and Cancel); the history has an **AI** filter and the assistant's calls highlighted with the message, what they said and the outcome, and **Details** with the whole conversation line by line. |
| **Tasks** | Add a task (day, time, priority, with whom); today (↻ shows days carried over, "late" when overdue), coming up, done today; tick off, reopen, edit, drop; filter by person. Same list as by voice. |
| **Memory** | Search the memory as the assistant does (by meaning, by who is linked to what, by words). People, projects, places and things it knows, with how linked each is: open one for its links and tasks, forget a link or the whole entity. Facts, each with Forget. |
| **History** | Everything asked and done, newest first, by kind: requests (heard → reply), songs played, timers, announcements, live sessions, meetings, volume, connection, dashboard actions. Clear deletes it all. |
| **Live** | Every live-mode conversation with its summary; open one for each line said. Facts too (also on Memory). |
| **Meetings** | Each recording with its notes status. Open one for the audio, summary, key points, decisions, action items and transcript; download the audio, notes (.md) or transcript (.txt); make notes again; delete. |
| **Music** | Search (best match plus "more like this"), play now, queue, add to a playlist. What is lined up, what played. |
| **Playlists** | Make, rename, delete; add by search, from the player or search results; reorder, remove; play, shuffle, queue, play from a song. Export as `.json` (to import again) or `.m3u` (YouTube links). Import a `.json`, an `.m3u`, YouTube links, or lines of "artist - title". Lines that cannot be found are listed. **Recommended**: songs that come up with the playlist's last 8 songs, those suggested by the most of them first. |

## Meeting notes

After each recording is saved as FLAC, notes are made on this PC. faster-whisper (`--meeting-whisper`, default
`small.en`: English only; a multilingual model such as `small` or `large-v3-turbo` is downloaded on first use) writes
the transcript, then the local language model (ollama, `--llm`) writes the notes. Nothing leaves the machine. Files
beside the recording: `<name>.txt` (transcript with times) and `<name>.notes.md`. One meeting at a time. Whisper is
loaded when needed and let go after 10 idle minutes, since the GPU is shared with ollama. A recording whose notes did
not finish (a restart) is queued again at start; a failed one waits for Make notes. Off with `--no-meeting-notes`.

## Security

- Plain HTTP: the password crosses the Wi-Fi unencrypted. Use it on your own network only, never port-forwarded.
- The password is stored as PBKDF2-SHA256 in `voice/.dashboard_pass` (mode 600). Logins are cookies (30 days,
  HttpOnly, SameSite=Strict), kept in `history.db`.
- Five wrong passwords a minute per address, then it waits. Every change needs a header that another site's page
  cannot send.
- The page loads song covers from `i.ytimg.com` (YouTube); nothing else leaves the network.
- Flags: `--dashboard-host` (default `0.0.0.0`; `127.0.0.1` for this PC only), `--dashboard-port` (4303),
  `--no-dashboard`, `--history` (`./history.db`).

Starting live mode or a recording from the page needs a hassmic from 2026-11-22 on, which starts a run when its client
asks.

## Tests

```
.venv/bin/python tests/test_dashboard.py     # the server on stand-ins: login, state, controls, history, live, playlists, meetings
.venv/bin/python tests/test_notes.py         # meeting notes on stand-ins of whisper and the model
.venv/bin/python tests/test_dashboard_ui.py  # the Calls tab run for real against a fake DOM (needs node)
```

## Where the code is

`dashboard/__init__.py` assembles and starts it and has the password commands (`dashboard.py` runs them).  `dashboard/core.py` holds the password, helpers and the
request `Context`; `dashboard/web.py` the replies, authentication, routing and login; the `/api/` routes are split by area in
`dashboard/echo_api.py` (Echo controls, timers, alarms, ring, wake word, Bluetooth, phone), `dashboard/memory_api.py` (tasks, memory,
history, facts), `dashboard/meetings_api.py` and `dashboard/music_api.py` (player, playlists, the song logger).  The page is in `dashboard/`.
