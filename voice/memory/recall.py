"""The assistant's memory, found by meaning and by who is linked to what.  Beside memory/facts.py's facts and conversations,
in the same memory.db:

  chunks   passages of what was said (six lines of a conversation at a time), conversation summaries, facts, meeting
           transcripts and notes, tasks; each with its embedding (ollama /api/embed, --embed-model).  A search is the
           cosine of the question's embedding against all of them, held as one numpy matrix: milliseconds for the
           tens of thousands a few years of talk come to
  nodes    the people, projects, places, organisations and things the user talks about (and the user, key "user")
  edges    how they are linked ("Mira - sister of - user", "Sam - works on - Budget", "Sam - has task - Call Sam")

After each live conversation and each meeting's notes, the local language model (ollama, --llm) reads it and adds what
it names to the graph; tasks join it as they are made.  All of it on a thread of its own: a conversation never waits.

search() mixes three: the graph (whatever the question names, with its links and open tasks), the passages closest in
meaning, and memory/facts.py's word matches.  Without the embedding model (not pulled yet: `ollama pull embeddinggemma`)
it is the graph and the words, as before.
"""
import json
import logging
import os
import queue
import re
import threading
import time
from datetime import datetime

import numpy as np

log = logging.getLogger("echo.recall")

SCHEMA = """
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, ref TEXT NOT NULL, ts REAL NOT NULL, text TEXT NOT NULL, vec BLOB,
    UNIQUE (kind, ref));
CREATE TABLE IF NOT EXISTS nodes (
    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, key TEXT NOT NULL UNIQUE, aliases TEXT,
    summary TEXT, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS edges (
    id INTEGER PRIMARY KEY, src INTEGER NOT NULL, rel TEXT NOT NULL, dst INTEGER NOT NULL, ts REAL NOT NULL, ref TEXT,
    UNIQUE (src, rel, dst));
CREATE INDEX IF NOT EXISTS edges_src ON edges(src);
CREATE INDEX IF NOT EXISTS edges_dst ON edges(dst);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""
WINDOW = 6                                # conversation lines in a passage
MEETING_WINDOW = 10                       # transcript lines in a passage
MIN_SCORE = 0.28                          # cosine below this is not "about" the question (embeddinggemma, prompted:
                                          # related 0.37-0.45, unrelated 0.07-0.18 on our own lines, 2026-11-22)
# embeddinggemma is trained with these in front: a question and a passage land further apart from the rest with them
Q_PROMPT, D_PROMPT = "task: search result | query: ", "title: none | text: "
KINDS = ("person", "project", "place", "org", "thing")
EXTRACT = ("You keep a graph of the people, projects, places, organisations and things in a user's life. From the "
           "text, list those it names that matter to the user, and how they are linked. The user is \"user\". Answer "
           "with JSON only: {\"entities\": [{\"name\": name as said, \"kind\": person|project|place|org|thing, "
           "\"aliases\": [other names used], \"summary\": one short line of what the text says about it}], "
           "\"relations\": [{\"src\": name, \"rel\": short verb phrase like \"sister of\", \"works on\", \"lives in\", "
           "\"dst\": name}]}. Only the user's own life: their people, work, plans, places and belongings. Leave out news, "
           "search results, general knowledge, the assistant and its devices, greetings and anything vague. Empty lists "
           "when there is nothing.")
EXTRACT_TOKENS = 700                      # the longest answer: without an end gemma4 once wrote for 10 minutes, and nobody else got
                                          # a word out of the model meanwhile (2026-12-23)
WORD = re.compile(r"[a-z0-9']+")


def key_of(name: str) -> str:
    k = " ".join(WORD.findall((name or "").lower()))
    return "user" if k in ("user", "the user", "me", "i", "myself") else k


def _day(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%a %d %b")


class Recall:
    def __init__(self, mem, args=None, embed=None, extract=None, tasks=None, meeting_dir=None, start=True):
        self.mem, self.db, self.lock = mem, mem.db, mem.lock
        self.a = args
        self._embed = embed if embed is not None else self._ollama_embed        # (texts) -> [vector]
        self._extract = extract if extract is not None else self._ollama_extract  # (text) -> {"entities","relations"}
        self.tasks = tasks
        self.meeting_dir = meeting_dir
        self.busy = lambda: False             # () -> bool: somebody talks to the model now, this can wait (core/main.py)
        self.q: queue.Queue = queue.Queue()
        self.mat = None                       # (ids, kinds/refs/ts/text, matrix): the passages, loaded on first search
        self.dirty = True
        self.embed_ok = True                  # False once the model is missing: said once, retried every 10 min
        self.embed_fail_at = 0.0
        with self.lock:
            self.db.executescript(SCHEMA)
            self.db.execute("INSERT OR IGNORE INTO nodes(kind, name, key, aliases, summary, updated) "
                            "VALUES ('person', 'You', 'user', '[]', 'the user', ?)", (time.time(),))
            self.db.commit()
        if tasks is not None:
            tasks.on_change.append(lambda: self.enqueue(("tasks",)))
        if start:
            threading.Thread(target=self._worker, daemon=True, name="recall").start()

    # --- jobs ----------------------------------------------------------------------------------------------------
    def enqueue(self, job: tuple) -> None:
        self.q.put(job)

    def episode_ended(self, ep: int, after: float = 30.0) -> None:
        """A live conversation is over; its summary comes a little later (voice/live.py), so it is read after `after` s"""
        t = threading.Timer(after, self.enqueue, args=(("episode", ep),))
        t.daemon = True
        t.start()

    def meeting_done(self, name: str) -> None:
        self.enqueue(("meeting", name))

    def backfill(self) -> None:
        self.enqueue(("backfill",))

    def drain(self, timeout: float = 30.0) -> None:
        """Until the queue is empty and the last job done (tests)"""
        done = threading.Event()
        self.q.put(("mark", done))
        done.wait(timeout)

    def _worker(self) -> None:
        while True:
            job = self.q.get()
            try:
                self._run(job)
            except Exception as e:
                log.warning("recall: %s: %s", job[0], e)

    def _run(self, job: tuple) -> None:
        kind = job[0]
        if kind == "mark":
            job[1].set()
        elif kind == "episode":
            self._index_episode(job[1])
        elif kind == "meeting":
            self._index_meeting(job[1])
        elif kind == "tasks":
            while not self.q.empty() and self.q.queue[0] == ("tasks",):            # a burst of changes: once
                self.q.get_nowait()
            self._index_tasks()
        elif kind == "facts":
            self._index_facts()
        elif kind == "backfill":
            self._backfill()

    # --- what goes in --------------------------------------------------------------------------------------------
    def _meta(self, key: str, value=None):
        with self.lock:
            if value is None:
                r = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
                return r[0] if r else None
            self.db.execute("INSERT INTO meta VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                            (key, str(value)))
            self.db.commit()

    def _put(self, rows: list[tuple]) -> int:
        """rows of (kind, ref, ts, text): embedded together, replacing what had that kind and ref"""
        rows = [r for r in rows if r[3].strip()]
        if not rows:
            return 0
        vecs = self._vectors([r[3] for r in rows])
        with self.lock:
            for (kind, ref, ts, text), v in zip(rows, vecs):
                self.db.execute("INSERT INTO chunks(kind, ref, ts, text, vec) VALUES (?, ?, ?, ?, ?) "
                                "ON CONFLICT(kind, ref) DO UPDATE SET ts = excluded.ts, text = excluded.text, vec = excluded.vec",
                                (kind, ref, ts, text[:2000], None if v is None else np.asarray(v, np.float32).tobytes()))
            self.db.commit()
        self.dirty = True
        return len(rows)

    def _drop(self, kind: str, keep: set[str]) -> None:
        with self.lock:
            for (ref,) in self.db.execute("SELECT ref FROM chunks WHERE kind = ?", (kind,)).fetchall():
                if ref not in keep:
                    self.db.execute("DELETE FROM chunks WHERE kind = ? AND ref = ?", (kind, ref))
            self.db.commit()
        self.dirty = True

    def _index_episode(self, ep: int) -> None:
        with self.lock:
            row = self.db.execute("SELECT started, summary FROM episodes WHERE id = ?", (ep,)).fetchone()
            turns = self.db.execute("SELECT ts, role, text FROM turns WHERE episode = ? ORDER BY id", (ep,)).fetchall()
        if not row:
            return
        rows = []
        for i in range(0, len(turns), WINDOW):
            part = turns[i:i + WINDOW]
            rows.append(("talk", f"{ep}:{i // WINDOW}", part[0][0],
                         "\n".join(f"{'User' if r == 'user' else 'Assistant'}: {t}" for _, r, t in part)))
        if row[1]:
            rows.append(("summary", str(ep), row[0], row[1]))
        self._put(rows)
        said = "\n".join(f"{'User' if r == 'user' else 'Assistant'}: {t}" for _, r, t in turns)
        if said.strip():
            self._graph(said[-8000:], f"talk:{ep}")
        self._index_facts()
        if ep > int(self._meta("episodes_done") or 0):
            self._meta("episodes_done", ep)

    def _index_facts(self) -> None:
        with self.lock:
            facts = self.db.execute("SELECT id, created, text FROM facts").fetchall()
        refs = {str(i) for i, _, _ in facts}
        with self.lock:
            have = {r for (r,) in self.db.execute("SELECT ref FROM chunks WHERE kind = 'fact'")}
        self._put([("fact", str(i), ts, t) for i, ts, t in facts if str(i) not in have])
        self._drop("fact", refs)

    def _index_tasks(self) -> None:
        if self.tasks is None:
            return
        rows, keep = [], set()
        for t in self.tasks.all(limit=5000):
            if t["status"] == "dropped":
                continue
            ref = str(t["id"])
            keep.add(ref)
            when = f" (due {t['due_date']}{' ' + t['due_time'] if t['due_time'] else ''})" if t["due_date"] else ""
            rows.append(("task", ref, t["created"], f"Task {t['status']}: {t['text']}{when}"
                         + (f", with {t['person']}" if t["person"] else "")))
            self._task_node(t)
        with self.lock:
            have = {(r, x) for r, x in self.db.execute("SELECT ref, text FROM chunks WHERE kind = 'task'")}
        self._put([r for r in rows if (r[1], r[3]) not in have])
        self._drop("task", keep)

    def _index_meeting(self, name: str) -> None:
        if not self.meeting_dir:
            return
        base = os.path.join(self.meeting_dir, name.rsplit(".", 1)[0])
        if not os.path.exists(base + ".txt"):
            return
        ts = os.path.getmtime(base + ".txt")
        lines = [l for l in open(base + ".txt").read().splitlines() if l.strip()]
        notes = open(base + ".notes.md").read() if os.path.exists(base + ".notes.md") else ""
        title = notes.splitlines()[0].lstrip("# ").strip() if notes else name
        rows = [("meeting", f"{name}:{i // MEETING_WINDOW}", ts, f"Meeting \"{title}\":\n" + "\n".join(lines[i:i + MEETING_WINDOW]))
                for i in range(0, len(lines), MEETING_WINDOW)]
        if notes:
            rows.append(("meeting_notes", name, ts, notes[:2000]))
        self._put(rows)
        self._graph((notes + "\n\nTranscript:\n" + "\n".join(lines))[:8000], f"meeting:{name}")

    def _backfill(self) -> None:
        t0 = time.monotonic()
        last = int(self._meta("episodes_done") or 0)
        with self.lock:
            eps = [e for (e,) in self.db.execute("SELECT id FROM episodes WHERE id > ? AND ended IS NOT NULL ORDER BY id",
                                                 (last,))]
        for ep in eps:
            self._index_episode(ep)
        self._index_facts()
        self._index_tasks()
        if self.meeting_dir and os.path.isdir(self.meeting_dir):
            with self.lock:
                have = {r.split(":")[0] for (r,) in self.db.execute("SELECT ref FROM chunks WHERE kind = 'meeting'")}
            for f in sorted(os.listdir(self.meeting_dir)):
                if f.endswith(".flac") and f not in have and os.path.exists(os.path.join(self.meeting_dir, f[:-5] + ".txt")):
                    self._index_meeting(f)
        with self.lock:
            missing = self.db.execute("SELECT id, text FROM chunks WHERE vec IS NULL").fetchall()
        if missing and self.embed_ok:                                # made while the model was missing
            vecs = self._vectors([t for _, t in missing])
            with self.lock:
                for (i, _), v in zip(missing, vecs):
                    if v is not None:
                        self.db.execute("UPDATE chunks SET vec = ? WHERE id = ?", (np.asarray(v, np.float32).tobytes(), i))
                self.db.commit()
            self.dirty = True
        log.info("recall: up to date (%d conversation%s, %.1f s)", len(eps), "" if len(eps) == 1 else "s",
                 time.monotonic() - t0)

    # --- the graph -----------------------------------------------------------------------------------------------
    def _node(self, name: str, kind: str = "thing", aliases=(), summary: str = "") -> int | None:
        k = key_of(name)
        if not k or len(k) > 60:
            return None
        akeys = {key_of(a) for a in aliases if key_of(a)} - {k}
        with self.lock:
            row = self.db.execute("SELECT id, aliases, summary FROM nodes WHERE key = ?", (k,)).fetchone()
            if not row:                                          # known by one of its other names?
                for nid, al, sm in self.db.execute("SELECT id, aliases, summary FROM nodes"):
                    if k in json.loads(al or "[]") or (akeys & set(json.loads(al or "[]"))):
                        row = (nid, al, sm); break
            if not row and akeys:
                for ak in akeys:
                    r = self.db.execute("SELECT id, aliases, summary FROM nodes WHERE key = ?", (ak,)).fetchone()
                    if r:
                        row = r; break
            if row:
                nid, al, sm = row
                al = sorted(set(json.loads(al or "[]")) | akeys | ({k} - {self._key_of_id(nid)}))
                self.db.execute("UPDATE nodes SET aliases = ?, summary = ?, updated = ? WHERE id = ?",
                                (json.dumps(al), (summary or sm or "")[:200], time.time(), nid))
            else:
                kind = kind if kind in KINDS else "thing"
                nid = self.db.execute("INSERT INTO nodes(kind, name, key, aliases, summary, updated) VALUES (?, ?, ?, ?, ?, ?)",
                                      (kind, name.strip()[:60], k, json.dumps(sorted(akeys)), (summary or "")[:200],
                                       time.time())).lastrowid
            self.db.commit()
        return nid

    def _key_of_id(self, nid: int) -> str:
        r = self.db.execute("SELECT key FROM nodes WHERE id = ?", (nid,)).fetchone()
        return r[0] if r else ""

    def _edge(self, src: int, rel: str, dst: int, ref: str) -> None:
        rel = " ".join(str(rel or "").lower().split())[:40]
        if not (src and dst and rel) or src == dst:
            return
        with self.lock:
            self.db.execute("INSERT INTO edges(src, rel, dst, ts, ref) VALUES (?, ?, ?, ?, ?) "
                            "ON CONFLICT(src, rel, dst) DO UPDATE SET ts = excluded.ts, ref = excluded.ref",
                            (src, rel, dst, time.time(), ref))
            self.db.commit()

    def _graph(self, text: str, ref: str) -> None:
        try:
            g = self._extract(text) or {}
        except Exception as e:
            log.warning("recall: graph from %s: %s", ref, e)
            return
        ids = {}
        for e in g.get("entities") or []:
            if isinstance(e, dict) and str(e.get("name") or "").strip():
                nid = self._node(str(e["name"]), str(e.get("kind") or "thing").lower(),
                                 [str(a) for a in e.get("aliases") or [] if isinstance(a, str)], str(e.get("summary") or ""))
                if nid:
                    ids[key_of(e["name"])] = nid
        n = 0
        for r in g.get("relations") or []:
            if not isinstance(r, dict):
                continue
            s, d = key_of(str(r.get("src") or "")), key_of(str(r.get("dst") or ""))
            sid = ids.get(s) or (self._node(str(r["src"])) if s else None)
            did = ids.get(d) or (self._node(str(r["dst"])) if d else None)
            if sid and did:
                self._edge(sid, str(r.get("rel") or ""), did, ref); n += 1
        log.info("recall: %s: %d in the graph, %d link%s", ref, len(ids), n, "" if n == 1 else "s")

    def _task_node(self, t: dict) -> None:
        """A task is a node of its own ("task:<id>"), linked to whoever it is with"""
        k = f"task {t['id']}"
        with self.lock:
            row = self.db.execute("SELECT id FROM nodes WHERE key = ?", (k,)).fetchone()
            if row:
                self.db.execute("UPDATE nodes SET name = ?, summary = ?, updated = ? WHERE id = ?",
                                (t["text"][:60], t["status"], time.time(), row[0]))
                nid = row[0]
            else:
                nid = self.db.execute("INSERT INTO nodes(kind, name, key, aliases, summary, updated) VALUES "
                                      "('task', ?, ?, '[]', ?, ?)", (t["text"][:60], k, t["status"], time.time())).lastrowid
            self.db.commit()
        if t.get("person"):
            pid = self._node(t["person"], "person")
            self._edge(pid, "has task", nid, f"task:{t['id']}")
        if t.get("project"):
            self._edge(self._node(t["project"], "project"), "has task", nid, f"task:{t['id']}")

    # --- out -----------------------------------------------------------------------------------------------------
    def _vectors(self, texts: list[str], query: bool = False) -> list:
        if not self.embed_ok and time.monotonic() - self.embed_fail_at < 600:
            return [None] * len(texts)
        if "embeddinggemma" in str(getattr(self.a, "embed_model", "")):
            texts = [(Q_PROMPT if query else D_PROMPT) + t for t in texts]
        try:
            out = []
            for i in range(0, len(texts), 32):
                out += self._embed(texts[i:i + 32])
            self.embed_ok = True
            return [None if v is None else np.asarray(v, np.float32) / (np.linalg.norm(v) or 1.0) for v in out]
        except Exception as e:
            if self.embed_ok:
                log.warning("recall: no embeddings (%s): words and the graph only. `ollama pull %s` for search "
                            "by meaning", e, getattr(self.a, "embed_model", "embeddinggemma"))
            self.embed_ok, self.embed_fail_at = False, time.monotonic()
            return [None] * len(texts)

    def _matrix(self):
        if self.dirty or self.mat is None:
            with self.lock:
                rows = self.db.execute("SELECT kind, ref, ts, text, vec FROM chunks WHERE vec IS NOT NULL").fetchall()
            meta = [(k, r, ts, t) for k, r, ts, t, _ in rows]
            m = np.frombuffer(b"".join(v for *_, v in rows), np.float32).reshape(len(rows), -1) if rows else None
            self.mat, self.dirty = (meta, m), False
        return self.mat

    def similar(self, query: str, k: int = 6) -> list[tuple[float, str, str, float, str]]:
        """(score, kind, ref, ts, text) of the passages closest in meaning, best first"""
        meta, m = self._matrix()
        if m is None:
            return []
        q = self._vectors([query], query=True)[0]
        if q is None or q.shape[0] != m.shape[1]:
            return []
        s = m @ q
        top = np.argsort(-s)[:k]
        return [(float(s[i]), *meta[i]) for i in top if s[i] >= MIN_SCORE]

    def nodes_named(self, text: str) -> list[dict]:
        """The graph's nodes the text names (their name or another name of theirs, as words)"""
        words = " " + " ".join(WORD.findall((text or "").lower())) + " "
        out = []
        with self.lock:
            for nid, kind, name, key, al in self.db.execute("SELECT id, kind, name, key, aliases FROM nodes WHERE kind != 'task'"):
                if key == "user":
                    continue
                if any(f" {n} " in words for n in [key, *json.loads(al or "[]")] if n):
                    out.append({"id": nid, "kind": kind, "name": name, "key": key})
        return out

    def about(self, nid: int) -> dict:
        """A node with its links, both ways, and its open tasks"""
        with self.lock:
            n = self.db.execute("SELECT id, kind, name, key, aliases, summary FROM nodes WHERE id = ?", (nid,)).fetchone()
            if not n:
                raise LookupError("no such entity")
            links = self.db.execute(
                "SELECT e.id, e.rel, e.dst, d.name, d.kind, d.summary, 'out' FROM edges e JOIN nodes d ON d.id = e.dst WHERE e.src = ? "
                "UNION ALL SELECT e.id, e.rel, e.src, s.name, s.kind, s.summary, 'in' FROM edges e JOIN nodes s ON s.id = e.src WHERE e.dst = ? "
                "ORDER BY 1 DESC LIMIT 60", (nid, nid)).fetchall()
        return {"id": n[0], "kind": n[1], "name": n[2], "key": n[3], "aliases": json.loads(n[4] or "[]"), "summary": n[5],
                "links": [{"edge": e, "rel": r, "id": o, "name": nm, "kind": k, "summary": sm, "dir": dr}
                          for e, r, o, nm, k, sm, dr in links]}

    def describe(self, nid: int) -> str:
        n = self.about(nid)
        who = "You" if n["key"] == "user" else n["name"]
        bits = []
        for l in n["links"]:
            other = "you" if l["name"] == "You" else l["name"]
            if l["kind"] == "task":
                if l["summary"] == "open":
                    bits.append(f"open task: {other}")
            else:
                bits.append(f"{l['rel']} {other}" if l["dir"] == "out" else f"{other} {l['rel']} {who if who != 'You' else 'you'}")
        line = f"{who}" + (f" ({n['summary']})" if n["summary"] and n["key"] != "user" else "")
        return line + (": " + "; ".join(bits[:8]) if bits else "")

    def search(self, query: str, limit: int = 8) -> list[str]:
        """What the assistant knows that bears on the question, a short line each, the surest first"""
        out, seen = [], set()

        def add(line: str):
            line = " ".join(line.split())[:300]
            if line and line not in seen:
                seen.add(line); out.append(line)

        named = self.nodes_named(query)[:3]
        for n in named:                                           # what the question names, first
            add("Known: " + self.describe(n["id"]))
        if not named and re.search(r"\b(me|my|myself|mine|i|i'm|i've)\b", (query or "").lower()):
            with self.lock:
                uid = self.db.execute("SELECT id FROM nodes WHERE key = 'user'").fetchone()[0]
            you = self.describe(uid)
            if ": " in you:                                       # about the user, and they have links: say them
                add("Known: " + you)
        label = {"talk": "said", "summary": "conversation", "fact": "fact", "task": "task", "meeting": "meeting",
                 "meeting_notes": "meeting notes"}
        for score, kind, ref, ts, text in self.similar(query, 6):
            add(f"{_day(ts)} ({label.get(kind, kind)}): {text}" if kind not in ("fact", "task") else
                f"{label[kind].title()}: {text}")
        for line in self.mem.recall(query, 5):
            add(line)
        return out[:limit]

    def profile(self) -> str:
        """memory/facts.py's profile, and the people and projects most linked to, one line each"""
        base = self.mem.profile()
        with self.lock:
            top = self.db.execute(
                "SELECT n.id, COUNT(*) c FROM nodes n JOIN edges e ON e.src = n.id OR e.dst = n.id "
                "WHERE n.kind IN ('person', 'project', 'org', 'place') AND n.key != 'user' "
                "GROUP BY n.id ORDER BY c DESC, n.updated DESC LIMIT 8").fetchall()
        lines = [self.describe(i) for i, _ in top]
        return base + ("\nPeople and things in their life:\n" + "\n".join(lines) if lines else "")

    def graph(self) -> dict:
        """Everything but tasks, for the dashboard: nodes with how linked they are, and the links"""
        with self.lock:
            nodes = self.db.execute(
                "SELECT n.id, n.kind, n.name, n.summary, n.aliases, "
                "(SELECT COUNT(*) FROM edges e WHERE e.src = n.id OR e.dst = n.id) FROM nodes n WHERE n.kind != 'task' "
                "ORDER BY 6 DESC, n.name").fetchall()
            edges = self.db.execute("SELECT e.id, e.src, e.rel, e.dst FROM edges e JOIN nodes a ON a.id = e.src "
                                    "JOIN nodes b ON b.id = e.dst WHERE a.kind != 'task' AND b.kind != 'task'").fetchall()
            n_chunks = self.db.execute("SELECT COUNT(*), COUNT(vec) FROM chunks").fetchone()
        return {"nodes": [{"id": i, "kind": k, "name": n, "summary": s, "aliases": json.loads(a or "[]"), "links": c}
                          for i, k, n, s, a, c in nodes],
                "edges": [{"id": i, "src": s, "rel": r, "dst": d} for i, s, r, d in edges],
                "passages": n_chunks[0], "embedded": n_chunks[1], "search_by_meaning": self.embed_ok}

    def delete_node(self, nid: int) -> None:
        with self.lock:
            if self._key_of_id(nid) == "user":
                raise ValueError("that is you")
            self.db.execute("DELETE FROM edges WHERE src = ? OR dst = ?", (nid, nid))
            self.db.execute("DELETE FROM nodes WHERE id = ?", (nid,))
            self.db.commit()

    def delete_edge(self, eid: int) -> None:
        with self.lock:
            self.db.execute("DELETE FROM edges WHERE id = ?", (eid,))
            self.db.commit()

    # --- the real services ---------------------------------------------------------------------------------------
    def _ollama_embed(self, texts: list[str]) -> list:
        import httpx
        r = httpx.post(f"{self.a.ollama}/api/embed", timeout=120,
                       json={"model": self.a.embed_model, "input": texts, "keep_alive": self.a.keep_alive})
        r.raise_for_status()
        return r.json()["embeddings"]

    def _ollama_extract(self, text: str) -> dict:
        """The model answers one request at a time, and a conversation goes first: this waits for one to be over, and is
        dropped and begun again when one starts"""
        body = {"model": self.a.llm, "stream": True, "think": False, "format": "json", "keep_alive": self.a.keep_alive,
                "options": {"temperature": 0.1, "num_predict": EXTRACT_TOKENS},
                "messages": [{"role": "system", "content": EXTRACT}, {"role": "user", "content": text}]}
        while True:
            while self.busy():
                time.sleep(0.5)
            out = self._stream(body)
            if out is not None:
                return json.loads(out)
            log.info("recall: the model is needed, the graph waits")

    def _stream(self, body: dict) -> str | None:
        """The model's whole answer; None when it was given up for a conversation (closing the request stops the model)"""
        import httpx
        out = ""
        with httpx.stream("POST", f"{self.a.ollama}/api/chat", timeout=60, json=body) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if self.busy():
                    return None
                if line.strip():
                    d = json.loads(line)
                    if d.get("error"):
                        raise RuntimeError(d["error"])
                    out += (d.get("message") or {}).get("content") or ""
        return out
