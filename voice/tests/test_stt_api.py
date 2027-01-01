#!/usr/bin/env python3
"""voice/stt.py and Brain.remote_stt against a fake OpenAI-style transcription server: the bearer key, the multipart fields, text
and JSON answers, one retry on a 5xx, no retry on a 401, and Groq as the fallback.  Run: .venv/bin/python tests/test_stt_api.py"""
import json, os, sys, threading, types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from voice import stt as _stt
from voice.stt import ApiStt, SttError
_stt.record_utterance = lambda *a, **k: None          # tests must not add to recording/

seen, script = [], []


class H(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n)
        seen.append((self.path, self.headers.get("Authorization"), self.headers.get("Content-Type", ""), body))
        code, ctype, out = script.pop(0) if script else (200, "text/plain", "hello there")
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(out.encode())))
        self.end_headers(); self.wfile.write(out.encode())
    def log_message(self, *a): pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{srv.server_port}/v1"
WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 30

st = ApiStt(url, "s3cret", language="en", timeout=3)
assert st.transcribe(WAV) == "hello there"
path, auth, ctype, body = seen[-1]
assert path == "/v1/audio/transcriptions" and auth == "Bearer s3cret" and ctype.startswith("multipart/form-data"), seen[-1][:3]
for field in (b'name="file"', b'filename="utt.wav"', b'name="response_format"', b"text", b'name="language"', b"en", b'name="model"', WAV):
    assert field in body, field
assert b"prompt" not in body, "the API ignores a prompt: none is sent"
print("ok   a request: bearer key, multipart file, language, text format")

script[:] = [(200, "application/json", json.dumps({"text": "  two  words "}))]
assert st.transcribe(WAV) == "two words"
script[:] = [(200, "text/plain", "")]
assert st.transcribe(WAV) == ""
script[:] = [(500, "application/json", '{"error":{"message":"upstream"}}'), (200, "text/plain", "second try")]
n = len(seen)
assert st.transcribe(WAV) == "second try" and len(seen) == n + 2
script[:] = [(401, "application/json", '{"error":{"message":"Invalid API key"}}')]
n = len(seen)
try: st.transcribe(WAV); assert False
except SttError as e: assert "401" in str(e) and "Invalid API key" in str(e) and len(seen) == n + 1, (e, len(seen) - n)
script[:] = [(502, "application/json", "{}"), (502, "application/json", "{}")]
try: st.transcribe(WAV); assert False
except SttError as e: assert "502" in str(e)
print("ok   JSON and text answers, silence, one retry on a 5xx, none on a 401, an error when it stays down")

# --- Brain.remote_stt: the API first, Groq when it fails (and only if there is a Groq key)
import server
class Groq:
    def __init__(self): self.calls = 0
    def call(self, what, fn):
        self.calls += 1
        class C:
            class audio:
                class transcriptions:
                    @staticmethod
                    def create(**kw): Groq.kw = kw; return "from groq "
        return fn(C)
b = types.SimpleNamespace(a=types.SimpleNamespace(stt_language="en", stt_model="m"), groq=Groq(), api_stt=st)
script[:] = [(200, "text/plain", "from the api")]
assert server.Brain.remote_stt(b, WAV, "Contacts: Admin.") == "from the api" and b.groq.calls == 0
script[:] = [(401, "application/json", "{}")]
assert server.Brain.remote_stt(b, WAV, "Contacts: Admin.") == "from groq" and b.groq.calls == 1
assert Groq.kw["prompt"] == "Contacts: Admin." and Groq.kw["language"] == "en", "Groq still gets the hint"
b.groq = None; script[:] = [(401, "application/json", "{}")]
try: server.Brain.remote_stt(b, WAV); assert False
except SttError: pass
print("ok   the API first, Groq (with the hint) when it fails, an error when there is neither")
print("PASS")
