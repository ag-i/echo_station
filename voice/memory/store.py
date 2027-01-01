"""What the dashboard keeps: a history of what the Echo was asked and did, meeting notes, playlists, login sessions.
One SQLite file (history.db, beside server.py), WAL so the dashboard's readers never wait for the writer.

The live conversations themselves stay in memory.db (memory/facts.py): the dashboard reads them from there.
"""
import json
import secrets
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, ts REAL NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL, detail TEXT);
CREATE INDEX IF NOT EXISTS events_kind ON events(kind, id);
CREATE TABLE IF NOT EXISTS meetings (
    name TEXT PRIMARY KEY, started REAL, seconds REAL, status TEXT, error TEXT,
    title TEXT, summary TEXT, points TEXT, decisions TEXT, actions TEXT, updated REAL);
CREATE TABLE IF NOT EXISTS playlists (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS playlist_songs (
    playlist INTEGER NOT NULL, pos INTEGER NOT NULL, id TEXT NOT NULL, title TEXT, artist TEXT, duration INTEGER,
    PRIMARY KEY (playlist, pos));
CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY, ts REAL NOT NULL, direction TEXT NOT NULL, number TEXT, name TEXT,
    seconds REAL, ended TEXT, answered INTEGER);
CREATE INDEX IF NOT EXISTS calls_ts ON calls(id);
CREATE TABLE IF NOT EXISTS ai_calls (
    id INTEGER PRIMARY KEY, created REAL NOT NULL, number TEXT NOT NULL, name TEXT, instruction TEXT NOT NULL,
    status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, last_attempt REAL, expires REAL,
    outcome TEXT, summary TEXT, report TEXT, transcript TEXT, delivered_at REAL, via TEXT);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY, created REAL NOT NULL, expires REAL NOT NULL, address TEXT);
