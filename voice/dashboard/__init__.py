"""The dashboard: one page on the Wi-Fi, behind a password, to watch and control the Echo.

    .venv/bin/python dashboard.py --set-password      set (or change) the password, then restart server.py
    .venv/bin/python dashboard.py --logout-all        end every logged-in browser

server.py starts it (start_dashboard) on --dashboard-host:--dashboard-port (0.0.0.0:4303).  The page itself is
static (dashboard/), everything else is JSON under /api/.  The code is split by what it does: core.py
(password, helpers, Context), web.py (replies, auth, routing, login), echo_api / memory_api / meetings_api / music_api.py
(the /api/ routes), and this file, which puts them together, starts the server and has the password commands (dashboard.py runs them).  What it reaches into: the Brain (status, timers, live
mode, meeting mode, history in memory/store.py), memory.db (live sessions), recordings/ (meetings and their notes), the music
bridge (player) and the song resolver (search, recommendations).

Security: plain HTTP on the LAN, so the password crosses the Wi-Fi unencrypted, as the Echo's own settings page does
not (it signs every request).  The password is stored as PBKDF2-SHA256 (600k rounds) in .dashboard_pass (0600); a
login gives an HttpOnly SameSite=Strict cookie, 30 days; 5 wrong passwords a minute per address are all that is
tried; every change needs the X-Dashboard header, which a form or a link from another site cannot send.
"""
import argparse
import getpass
import logging
import os
import sys
import threading
from http.server import ThreadingHTTPServer

from dashboard.core import ROOT, Context, hash_password, read_password
from dashboard.core import (  # noqa: F401  (also reached as dashboard.<name> by other code and the tests)
    COOKIE, MAX_IMPORT, MEETING_NAME, ROUNDS, SONG, STATIC, TRIES_PER_MIN, TYPES, YT_ID,
    check_password, clean_title, http_json, say_secs, song_of,
)
from dashboard.echo_api import EchoApi
from dashboard.web import HttpBase
from dashboard.meetings_api import MeetingsApi
from dashboard.memory_api import MemoryApi
from dashboard.music_api import MusicApi, song_logger

log = logging.getLogger("echo.dashboard")


class Handler(EchoApi, MemoryApi, MeetingsApi, MusicApi, HttpBase):
    """The HttpBase, with every area's api_<method>_<name> routes."""


def start_dashboard(brain, a, loop) -> bool:
    if not read_password(a.dashboard_pass):            # read at each login: setting one needs no restart
        log.warning("dashboard: no password yet, nobody can log in. Set one with: .venv/bin/python dashboard.py --set-password")
    ctx = Context(brain, a, loop)
    Handler.ctx = ctx
    srv = ThreadingHTTPServer((a.dashboard_host, a.dashboard_port), Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True, name="dashboard").start()
    if a.music:
        threading.Thread(target=song_logger, args=(ctx,), daemon=True, name="songs").start()
    shown = a.dashboard_host if a.dashboard_host not in ("0.0.0.0", "::") else "<this PC's address>"
    log.info("dashboard on http://%s:%d (password in %s)", shown, a.dashboard_port, a.dashboard_pass)
    return True


def main():
    p = argparse.ArgumentParser(description="The dashboard's password and logins (server.py runs the page)")
    p.add_argument("--set-password", action="store_true", help="set or change the password")
    p.add_argument("--logout-all", action="store_true", help="end every logged-in browser")
    p.add_argument("--dashboard-pass", default=os.path.join(ROOT, ".dashboard_pass"))
    p.add_argument("--history", default=os.path.join(ROOT, "history.db"))
    a = p.parse_args()
    if a.set_password:
        pw = os.environ.get("DASHBOARD_PASSWORD") or getpass.getpass("New dashboard password: ")
        if not os.environ.get("DASHBOARD_PASSWORD") and getpass.getpass("Again: ") != pw:
            sys.exit("they differ: nothing changed")
        if len(pw) < 8:
            sys.exit("at least 8 characters, please")
        fd = os.open(a.dashboard_pass + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(hash_password(pw) + "\n")
        os.replace(a.dashboard_pass + ".new", a.dashboard_pass)
        from memory.store import Store
        Store(a.history).sessions_clear()                       # a new password logs everyone out
        print(f"password set ({a.dashboard_pass}); every browser logged out. It works at once, no restart needed.")
    elif a.logout_all:
        from memory.store import Store
        Store(a.history).sessions_clear()
        print("every browser logged out")
    else:
        p.print_help()


if __name__ == "__main__":
    main()
