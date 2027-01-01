# Echo assistant: agent guide

The voice server's HTTP APIs. The full reference is [API.md](voice/API.md); start with the [README](README.md).

| Port | What |
|---|---|
| 4301 | music bridge |
| 4302 | voice server API, loopback only |
| 4303 | dashboard, password protected |

```sh
curl http://127.0.0.1:4301/netplay
```
