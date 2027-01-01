"""The dashboard's HTTP base: replies and security headers, authentication, routing to api_<method>_<name> methods, the static
page, login, logout and the state the page polls.  The routes themselves are in dashboard_echo / _memory / _meetings / _music."""
import json
import logging
import os
import time
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

from dashboard.core import Context, COOKIE, STATIC, TYPES, check_password, read_password
from dashboard import docs

log = logging.getLogger("echo.dashboard")


# --- the handler ----------------------------------------------------------------------------------------------------
class HttpBase(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    ctx: Context = None
    server_version = "echo-dashboard"
    sys_version = ""

    # replies
    def _headers(self, code: int, ctype: str, length: int, extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data: https://i.ytimg.com "
                         "https://*.googleusercontent.com https://*.ggpht.com; "
                         "media-src 'self'; style-src 'self'; script-src 'self'; frame-ancestors 'none'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def send(self, code: int, obj, extra: dict | None = None):
        body = json.dumps(obj).encode()
        self._headers(code, "application/json", len(body), extra)
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_text(self, text: str, ctype: str, filename: str | None = None):
        body = text.encode()
        extra = {"Content-Disposition": f'attachment; filename="{filename}"'} if filename else None
        self._headers(200, ctype, len(body), extra)
        self.wfile.write(body)

    def log_message(self, *a):
        pass

    # who is asking
    def addr(self) -> str:
        return self.client_address[0]

    def token(self) -> str | None:
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE:
                return v
        return None

    def authed(self) -> bool:
        return self.ctx.store.session_ok(self.token())

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 5_000_000:
            raise ValueError("too large")
        raw = self.rfile.read(n) if n else b""
        if not raw:
            return {}
        return json.loads(raw)

    # routing
    def do_GET(self):
        self._route("GET")

    def do_HEAD(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_PUT(self):
        self._route("PUT")

    def do_DELETE(self):
        self._route("DELETE")

    def _route(self, method: str):
        u = urlparse(self.path)
        path, q = u.path, {k: v[-1] for k, v in parse_qs(u.query).items()}
        try:
            if method == "GET" and (path == "/docs" or path.startswith(("/docs/", "/docs."))) and path != "/docs.css":
                return self.docs(path)               # the agents' guide: open without a login (no secrets in it)
            if method == "GET" and not path.startswith("/api/"):
                return self.static(path)
            if path == "/api/login" and method == "POST":
                return self.login()
            if path == "/api/me":
                return self.send(200, {"logged_in": self.authed()})
            if not self.authed():
                return self.send(401, {"error": "log in first"})
            if method != "GET" and self.headers.get("X-Dashboard") != "1":
                return self.send(403, {"error": "missing X-Dashboard header"})
            parts = [p for p in path[len("/api/"):].split("/") if p]
            fn = getattr(self, f"api_{method.lower()}_{parts[0].replace('-', '_')}", None) if parts else None
            if fn is None:
                return self.send(404, {"error": "no such path"})
            data = self.body() if method in ("POST", "PUT") else {}
            out = fn(parts[1:], q, data)
            if out is not None:
                self.send(200, out)
        except LookupError as e:
            self.send(404 if "no such" in str(e) else 503, {"error": str(e)})
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as e:
            self.send(400, {"error": str(e) or type(e).__name__})
        except Exception as e:
            log.warning("dashboard: %s %s: %s", method, path, e)
            try:
                self.send(500, {"error": str(e)})
            except Exception:
                pass

    def docs(self, path: str):
        got = docs.page(path)
        if got is None:
            return self.send(404, {"error": "no such page"})
        ctype, text = got
        body = text.encode()
        self._headers(200, ctype, len(body))
        if self.command != "HEAD":
            self.wfile.write(body)

    def static(self, path: str):
        name = "index.html" if path in ("/", "") else path.lstrip("/")
        full = os.path.realpath(os.path.join(STATIC, name))
        if not full.startswith(os.path.realpath(STATIC) + os.sep) or not os.path.isfile(full):
            return self.send(404, {"error": "no such page"})
        with open(full, "rb") as f:
            body = f.read()
        self._headers(200, TYPES.get(os.path.splitext(full)[1], "application/octet-stream"), len(body))
        if self.command != "HEAD":
            self.wfile.write(body)

    # --- login ---------------------------------------------------------------------------------------------------
    def login(self):
        c = self.ctx
        if not c.may_try(self.addr()):
            return self.send(429, {"error": "too many tries: wait a minute"})
        stored = read_password(c.pw_file)
        pw = str(self.body().get("password") or "")
        if not stored:
            return self.send(503, {"error": "no password set yet: on the PC run  .venv/bin/python dashboard.py --set-password"})
        if not check_password(pw, stored):
            c.failed(self.addr())
            log.warning("dashboard: wrong password from %s", self.addr())
            time.sleep(0.5)
            return self.send(401, {"error": "wrong password"})
        tok = c.store.session_new(self.addr())
        c.store.add_event("dashboard", f"logged in from {self.addr()}")
        self.send(200, {"ok": True}, {"Set-Cookie": f"{COOKIE}={tok}; Max-Age={30 * 86400}; Path=/; HttpOnly; SameSite=Strict"})

    def api_post_logout(self, p, q, d):
        if self.token():
            self.ctx.store.session_end(self.token())
        self.send(200, {"ok": True}, {"Set-Cookie": f"{COOKIE}=; Max-Age=0; Path=/; HttpOnly; SameSite=Strict"})

    # --- state ---------------------------------------------------------------------------------------------------
    def api_get_state(self, p, q, d):
        c, b = self.ctx, self.ctx.brain
        echo = dict(b.status, address=c.a.host, settings_url=f"http://{c.a.host}:28931")
        m = b.meeting.status() if b.meeting else {"active": False}
        live = bool(b.live and b.live.active())
        echo["mode"] = "recording" if m.get("active") else "live" if live else echo["state"]
        try:
            music = c.bridge("/status", timeout=3)
        except Exception as e:
            music = {"error": str(e)}
        timers = [{"kind": k, "for": said, "seconds_left": round(sec, 1)} for k, said, sec in b.timers.pending()]
        tasks = None
        if getattr(b, "tasks", None):
            tasks = {"today": len(b.tasks.open_today()), "overdue": len(b.tasks.overdue()),
                     "next_reminder": b.planner.next_reminder() if getattr(b, "planner", None) else None}
        return {"echo": echo, "tasks": tasks, "live": {"enabled": b.live is not None, "active": live},
                "meeting": {"enabled": b.meeting is not None, **m}, "notes": b.notes.status() if b.notes else None,
                "phone": {"enabled": getattr(b, "phone", None) is not None, **(b.phone.status() if getattr(b, "phone", None) else {"active": False})},
                "timers": timers, "alarm_ringing": getattr(b, "alarm_stop", None) is not None,
                "alarms": b.alarms.all() if getattr(b, "alarms", None) else None,
                "music": music, "now": time.time()}
