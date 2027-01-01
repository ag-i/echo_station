"""Meeting notes, made on this PC after each recording: faster-whisper writes the transcript, the local language
model (ollama) the notes.  Nothing leaves the machine.

One meeting at a time on a thread of its own, queued as agents/meeting.py saves each FLAC.  Beside it:
  <name>.txt       the transcript, a line per segment with its time ("[00:12:05] ...")
  <name>.notes.md  title, summary, key points, decisions, action items
and the same in history.db's meetings table, with the status the dashboard shows:
queued -> transcribing -> summarizing -> done | failed (with the error; Retry queues it again).

The whisper model is loaded on first use and let go after 10 minutes without work: the GPU is shared with ollama.
"""
import glob
import json
import logging
import os
import queue
import threading
import time

log = logging.getLogger("echo.notes")

CHUNK_CHARS = 12000                       # a transcript part the model summarises in one call (~3k tokens)
IDLE_S = 600                              # whisper's VRAM back after this long without a meeting

PROMPT = ("You write meeting notes from a raw transcript (speech to text, no speaker names, may contain errors). "
          "Answer with JSON only: {\"title\": short title, \"summary\": 2-5 sentences, \"points\": [key points], "
          "\"decisions\": [decisions made], \"actions\": [{\"who\": person or \"\", \"task\": what}]}. "
          "Use only what the transcript says; empty lists when there is nothing.")
COMBINE = ("These are notes of consecutive parts of one meeting, as JSON. Merge them into one set of notes for the "
           "whole meeting, in the same JSON shape, without repeating yourself.")


def stamp(secs: float) -> str:
    s = int(secs)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def tidy(n: dict) -> dict:
    """Whatever the model answered, in the shape the dashboard reads"""
    def strs(v):
        return [str(x).strip() for x in (v or []) if str(x).strip()] if isinstance(v, list) else []
    acts = []
    for a in n.get("actions") or []:
        if isinstance(a, dict) and str(a.get("task", "")).strip():
            acts.append({"who": str(a.get("who") or "").strip(), "task": str(a["task"]).strip()})
        elif isinstance(a, str) and a.strip():
            acts.append({"who": "", "task": a.strip()})
    return {"title": str(n.get("title") or "Meeting").strip()[:120], "summary": str(n.get("summary") or "").strip(),
            "points": strs(n.get("points")), "decisions": strs(n.get("decisions")), "actions": acts}


def markdown(n: dict, when: str, length: str) -> str:
    out = [f"# {n['title']}", "", f"{when} · {length}", "", "## Summary", "", n["summary"] or "-", ""]
    for head, key in (("Key points", "points"), ("Decisions", "decisions")):
        if n[key]:
            out += [f"## {head}", ""] + [f"- {p}" for p in n[key]] + [""]
    if n["actions"]:
        out += ["## Action items", ""] + [f"- [ ] {a['task']}" + (f" ({a['who']})" if a["who"] else "")
                                         for a in n["actions"]] + [""]
    return "\n".join(out)


