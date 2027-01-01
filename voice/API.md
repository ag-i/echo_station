# Every way to control Echo 2

JSON in and out. Bodies go with `-H 'Content-Type: application/json' -d '{...}'`.

## On this PC

### Loopback API: `http://127.0.0.1:4302` (this PC only, no login: for scripts)

| Method and path | Does |
|---|---|
| `POST /announce {"text"}` | speak on the Echo, after three beeps |
| `POST /timer {"seconds", "label"}` · `GET /timers` | set a timer · list them |
| `POST /alarm {"minutes" or "time": "HH:MM", "label"}` | set an alarm that rings once (alarms.json, the alarm tone) |
| `POST /live/start` · `POST /live/stop` · `GET /live` | live conversation |
| `POST /phone/call {"to": name or number}` · `POST /phone/answer` · `POST /phone/hangup` · `GET /phone` | phone calls ([PHONE.md](PHONE.md)); the dashboard's `/api/phone` adds contacts (`POST` / `PUT` / `DELETE phone/contacts[/<name>]`) and the call history (`GET phone/calls?kind=in\|out\|missed\|ai`, `DELETE phone/calls[/<id>]`) and the assistant's own calls (`POST phone/ai {"to", "message"}`, `GET phone/ai[?open=1]`, `GET phone/ai/<id>`, `POST phone/ai/<id>/retry`, `DELETE phone/ai/<id>`) |
| `POST /meeting/stop` · `GET /meeting` | stop a recording · what is recording or was last |
| `POST /bluetooth {"do"}` · `GET /bluetooth` | Bluetooth (`do` below) and what came and went |
| `GET /wake` · `POST /wake {"word"}` or `{"engine", "set", "second"}` | the wake words, the active one and the second · pick one by name (switching engine as needed), or by engine and id; `second`: the id of the word that starts live mode, `""` for none |
| `GET /ring` · `POST /ring {"kind", "value"}` or `{"do", ...}` | the light ring: `kind` color / effect / design / brighter / dimmer / off; or the raw command below |

```
curl -X POST 127.0.0.1:4302/announce -H 'Content-Type: application/json' -d '{"text":"Dinner is ready"}'
curl -X POST 127.0.0.1:4302/bluetooth -d '{"do":"pair"}'
```

### Dashboard API: `http://172.16.99.251:4303/api/...` (the Wi-Fi, with the password)

`POST /api/login {"password"}` sets a cookie (30 days); every call other than GET also needs the header
`X-Dashboard: 1`. Five wrong passwords a minute per address, then 429.

| Area | Endpoints |
|---|---|
| Session | `POST login`, `POST logout`, `GET me` |
| Status | `GET state`: the Echo (link, mode, last heard and said, version), music, timers, live, meeting, notes queue, tasks today and the next reminder |
| Echo | `POST echo/announce {"text"}`, `POST echo/volume {"percent" \| "delta" \| "mute"}` |
| Timers | `POST timers {"seconds", "label"}`, `POST timers/cancel` |
| Live, meeting | `POST live/start`, `POST live/stop`, `POST meeting/start`, `POST meeting/stop` |
| Bluetooth | `GET bluetooth[?fresh=1]`, `POST bluetooth {"do"}` |
| Wake word | `GET wake`, `POST wake {"engine": "amazon" \| "microwakeword", "set": "<id>", "second": "<id>" or ""}` |
| Light ring | `GET ring` (status, what shows, designs), `POST ring {"kind": "color" \| "effect" \| "design" \| "brighter" \| "dimmer" \| "off", "value"}`, `POST ring {"kind": "light", "color", "effect", "brightness"}`, `POST ring {"kind": "live", "on"}` |
| Tasks | `GET tasks` (today, upcoming, done), `GET tasks/<id>`, `POST tasks {"text", "due", "time", "priority", "person"}`, `POST tasks/<id>/done` · `/drop` · `/reopen`, `PUT tasks/<id>`, `DELETE tasks/<id>` |
| Memory | `GET memory/search?q=`, `GET memory/graph`, `GET memory/node/<id>`, `GET memory/facts`, `DELETE memory/node/<id>`, `DELETE memory/edge/<id>`, `GET facts`, `DELETE facts?text=` |
| History | `GET history?kind=&before=&limit=`, `DELETE history` |
| Live sessions | `GET live/sessions[?before=]`, `GET live/sessions/<id>` |
| Meetings | `GET meetings`, `GET meetings/<name>`, `GET meetings/<name>/audio` (Range), `/notes.md`, `/transcript.txt`, `POST meetings/<name>/retry`, `DELETE meetings/<name>` |
| Music | `POST music/play {"query" \| "song"}`, `POST music/pause {"on"}`, `POST music/next` · `/previous` · `/stop`, `POST music/radio {"on"}`, `POST music/repeat {"on"}`, `POST music/netplay {"on", "url"?}`, `GET music/netplay`, `POST music/queue {"songs", "start", "replace"}`, `GET music/queue`, `GET music/history`, `GET music/search?q=` |
| Playlists | `GET` / `POST playlists`, `GET` / `PUT` / `DELETE playlists/<id>`, `POST playlists/<id>/add {"query" \| "current" \| "song" \| "songs"}`, `POST playlists/<id>/play {"start", "shuffle"}`, `POST playlists/<id>/queue`, `GET playlists/<id>/export?format=json\|m3u`, `GET playlists/<id>/recommend`, `POST playlists/import {"text", "name"}` |

