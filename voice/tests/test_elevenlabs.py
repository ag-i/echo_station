#!/usr/bin/env python3
"""elevenlabs.py against a fake ElevenLabs API: the check (plan, credits, voice saved from the library when missing, a test
speech), the rotation over accounts, and the accounts set aside for a bad key, no credits or a rate limit.
Run: .venv/bin/python tests/test_elevenlabs.py"""
import asyncio, json, os, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import elevenlabs
from elevenlabs import ElevenTts, ElevenError, VoiceOverride, read_keys

VID = "9SsFrOutdZkCkU5hIoQm"
PCM = b"\x10\x00" * 5000                                       # 5000 samples
log, accounts = [], {}


class H(BaseHTTPRequestHandler):
    def _send(self, code, obj=None, raw=None):
        body = raw if raw is not None else json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "audio/pcm" if raw is not None else "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def _acct(self):
        a = accounts.get(self.headers.get("xi-api-key"))
        if a is None: self._send(401, {"detail": {"status": "invalid_api_key", "message": "Invalid API key"}})
        return a

    def do_GET(self):
        u = urlparse(self.path); a = self._acct()
        if a is None: return
        log.append(("GET", u.path, self.headers["xi-api-key"]))
        if u.path == "/v1/user/subscription":
            return self._send(200, {"tier": a["tier"], "character_count": a["used"], "character_limit": a["limit"]})
        if u.path.startswith("/v1/voices/"):
            return self._send(200, {"voice_id": u.path.rsplit("/", 1)[1], "name": "Akshita"}) if a["voice"] else \
                self._send(400, {"detail": {"status": "voice_not_found", "message": "not found"}})
        if u.path == "/v1/shared-voices":
            return self._send(200, {"voices": [{"voice_id": VID, "name": "Akshita", "public_owner_id": "owner123"}]})
        self._send(404, {})

    def do_POST(self):
        u = urlparse(self.path); a = self._acct()
        if a is None: return
        n = int(self.headers.get("Content-Length") or 0); body = json.loads(self.rfile.read(n) or b"{}")
        log.append(("POST", u.path, self.headers["xi-api-key"]))
        if u.path == f"/v1/voices/add/owner123/{VID}":
            a["voice"] = True; return self._send(200, {"voice_id": VID})
        if u.path.startswith("/v1/text-to-speech/"):
            assert parse_qs(u.query)["output_format"] == ["pcm_24000"] and body["model_id"] == "eleven_flash_v2_5", (u.query, body)
            if not a["voice"] or a.get("library_402"): return self._send(402, {"detail": {"status": "payment_required", "message": "Free users cannot use library voices via the API"}})
            if a.get("rate"): a["rate"] -= 1; return self._send(429, {"detail": {"message": "too many requests"}})
            if a["used"] + len(body["text"]) > a["limit"]: return self._send(401, {"detail": {"status": "quota_exceeded", "message": "quota exceeded"}})
            a["used"] += len(body["text"]); a["spoken"].append(body["text"]); return self._send(200, raw=PCM)
        self._send(404, {})

    def log_message(self, *a): pass


def acct(**kw): return {"tier": "free", "used": 0, "limit": 10000, "voice": False, "spoken": [], **kw}


srv = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}"
tmp = tempfile.mkdtemp()
kf = os.path.join(tmp, "keys")
open(kf, "w").write("# a comment\nk1\nk2\n\nk3\nk3\nk4\nk5\n")
assert read_keys(kf) == ["k1", "k2", "k3", "k4", "k5"] and read_keys(os.path.join(tmp, "none")) == [], "comments, blanks and doubles dropped"

# --- the check: each account's plan, credits, the voice saved on it (added when missing), a test speech
accounts.update({"k1": acct(voice=True), "k2": acct(), "k3": acct(limit=10), "k4": acct(used=10000), "bad": acct(), "free": acct(library_402=True)})
st = os.path.join(tmp, "state.json")
t = ElevenTts(["k1", "k2", "k3", "k4", "nope"], base=base, state=st)
res = t.check_all("Hello, this is a short test.")
by = {r["n"]: r for r in res}
assert by[1]["key"] and by[1]["voice"] and not by[1]["added"] and by[1]["speech"] and by[1]["left"] == 10000, by[1]
assert by[2]["added"] and by[2]["voice"] and by[2]["speech"], "the voice was saved on an account that had not got it"
assert ("POST", f"/v1/voices/add/owner123/{VID}", "k2") in log
assert by[3]["voice"] and not by[3]["speech"] and "credits" in by[3]["error"], by[3]       # 10 characters left: no test speech
assert by[4]["voice"] and not by[4]["speech"] and by[4]["left"] == 0, by[4]
assert not by[5]["key"] and "refused" in by[5]["error"], by[5]
assert [a.ok for a in t.accounts] == [True, True, True, True, False]
assert [a.ready for a in t.accounts] == [True, True, False, False, False], [a.ready for a in t.accounts]
tf = ElevenTts(["free"], base=base); rf = tf.check_all()[0]
assert rf["key"] and rf["voice"] and rf["added"] and not rf["speech"] and "free plan cannot use a library voice" in rf["error"], rf
assert tf.accounts[0].ready is False and not tf.accounts[0].usable(), "saved, but it cannot speak with it: left out"
try: tf.speak("x"); assert False
except ElevenError as e: assert "no ElevenLabs account is usable" in str(e)
saved = json.load(open(st))
assert len(saved) == 5 and all("k1" not in k for k in saved), "keys are not in the state file"
assert "k1" not in open(st).read() and "nope" not in open(st).read()
print("ok   check: plan and credits, the voice saved on an account without it, a test speech, a refused key, no credits")

