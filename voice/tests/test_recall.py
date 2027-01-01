#!/usr/bin/env python3
"""memory/recall.py on stand-ins: an embedder whose "meaning" is word groups, and a graph extractor that reads names.
Run: .venv/bin/python tests/test_recall.py"""
import os, shutil, sys, tempfile, time, zlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from memory import recall
from memory.facts import Memory
from memory.recall import Recall, key_of
from productivity.tasks import Tasks

GROUPS = {"call": "call", "phone": "call", "ring": "call", "dentist": "teeth", "teeth": "teeth", "tooth": "teeth",
          "budget": "money", "money": "money", "costs": "money", "spending": "money", "sister": "family",
          "mira": "family", "family": "family", "birthday": "party", "party": "party"}


def embed(texts):
    out = []
    for t in texts:
        v = np.zeros(64, np.float32)
        for w in recall.WORD.findall(t.lower()):
            g = GROUPS.get(w)
            if g:
                v[zlib.crc32(g.encode()) % 64] += 1.0
        v[63] += 0.05                                   # never all zeros
        out.append(v.tolist())
    return out


def extract(text):
    ents, rels = [], []
    low = text.lower()
    if "mira" in low:
        ents.append({"name": "Mira", "kind": "person", "aliases": ["my sister"], "summary": "the user's sister"})
        rels.append({"src": "Mira", "rel": "sister of", "dst": "user"})
    if "sam" in low or "samuel" in low:
        ents.append({"name": "Samuel" if "samuel" in low else "Sam", "kind": "person",
                     "aliases": ["Sam"] if "samuel" in low else [], "summary": "works with the user"})
    if "budget" in low:
        ents.append({"name": "Budget", "kind": "project", "summary": "the yearly budget"})
        if "sam" in low:
            rels.append({"src": "Sam", "rel": "works on", "dst": "Budget"})
    return {"entities": ents, "relations": rels}


def t_the_graph_gives_way(d):
    """A conversation goes first: the extraction waits for it, stops when one starts, and has a longest answer"""
    import http.server, json, threading, types
    asked, busy = [], [False]

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200); self.end_headers()
            if len(asked) == 1:
                busy[0] = True                              # somebody says "Ziggy" while it writes
                threading.Timer(0.8, lambda: busy.__setitem__(0, False)).start()
            for part in ('{"entities": [], ', '"relations": []}'):
                self.wfile.write(json.dumps({"message": {"content": part}}).encode() + b"\n")

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        r = Recall(Memory(os.path.join(d, "m.db")), types.SimpleNamespace(
            ollama=f"http://127.0.0.1:{srv.server_port}", llm="m", keep_alive="1h"), embed=embed, start=False)
        r.busy = lambda: busy[0]
        t = time.monotonic()
        assert r._ollama_extract("hello") == {"entities": [], "relations": []}
        assert len(asked) == 2 and time.monotonic() - t > 0.7, asked
        assert all(b["think"] is False and b["options"]["num_predict"] == recall.EXTRACT_TOKENS for b in asked)
    finally:
        srv.shutdown()


def talk(mem, lines, summary):
    e = mem.begin()
    for role, text in lines:
        mem.log(e, role, text)
    mem.end(e, summary)
    return e


def rig(d, emb=embed):
    mem = Memory(os.path.join(d, "m.db"))
    tasks = Tasks(mem)
    r = Recall(mem, embed=emb, extract=extract, tasks=tasks, meeting_dir=d)
    return mem, tasks, r


def t_keys(d):
    assert key_of("  Sam! ") == "sam" and key_of("The user") == "user" and key_of("Mira's") == "mira's"


