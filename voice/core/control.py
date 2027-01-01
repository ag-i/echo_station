"""The loopback control API beside the voice: announce, timers, alarms, live, phone and meeting."""
import asyncio, json
from datetime import datetime, timedelta

from http.server import BaseHTTPRequestHandler

from integrations.bluetooth import COMMANDS as BT_COMMANDS

from productivity.timer_words import say_duration


class Control(BaseHTTPRequestHandler):
    """Loopback API beside the voice: POST /announce {"text"} speaks on the Echo, POST /timer
    {"seconds","label"} sets one, GET /timers lists them.  Handy for scripts, and it is how the
    announcement path was first tried without having to speak to the Echo."""
    protocol_version = "HTTP/1.1"
    brain = None
    loop = None

    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/live":
            h = self.brain.live
            self._send(200, {"enabled": h is not None, "active": bool(h and h.active())})
        elif self.path == "/bluetooth":
            bt = self.brain.bt
            st = asyncio.run_coroutine_threadsafe(bt.command("status"), self.loop).result(timeout=6) if bt else None
            self._send(200, {"status": st, "devices": [{"ts": t, "name": n, "on": o} for t, n, o in (bt.devices if bt else [])]})
        elif self.path == "/ring":
            st = asyncio.run_coroutine_threadsafe(self.brain.ring.ask(do="status"), self.loop).result(timeout=6)
            self._send(200 if st else 503, st or {"error": "the Echo did not answer"})
        elif self.path == "/wake":
            self._send(200, asyncio.run_coroutine_threadsafe(self.brain.wake.ask(), self.loop).result(timeout=6) or
                       {"error": "the Echo did not answer"})
        elif self.path == "/speaker":
            v = self.brain.voice
            self._send(200, {"enabled": v is not None, **({"known": v.known, "only": v.only, "last": v.last} if v else {})})
        elif self.path == "/phone":
            ph = self.brain.phone
            self._send(200, {"enabled": ph is not None, **(ph.status() if ph else {"active": False})})
        elif self.path == "/meeting":
            m = self.brain.meeting
            self._send(200, {"enabled": m is not None, **(m.status() if m else {"active": False})})
        elif self.path == "/power":
            pw = self.brain.power
            self._send(200, {"enabled": pw is not None, **(pw.status() if pw else {})})
        elif self.path == "/timers":
            self._send(200, {"timers": [{"kind": k, "for": said, "seconds_left": round(sec, 1)}
                                        for k, said, sec in self.brain.timers.pending()]})
        else:
            self._send(404, {"error": "no such path"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        data = json.loads(self.rfile.read(n) or b"{}") if n else {}
        try:
            if self.path == "/announce":
                words = (data.get("text") or "").strip()
                if not words:
                    return self._send(400, {"error": "no text"})
                asyncio.run_coroutine_threadsafe(self.brain.timers.ring(words),
                                                 self.loop).result(timeout=90)
                self._send(200, {"ok": True})
            elif self.path in ("/live/start", "/live/stop"):
                h = self.brain.live
                if h is None:
                    return self._send(409, {"error": "live mode is off (--no-live or no Groq keys)"})
                if self.path == "/live/stop":
                    self.loop.call_soon_threadsafe(h.stop, "api")
                    return self._send(200, {"ok": True})
                ok = asyncio.run_coroutine_threadsafe(h.trigger(), self.loop).result(timeout=10)
                self._send(200 if ok else 409, {"ok": ok} if ok else {"error": "the Echo is not connected"})
            elif self.path in ("/phone/call", "/phone/answer", "/phone/hangup"):
                ph = self.brain.phone
                if ph is None:
                    return self._send(409, {"error": "phone calls are off (no --phone-listen)"})
                if self.path == "/phone/hangup":
                    self.loop.call_soon_threadsafe(ph.stop, "api")
                    return self._send(200, {"ok": True})
                if self.path == "/phone/answer":
                    ok = asyncio.run_coroutine_threadsafe(ph.answer(), self.loop).result(timeout=10)
                    return self._send(200 if ok else 409, {"ok": ok} if ok else {"error": "nothing is ringing"})
                to = str(data.get("to") or "").strip()
                num = ph.contacts.get(to.lower()) or to
                ok, why = asyncio.run_coroutine_threadsafe(ph.dial(num, to if to.lower() in ph.contacts else ""),
                                                           self.loop).result(timeout=20)
                self._send(200 if ok else 409, {"ok": True} if ok else {"error": why})
            elif self.path == "/bluetooth":
                bt, do = self.brain.bt, str(data.get("do") or "status")
                if bt is None:
                    return self._send(409, {"error": "no Bluetooth here"})
                if do not in BT_COMMANDS:
                    return self._send(400, {"error": "do: " + ", ".join(BT_COMMANDS)})
                st = asyncio.run_coroutine_threadsafe(bt.command(do), self.loop).result(timeout=10)
                self._send(200 if st else 503, {"status": st, "said": bt.spoken(do, st)})
            elif self.path == "/ring":
                r = self.brain.ring
                if data.get("kind"):
                    if data["kind"] not in ("off", "brighter", "dimmer", "color", "effect", "design"):
                        return self._send(400, {"error": "kind: off, brighter, dimmer, color, effect, design"})
                    st, said = asyncio.run_coroutine_threadsafe(r.choose(data["kind"], data.get("value")), self.loop).result(timeout=15)
                    return self._send(200 if st else 503, {"status": st, "said": said})
                if data.get("do") not in ("status", "live", "light", "frame", "animation", "design", "stop", "clear"):
                    return self._send(400, {"error": "do: status, live, light, frame, animation, design, stop, clear"})
                st = asyncio.run_coroutine_threadsafe(r.ask(**data), self.loop).result(timeout=10)
                self._send(200 if st else 503, st or {"error": "the Echo did not answer"})
            elif self.path == "/wake":
                w = self.brain.wake
                if data.get("word"):
                    st, said = asyncio.run_coroutine_threadsafe(w.choose(str(data["word"])), self.loop).result(timeout=15)
                    return self._send(200 if st else 503, {"state": st, "said": said})
                kw = {k: str(data[k]) for k in ("engine", "set") if data.get(k)}
                if "second" in data:                  # "" for none
                    kw["second"] = str(data["second"] or "")
                if kw.get("engine") and kw["engine"] not in ("amazon", "microwakeword"):
                    return self._send(400, {"error": "engine: amazon or microwakeword"})
                st = asyncio.run_coroutine_threadsafe(w.ask(**kw), self.loop).result(timeout=10)
                self._send(200 if st else 503, st or {"error": "the Echo did not answer"})
            elif self.path == "/speaker":             # {"only": bool}: the way back when it does not know them any more
                v = self.brain.voice
                if v is None or not isinstance(data.get("only"), bool) or (data["only"] and not v.known):
                    return self._send(409 if v is None or data.get("only") else 400,
                                      {"error": "only: true or false, once a voice is learned (say: learn my voice)"})
                v.set_only(data["only"])
                self._send(200, {"known": v.known, "only": v.only})
            elif self.path == "/meeting/stop":
                m = self.brain.meeting
                if not (m and m.active()):
                    return self._send(409, {"error": "nothing is being recorded"})
                self.loop.call_soon_threadsafe(m.stop, "api")
                self._send(200, {"ok": True, "file": m.status().get("file")})
            elif self.path == "/timer":
                secs = float(data.get("seconds") or 0)
                if secs <= 0:
                    return self._send(400, {"error": "seconds must be positive"})
                said = data.get("label") or say_duration(secs)
                self.loop.call_soon_threadsafe(self.brain.timers.add_seconds, secs, said)
                self._send(200, {"ok": True, "for": said})
            elif self.path == "/alarm":                # a real alarm (alarms.json, Alexa's tone), rings once
                if not self.brain.alarms:
                    return self._send(503, {"error": "no alarms here"})
                at = data.get("time") or (datetime.now() + timedelta(minutes=float(data.get("minutes") or 0))
                                          ).strftime("%H:%M")
                async def add():                       # on the loop, where the alarms tick
                    return self.brain.alarms.add(at, data.get("label") or "")
                fut = asyncio.run_coroutine_threadsafe(add(), self.loop)
                self._send(200, {"ok": True, "alarm": fut.result(timeout=10)})
            else:
                self._send(404, {"error": "no such path"})
        except Exception as e:
            self._send(500, {"error": str(e)})

    def log_message(self, *a):
        pass