class Notes:
    def __init__(self, store, args, transcribe=None, chat=None):
        self.store, self.a = store, args
        self._transcribe = transcribe or self._whisper          # (path) -> [(start, end, text)]
        self._chat = chat or self._ollama                       # (messages) -> dict
        self.q: queue.Queue = queue.Queue()
        self.model = None
        self.used = 0.0
        self.busy = None                                        # the meeting being worked on
        self.queued: set[str] = set()
        self.on_actions = None                                  # fn(name, actions): the action items as tasks
        self.on_done = None                                     # fn(name): the memory reads the meeting
        threading.Thread(target=self._worker, daemon=True, name="notes").start()

    # --- in ------------------------------------------------------------------------------------------------------
    def enqueue(self, path: str) -> None:
        name = os.path.basename(path)
        if name in self.queued:
            return
        self.queued.add(name)
        self.store.meeting_set(name, status="queued", error=None)
        self.q.put(path)
        log.info("notes: %s queued", name)

    def requeue(self, folder: str) -> int:
        """Recordings whose notes never got done (a crash, a restart mid-way): queued again, oldest first"""
        have = self.store.meetings()
        n = 0
        for path in sorted(glob.glob(os.path.join(folder, "meeting-*.flac"))):
            m = have.get(os.path.basename(path))
            if not m or m["status"] in ("queued", "transcribing", "summarizing"):
                self.enqueue(path); n += 1
        return n

    def status(self) -> dict:
        return {"busy": self.busy, "waiting": max(0, len(self.queued) - (1 if self.busy else 0))}

    # --- work ----------------------------------------------------------------------------------------------------
    def _worker(self) -> None:
        while True:
            try:
                path = self.q.get(timeout=30)
            except queue.Empty:
                if self.model is not None and time.monotonic() - self.used > IDLE_S:
                    self.model = None
                    log.info("notes: whisper let go (idle)")
                continue
            name = os.path.basename(path)
            self.busy = name
            try:
                self._one(path)
            except Exception as e:
                log.error("notes: %s: %s", name, e)
                self.store.meeting_set(name, status="failed", error=str(e)[:500])
            finally:
                self.busy = None
                self.queued.discard(name)

    def _one(self, path: str) -> None:
        name = os.path.basename(path)
        if not os.path.exists(path):
            raise FileNotFoundError(f"{name} is gone")
        base = path[:-5]
        t0 = time.monotonic()
        self.store.meeting_set(name, status="transcribing", error=None)
        segs = self._transcribe(path)
        self.used = time.monotonic()
        lines = [f"[{stamp(s)}] {t.strip()}" for s, e, t in segs if t.strip()]
        with open(base + ".txt", "w") as f:
            f.write("\n".join(lines) + ("\n" if lines else ""))
        import soundfile as sf
        seconds = sf.info(path).duration
        self.store.meeting_set(name, seconds=round(seconds, 1), started=os.path.getmtime(path) - seconds)
        log.info("notes: %s transcribed, %d segments (%.0f s)", name, len(lines), time.monotonic() - t0)

        text = " ".join(t.strip() for _, _, t in segs if t.strip())
        if not text:
            n = tidy({"title": "Meeting", "summary": "Nothing was said that speech to text could make out."})
        else:
            self.store.meeting_set(name, status="summarizing")
            n = self._summarise(text)
        when = time.strftime("%a %d %b %Y, %H:%M", time.localtime(os.path.getmtime(path)))
        from agents.meeting import say_length
        with open(base + ".notes.md", "w") as f:
            f.write(markdown(n, when, say_length(seconds)))
        first = (self.store.meeting(name) or {}).get("title") is None   # "Redo notes" adds no second set of tasks
        self.store.meeting_set(name, status="done", error=None, **n)
        if first and n["actions"] and self.on_actions:
            try:
                self.on_actions(name, n["actions"])
                log.info("notes: %s: %d action item(s) are tasks now", name, len(n["actions"]))
            except Exception as e:
                log.error("notes: %s: tasks: %s", name, e)
        log.info("notes: %s done: %s (%.0f s in all)", name, n["title"], time.monotonic() - t0)
        if self.on_done:
            self.on_done(name)

    def _summarise(self, text: str) -> dict:
        parts = [text[i:i + CHUNK_CHARS] for i in range(0, len(text), CHUNK_CHARS)]
        notes = [tidy(self._chat([{"role": "system", "content": PROMPT},
                                  {"role": "user", "content": f"Transcript{f' (part {i + 1} of {len(parts)})' if len(parts) > 1 else ''}:\n{p}"}]))
                 for i, p in enumerate(parts)]
        if len(notes) == 1:
            return notes[0]
        return tidy(self._chat([{"role": "system", "content": COMBINE},
                                {"role": "user", "content": json.dumps(notes)}]))

    # --- the real services ---------------------------------------------------------------------------------------
    def _whisper(self, path: str):
        if self.model is None:
            from faster_whisper import WhisperModel
            t = time.monotonic()
            try:
                self.model = WhisperModel(self.a.meeting_whisper, device=self.a.device,
                                          compute_type=self.a.compute_type, download_root=self.a.models)
            except Exception as e:                                   # no GPU room: slower, but notes all the same
                log.warning("notes: whisper on %s: %s - on the CPU", self.a.device, e)
                self.model = WhisperModel(self.a.meeting_whisper, device="cpu", compute_type="int8",
                                          download_root=self.a.models)
            log.info("notes: whisper %s loaded in %.1f s", self.a.meeting_whisper, time.monotonic() - t)
        # The samples, not the path: faster-whisper decodes a path through PyAV, whose 16.x dropped an argument it
        # passes (metadata_errors).  The recordings are 16 kHz mono already, what whisper takes
        import soundfile as sf
        audio, rate = sf.read(path, dtype="float32", always_2d=False)
        if rate != 16000:
            raise ValueError(f"{os.path.basename(path)} is {rate} Hz, not 16000")
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        segments, _ = self.model.transcribe(audio, beam_size=5, vad_filter=True)
        return [(s.start, s.end, s.text) for s in segments]

    def _ollama(self, messages) -> dict:
        import httpx
        r = httpx.post(f"{self.a.ollama}/api/chat", timeout=900,
                       json={"model": self.a.llm, "messages": messages, "stream": False, "format": "json",
                             "keep_alive": self.a.keep_alive, "options": {"temperature": 0.2}})
        r.raise_for_status()
        return json.loads(r.json()["message"]["content"])
