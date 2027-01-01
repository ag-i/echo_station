"""deskstation.py is a Music Station client: token from station.json, controls, outputs, play by name.  Fake box."""
import asyncio
import http.server
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import deskstation as ds  # noqa: E402

SEEN = []


class Box(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def reply(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        if self.headers.get("Authorization") != "Bearer TOK":
            return self.reply(401, {"error": "pair"})
        SEEN.append(("GET", self.path))
        if self.path.startswith("/api/search"):
            return self.reply(200, [{"id": "abc", "title": "Ve Maahi", "artist": "Arijit Singh", "durationSec": 224}])
        self.reply(200, {"phone": True, "players": [{"id": "p1", "name": "Echo Dot", "connected": True, "selected": False}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        SEEN.append((self.path, body, self.headers.get("X-Station")))
        self.reply(409 if body.get("action") == "next" else 200, {"ok": True})


async def main():
    srv = http.server.HTTPServer(("127.0.0.1", 0), Box)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    ds.API_PORT = srv.server_port
    os.environ["STATION_HOST"] = "127.0.0.1"
    os.environ.pop("STATION_TOKEN", None)
    tmp = Path(tempfile.mkdtemp())
    ds.CONFIG = tmp / "station.json"
    try:                                        # not paired: a clear error
        await ds.outputs()
        raise SystemExit("FAIL: unpaired call worked")
    except ds.PhoneError as e:
        assert "not paired" in str(e), e
    print("ok   not paired: said so")
    ds.CONFIG.write_text(json.dumps({"token": "TOK"}))
    outs = await ds.outputs()
    assert outs["players"][0]["name"] == "Echo Dot"
    await ds.select(["p1"], phone=False)
    assert SEEN[-1][:2] == ("/api/select", {"ids": ["p1"], "phone": False}) and SEEN[-1][2] == "1", SEEN[-1]
    await ds.phone_cmd("media.pause")
    assert SEEN[-1][1] == {"action": "pause"}
    try:
        await ds.phone_cmd("media.next")        # 409: empty queue
        raise SystemExit("FAIL: 409 not reported")
    except ds.PhoneError:
        pass
    song = await ds.play_query("ve maahi")
    assert song["title"] == "Ve Maahi" and SEEN[-1][1]["id"] == "abc" and SEEN[-1][1]["radio"] is True, SEEN[-1]
    print("ok   outputs, select, pause, empty queue, play by name")
    srv.shutdown()


asyncio.run(main())
print("PASS")
