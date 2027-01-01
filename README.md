# Echo Station

A self-hosted voice assistant for a rooted Amazon Echo: no Amazon cloud and no Home Assistant. The Echo hears its
wake word itself and streams what follows to a PC on the same network, which answers.

> **This is a personal build.** I made it for my own Echo and network. It is public so you can see how it works: there
> are no releases, addresses match my LAN, and there is no support. It is not affiliated with or endorsed by Amazon.

![The dashboard: the Echo, what is playing, timers and alarms](docs/screenshots/dashboard-now.png)

![Calls: ask the assistant to phone someone and deliver a message](docs/screenshots/dashboard-calls.png)

The names, numbers and songs in these screenshots are made up.

## What it does

- Voice requests, timers, alarms, tasks and a live conversation mode.
- Phone calls through Asterisk, including calls the assistant makes to deliver a message ([PHONE.md](voice/PHONE.md)).
- Meeting recording with notes ([MEETING.md](voice/MEETING.md)) and a searchable memory.
- Light ring control ([RING.md](voice/RING.md)) and Bluetooth.
- Plays on the Echo as a Sendspin player ([musicbridge](voice/musicbridge/README.md)).
- A password-protected web dashboard and HTTP APIs ([API.md](voice/API.md)).

## Parts

```
Echo -- Wyoming 16700 --> voice/server.py   requests, calls, meetings; dashboard :4303, loopback API :4302
   \-- Sendspin 28928 <-- voice/musicbridge/bridge.py :4301   music from the network
```

| Path | What |
|---|---|
| `voice/` | the voice server and dashboard (Python) |
| `voice/musicbridge/` | Sendspin bridge to the Echo (Python, own environment) |
| `openrc/`, `start-all.sh` | services for OpenRC |

## What you need

- A rooted Echo running [echo-dot-assist](https://github.com/Gamer92000/echo-dot-assist). I run it with a few local
  changes that are not published, so some features may not work with the upstream build.
- A PC with Python 3.13 and, for the local models, an NVIDIA GPU. [Ollama](https://ollama.com) for the language model.
- Optional: [Music Station](https://github.com/ag-i/music_station) for music, Asterisk and a SIP trunk for calls.

Speech to text and the voice can be local or an API you choose; with an API, your audio or text goes to that service.
The `*.args` files in `voice/` hold my settings. Replace the addresses and numbers in them.

## Run

This is not a one-step install. There is no pinned requirements file, and the model files are not included.

```sh
cd voice
uv venv .venv --python 3.13
uv pip install --python .venv/bin/python wyoming faster-whisper onnxruntime numpy scipy soundfile httpx cryptography \
    paho-mqtt groq piper-tts voxlock
.venv/bin/python dashboard.py --set-password
./run.sh <echo-ip>
```

Put the keys for the services you use in `voice/`, each in its own file with mode 600 (git ignores them):
`.stt_api_key`, `.groq_keys`, `.search_api_key`, `.phone_ami_secret`, `.mqtt_pass`. Contacts go in
`voice/phone_contacts.json` as `{"name": "number"}`. The docs in `voice/` explain each feature.

Tests are standalone scripts: `.venv/bin/python tests/test_<feature>.py` from `voice/`. Some need model files or a
build of echo-dot-assist, and fail without them.

## Credits

[echo-dot-assist](https://github.com/Gamer92000/echo-dot-assist) (the software on the Echo),
[Wyoming](https://github.com/OHF-Voice/wyoming), [aiosendspin](https://github.com/Sendspin/aiosendspin),
[faster-whisper](https://github.com/SYSTRAN/faster-whisper), [Piper](https://github.com/OHF-Voice/piper1-gpl),
[Kokoro](https://huggingface.co/hexgrad/Kokoro-82M).
