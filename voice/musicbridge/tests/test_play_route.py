"""bridge.py's POST /play: Music Station plays the song, then the bridge moves it to the Echo or to DeskStation."""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bridge  # noqa: E402

calls = []


class FakeNp:
    async def turn_on(self): calls.append("echo"); return {"ok": True}
    async def turn_off(self): calls.append("desk"); return {"ok": True}


class Req:
    can_read_body = True
    def __init__(self, d): self.d = d
    async def json(self, loads=None): return self.d


async def fake_play(q):
    calls.append(("play", q))
    return {"id": "abc", "title": "Ve Maahi", "artist": "Arijit Singh", "durationSec": 224}

bridge.deskstation.play_query = fake_play


async def main():
    api = bridge.Api(FakeNp())
    r = json.loads((await api.play(Req({"query": "ve maahi"}))).text)
    assert r["ok"] and r["where"] == "echo" and r["playing"]["title"] == "Ve Maahi" and calls == [("play", "ve maahi"), "echo"], (r, calls)
    calls.clear()
    r = json.loads((await api.play(Req({"query": "ve maahi", "where": "desk"}))).text)
    assert r["where"] == "desk" and calls == [("play", "ve maahi"), "desk"], calls
    assert (await api.play(Req({}))).status == 400
    print("ok   /play: song on Music Station, then to the Echo (default) or DeskStation")

asyncio.run(main())
print("PASS")
