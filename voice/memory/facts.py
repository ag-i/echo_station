"""The assistant's memory: what the user told it, and every conversation, kept in one SQLite file.

Three kinds of thing, because they are used differently:
  facts     short lasting statements ("Her sister is called Mira"), put in front of the model every session
  episodes  one live conversation each, with a few-sentence summary written when it ends
  turns     every line said in every episode, so nothing is ever lost: recall() can search them

Nothing is deleted except by forget() on a fact.  The file is the user's, local, and never leaves this machine
(the model only ever sees what profile() and recall() hand it).
"""
import re
import sqlite3
import threading
import time
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY, text TEXT NOT NULL UNIQUE COLLATE NOCASE, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS episodes (
    id INTEGER PRIMARY KEY, started REAL NOT NULL, ended REAL, summary TEXT);
CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY, episode INTEGER NOT NULL, ts REAL NOT NULL, role TEXT NOT NULL, text TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS turns_episode ON turns(episode);
"""

WORD = re.compile(r"[a-z0-9']{3,}")
STOP = {"the", "and", "you", "was", "what", "when", "where", "who", "how", "did", "does", "about", "that", "this",
        "with", "for", "are", "have", "has", "had", "tell", "say", "said", "remember", "ask", "told"}


def _day(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%a %d %b")


class Memory:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock:
            self.db.executescript(SCHEMA)
            self.db.commit()
            # an episode that never ended (power cut, crash): keep it, mark it so its summary can be made later
            self.db.execute("UPDATE episodes SET ended = started WHERE ended IS NULL")
            self.db.commit()

    # --- facts -------------------------------------------------------------------------------------------------
    def remember(self, text: str) -> bool:
        """True when it is new (the same words in another case are the same fact)."""
        text = " ".join(text.split())[:300]
        if not text:
            return False
        with self.lock:
            cur = self.db.execute("INSERT OR IGNORE INTO facts(text, created) VALUES (?, ?)", (text, time.time()))
            self.db.commit()
            return cur.rowcount > 0

    def forget(self, needle: str) -> int:
        """Facts containing the words; how many went."""
        needle = needle.strip()
        if len(needle) < 3:
            return 0
        with self.lock:
            cur = self.db.execute("DELETE FROM facts WHERE text LIKE ?", (f"%{needle}%",))
            self.db.commit()
            return cur.rowcount

    def facts(self) -> list[str]:
        with self.lock:
            return [r[0] for r in self.db.execute("SELECT text FROM facts ORDER BY created")]

    # --- episodes ----------------------------------------------------------------------------------------------
    def begin(self) -> int:
        with self.lock:
            cur = self.db.execute("INSERT INTO episodes(started) VALUES (?)", (time.time(),))
            self.db.commit()
            return cur.lastrowid

    def log(self, episode: int, role: str, text: str) -> None:
        if text.strip():
            with self.lock:
                self.db.execute("INSERT INTO turns(episode, ts, role, text) VALUES (?, ?, ?, ?)",
                                (episode, time.time(), role, text.strip()))
                self.db.commit()

    def end(self, episode: int, summary: str | None = None) -> None:
        with self.lock:
            self.db.execute("UPDATE episodes SET ended = ?, summary = COALESCE(?, summary) WHERE id = ?",
                            (time.time(), summary or None, episode))
            self.db.commit()

    def transcript(self, episode: int, limit: int = 60) -> str:
        with self.lock:
            rows = self.db.execute("SELECT role, text FROM turns WHERE episode = ? ORDER BY id DESC LIMIT ?",
                                   (episode, limit)).fetchall()
        return "\n".join(f"{'User' if r == 'user' else 'Assistant'}: {t}" for r, t in reversed(rows))

    def unsummarised(self) -> list[int]:
        """Finished episodes with words in them and no summary (a session that ended badly)."""
        with self.lock:
            return [r[0] for r in self.db.execute(
                "SELECT e.id FROM episodes e WHERE e.summary IS NULL AND e.ended IS NOT NULL "
                "AND EXISTS (SELECT 1 FROM turns t WHERE t.episode = e.id) ORDER BY e.id")]

    # --- what the model sees -----------------------------------------------------------------------------------
    def profile(self, max_facts: int = 40, max_summaries: int = 5) -> str:
        """The block for the system prompt: the newest facts and the last few conversations in a line each."""
        with self.lock:
            facts = [r[0] for r in self.db.execute(
                "SELECT text FROM facts ORDER BY created DESC LIMIT ?", (max_facts,))][::-1]
            eps = self.db.execute(
                "SELECT started, summary FROM episodes WHERE summary IS NOT NULL ORDER BY id DESC LIMIT ?",
                (max_summaries,)).fetchall()[::-1]
        out = []
        if facts:
            out.append("What you know about the user:\n" + "\n".join(f"- {f}" for f in facts))
        if eps:
            out.append("Your recent conversations with them:\n" + "\n".join(f"- {_day(s)}: {t}" for s, t in eps))
        return "\n".join(out)

    def recall(self, query: str, limit: int = 5) -> list[str]:
        """Lines from facts, summaries and what the user once said, best match first.  Words, not meaning: the model
        is asked to search with the words the user would have used."""
        words = [w for w in WORD.findall(query.lower()) if w not in STOP][:6]
        if not words:
            return []
        hits: list[tuple[int, float, str]] = []

        def score(text: str) -> int:
            low = text.lower()
            return sum(1 for w in words if w in low)

        with self.lock:
            for text, ts in self.db.execute("SELECT text, created FROM facts"):
                if (n := score(text)):
                    hits.append((n + 1, ts, f"Fact: {text}"))
            for ts, text in self.db.execute("SELECT started, summary FROM episodes WHERE summary IS NOT NULL"):
                if (n := score(text)):
                    hits.append((n, ts, f"{_day(ts)}: {text}"))
            like = " OR ".join("text LIKE ?" for _ in words)
            for ts, role, text in self.db.execute(
                    f"SELECT ts, role, text FROM turns WHERE role = 'user' AND ({like}) ORDER BY id DESC LIMIT 40",
                    [f"%{w}%" for w in words]):
                hits.append((score(text), ts, f"{_day(ts)} the user said: {text}"))
        hits.sort(key=lambda h: (-h[0], -h[1]))
        seen, out = set(), []
        for _, _, line in hits:
            if line not in seen:
                seen.add(line)
                out.append(line)
            if len(out) >= limit:
                break
        return out