"""
KINDS = ("request", "music", "volume", "timer", "announce", "live", "meeting", "link", "dashboard", "phone")
SONG = ("id", "title", "artist", "duration")


class Store:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.executescript(SCHEMA)
            if "ai_id" not in {r[1] for r in self.db.execute("PRAGMA table_info(calls)")}:      # a history.db from before
                self.db.execute("ALTER TABLE calls ADD COLUMN ai_id INTEGER")
            self.db.commit()

    def _run(self, sql, args=(), many=False):
        with self.lock:
            cur = self.db.executemany(sql, args) if many else self.db.execute(sql, args)
            self.db.commit()
            return cur

    def _all(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args)]

    # --- history -----------------------------------------------------------------------------------------------
    def add_event(self, kind: str, text: str, **detail) -> None:
        """Never raises: a full disk must not take the voice down with it"""
        try:
            self._run("INSERT INTO events(ts, kind, text, detail) VALUES (?, ?, ?, ?)",
                      (time.time(), kind, text[:2000], json.dumps(detail) if detail else None))
        except Exception:
            pass

    def events(self, before: int | None = None, kind: str | None = None, limit: int = 100) -> list[dict]:
        sql, args = "SELECT * FROM events WHERE 1", []
        if before:
            sql += " AND id < ?"; args.append(int(before))
        if kind:
            sql += " AND kind = ?"; args.append(kind)
        rows = self._all(sql + " ORDER BY id DESC LIMIT ?", (*args, max(1, min(int(limit), 500))))
        for r in rows:
            r["detail"] = json.loads(r["detail"]) if r["detail"] else {}
        return rows

    def clear_events(self) -> int:
        return self._run("DELETE FROM events").rowcount

    # --- phone calls (communication/phone): each one that rang, when it ended -----------------------------------------------
    def add_call(self, ts: float, direction: str, number: str = "", name: str = "", seconds: float = 0.0,
                 ended: str = "", answered: bool = False, ai_id: int | None = None) -> int | None:
        """Never raises, as add_event.  ai_id: the AI call task (ai_calls) this call was for"""
        try:
            return self._run("INSERT INTO calls(ts, direction, number, name, seconds, ended, answered, ai_id) "
                             "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                             (ts, direction, number, name, seconds, ended, 1 if answered else 0, ai_id)).lastrowid
        except Exception:
            return None

    def calls(self, before: int | None = None, kind: str = "", limit: int = 100) -> list[dict]:
        """kind: "in", "out", or "missed" (came in and was not answered); newest first"""
        sql, args = ("SELECT c.*, a.instruction AS ai_instruction, a.status AS ai_status, a.outcome AS ai_outcome, "
                     "a.summary AS ai_summary FROM calls c LEFT JOIN ai_calls a ON a.id = c.ai_id WHERE 1"), []
        if before:
            sql += " AND c.id < ?"; args.append(int(before))
        if kind in ("in", "out"):
            sql += " AND c.direction = ?"; args.append(kind)
        elif kind == "missed":
            sql += " AND c.direction = 'in' AND c.answered = 0"
        elif kind == "ai":
            sql += " AND c.ai_id IS NOT NULL"
        rows = self._all(sql + " ORDER BY c.id DESC LIMIT ?", (*args, max(1, min(int(limit), 500))))
        for r in rows:
            r["answered"] = bool(r["answered"])
            r["ai"] = r["ai_id"] is not None
        return rows

    def call_delete(self, cid: int | None = None) -> int:
        return self._run("DELETE FROM calls WHERE id = ?", (cid,)).rowcount if cid else self._run("DELETE FROM calls").rowcount

    # --- AI calls: a message the assistant is to deliver by phone (agents/callagent) ----------------------------------
    AI_OPEN = ("queued", "calling", "waiting")             # not delivered, not given up

    def ai_add(self, number: str, name: str, instruction: str, ttl_h: float = 48.0) -> int:
        now = time.time()
        return self._run("INSERT INTO ai_calls(created, number, name, instruction, status, expires) VALUES (?, ?, ?, ?, 'queued', ?)",
                         (now, number, name, instruction[:1000], now + ttl_h * 3600)).lastrowid

    def ai_get(self, tid: int) -> dict | None:
        rows = self._all("SELECT * FROM ai_calls WHERE id = ?", (int(tid),))
        if not rows:
            return None
        r = rows[0]
        r["transcript"] = json.loads(r["transcript"]) if r["transcript"] else []
        return r

    def ai_list(self, open_only: bool = False, limit: int = 100) -> list[dict]:
        sql = "SELECT * FROM ai_calls"
        if open_only:
            sql += " WHERE status IN ('queued', 'calling', 'waiting')"
        rows = self._all(sql + " ORDER BY id DESC LIMIT ?", (max(1, min(int(limit), 500)),))
        for r in rows:
            r["transcript"] = json.loads(r["transcript"]) if r["transcript"] else []
        return rows

    def ai_update(self, tid: int, **fields) -> None:
        if "transcript" in fields and not isinstance(fields["transcript"], str):
            fields["transcript"] = json.dumps(fields["transcript"])
        sets = ", ".join(f"{k} = ?" for k in fields)
        self._run(f"UPDATE ai_calls SET {sets} WHERE id = ?", (*fields.values(), int(tid)))

    def ai_pending_for(self, number: str) -> dict | None:
        """The oldest message still to be delivered to this number (compared by its last ten digits): the one a call back
        is about"""
        tail = "".join(c for c in (number or "") if c.isdigit())[-10:]
        if len(tail) < 7:
            return None
        self.ai_expire()
        for r in self._all("SELECT * FROM ai_calls WHERE status = 'waiting' ORDER BY id"):
            if "".join(c for c in r["number"] if c.isdigit())[-10:] == tail:
                r["transcript"] = json.loads(r["transcript"]) if r["transcript"] else []
                return r
        return None

    def ai_recover(self) -> int:
        """After a restart: a message whose call was cut off by it waits for another try; a call the assistant was
        answering for the user is over"""
        self._run("UPDATE ai_calls SET status = 'answered' WHERE status = 'screening'")
        return self._run("UPDATE ai_calls SET status = 'waiting' WHERE status IN ('calling', 'queued')").rowcount

    def ai_last_for(self, number: str) -> dict | None:
        """The latest message for this number (compared by its last ten digits), whatever came of it: "call him again" """
        tail = "".join(c for c in (number or "") if c.isdigit())[-10:]
        if len(tail) < 7:
            return None
        for r in self._all("SELECT * FROM ai_calls WHERE status != 'cancelled' AND COALESCE(via, '') != 'screen' "
                           "ORDER BY id DESC LIMIT 50"):
            if "".join(c for c in r["number"] if c.isdigit())[-10:] == tail:
                return r
        return None

    def ai_expire(self) -> int:
        """Messages nobody called back about in time stop waiting"""
        return self._run("UPDATE ai_calls SET status = 'expired' WHERE status = 'waiting' AND expires < ?", (time.time(),)).rowcount

    # --- meetings ----------------------------------------------------------------------------------------------
    def meeting_set(self, name: str, **fields) -> None:
        for k in ("points", "decisions", "actions"):
            if k in fields and not isinstance(fields[k], str):
                fields[k] = json.dumps(fields[k])
        fields["updated"] = time.time()
        cols = ", ".join(fields)
        marks = ", ".join("?" for _ in fields)
        upd = ", ".join(f"{k} = excluded.{k}" for k in fields)
        self._run(f"INSERT INTO meetings(name, {cols}) VALUES (?, {marks}) ON CONFLICT(name) DO UPDATE SET {upd}",
                  (name, *fields.values()))

    def meeting(self, name: str) -> dict | None:
        rows = self._all("SELECT * FROM meetings WHERE name = ?", (name,))
        if not rows:
            return None
        r = rows[0]
        for k in ("points", "decisions", "actions"):
            r[k] = json.loads(r[k]) if r[k] else []
        return r

    def meetings(self) -> dict[str, dict]:
        return {r["name"]: r for r in self._all("SELECT name, status, error, title, summary, updated FROM meetings")}

    def meeting_delete(self, name: str) -> None:
        self._run("DELETE FROM meetings WHERE name = ?", (name,))

    # --- playlists ---------------------------------------------------------------------------------------------
    def playlists(self) -> list[dict]:
        return self._all("SELECT p.id, p.name, p.created, COUNT(s.id) AS songs, COALESCE(SUM(s.duration), 0) AS seconds "
                         "FROM playlists p LEFT JOIN playlist_songs s ON s.playlist = p.id "
                         "GROUP BY p.id ORDER BY p.name COLLATE NOCASE")

    def playlist(self, pid: int) -> dict | None:
        rows = self._all("SELECT * FROM playlists WHERE id = ?", (pid,))
        if not rows:
            return None
        p = rows[0]
        p["songs"] = self._all("SELECT id, title, artist, duration FROM playlist_songs WHERE playlist = ? "
                               "ORDER BY pos", (pid,))
        return p

    def playlist_create(self, name: str, songs=()) -> int:
        name = " ".join((name or "").split())[:100] or "New playlist"
        pid = self._run("INSERT INTO playlists(name, created) VALUES (?, ?)", (name, time.time())).lastrowid
        if songs:
            self.playlist_set_songs(pid, songs)
        return pid

    def playlist_rename(self, pid: int, name: str) -> None:
        name = " ".join((name or "").split())[:100]
        if name:
            self._run("UPDATE playlists SET name = ? WHERE id = ?", (name, pid))

    def playlist_set_songs(self, pid: int, songs) -> int:
        """The whole list, in order (a reorder, a removal and an add are all this).  Songs without an id are left out"""
        rows = [(pid, i, s["id"], s.get("title"), s.get("artist"), int(s.get("duration") or 0))
                for i, s in enumerate(s for s in songs if s.get("id"))]
        with self.lock:
            self.db.execute("DELETE FROM playlist_songs WHERE playlist = ?", (pid,))
            self.db.executemany("INSERT INTO playlist_songs VALUES (?, ?, ?, ?, ?, ?)", rows)
            self.db.commit()
        return len(rows)

    def playlist_add(self, pid: int, songs) -> int:
        p = self.playlist(pid)
        have = {s["id"] for s in p["songs"]}
        new = [s for s in songs if s.get("id") and s["id"] not in have]
        self.playlist_set_songs(pid, p["songs"] + new)
        return len(new)

    def playlist_delete(self, pid: int) -> None:
        with self.lock:
            self.db.execute("DELETE FROM playlist_songs WHERE playlist = ?", (pid,))
            self.db.execute("DELETE FROM playlists WHERE id = ?", (pid,))
            self.db.commit()

    # --- dashboard logins --------------------------------------------------------------------------------------
    def session_new(self, address: str, days: float = 30) -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        self._run("DELETE FROM sessions WHERE expires < ?", (now,))
        self._run("INSERT INTO sessions VALUES (?, ?, ?, ?)", (token, now, now + days * 86400, address))
        return token

    def session_ok(self, token: str | None) -> bool:
        if not token:
            return False
        return bool(self._all("SELECT 1 FROM sessions WHERE token = ? AND expires > ?", (token, time.time())))

    def session_end(self, token: str) -> None:
        self._run("DELETE FROM sessions WHERE token = ?", (token,))

    def sessions_clear(self) -> None:
        self._run("DELETE FROM sessions")
