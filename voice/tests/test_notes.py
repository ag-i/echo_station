#!/usr/bin/env python3
"""productivity/notes.py on stand-ins: a real FLAC on disk, a fake whisper and a fake language model.
Run: .venv/bin/python tests/test_notes.py"""
import os, shutil, sys, tempfile, time, types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
import soundfile as sf
from productivity import notes
from productivity.notes import Notes, tidy
from memory.store import Store


def flac(d, name="meeting-2026-11-22_10-00-00.flac", secs=3.0):
    p = os.path.join(d, name)
    sf.write(p, (np.sin(np.arange(int(16000 * secs)) * 0.05) * 3000).astype("int16"), 16000, format="FLAC")
    return p


def until(cond, secs=10, what="it"):
    end = time.monotonic() + secs
    while not cond():
        assert time.monotonic() < end, f"timed out: {what}"
        time.sleep(0.02)


ARGS = types.SimpleNamespace(meeting_whisper="x", device="cpu", compute_type="int8", models=".", ollama="", llm="", keep_alive="1m")


def t_done(d):
    st = Store(os.path.join(d, "h.db"))
    chats = []
    def chat(m):
        chats.append(m)
        return {"title": "Budget review", "summary": "We went over the budget.", "points": ["Costs are up"],
                "decisions": ["Cut travel"], "actions": [{"who": "Sam", "task": "Send the numbers"}, "Book a room"]}
    n = Notes(st, ARGS, transcribe=lambda p: [(0.0, 1.5, " Hello all."), (61.0, 63.0, " Costs are up. ")], chat=chat)
    got = []
    n.on_actions = lambda name, acts: got.append((name, acts))
    p = flac(d)
    n.enqueue(p)
    until(lambda: (st.meeting(os.path.basename(p)) or {}).get("status") == "done", what="done")
    assert got == [(os.path.basename(p), [{"who": "Sam", "task": "Send the numbers"}, {"who": "", "task": "Book a room"}])], got
    n.enqueue(p)                                              # "Redo notes": no second set of tasks
    until(lambda: not n.queued, what="redo")
    assert len(got) == 1, got
    m = st.meeting(os.path.basename(p))
    assert m["title"] == "Budget review" and m["actions"][1] == {"who": "", "task": "Book a room"}, m
    assert abs(m["seconds"] - 3.0) < 0.1, m["seconds"]
    txt = open(p[:-5] + ".txt").read()
    assert txt == "[00:00:00] Hello all.\n[00:01:01] Costs are up.\n", repr(txt)
    md = open(p[:-5] + ".notes.md").read()
    assert md.startswith("# Budget review") and "- [ ] Send the numbers (Sam)" in md and "## Decisions" in md, md
    assert len(chats) == 2 and "Hello all. Costs are up." in chats[0][1]["content"]     # the notes, then the redo


def t_chunks(d):
    notes.CHUNK_CHARS = 50
    st = Store(os.path.join(d, "h.db"))
    calls = []
    def chat(m):
        calls.append(m)
        return {"title": f"part {len(calls)}", "summary": "s", "points": [f"p{len(calls)}"]}
    words = [(i * 2.0, i * 2.0 + 1, f" sentence number {i} here") for i in range(10)]
    n = Notes(st, ARGS, transcribe=lambda p: words, chat=chat)
    p = flac(d)
    n.enqueue(p)
    until(lambda: (st.meeting(os.path.basename(p)) or {}).get("status") == "done", what="done")
    parts = -(-len(" ".join(t.strip() for *_, t in words)) // 50)
    assert len(calls) == parts + 1, (len(calls), parts)
    assert calls[-1][0]["content"] == notes.COMBINE and st.meeting(os.path.basename(p))["title"] == f"part {parts + 1}"


def t_silent(d):
    st = Store(os.path.join(d, "h.db"))
    n = Notes(st, ARGS, transcribe=lambda p: [], chat=lambda m: (_ for _ in ()).throw(AssertionError("no model call")))
    p = flac(d)
    n.enqueue(p)
    until(lambda: (st.meeting(os.path.basename(p)) or {}).get("status") == "done", what="done")
    assert "Nothing was said" in st.meeting(os.path.basename(p))["summary"]


def t_failed_and_retry(d):
    st = Store(os.path.join(d, "h.db"))
    ok = {"v": False}
    def chat(m):
        if not ok["v"]:
            raise ConnectionError("ollama is down")
        return {"title": "Fine now", "summary": "x"}
    n = Notes(st, ARGS, transcribe=lambda p: [(0, 1, "hi")], chat=chat)
    p = flac(d)
    n.enqueue(p)
    until(lambda: (st.meeting(os.path.basename(p)) or {}).get("status") == "failed", what="failed")
    assert "ollama is down" in st.meeting(os.path.basename(p))["error"]
    ok["v"] = True
    until(lambda: not n.queued, what="the queue empty")
    n.enqueue(p)
    until(lambda: (st.meeting(os.path.basename(p)) or {}).get("status") == "done", what="retry done")
    assert st.meeting(os.path.basename(p))["error"] is None


def t_requeue(d):
    st = Store(os.path.join(d, "h.db"))
    a, b, c = flac(d, "meeting-2026-11-20_10-00-00.flac"), flac(d, "meeting-2026-11-21_10-00-00.flac"), flac(d, "meeting-2026-11-22_10-00-00.flac")
    st.meeting_set(os.path.basename(a), status="done")
    st.meeting_set(os.path.basename(b), status="transcribing")       # a crash mid-way
    st.meeting_set(os.path.basename(c), status="failed", error="x")   # failed: only by Retry
    seen = []
    n = Notes(st, ARGS, transcribe=lambda p: seen.append(os.path.basename(p)) or [], chat=lambda m: {})
    assert n.requeue(d) == 1
    until(lambda: (st.meeting(os.path.basename(b)) or {}).get("status") == "done", what="requeued done")
    assert seen == [os.path.basename(b)], seen


def t_tidy(d):
    t = tidy({"title": None, "points": "not a list", "actions": [{"task": ""}, {"who": "A", "task": "B"}, 3]})
    assert t == {"title": "Meeting", "summary": "", "points": [], "decisions": [], "actions": [{"who": "A", "task": "B"}]}, t


TESTS = {k[2:]: v for k, v in globals().items() if k.startswith("t_")}
if __name__ == "__main__":
    bad = 0
    saved = notes.CHUNK_CHARS
    for name in sys.argv[1:] or TESTS:
        d = tempfile.mkdtemp()
        try:
            TESTS[name](d); print(f"ok   {name}")
        except Exception as e:
            bad += 1; import traceback; traceback.print_exc(); print(f"FAIL {name}: {e!r}")
        finally:
            notes.CHUNK_CHARS = saved
            shutil.rmtree(d, ignore_errors=True)
    print("PASS" if not bad else f"{bad} failed"); sys.exit(1 if bad else 0)
