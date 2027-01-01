"""Dashboard routes for what the assistant keeps: tasks, memory, history, live sessions and facts."""
import logging

log = logging.getLogger("echo.dashboard")


class MemoryApi:
    # --- tasks ---------------------------------------------------------------------------------------------------
    def _tasks(self):
        t = getattr(self.ctx.brain, "tasks", None)
        if t is None:
            raise LookupError("tasks need live mode (Groq keys)")
        return t

    def api_get_tasks(self, p, q, d):
        t = self._tasks()
        t.rollover()
        if p:
            got = t.get(int(p[0]))
            if not got:
                raise LookupError("no such task")
            return got
        return {"today": t.open_today(), "upcoming": t.upcoming(int(q.get("days") or 14)), "done_today": t.done_on(),
                "done": t.all("done", 50), "dropped": t.all("dropped", 20), "date": t.today().isoformat()}

    def api_post_tasks(self, p, q, d):
        t = self._tasks()
        if p and len(p) == 2 and p[1] in ("done", "drop", "reopen"):
            tid = int(p[0])
            out = t.done(tid) if p[1] == "done" else t.drop(tid) if p[1] == "drop" else t.update(tid, status="open")
            self.ctx.store.add_event("task", f"{p[1]}: {out['text']} (dashboard)")
            return out
        got = t.add(d.get("text"), due=d.get("due") or None, at=d.get("time") or None, priority=d.get("priority") or None,
                    person=d.get("person") or None, project=d.get("project") or None, notes=d.get("notes") or None,
                    source="dashboard")
        self.ctx.store.add_event("task", f"added: {got['text']} (dashboard)")
        return got

    def api_put_tasks(self, p, q, d):
        t = self._tasks()
        f = {k: d[k] for k in ("text", "priority", "person", "project", "notes", "status") if k in d}
        if "due" in d:
            f["due"] = d["due"]
        if "time" in d:
            f["at"] = d["time"]
        return t.update(int(p[0]), **f)

    def api_delete_tasks(self, p, q, d):
        self._tasks().delete(int(p[0]))
        return {"ok": True}

    # --- memory ----------------------------------------------------------------------------------------------------
    def _recall(self):
        r = getattr(self.ctx.brain, "recall", None)
        if r is None:
            raise LookupError("the memory needs live mode (Groq keys)")
        return r

    def api_get_memory(self, p, q, d):
        r = self._recall()
        what = p[0] if p else ""
        if what == "search":
            query = (q.get("q") or "").strip()
            if not query:
                raise ValueError("search for what?")
            return {"lines": r.search(query, 12)}
        if what == "graph":
            return r.graph()
        if what == "node":
            return r.about(int(p[1]))
        if what == "facts":
            return {"facts": r.mem.facts()}
        raise LookupError("no such path")

    def api_delete_memory(self, p, q, d):
        r = self._recall()
        if len(p) == 2 and p[0] == "node":
            r.delete_node(int(p[1])); return {"ok": True}
        if len(p) == 2 and p[0] == "edge":
            r.delete_edge(int(p[1])); return {"ok": True}
        raise LookupError("no such path")

    # --- history -------------------------------------------------------------------------------------------------
    def api_get_history(self, p, q, d):
        return {"events": self.ctx.store.events(q.get("before"), q.get("kind") or None, int(q.get("limit", 100)))}

    def api_delete_history(self, p, q, d):
        return {"ok": True, "deleted": self.ctx.store.clear_events()}

    # --- live sessions (memory.db) -------------------------------------------------------------------------------
    def _mem(self):
        h = self.ctx.brain.live
        if h is None:
            raise LookupError("live mode is off")
        return h.mem

    def api_get_live(self, p, q, d):
        mem = self._mem()
        if not p or p[0] != "sessions":
            raise LookupError("no such path")
        with mem.lock:
            if len(p) > 1:
                eid = int(p[1])
                row = mem.db.execute("SELECT id, started, ended, summary FROM episodes WHERE id = ?", (eid,)).fetchone()
                if not row:
                    raise LookupError("no such session")
                turns = mem.db.execute("SELECT ts, role, text FROM turns WHERE episode = ? ORDER BY id", (eid,)).fetchall()
                return {"id": row[0], "started": row[1], "ended": row[2], "summary": row[3],
                        "turns": [{"ts": t, "role": r, "text": x} for t, r, x in turns]}
            before = int(q.get("before") or 1 << 62)
            rows = mem.db.execute(
                "SELECT e.id, e.started, e.ended, e.summary, COUNT(t.id) FROM episodes e LEFT JOIN turns t "
                "ON t.episode = e.id WHERE e.id < ? GROUP BY e.id ORDER BY e.id DESC LIMIT 50", (before,)).fetchall()
        return {"sessions": [{"id": i, "started": s, "ended": e, "summary": x, "turns": n} for i, s, e, x, n in rows],
                "active": bool(self.ctx.brain.live.active())}

    def api_get_facts(self, p, q, d):
        return {"facts": self._mem().facts()}

    def api_delete_facts(self, p, q, d):
        text = (q.get("text") or "").strip()
        if not text:
            raise ValueError("which fact?")
        return {"ok": True, "deleted": self._mem().forget(text)}
