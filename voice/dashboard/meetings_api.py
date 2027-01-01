"""Dashboard routes for meeting recordings and their notes."""
import glob
import logging
import os
import re

from dashboard.core import MEETING_NAME

log = logging.getLogger("echo.dashboard")


class MeetingsApi:
    # --- meetings ------------------------------------------------------------------------------------------------
    def api_get_meetings(self, p, q, d):
        c = self.ctx
        if not p:
            notes = c.store.meetings()
            now = c.brain.meeting.status() if c.brain.meeting else {}
            out = []
            for path in glob.glob(os.path.join(c.meeting_dir(), "meeting-*.*")):
                name = os.path.basename(path)
                if not MEETING_NAME.match(name):
                    continue
                recording = now.get("active") and os.path.abspath(now.get("file") or "") == path
                if name.endswith(".wav") and os.path.exists(path[:-4] + ".flac"):
                    continue                                    # half way through its FLAC: the FLAC is the one
                n = notes.get(name, {})
                out.append({"name": name, "started": os.path.getmtime(path) - (0 if recording else c.duration(path)),
                            "seconds": now.get("seconds") if recording else c.duration(path),
                            "size": os.path.getsize(path), "recording": bool(recording),
                            "status": "recording" if recording else n.get("status") or ("none" if c.brain.notes is None else "waiting"),
                            "title": n.get("title"), "summary": n.get("summary"), "error": n.get("error")})
            out.sort(key=lambda m: m["started"], reverse=True)
            return {"meetings": out, "notes_on": c.brain.notes is not None}
        name = p[0]
        path = c.meeting_path(name)
        if not path:
            raise LookupError("no such meeting")
        base = path.rsplit(".", 1)[0]
        what = p[1] if len(p) > 1 else ""
        if what == "audio":
            return self.send_file(path, "audio/flac" if path.endswith(".flac") else "audio/wav")
        if what == "transcript.txt":
            if not os.path.exists(base + ".txt"):
                raise LookupError("no such transcript yet")
            return self.send_text(open(base + ".txt").read(), "text/plain; charset=utf-8", os.path.basename(base) + ".txt")
        if what == "notes.md":
            if not os.path.exists(base + ".notes.md"):
                raise LookupError("no such notes yet")
            return self.send_text(open(base + ".notes.md").read(), "text/markdown; charset=utf-8",
                                  os.path.basename(base) + ".notes.md")
        n = c.store.meeting(name) or {}
        transcript = open(base + ".txt").read() if os.path.exists(base + ".txt") else None
        return {"name": name, "seconds": c.duration(path), "size": os.path.getsize(path),
                "started": os.path.getmtime(path) - c.duration(path), "transcript": transcript,
                **{k: n.get(k) for k in ("status", "error", "title", "summary", "points", "decisions", "actions")}}

    def send_file(self, path: str, ctype: str):
        size = os.path.getsize(path)
        rng = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range") or "")
        start, end = 0, size - 1
        if rng and (rng.group(1) or rng.group(2)):
            if rng.group(1):
                start = int(rng.group(1)); end = int(rng.group(2)) if rng.group(2) else size - 1
            else:
                start = max(0, size - int(rng.group(2)))
            end = min(end, size - 1)
            if start > end:
                self._headers(416, "text/plain", 0, {"Content-Range": f"bytes */{size}"})
                return
        part = bool(rng and (rng.group(1) or rng.group(2)))
        extra = {"Accept-Ranges": "bytes"}
        if part:
            extra["Content-Range"] = f"bytes {start}-{end}/{size}"
        self._headers(206 if part else 200, ctype, end - start + 1, extra)
        if self.command == "HEAD":
            return
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(65536, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    def api_post_meetings(self, p, q, d):
        c = self.ctx
        if len(p) == 2 and p[1] == "retry":
            path = c.meeting_path(p[0])
            if not path or not path.endswith(".flac"):
                raise LookupError("no such meeting")
            if c.brain.notes is None:
                raise ValueError("meeting notes are off (--no-meeting-notes)")
            c.brain.notes.enqueue(path)
            return {"ok": True}
        raise LookupError("no such path")

    def api_delete_meetings(self, p, q, d):
        c = self.ctx
        path = c.meeting_path(p[0]) if p else None
        if not path:
            raise LookupError("no such meeting")
        now = c.brain.meeting.status() if c.brain.meeting else {}
        if now.get("active") and os.path.abspath(now.get("file") or "") == path:
            raise ValueError("it is still being recorded")
        if c.brain.notes and c.brain.notes.busy == os.path.basename(path):
            raise ValueError("its notes are being made: try again in a moment")
        base = path.rsplit(".", 1)[0]
        for ext in (".flac", ".wav", ".txt", ".notes.md"):
            if os.path.exists(base + ext):
                os.unlink(base + ext)
        c.store.meeting_delete(os.path.basename(path))
        c.store.add_event("meeting", f"{os.path.basename(path)} deleted (dashboard)")
        return {"ok": True}