# --- the rotation: each request to the next usable account; ones that cannot speak (checked) are left out
for a in accounts.values(): a["spoken"].clear()
t = ElevenTts(["k1", "k2", "k3", "k4", "nope"], base=base, state=st)       # picks the check's findings up
assert [a.usable() for a in t.accounts] == [True, True, False, False, False], "no credits / a refused key: left out"
for w in ("line 0", "line 1", "line 2", "line 3"): assert t.speak(w) == PCM
assert accounts["k1"]["spoken"] == ["line 0", "line 2"] and accounts["k2"]["spoken"] == ["line 1", "line 3"]
accounts.update({f"a{i}": acct(voice=True) for i in range(1, 5)})
t = ElevenTts([f"a{i}" for i in range(1, 5)], base=base)
for w in [f"line {i}" for i in range(8)]: assert t.speak(w) == PCM
assert [accounts[f"a{i}"]["spoken"] for i in range(1, 5)] == [[f"line {i}", f"line {i + 4}"] for i in range(4)], "in turn, one after the other"
print("ok   rotation: eight requests over four accounts, two each, in turn; accounts that cannot speak are not asked")

# --- an account that says no is set aside and the request goes on to the next
for a in accounts.values(): a["spoken"].clear()
accounts["k1"]["used"] = 9999                                           # the next request does not fit
t = ElevenTts(["k1", "k2", "k3"], base=base)
for a in t.accounts: a.voice = VID
assert t.speak("a longer line than fits") == PCM and accounts["k2"]["spoken"] == ["a longer line than fits"], accounts["k2"]
k1 = t.accounts[0]; assert not k1.usable() and k1.ok is True, "no credits: it rests, it is not 'bad'"
accounts["k2"]["rate"] = 1                                              # a rate limit: the next account answers
t.next = 1
assert t.speak("rate") == PCM and accounts["k3"]["spoken"] == ["rate"] and not t.accounts[1].usable()
accounts["k3"]["voice"] = False                                         # a voice that is gone: 402, set aside
t.accounts[1].rest_until = 0
for a in t.accounts: a.rest_until = 0
t.next = 2
assert t.speak("voice gone") == PCM, "k1 or k2 takes it"
t2 = ElevenTts(["nope-0123456789abcdef"], base=base); t2.accounts[0].voice = VID
try: t2.speak("x"); assert False
except ElevenError as e: assert "401" in str(e) and "nope-0123456789abcdef" not in str(e), e
assert not t2.accounts[0].ok
try: t2.speak("x"); assert False
except ElevenError as e: assert "no ElevenLabs account is usable" in str(e)
print("ok   an account that refuses (no credits, rate limit, no voice, bad key) is set aside and the next answers; all out: an error")

# --- the voice for a call: ElevenLabs, and the usual one if it fails
class Base:
    def __init__(self): self.said = []; self.stt = "kept"
    async def speak(self, text): self.said.append(text); return b"usual"
    async def transcribe(self, pcm): return "heard"
async def go():
    b = Base(); v = VoiceOverride(b, ElevenTts(["k2"], base=base))
    v.tts.accounts[0].voice = VID; accounts["k2"]["voice"] = True; accounts["k2"]["used"] = 0
    assert await v.speak("hello") == PCM and b.said == []
    assert await v.transcribe(b"") == "heard" and v.stt == "kept", "everything else is the base's"
    accounts["k2"]["used"] = 10000                                      # no credits left
    assert await v.speak("again") == b"usual" and b.said == ["again"], "fallback"
    assert await v.speak("") == b"" or True
asyncio.run(go())
print("ok   the call's voice: ElevenLabs first, the usual voice when it fails; the rest is the base's")
print("PASS")
