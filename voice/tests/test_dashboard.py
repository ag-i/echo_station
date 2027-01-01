#!/usr/bin/env python3
"""dashboard.py against stand-ins: a fake music bridge and song resolver (local HTTP servers), a stand-in Brain, a real
Store and Memory.  Run: .venv/bin/python tests/test_dashboard.py"""
import asyncio, hashlib, json, os, shutil, sys, tempfile, threading, time, types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
import soundfile as sf
import dashboard
from dashboard import core as dashboard_core
from memory.facts import Memory
from memory.store import Store
from productivity.tasks import Tasks
from memory.recall import Recall

PW = "correct horse battery"


def vid(s):                                   # a stand-in YouTube id: 11 characters from the words
    return hashlib.sha1(s.encode()).hexdigest()[:11]


class Fakes(BaseHTTPRequestHandler):
    posts = []
    queue = []

    def _send(self, obj):
        b = json.dumps(obj).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/status":
            return self._send({"playing": {"id": vid("now"), "title": "Now Song", "artist": "Band - Topic", "duration": 200},
                               "echo_connected": True, "radio": True, "paused": False, "position": 12.0, "volume": 40,
                               "muted": False, "next": []})
        if u.path == "/queue":
            return self._send({"queue": Fakes.queue})
        if u.path == "/history":
            return self._send({"history": [{"id": vid("old"), "title": "Old", "artist": "B", "duration": 100}]})
        if u.path == "/search":
            if q["q"] == "nothing at all":
                return self._send({"error": "not found"})
            return self._send({"id": vid(q["q"]), "title": q["q"].title(), "artist": "Artist", "duration": 180, "url": "x"})
        if u.path == "/stream":
            return self._send({"id": q["v"], "title": "Linked " + q["v"], "artist": "Linker", "duration": 99, "url": "x"})
        if u.path == "/radio":     # seed's radio: itself first, then two of its own and one everyone shares
            v = q["v"]
            return self._send({"songs": [{"id": v, "title": "seed"}, {"id": "own" + v[:8], "title": "own " + v},
                                         {"id": "shared00001", "title": "Shared", "artist": "S", "duration": 1}]})
        self.send_response(404); self.end_headers()

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        Fakes.posts.append((self.path, body))
        self._send({"ok": True, "volume": body.get("percent")} if self.path == "/volume" else {"ok": True})

    def log_message(self, *a):
        pass


class Timers:
    def __init__(self): self.items, self.rung = [], []
    def pending(self): return [("timer", s, n) for s, n in self.items]
    def add_seconds(self, n, said): self.items.append((said, n))
    def cancel_all(self): n = len(self.items); self.items.clear(); return n
    async def ring(self, words): self.rung.append(words)


class Trig:
    """live / meeting stand-in: trigger() and stop() as the real ones are called"""
    def __init__(self, mem=None): self.mem, self.on, self.calls = mem, False, []
    def active(self): return self.on
    async def trigger(self): self.calls.append("trigger"); return True
    def stop(self, why): self.calls.append("stop:" + why)
    def status(self): return {"active": self.on, "file": None, "seconds": 0}


class Client:
    def __init__(self, base): self.base, self.cookie = base, None
    def __call__(self, method, path, body=None, header=True, raw=False):
        data = json.dumps(body).encode() if body is not None else None
        req = Request(self.base + path, data=data, method=method)
        if data is not None: req.add_header("Content-Type", "application/json")
        if header and method != "GET": req.add_header("X-Dashboard", "1")
        if self.cookie: req.add_header("Cookie", self.cookie)
        try:
            with urlopen(req, timeout=20) as r:
                c = r.headers.get("Set-Cookie")
                if c: self.cookie = c.split(";")[0] if "Max-Age=0" not in c else None
                b = r.read()
                return (r.status, dict(r.headers), b) if raw else (r.status, json.loads(b or b"{}"))
        except HTTPError as e:
            b = e.read()
            return (e.code, dict(e.headers), b) if raw else (e.code, json.loads(b or b"{}"))