Days for tasks: `YYYY-MM-DD` or words (`today`, `tomorrow`, `friday`, `next week`, `in 3 days`); times `16:30`,
`4 pm`.

### Music bridge: `http://127.0.0.1:4301` (this PC only)

| Method and path | Does |
|---|---|
| `POST /play {"query"}` | find a song and play it, then its radio |
| `POST /queue {"songs", "start", "replace"}` | play a list of songs (`{"id", "title", "artist", "duration"}`) |
| `POST /pause {"on"}` · `POST /next` · `POST /previous` · `POST /stop` | controls |
| `POST /volume {"percent" \| "delta" \| "mute"}` | the Echo's volume |
| `POST /radio {"on"}` | carry on with related songs after the request |
| `POST /repeat {"on"}` | loop the song that plays (no body: toggle); `GET /status` shows `repeat`; "next" still moves on |
| `POST /netplay {"on", "url"?}` | network play: the bridge joins DeskStation's Sendspin (`ws://172.16.99.154:8927/sendspin`, default `--netplay`) as one more player (`player@v1`, `metadata@v1`) and the Echo plays behind a 2 s lead of its own, about 2 s behind DeskStation's other players (the desktop player); `--netplay-sync` keeps DeskStation's play times instead (needs DeskStation to send ~0.8 s ahead; `late` counts dropped chunks). `on: false`, `/stop` or any song takes only the Echo off (`client/goodbye` `user_request`): DeskStation's music goes on. `/pause` only silences the Echo; nothing here pauses DeskStation. Voice: "play from my phone", "play on the Echo" (joins; with a Bluetooth speaker in use it brings the sound back from it instead), "play on DeskStation" / "my system" / "my computer" (the Echo leaves) |
| `GET /status` · `GET /queue` · `GET /history` | what plays (with position), what is next, what played |
| `GET /netplay` | where DeskStation's music plays: `{"source", "address", "playing_on": "echo" \| "deskstation", "echo_joined", "players_note", "sync", "late", "streaming", "paused_here", "state", "since", "song", "song_note", "remote": {"paired", "url"}}`. `"echo"` means the Echo is *one of* DeskStation's players (others may be joined, in sync); `"deskstation"` means the Echo is not joined (DeskStation plays on its other players, or its own speaker when none is). `song` (`title`, `artist`, `album_artist`, `album`, `year`, `track`, `artwork`, `progress` {`position`, `duration` s, `paused`}) comes from DeskStation's `server/state` while the Echo is joined; the position is DeskStation's own (about 0.5 s ahead of the Echo). `late` counts chunks that came too late for the Echo. Also in `GET /status` as `where`. Voice: "where is the music playing", "what's playing" |
| `POST /next` · `POST /previous` during network play | skip on DeskStation through Prism's web remote (`http://172.16.99.154:47320`), when paired; else `{"ok": false, "reason"}`. DeskStation serves no Sendspin controller role yet |
| `POST /netplay/remote/pair {"code"}` · `{"unpair": true}` | pair Prism's web remote with the 6 digits in Prism → Settings → Prism Connect; its cookie is kept in `musicbridge/prism_remote.cookie` (0600) |
| `POST /netplay/remote {"action", "value"?}` | an explicit remote action: `play`, `pause`, `toggle`, `next`, `previous`, `shuffle`, `repeat`, `seek` (ms), `volume` (0-100). Nothing automatic ever goes there |

### Song resolver: `http://127.0.0.1:4300` (this PC only)

`GET /search?q=` (the best match, with a stream URL), `GET /stream?v=<id>`, `GET /radio?v=<id>&n=` (related songs),
`GET /health`.

