"""Dashboard routes for the player and playlists, and the logger that puts each song that played into the history."""
import json
import logging
import random
import re
import time
from urllib.parse import quote

from dashboard.core import Context, MAX_IMPORT, YT_ID, clean_title, song_of

log = logging.getLogger("echo.dashboard")


class MusicApi:
    # --- music ---------------------------------------------------------------------------------------------------
    def api_get_music(self, p, q, d):
        c = self.ctx
        what = p[0] if p else ""
        if what in ("queue", "history"):
            return c.bridge("/" + what)
        if what == "netplay":                       # where DeskStation's music plays: the Echo or its own speaker
            return c.bridge("/netplay", timeout=5)
        if what == "search":
            query = (q.get("q") or "").strip()
            if not query:
                raise ValueError("no query")
            best = c.search(query)
            more = c.radio(best["id"], 15)[1:] if best else []
            return {"best": best, "more": more}
        raise LookupError("no such path")

    def api_post_music(self, p, q, d):
        c = self.ctx
        what = p[0] if p else ""
        if what == "play":
            if d.get("song"):
                return c.bridge("/queue", {"songs": [song_of(d["song"])], "replace": not d.get("append")}, 120)
            query = str(d.get("query") or "").strip()
            if not query:
                raise ValueError("no query")
            out = c.bridge("/play", {"query": query}, 120)
            c.store.add_event("music", f"play \"{query}\" (dashboard)")
            return out
        if what == "pause":
            return c.bridge("/pause", {"on": bool(d.get("on", True))}, 120)
        if what in ("next", "previous", "stop"):
            return c.bridge("/" + what, {})
        if what == "radio":
            on = bool(d.get("on", True))
            c.store.add_event("music", f"radio {'on' if on else 'off'} (dashboard)")
            return c.bridge("/radio", {"on": on})
        if what == "netplay":                       # the phone's network play on the Echo (bridge_netplay.py)
            on = bool(d.get("on", True))
            c.store.add_event("music", f"network play {'on' if on else 'off'} (dashboard)")
            return c.bridge("/netplay", {"on": on, **({"url": d["url"]} if d.get("url") else {})}, 40)
        if what == "repeat":
            on = bool(d.get("on", True))
            c.store.add_event("music", f"repeat {'on' if on else 'off'} (dashboard)")
            return c.bridge("/repeat", {"on": on})
        if what == "queue":
            return c.bridge("/queue", {"songs": [song_of(s) for s in d.get("songs") or []],
                                       "start": int(d.get("start") or 0), "replace": bool(d.get("replace", True))}, 120)
        raise LookupError("no such path")

    # --- playlists -----------------------------------------------------------------------------------------------
    def _pl(self, p) -> dict:
        try:
            pid = int(p[0])
        except (IndexError, ValueError):
            raise LookupError("no such playlist")
        pl = self.ctx.store.playlist(pid)
        if not pl:
            raise LookupError("no such playlist")
        return pl

    def api_get_playlists(self, p, q, d):
        c = self.ctx
        if not p:
            return {"playlists": c.store.playlists()}
        pl = self._pl(p)
        what = p[1] if len(p) > 1 else ""
        if what == "export":
            fname = re.sub(r"[^A-Za-z0-9 _.-]", "", pl["name"]).strip() or "playlist"
            if q.get("format") == "m3u":
                lines = ["#EXTM3U", f"#PLAYLIST:{pl['name']}"]
                for s in pl["songs"]:
                    lines += [f"#EXTINF:{s['duration'] or -1},{clean_title(s['artist'])} - {s['title']}",
                              f"https://www.youtube.com/watch?v={s['id']}"]
                return self.send_text("\n".join(lines) + "\n", "audio/x-mpegurl; charset=utf-8", fname + ".m3u")
            return self.send_text(json.dumps({"format": "echo-playlist", "version": 1, "name": pl["name"],
                                              "exported": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                              "songs": [song_of(s) for s in pl["songs"]]}, indent=1),
                                  "application/json", fname + ".json")
        if what == "recommend":
            return {"songs": self.recommend(pl, int(q.get("n") or 30))}
        return pl

    def recommend(self, pl: dict, n: int) -> list[dict]:
        """More like this playlist: the radio of up to 8 of its songs (the newest), merged; ranked by how many of them
        suggest each song, then by how early it comes up; nothing it holds already"""
        c = self.ctx
        seeds = [s["id"] for s in pl["songs"]][-8:]
        if not seeds:
            return []
        have = {s["id"] for s in pl["songs"]}
        score: dict[str, list] = {}
        for got in c.pool.map(lambda v: (c.radio(v, 25) if v else []), seeds):
            for rank, s in enumerate(got):
                if s["id"] in have:
                    continue
                if s["id"] not in score:
                    score[s["id"]] = [0, 0.0, s]
                score[s["id"]][0] += 1
                score[s["id"]][1] += rank
        best = sorted(score.values(), key=lambda v: (-v[0], v[1] / v[0]))
        return [dict(v[2], votes=v[0]) for v in best[:max(1, min(n, 100))]]

    def api_post_playlists(self, p, q, d):
        c = self.ctx
        if not p:
            pid = c.store.playlist_create(d.get("name"), [song_of(s) for s in d.get("songs") or []])
            c.store.add_event("dashboard", f"playlist \"{c.store.playlist(pid)['name']}\" made")
            return c.store.playlist(pid)
        if p[0] == "import":
            return self.import_playlist(d)
        pl = self._pl(p)
        what = p[1] if len(p) > 1 else ""
        if what == "add":
            songs = []
            if d.get("current"):
                now = (c.bridge("/status") or {}).get("playing") or {}
                if not now.get("id"):
                    raise ValueError("nothing is playing")
                songs = [song_of(now)]
            elif d.get("song"):
                songs = [song_of(d["song"])]
            elif d.get("songs"):
                songs = [song_of(s) for s in d["songs"]]
            elif str(d.get("query") or "").strip():
                s = c.search(str(d["query"]).strip())
                if not s:
                    raise LookupError("no such song found")
                songs = [s]
            else:
                raise ValueError("add what?")
            added = c.store.playlist_add(pl["id"], songs)
            return {"added": added, **c.store.playlist(pl["id"])}
        if what in ("play", "queue"):
            songs = [song_of(s) for s in pl["songs"]]
            if not songs:
                raise ValueError("the playlist is empty")
            start = int(d.get("start") or 0)
            if d.get("shuffle"):
                random.shuffle(songs); start = 0
            out = c.bridge("/queue", {"songs": songs, "start": start, "replace": what == "play"}, 120)
            c.store.add_event("music", f"playlist \"{pl['name']}\" {'played' if what == 'play' else 'queued'} (dashboard)")
            return out
        raise LookupError("no such path")

    def api_put_playlists(self, p, q, d):
        pl = self._pl(p)
        if "name" in d:
            self.ctx.store.playlist_rename(pl["id"], d["name"])
        if "songs" in d:
            self.ctx.store.playlist_set_songs(pl["id"], [song_of(s) for s in d["songs"]])
        return self.ctx.store.playlist(pl["id"])

    def api_delete_playlists(self, p, q, d):
        pl = self._pl(p)
        self.ctx.store.playlist_delete(pl["id"])
        self.ctx.store.add_event("dashboard", f"playlist \"{pl['name']}\" deleted")
        return {"ok": True}

    def import_playlist(self, d: dict):
        """Our own JSON export, an M3U (YouTube links, #EXTINF names), or plain lines of "artist - title" or links.
        What cannot be found is said, not guessed"""
        c = self.ctx
        text = str(d.get("text") or "")
        name = str(d.get("name") or "").strip()
        songs, failed = [], []
        try:
            js = json.loads(text) if text.lstrip().startswith("{") else None
        except json.JSONDecodeError:
            js = None
        if js is not None:
            songs = [song_of(s) for s in js.get("songs") or [] if isinstance(s, dict) and s.get("id")]
            name = name or str(js.get("name") or "")
        else:
            wants, label = [], None
            for line in text.splitlines():
                line = line.strip()
                if not line:
                    continue
                if line.upper().startswith("#PLAYLIST:"):
                    name = name or line.split(":", 1)[1].strip(); continue
                if line.upper().startswith("#EXTINF:"):
                    label = line.split(",", 1)[1].strip() if "," in line else None; continue
                if line.startswith("#"):
                    continue
                m = YT_ID.search(line)
                wants.append(("id", m.group(1), label or line) if m else ("q", line, line))
                label = None
            if len(wants) > MAX_IMPORT:
                raise ValueError(f"at most {MAX_IMPORT} songs at a time ({len(wants)} given)")

            def find(w):
                kind, val, shown = w
                try:
                    if kind == "id":
                        got = c.resolver(f"/stream?v={quote(val)}")
                        return song_of(got) if got.get("id") else None
                    return c.search(val)
                except Exception:
                    return None
            for w, s in zip(wants, c.pool.map(find, wants)):
                (songs.append(s) if s else failed.append(w[2]))
        if not songs:
            raise ValueError("no songs found in that" + (f" ({len(failed)} lines not found)" if failed else ""))
        pid = c.store.playlist_create(name or time.strftime("Imported %d %b %H:%M"), songs)
        c.store.add_event("dashboard", f"playlist \"{c.store.playlist(pid)['name']}\" imported ({len(songs)} songs)")
        return {**c.store.playlist(pid), "not_found": failed}


# --- the songs that played, into the history --------------------------------------------------------------------------
def song_logger(ctx: Context, every: float = 5.0) -> None:
    last = None
    while True:
        time.sleep(every)
        try:
            now = (ctx.bridge("/status", timeout=3) or {}).get("playing") or {}
        except Exception:
            continue
        sid = now.get("id")
        if sid and sid != last:
            ctx.store.add_event("music", f"{now.get('title')} — {clean_title(now.get('artist') or '')}",
                                id=sid, duration=now.get("duration"))
        last = sid
