# musicbridge: Music Station on the Echo (network play)

**Since 2026-12-18 the source is Music Station**, the TV box at `172.16.99.245` (DeskStation's music, see
deskstation/docs/API-music.md), not the phone's Prism. The bridge joins the box's Sendspin server
`ws://172.16.99.245:8927/sendspin` as the player "Echo Dot"; `deskstation.py` is now a Music Station API client
(bearer token from `~/.config/deskstation/station.json`, shared with DeskStation: pair once with
`cd deskstation/pc/agent && python3 -m dsmusic.station pair <code>`). Voice, through the voice server:
"pause" / "play" / "next" / "previous" → `/api/control`; "play <song>" → the box searches and plays it
(`POST /play {query, where}`), and it goes to the Echo; "play <song> on DeskStation" / "play on DeskStation" → the box's
other player ("Desk PC") or its own output; "play on the Echo" → selects "Echo Dot". The text below still says "phone"
and "Prism" in places: read them as the box and its Sendspin server.


```
phone (Prism)  ── Sendspin ws://172.16.99.154:8927/sendspin ──▶  bridge.py  ── Sendspin ──▶  Echo :28928/sendspin
                   the bridge joins as the player "Echo Dot"          (127.0.0.1:4301)          the bridge is its server
phone outputs  ◀── sendspin.select through the DeskStation agent (127.0.0.1:47800, deskstation.py)
```

- **"Play on the Echo"** (`POST /netplay {"on": true}`) links the Echo, notes what the phone plays on now, and selects
  "Echo Dot" as the phone's only output (`sendspin.select`, one output at a time).
- **"Play on DeskStation"** (`{"on": false}`) moves the music back (see below for where it goes).
- Choosing "Echo Dot" under "Play on" on the phone does the same as "play on the Echo": the bridge stays joined to the
  phone and sends on whatever comes.
- Pause, resume, stop, next and previous go to Prism through the agent (`media.*`). Volume is the Echo's own
  (Sendspin player volume).
- The Echo plays 2 s behind (`--lead`), to ride out its Wi-Fi pauses. Its music player takes **one Sendspin server at
  a time**: while another one holds it, it refuses the bridge (`concurrent_attempt`), and `/netplay` says so in
  `echo_note`.
- **Two approvals make audio flow.** On the phone, Prism only activates players that offer unpaired access, so the bridge offers it. On the Echo, the Sendspin library gives an unpaired client no role until it is approved, so the bridge approves the Echo it dials (kept in `echo-pairing.json`). Without either one, both sides look connected but no audio plays. `GET /debug` shows the Echo's active roles, player state and lead.
- **Paired with the Echo (since 2026-12-11).** The bridge pairs with the Echo once, with the Echo's Sendspin pairing
  token (`echo-sendspin.token` here, or `$ECHO_SENDSPIN_TOKEN` / `--token`). Both sides keep the pairing
  (`echo-pairing.json` "records" here), so after any restart of either one the Echo plays the bridge **whatever its setting
  "Music Assistant without pairing"** (`sendspin_unpaired`, group Music on its settings page `:28931`) says.
  `/netplay` shows `echo_paired` and `pair_note`. The bridge pairs at a quiet moment (never while music plays to the
  Echo, since a failed attempt closes the link), or at once when the Echo gives it no role. A token that fails is not
  tried again until the bridge restarts. A factory-reset Echo has a new token: put it in the file and restart the bridge.
- **Without a pairing** (no token, or it failed), the Echo plays the bridge only while that setting is on. With the
  setting off it keeps the link but gives it **no role**, so it takes the audio and plays none of it. This happened on
  2026-12-11 from 07:43: the phone and the PC showed "playing on the Echo" and nothing was heard. The bridge counts such a
  link as not linked (`echo_linked: false`, `streaming: false`, the reason in `echo_note`, "play on the Echo" refused
  with it), and dials it again every 60 s, or at once on "play on the Echo".
  Test: `.venv/bin/python tests/test_echo_roles.py`.
- "Play on DeskStation" goes back to the output remembered in `netplay-restore.json` if it is online. Otherwise it uses another connected player (the desktop's "Desk PC", from the `deskstation-manager` service), and only then the phone's speaker. It never switches to an offline player.
- There's no YouTube playback of the bridge's own: `/play`, `/queue`, `/radio` and `/repeat` answer 501.

Setup and start:

```
cd voice/musicbridge && uv venv .venv --python 3.13 && uv pip install --python .venv/bin/python 'aiosendspin[server]'
../../start-all.sh install              # once: the bridge and the voice assistant as OpenRC user services
../../start-all.sh restart bridge       # through the service (rc-service --user echo-musicbridge ...)
curl -s 127.0.0.1:4301/netplay          # where the music plays, and why the Echo is not linked if it is not
```

## Restarts: what comes back by itself

| What restarts | What happens |
|---|---|
| This PC, or a new login | The user `default` runlevel starts `echo-musicbridge` and `echo-voice` (`../../openrc/`). |
| The bridge crashes or hangs | supervise-daemon starts it again in 3 s. A health check on `GET /debug` every 60 s restarts a stuck bridge. Tested 2026-12-11: killed with SIGKILL, back and paired in 4 s. |
| The phone or Prism | The bridge joins Prism again within 5 s. The phone keeps "Echo Dot" as its chosen output (`files/sendspin-outputs.json`), so the music goes back to the Echo. Until then the phone's speaker plays it. |
| The Echo | The bridge dials it again within 20 s. Paired, it plays at once, whatever its settings. The voice assistant connects again by itself (`voice/core/link.py`). |
| The desktop's "Desk PC" player | `deskstation-manager` (deskstation repo): Hyprland starts it at login, and supervise-daemon restarts it. |

Not covered: another Sendspin server taking the Echo (it plays for one server at a time, and the one dialing with
music wins; the bridge takes it back on its next dial with music), and the phone powered off.

Kept here, secret (git-ignored, 0600): `echo-server.key` (how the Echo knows the bridge), `netplay.key` (how the
phone knows "Echo Dot"; a new key shows up on the phone as a new player), the pairing stores `*-pairing.json`, and the Echo's pairing token `echo-sendspin.token`.
Log: `bridge.log` (appended by the service; moved to `bridge.log.1` past 20 MB).