def serve(handler):
    s = ThreadingHTTPServer(("127.0.0.1", 0), handler); threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def main():
    d = tempfile.mkdtemp()
    try:
        fakes = serve(Fakes)
        loop = asyncio.new_event_loop(); threading.Thread(target=loop.run_forever, daemon=True).start()
        rec = os.path.join(d, "recordings"); os.mkdir(rec)
        a = types.SimpleNamespace(host="10.0.0.9", music=f"http://127.0.0.1:{fakes.server_port}", resolver=f"http://127.0.0.1:{fakes.server_port}",
                                  meeting_dir=rec, dashboard_pass=os.path.join(d, "pass"), dashboard_host="127.0.0.1", dashboard_port=0)
        mem = Memory(os.path.join(d, "m.db"))
        e = mem.begin(); mem.log(e, "user", "hello there"); mem.log(e, "assistant", "hi!"); mem.end(e, "A greeting.")
        mem.remember("Sam likes tea")
        st = Store(os.path.join(d, "h.db"))
        tasks = Tasks(mem)
        recl = Recall(mem, embed=lambda texts: [[1.0, float(len(t) % 7)] for t in texts],
                     extract=lambda text: {"entities": [{"name": "Sam", "kind": "person"}], "relations": [{"src": "Sam", "rel": "works with", "dst": "user"}]},
                     tasks=tasks, meeting_dir=rec)
        brain = types.SimpleNamespace(store=st, timers=Timers(), live=Trig(mem), meeting=Trig(), notes=None, tasks=tasks, recall=recl,
                                      planner=types.SimpleNamespace(next_reminder=lambda: {"text": "Call Sam", "said": "today 4 pm"}),
                                      status={"link": True, "echo": "Echo 2", "hassmic": "v", "state": "idle", "last_heard": None,
                                              "last_reply": None, "since": time.time()})

        ctx = dashboard.Context(brain, a, loop); dashboard.Handler.ctx = ctx
        srv = serve(dashboard.Handler)
        c = Client(f"http://127.0.0.1:{srv.server_port}")
        code, out = c("POST", "/api/login", {"password": PW})
        assert code == 503 and "--set-password" in out["error"], (code, out)
        with open(a.dashboard_pass, "w") as f: f.write(dashboard.hash_password(PW))      # taken without a restart

        # login
        assert c("GET", "/api/state")[0] == 401
        code, hdr, page = c("GET", "/", raw=True)
        assert code == 200 and b"app.js" in page and "frame-ancestors 'none'" in hdr["Content-Security-Policy"]
        assert c("GET", "/../store.py", raw=True)[0] == 404
        assert c("POST", "/api/login", {"password": "nope"})[0] == 401
        assert c("POST", "/api/login", {"password": PW})[0] == 200 and c.cookie
        assert c("GET", "/api/me")[1] == {"logged_in": True}
        print("ok   login: refused without, cookie with the password, static page with its CSP, no way out of it")
        assert c("POST", "/api/echo/announce", {"text": "hi"}, header=False)[0] == 403
        print("ok   changes need the X-Dashboard header")

        s = c("GET", "/api/state")[1]
        assert s["echo"]["mode"] == "idle" and s["music"]["volume"] == 40 and s["echo"]["settings_url"] == "http://10.0.0.9:28931", s
        assert c("POST", "/api/echo/announce", {"text": "dinner is ready"})[0] == 200 and brain.timers.rung == ["dinner is ready"]
        assert c("POST", "/api/echo/volume", {"percent": 55})[1]["volume"] == 55 and Fakes.posts[-1] == ("/volume", {"percent": 55})
        assert c("POST", "/api/timers", {"seconds": 90})[1]["for"] == "90 seconds"
        assert c("POST", "/api/timers", {"seconds": 300, "label": "tea"})[1]["for"] == "tea"
        time.sleep(0.1)
        assert len(c("GET", "/api/state")[1]["timers"]) == 2
        assert c("POST", "/api/timers/cancel")[1]["cancelled"] == 2
        assert c("POST", "/api/live/start")[1] == {"ok": True} and brain.live.calls == ["trigger"]
        assert c("POST", "/api/meeting/stop")[0] == 409
        brain.meeting.on = True
        assert c("POST", "/api/live/start")[0] == 400, "no live session over a recording"
        assert c("POST", "/api/meeting/stop")[0] == 200; time.sleep(0.1)
        assert brain.meeting.calls == ["stop:dashboard"]; brain.meeting.on = False
        print("ok   state; announce, volume, timers, live and meeting start/stop")

        # history
        for i in range(130): st.add_event("request" if i % 2 else "music", f"e{i}")
        h1 = c("GET", "/api/history")[1]["events"]
        h2 = c("GET", f"/api/history?before={h1[-1]['id']}")[1]["events"]
        assert len(h1) == 100 and h1[0]["text"] == "e129" and h2[0]["id"] == h1[-1]["id"] - 1
        assert {e["kind"] for e in c("GET", "/api/history?kind=music")[1]["events"]} == {"music"}
        print("ok   history: pages, newest first, by kind")

        # phone calls: off, then contacts, calls and the call history
        assert c("GET", "/api/state")[1]["phone"] == {"enabled": False, "active": False}
        assert c("GET", "/api/phone")[0] == 503 and "--phone-listen" in c("GET", "/api/phone")[1]["error"]
        import phone as phonemod
        cf = os.path.join(d, "contacts.json")
        brain.phone = ph = phonemod.PhoneHost(brain, types.SimpleNamespace(
            listen=("127.0.0.1", 0), advertise="", ami=("127.0.0.1", 1, "u", "s"), dial="x", callerid="", country="91",
            contacts=cf, ring_s=1, max_min=1, allow=set()), lambda: None)
        dialed = []
        async def fake_dial(number, name="", in_run=False):
            dialed.append((number, name))
            return (number != "+911111111111", "I am on a call already.")
        ph.dial = fake_dial
        assert c("GET", "/api/state")[1]["phone"] == {"enabled": True, "active": False}
        o = c("GET", "/api/phone")[1]
        assert o["contacts"] == [] and o["can_dial"] is True and o["status"]["active"] is False
        assert c("POST", "/api/phone/contacts", {"name": "Mom", "number": "90000 12345"})[1] == {"name": "Mom", "number": "+919000012345"}
        assert c("POST", "/api/phone/contacts", {"name": "Dr Rao", "number": "+14155550123"})[0] == 200
        assert c("POST", "/api/phone/contacts", {"name": "mom", "number": "9876543210"})[0] == 400, "a name once"
        code, out = c("POST", "/api/phone/contacts", {"name": "Bad", "number": "112"})
        assert code == 400 and "not a number" in out["error"], out
        assert c("POST", "/api/phone/contacts", {"name": "", "number": "9876543210"})[0] == 400
        assert json.load(open(cf)) == {"Dr Rao": "+14155550123", "Mom": "+919000012345"}, "kept in the file the voice reads"
        assert c("PUT", "/api/phone/contacts/Dr%20Rao", {"name": "Doctor Rao", "number": "+14155550123"})[1]["name"] == "Doctor Rao"
        assert c("PUT", "/api/phone/contacts/nobody", {"name": "X", "number": "9876543210"})[0] == 404
        assert [x["name"] for x in c("GET", "/api/phone")[1]["contacts"]] == ["Doctor Rao", "Mom"]
        assert ph.request("call doctor rao") == ("call", "+14155550123", "Doctor Rao"), "by voice at once, no restart"
        assert c("POST", "/api/phone/call", {"to": "mom"})[0] == 200 and dialed[-1] == ("+919000012345", "Mom")
        assert c("POST", "/api/phone/call", {"to": "90000 12345"})[0] == 200 and dialed[-1] == ("90000 12345", "")
        code, out = c("POST", "/api/phone/call", {"to": "+911111111111"})
        assert code == 400 and out["error"] == "I am on a call already.", (code, out)
        assert c("POST", "/api/phone/call", {"to": " "})[0] == 400
        code, out = c("POST", "/api/phone/answer"); assert code == 400 and "nothing is ringing" in out["error"]
        assert c("POST", "/api/phone/hangup")[0] == 200
        assert c("DELETE", "/api/phone/contacts/Doctor%20Rao")[0] == 200 and c("DELETE", "/api/phone/contacts/Doctor%20Rao")[0] == 404
        assert list(json.load(open(cf))) == ["Mom"]
        now = time.time()
        ph.on_call = lambda r: st.add_call(**r)
        c0 = types.SimpleNamespace(ai_id=None, ts=now - 300, direction="in", number="+919000012345", name="Mom", answered=100.0)
        ph._record(c0, 62.0, "remote")
        ph._record(types.SimpleNamespace(ai_id=None, ts=now - 200, direction="in", number="+919000000001", name="", answered=0.0), 0.0, "missed")
        ph._record(types.SimpleNamespace(ai_id=None, ts=now - 100, direction="out", number="+919000012345", name="Mom", answered=50.0), 12.4, "button")
        calls = c("GET", "/api/phone/calls")[1]["calls"]
        assert [(x["direction"], x["answered"], x["ended"]) for x in calls] == [("out", True, "button"), ("in", False, "missed"), ("in", True, "remote")], calls
        assert [x["ended"] for x in c("GET", "/api/phone/calls?kind=missed")[1]["calls"]] == ["missed"]
        assert [x["ended"] for x in c("GET", "/api/phone/calls?kind=in")[1]["calls"]] == ["missed", "remote"]
        assert [x["ended"] for x in c("GET", "/api/phone/calls?kind=out")[1]["calls"]] == ["button"]
        assert [x["ended"] for x in c("GET", f"/api/phone/calls?before={calls[0]['id']}&limit=1")[1]["calls"]] == ["missed"]
        assert c("DELETE", f"/api/phone/calls/{calls[1]['id']}")[1]["deleted"] == 1
        assert c("DELETE", "/api/phone/calls")[1]["deleted"] == 2 and c("GET", "/api/phone/calls")[1]["calls"] == []
        assert any(e["text"].startswith("contact Mom saved") for e in c("GET", "/api/history?kind=dashboard")[1]["events"])
        # the assistant's own calls: ask, messages waiting, details, another try, cancel; AI rows in the call history
        o = c("GET", "/api/phone")[1]
        assert o["ai"]["ready"] is False and "live mode" in o["ai"]["why"], o["ai"]
        ph.store, ph.ai_svc = st, object()
        o = c("GET", "/api/phone")[1]; assert o["ai"] == {"ready": True, "why": "", "owner": "", "alias": ""}, o["ai"]
        ai_dialed = []
        async def fake_ai(number, name="", instruction="", task_id=None):
            ai_dialed.append((number, name, instruction, task_id))
            return (instruction != "refuse me", "I am on a call already.")
        ph.dial_ai = fake_ai
        assert c("POST", "/api/phone/contacts", {"name": "Rahul Sharma", "number": "98765 43210"})[0] == 200
        assert c("POST", "/api/phone/ai", {"to": "Rahul Sharma", "message": "  tell him I will be   late "})[0] == 200
        assert ai_dialed[-1] == ("+919876543210", "Rahul Sharma", "tell him I will be late", None), ai_dialed
        assert c("POST", "/api/phone/ai", {"to": "90000 12345", "message": "hello"})[0] == 200 and ai_dialed[-1][:2] == ("90000 12345", "")
        assert c("POST", "/api/phone/ai", {"to": "mom"})[0] == 400 and c("POST", "/api/phone/ai", {"message": "x"})[0] == 400
        code, out = c("POST", "/api/phone/ai", {"to": "mom", "message": "refuse me"}); assert code == 400 and out["error"] == "I am on a call already."
        t1 = st.ai_add("+919876543210", "Rahul Sharma", "tell him the keys are with the guard")
        st.ai_update(t1, status="waiting", attempts=1, outcome="no_answer", report="Rahul didn't pick up.", transcript=[{"t": 1.0, "who": "ai", "text": "Hello Rahul!"}])
        t2 = st.ai_add("+919000000001", "", "old, delivered"); st.ai_update(t2, status="delivered")
        o = c("GET", "/api/phone/ai?open=1")[1]["tasks"]
        assert [t["id"] for t in o] == [t1] and o[0]["transcript"][0]["text"] == "Hello Rahul!", o
        assert {t["id"] for t in c("GET", "/api/phone/ai")[1]["tasks"]} == {t1, t2}
        one = c("GET", f"/api/phone/ai/{t1}")[1]
        assert one["instruction"].startswith("tell him the keys") and one["status"] == "waiting" and one["report"], one
        assert c("GET", "/api/phone/ai/9999")[0] == 404
        assert c("POST", f"/api/phone/ai/{t1}/retry")[0] == 200 and ai_dialed[-1] == ("", "", "", t1), ai_dialed[-1]
        assert c("DELETE", f"/api/phone/ai/{t1}")[0] == 200 and st.ai_get(t1)["status"] == "cancelled"
        assert c("DELETE", f"/api/phone/ai/{t1}")[0] == 404 and c("DELETE", f"/api/phone/ai/{t2}")[0] == 404, "only a waiting one"
        assert c("GET", "/api/phone/ai?open=1")[1]["tasks"] == []
        st.add_call(time.time(), "out", "+919876543210", "Rahul Sharma", 40.0, "ai-done", True, ai_id=t2)
        st.add_call(time.time(), "out", "+919000012345", "Mom", 5.0, "remote", True)
        ac = c("GET", "/api/phone/calls?kind=ai")[1]["calls"]
        assert len(ac) == 1 and ac[0]["ai"] and ac[0]["ai_status"] == "delivered" and ac[0]["ai_instruction"] == "old, delivered", ac
        allc = c("GET", "/api/phone/calls")[1]["calls"]
        assert [x["ai"] for x in allc] == [False, True], allc
        print("ok   AI calls: ask by name or number, messages waiting, details with the conversation, another try, cancel, AI rows in the history")
        print("ok   phone: off without it; contacts added, changed, deleted (kept in the voice's file); calls by name or number; the call history")
        brain.phone = None

        # live sessions
        ls = c("GET", "/api/live/sessions")[1]["sessions"]
        assert ls[0]["summary"] == "A greeting." and ls[0]["turns"] == 2
        one = c("GET", f"/api/live/sessions/{ls[0]['id']}")[1]
        assert [t["text"] for t in one["turns"]] == ["hello there", "hi!"]
        assert c("GET", "/api/facts")[1]["facts"] == ["Sam likes tea"]
        assert c("DELETE", "/api/facts?text=tea")[1]["deleted"] == 1
        print("ok   live sessions, their lines, facts and forgetting one")

        # playlists
        p = c("POST", "/api/playlists", {"name": "  Road   trip "})[1]
        assert p["name"] == "Road trip" and p["songs"] == []
        pid = p["id"]
        for q in ("one song", "two song", "three song"):
            assert c("POST", f"/api/playlists/{pid}/add", {"query": q})[1]["added"] == 1
        assert c("POST", f"/api/playlists/{pid}/add", {"query": "one song"})[1]["added"] == 0, "no doubles"
        assert c("POST", f"/api/playlists/{pid}/add", {"current": True})[1]["songs"][-1]["title"] == "Now Song"
        assert c("POST", f"/api/playlists/{pid}/add", {"query": "nothing at all"})[0] == 404
        songs = c("GET", f"/api/playlists/{pid}")[1]["songs"]
        assert [s["title"] for s in songs] == ["One Song", "Two Song", "Three Song", "Now Song"]
        r = c("PUT", f"/api/playlists/{pid}", {"songs": songs[::-1][:3], "name": "Trip"})[1]
        assert r["name"] == "Trip" and [s["title"] for s in r["songs"]] == ["Now Song", "Three Song", "Two Song"]
        assert c("POST", f"/api/playlists/{pid}/play", {"start": 1})[0] == 200
        path, body = Fakes.posts[-1]
        assert path == "/queue" and body["start"] == 1 and body["replace"] is True and len(body["songs"]) == 3
        c("POST", f"/api/playlists/{pid}/queue", {}); assert Fakes.posts[-1][1]["replace"] is False
        rec_ = c("GET", f"/api/playlists/{pid}/recommend")[1]["songs"]
        ids = [s["id"] for s in rec_]
        assert ids[0] == "shared00001" and rec_[0]["votes"] == 3 and not set(ids) & {s["id"] for s in r["songs"]}, rec_
        assert len(ids) == len(set(ids)) == 4, ids
        print("ok   playlists: make, add (search, what plays, no doubles), reorder, rename, play, queue, recommendations")

        code, hdr, js = c("GET", f"/api/playlists/{pid}/export?format=json", raw=True)
        assert code == 200 and 'filename="Trip.json"' in hdr["Content-Disposition"]
        back = c("POST", "/api/playlists/import", {"text": js.decode()})[1]
        assert back["name"] == "Trip" and back["songs"] == r["songs"] and back["not_found"] == []
        code, hdr, m3u = c("GET", f"/api/playlists/{pid}/export?format=m3u", raw=True)
        assert m3u.startswith(b"#EXTM3U") and b"#EXTINF:200,Band - Now Song" in m3u
        back = c("POST", "/api/playlists/import", {"text": m3u.decode(), "name": "From m3u"})[1]
        assert back["name"] == "From m3u" and [s["id"] for s in back["songs"]] == [s["id"] for s in r["songs"]]
        text = "Queen - Bohemian Rhapsody\nhttps://youtu.be/abcdefghijk\n\nnothing at all\n# a comment\n"
        back = c("POST", "/api/playlists/import", {"text": text})[1]
        assert [s["title"] for s in back["songs"]] == ["Queen - Bohemian Rhapsody", "Linked abcdefghijk"], back["songs"]
        assert back["not_found"] == ["nothing at all"]
        assert c("POST", "/api/playlists/import", {"text": "nothing at all"})[0] == 400
        assert c("DELETE", f"/api/playlists/{pid}")[0] == 200 and c("GET", f"/api/playlists/{pid}")[0] == 404
        print("ok   export/import: JSON and M3U round trips, text lines and links, what is not found reported")

        # meetings
        name = "meeting-2026-11-22_10-00-00.flac"
        sf.write(os.path.join(rec, name), (np.sin(np.arange(32000) * .05) * 3000).astype("int16"), 16000, format="FLAC")
        open(os.path.join(rec, name[:-5] + ".txt"), "w").write("[00:00:00] hello\n")
        open(os.path.join(rec, name[:-5] + ".notes.md"), "w").write("# Notes\n")
        st.meeting_set(name, status="done", title="Standup", summary="Short.", points=["a"], actions=[{"who": "", "task": "b"}])
        ms = c("GET", "/api/meetings")[1]["meetings"]
        assert len(ms) == 1 and ms[0]["title"] == "Standup" and ms[0]["status"] == "done" and abs(ms[0]["seconds"] - 2.0) < .1, ms
        m = c("GET", f"/api/meetings/{name}")[1]
        assert m["transcript"] == "[00:00:00] hello\n" and m["points"] == ["a"]
        size = os.path.getsize(os.path.join(rec, name))
        req = Request(c.base + f"/api/meetings/{name}/audio", headers={"Cookie": c.cookie, "Range": "bytes=10-19"})
        with urlopen(req) as r_:
            assert r_.status == 206 and r_.headers["Content-Range"] == f"bytes 10-19/{size}" and len(r_.read()) == 10
        code, hdr, whole = c("GET", f"/api/meetings/{name}/audio", raw=True)
        assert code == 200 and len(whole) == size and hdr["Content-Type"] == "audio/flac"
        assert c("GET", f"/api/meetings/{name}/notes.md", raw=True)[2] == b"# Notes\n"
        for bad in ("..%2Fh.db", "meeting-x.flac", "notes.flac", "meeting-1;rm.flac"):
            assert c("GET", f"/api/meetings/{bad}")[0] == 404, bad
        assert c("POST", f"/api/meetings/{name}/retry")[0] == 400, "notes are off here"
        assert c("DELETE", f"/api/meetings/{name}")[0] == 200
        assert os.listdir(rec) == [] and c("GET", "/api/meetings")[1]["meetings"] == []
        print("ok   meetings: list with notes, detail, audio with ranges, downloads, no path tricks, delete")

        # tasks
        t1 = c("POST", "/api/tasks", {"text": "Call Sam", "due": "today", "time": "16:00", "person": "Sam"})[1]
        assert t1["due_time"] == "16:00" and t1["source"] == "dashboard", t1
        assert c("POST", "/api/tasks", {"text": "x", "due": "someday"})[0] == 400
        t2 = c("POST", "/api/tasks", {"text": "Later thing", "due": "in 3 days"})[1]
        tl = c("GET", "/api/tasks")[1]
        assert [t["text"] for t in tl["today"]] == ["Call Sam"] and [t["text"] for t in tl["upcoming"]] == ["Later thing"]
        assert c("PUT", f"/api/tasks/{t2['id']}", {"due": "today", "priority": "high"})[1]["priority"] == "high"
        assert c("POST", f"/api/tasks/{t1['id']}/done")[1]["status"] == "done"
        assert [t["text"] for t in c("GET", "/api/tasks")[1]["done_today"]] == ["Call Sam"]
        assert c("POST", f"/api/tasks/{t1['id']}/reopen")[1]["status"] == "open"
        s_ = c("GET", "/api/state")[1]["tasks"]
        assert s_["today"] == 2 and s_["next_reminder"]["text"] == "Call Sam", s_
        assert c("DELETE", f"/api/tasks/{t2['id']}")[0] == 200 and c("GET", f"/api/tasks/{t2['id']}")[0] == 404
        print("ok   tasks: add (bad days refused), lists, edit, done and reopen, delete; today's count and next reminder in the state")

        # memory
        recl.backfill(); recl.drain()
        g = c("GET", "/api/memory/graph")[1]
        sam = [n for n in g["nodes"] if n["name"] == "Sam"]
        assert sam and g["passages"] > 0, g
        about = c("GET", f"/api/memory/node/{sam[0]['id']}")[1]
        assert any(l["rel"] == "works with" for l in about["links"]) and any(l["kind"] == "task" for l in about["links"]), about
        lines = c("GET", "/api/memory/search?q=what%20about%20sam")[1]["lines"]
        assert lines[0].startswith("Known: Sam"), lines
        edge = [l for l in about["links"] if l["rel"] == "works with"][0]["edge"]
        assert c("DELETE", f"/api/memory/edge/{edge}")[0] == 200
        assert not any(l["rel"] == "works with" for l in c("GET", f"/api/memory/node/{sam[0]['id']}")[1]["links"])
        you = [n for n in g["nodes"] if n["name"] == "You"][0]
        assert c("DELETE", f"/api/memory/node/{you['id']}")[0] == 400, "the user stays"
        assert c("DELETE", f"/api/memory/node/{sam[0]['id']}")[0] == 200
        print("ok   memory: graph, an entity with its links and tasks, search, forgetting a link and an entity")

        assert c("POST", "/api/logout")[0] == 200 and c("GET", "/api/state")[0] == 401
        dashboard_core.TRIES_PER_MIN = 3
        codes = [c("POST", "/api/login", {"password": "x"})[0] for _ in range(4)]
        assert codes == [401, 401, 429, 429], codes      # "nope" at the start counts: 3 a minute, the third is refused
        print("ok   logout; wrong passwords throttled")
        print("PASS")
    finally:
        shutil.rmtree(d, ignore_errors=True)


main()