Every stream answer says `"via"` which way gave the link (`visionOS`, `NewPipe`, `tv`, `account:<client>`), and may leave
out `title`/`artist` (the TV app's answers carry none): keep what you already had. An error carries `"kind"`: `blocked`
(YouTube wants this network to prove it isn't a bot — every way was turned away), `unavailable` (the song can't be
played), `notfound` (search). `POST /refused {"id", "via", "code"}` reports a link that was refused (403/410) or not
served (5xx), so that way is asked last for that song.

## On the Echo (172.16.99.114)

| Port | What | Who |
|---|---|---|
| 16700 TCP | Wyoming: voice, audio, Bluetooth, events | one client at a time: server.py holds it, so go through the PC's APIs |
| 28931 HTTP | hassmic's settings page | a browser approved by a press of the action button; every request signed, so not for curl (`echoweb.py` signs them: the alarm volume) |
| 28928 | Sendspin music player | the bridge, paired by the Echo's token |
| 28929 TCP | push updates, opening adb | `secrets/update.key` only (`scripts/ota-push.sh`, `scripts/adb-wifi.sh`) |
| 5555 | adb root shell | only for 30 min once opened |

### Wyoming (port 16700)

| To the Echo | |
|---|---|
| `describe`, `run-satellite`, `pause-satellite`, `ping` | the link |
| `run-pipeline` | start listening, as the action button does (only when idle) |
| `audio-start`, `audio-chunk`, `audio-stop` | play sound (a reply, an announcement, a held live or meeting stream) |
| `transcript`, `detection`, `error` | the run's steps |
| `hassmic-bt {"do"}` | Bluetooth: `pair`, `pair-stop`, `speaker-search`, `speaker-stop`, `speaker-on`, `speaker-off`, `status` |
| `hassmic-wake-word {"engine", "set", "second"}` | list the wake words, switch engine, pick the first, pick the second (`""`: none; the same engine's) |
| `hassmic-ring {"do"}` | the light ring: `light` (`on`, `color` `#rrggbb`, `brightness` 0-1, `effect`), `frame` (`colors`: 12 `RRGGBB` comma-separated, `brightness`, `timeout`), `animation` (`frames`: `ms:RRGGBB,...` joined by `;`, `repeat`, `brightness`), `design` (`name`, `repeat`), `stop`, `clear`, `live` (`on`), `status` |
| `audio-start` with `"hassmic_ring": "client"` | a stream whose ring the client draws: no talking pattern while it plays |
| `hassmic-time {"epoch", "tz"}` | set the clock and time zone |

| From the Echo | |
|---|---|
| `info`, `pong` | the link |
| `run-pipeline` | the wake word was heard (or the button): a request follows. `wake_word_name`: which; `hassmic_second: true`: the second one, which starts live mode |
| `audio-chunk` | the microphone, 16 kHz mono |
| `played` | what it was sent has played |
| `hassmic-wake` | the wake word during a held reply (`-D` only) |
| `hassmic-button {"event"}` | a press: `action`, `action_hold`, `volume_up`, `volume_up_hold`, `volume_down`, `volume_down_hold` (`-D` only) |
| `hassmic-bt-status` | `present`, `pairing`, `searching`, `speaker_on`, `speaker`: the answer to each `hassmic-bt` |
| `hassmic-bt-device {"name", "on"}` | a phone or speaker connected or went |
| `hassmic-wake-words` | `engine`, `active`, `second` (`""`: none), `words` [{`id`, `name`, `lang`}], `refused`: the answer to each `hassmic-wake-word` |
| `hassmic-ring-status` | `available`, `live`, `light_ok`, `playing`, `error`, `light` {`on`, `color`, `brightness`, `effect`}, `effects`, `designs`: the answer to each `hassmic-ring` |
| `hassmic-sound {"event"}` | sound detection heard something: `smoke_or_co_alarm`, `glass_break`, `baby_cry`, `dog_bark`, … |

### Settings page (port 28931), in a browser

Login (`/api/hello`, `/api/login`, `/api/revoke`, `/api/vouch/*`); state and settings (`/api/state`, `/api/set`,
`/api/export`, `/api/note`, `/api/log/0|1`); the device (`/api/identify`, `/api/reboot`, `/api/reset`, `/api/adb`);
Wi-Fi (`/api/wifi`, `/api/wifi/scan`, `/api/wifi/join`); wake words (`/api/mww`, `/api/mww/add/*`); sounds
(`/api/sound/*`, `/api/sound-pack`, `/api/timer-sound`, `/api/timer-sound/play`); the light ring (`/api/ring`,
`/api/ring/apply`, `/assign`, `/design/*`, `/designs`, `/live`, `/packs`); Amazon models (`/api/artifacts`,
`/api/artifact/*`, `/api/davs/*`); `/api/dropin`, `/api/mass`, `/api/screen`.

## By voice, after "Echo"

Music ("play …", "stop", "pause", "next", "volume 5") · timers ("set a timer for 10 minutes", "what timers",
"cancel the timers") · tasks ("add …", "what's pending", "I did …", "move … to Friday") · live mode ("let's talk",
"plan my day") · meetings ("start meeting notes", then "Echo, stop recording" or the action button) ·
Bluetooth ("pair my phone", "find a Bluetooth speaker", "play on the speaker", "Bluetooth status") · the wake word
("change the wake word to Computer", "what's the wake word") · the light ring ("light ring blue", "music lights",
"play design Sunrise", "lights off"): [RING.md](RING.md) · calls ("call mom", "call 90000 12345"; answer with the action button or "answer"; "call Rahul and tell him I will be late": the assistant calls and delivers it; "did you call Rahul?" / "what did Rahul say?": answered from its calls, no call is made): [PHONE.md](PHONE.md).