def t_meaning_and_graph(d):
    mem, tasks, r = rig(d)
    talk(mem, [("user", "My sister Mira has her birthday on March 3"), ("assistant", "Noted.")], "Mira's birthday is March 3.")
    talk(mem, [("user", "Sam and I went over the budget, costs are up"), ("assistant", "Okay.")], "Budget review with Sam.")
    mem.remember("The user has a dentist appointment every six months")
    r.backfill(); r.drain()
    g = r.graph()
    names = {n["name"] for n in g["nodes"]}
    assert {"Mira", "Sam", "Budget", "You"} <= names and g["embedded"] == g["passages"] > 0, g
    hits = r.search("when is the party for my family")         # no word in common with "birthday", "sister"
    assert any("Mira" in h and "birthday" in h.lower() for h in hits), hits
    hits = r.search("tooth doctor")
    assert any("dentist" in h for h in hits), hits
    me = r.search("what do you know about me")
    assert me[0].startswith("Known: You:") and "Mira sister of you" in me[0], me
    k = r.search("what does Sam do")
    assert k[0].startswith("Known: Sam") and "works on Budget" in k[0], k


def t_alias_merge(d):
    mem, tasks, r = rig(d)
    talk(mem, [("user", "Sam called")], "Sam called.")
    talk(mem, [("user", "Samuel, that is Sam, sent the file")], "Samuel sent the file.")
    r.backfill(); r.drain()
    people = [n for n in r.graph()["nodes"] if n["kind"] == "person" and n["name"] in ("Sam", "Samuel")]
    assert len(people) == 1, people
    assert r.nodes_named("did samuel reply")[0]["id"] == r.nodes_named("did sam reply")[0]["id"]


def t_tasks_in_graph(d):
    mem, tasks, r = rig(d)
    talk(mem, [("user", "Sam is on the budget")], "Sam, budget.")
    r.backfill(); r.drain()
    tasks.add("Call Sam about the numbers", person="Sam", due="tomorrow")
    r.drain()
    k = r.search("anything for sam")
    assert "open task: Call Sam about the numbers" in k[0], k
    t = tasks.find("numbers")[0]; tasks.done(t["id"]); r.drain()
    assert "open task" not in r.search("anything for sam")[0]
    hits = r.search("did I phone him")                     # "phone", not "call": by meaning
    assert any("Task done: Call Sam about the numbers" in h for h in hits), hits


def t_meeting(d):
    mem, tasks, r = rig(d)
    base = os.path.join(d, "meeting-2026-11-22_10-00-00")
    open(base + ".flac", "wb").write(b"x")
    open(base + ".txt", "w").write("[00:00:01] Sam says the budget costs are up\n[00:00:09] we need to cut spending\n")
    open(base + ".notes.md", "w").write("# Budget review\n\nCosts are up.")
    r.backfill(); r.drain()
    hits = r.search("money problems")
    assert any("meeting" in h and "Budget review" in h for h in hits), hits


def t_no_embeddings(d):
    def broken(texts):
        raise ConnectionError("model 'embeddinggemma' not found")
    mem, tasks, r = rig(d, broken)
    talk(mem, [("user", "Mira is my sister")], "Mira is the user's sister.")
    r.backfill(); r.drain()
    assert not r.embed_ok and r.graph()["embedded"] == 0
    hits = r.search("tell me about mira")
    assert hits[0].startswith("Known: Mira") and "sister of you" in hits[0], hits
    r.embed_ok, r._embed = True, embed                      # the model pulled: the next backfill embeds what it missed
    r.backfill(); r.drain()
    g = r.graph()
    assert g["embedded"] == g["passages"] > 0, g


def t_profile_and_delete(d):
    mem, tasks, r = rig(d)
    talk(mem, [("user", "My sister Mira")], "Mira.")
    r.backfill(); r.drain()
    assert "People and things in their life:" in r.profile() and "Mira" in r.profile()
    mira = r.nodes_named("mira")[0]["id"]
    r.delete_node(mira)
    assert r.nodes_named("mira") == [] and "Mira (" not in r.profile()
    try:
        r.delete_node(1); raise AssertionError("deleted the user")
    except ValueError:
        pass


TESTS = {k[2:]: v for k, v in globals().items() if k.startswith("t_")}
if __name__ == "__main__":
    bad = 0
    for name in sys.argv[1:] or TESTS:
        d = tempfile.mkdtemp()
        try:
            TESTS[name](d); print(f"ok   {name}")
        except Exception as e:
            bad += 1; import traceback; traceback.print_exc(); print(f"FAIL {name}: {e!r}")
        finally:
            shutil.rmtree(d, ignore_errors=True)
    print("PASS" if not bad else f"{bad} failed"); sys.exit(1 if bad else 0)
