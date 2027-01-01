"""Mends what the speech recogniser mis-heard in a command, from what the assistant knows: the phone contacts' names and
the songs played lately.  The Wispr API ignores spelling hints (voice/stt.py), so the fix is made on its text.  Cautious:
a word is changed only when it is clearly the known one (a close match with a clear lead over the next), else the text
stays as heard.  Used by core/speech.py (Brain.fix_heard), after each transcription:

    fix("Plate झोल", titles=["Jhol"])                   -> "Play झोल"
    fix("Call Arju.", contacts=["Arjun Mehta", ...])  -> "Call Arjun Mehta."
    fix("Play होऊन ऐकू.")                               -> "Play on echo."
"""
import re
from difflib import SequenceMatcher

# "play" as it was written for the same sound: "Place 24-hour radio lofi stream", "Plate झोल", "Pledge helm" (2026-11-28/29)
PLAY_ALIASES = ("plate", "pledge", "place", "plays", "plea", "pleas", "blade", "lay")
LEAD = r"^((?:(?:sir|alexa|hey|ok|okay)\W+)*)"
PLAY_RE = re.compile(LEAD + r"(" + "|".join(PLAY_ALIASES) + r")\b(\W+)(?!a\b|an\b|the\b|my\b|your\b|this\b|that\b|it\b|call\b)(.+)$",
                     re.I | re.S)
# the name is what follows the verb up to a stop or a "tell/and/ask ..." (the rest of the sentence is left as it is)
CALL_RE = re.compile(LEAD + r"((?:make a call to|call up|call|phone|dial|ring)\W+)(?:(?:to|my|the)\W+)?"
                     r"([^.,!?;:]+?)(?=$|[.,!?;:]|\s+(?:and|then|tell|ask|say|that|to)\b)(.*)$", re.I | re.S)


def _ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def best(word: str, names, floor: float = 0.7, lead: float = 0.08):
    """The name closest to `word` when it is close enough and clearly closer than the runner-up, else None"""
    w = word.lower().strip()
    scored = sorted(((_ratio(w, n.lower()), n) for n in names), reverse=True)
    if not scored or scored[0][0] < floor:
        return None
    if len(scored) > 1 and scored[1][1] != scored[0][1] and scored[0][0] - scored[1][0] < lead:
        return None
    return scored[0][1]


def contact_target(target: str, contacts) -> str | None:
    """A contact for what was heard after "call": its full name, or first name when that is all that was said"""
    full = list(contacts)
    firsts = {}
    for n in full:
        firsts.setdefault(n.split()[0], []).append(n)
    t = target.strip()
    if t.lower() in (n.lower() for n in full):
        return None                                               # already exact
    words = t.split()
    if len(words) >= 2:
        hit = best(t, full, floor=0.75)
        if hit:
            return hit
    hit = best(words[0], list(firsts), floor=0.66) if words else None
    if hit and len(firsts[hit]) == 1 and len(words) <= 1:
        return firsts[hit][0]
    if hit and len(words) >= 2:                                   # "Vivek Naya": the first name is sure, the rest
        rest = best(" ".join(words[1:]), [n.split(" ", 1)[1] for n in firsts[hit] if " " in n], floor=0.6, lead=0.0)
        if rest:
            return f"{hit} {rest}"
    return hit if hit and len(firsts[hit]) == 1 else None


# "on echo" / "on DeskStation" written in Devanagari: Wispr heard "play on echo" as "Play होऊन ऐकू" (2026-12-11), so it
# searched YouTube for a song; asking it for English gives the same.  Matched by sound, as consonants with the vowels
# left out ("h" is silent here): "on" is n alone (ऑन, ओन, होऊन), "the" d/th, "echo" is k between vowels (इको, एको, ऐकू),
# DeskStation is d-s-k then s-t-n.  Hindi titles do not fit ("तुम ही हो", "हो न हो", "होंठों से" stay songs).
_V = {"अ": "a", "आ": "a", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ए": "e", "ऐ": "e", "ओ": "o", "औ": "o", "ऑ": "o",
      "ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "े": "e", "ै": "e", "ो": "o", "ौ": "o", "ॉ": "o"}
_C = dict(zip("कखगघचछजझटठडढतथदधनणपफबभमयरलवशषसहक़ग़ज़ड़ढ़फ़",
              "k k g g c c j j t t d d t t d d n n p p b b m y r l v s s s h k g j r r f".split()))
DEVA_TAIL = re.compile(LEAD + r"(play\W+)((?:(?:it|this|the music|music)\s+)?)([\u0900-\u097f\s]+?)([.!?]*)$", re.I | re.S)


def _sound(word: str) -> str:
    """A Devanagari word as consonants and vowel marks: "होऊन" -> "oun", "ऐकू" -> "eku" (no inherent "a": it is
    not said at the end of a word, and in the middle it does not matter here)"""
    return "".join(_V.get(ch) or _C.get(ch, "") for ch in word).replace("h", "")


def _skeleton(word: str) -> str:
    return re.sub(r"[aeiou]", "", _sound(word))


def deva_place(tail: str) -> str | None:
    """"echo" / "desk" when a Devanagari phrase is "on (the) echo" / "on DeskStation" by its sound, else None"""
    words = tail.split()
    if len(words) < 2 or len(words) > 4 or _skeleton(words[0]) not in ("n", "t"):   # on / to
        return None
    rest = words[1:]
    if len(rest) > 1 and _skeleton(rest[0]) in ("d", "t") and len(_sound(rest[0])) <= 2:   # "the"
        rest = rest[1:]
    if len(rest) == 1:
        w = _sound(rest[0])
        if _skeleton(rest[0]) in ("k", "g") and w[:1] in "aeiou" and w[-1:] in "aeiou":
            return "echo"
    sk = "".join(_skeleton(w) for w in rest)
    if sk.startswith("dsk") and (sk == "dsk" or sk[3:].startswith("st")):
        return "desk"
    return None


def fix(text: str, contacts=(), titles=()) -> str:
    """`text` with the play verb, a contact's name and a recently played title put right where it is clear"""
    out = text
    m = PLAY_RE.match(out)
    if m and len(out.split()) <= 10:
        out = f"{m.group(1)}Play{m.group(3)}{m.group(4)}"
    m = DEVA_TAIL.match(out)
    if m:
        place = deva_place(m.group(4))
        if place:
            where = "on echo" if place == "echo" else "on DeskStation"
            return f"{m.group(1)}{m.group(2)}{m.group(3)}{where}{m.group(5)}"
    m = CALL_RE.match(out)
    if m and contacts:
        name = contact_target(m.group(3), contacts)
        if name:
            out = f"{m.group(1)}{m.group(2)}{name}{m.group(4)}"
    elif titles and re.match(LEAD + r"play\b", out, re.I):
        m = re.match(LEAD + r"(play\W+)(.+?)(\W*)$", out, re.I | re.S)
        if m and " by " not in m.group(3).lower():
            hit = best(m.group(3), titles, floor=0.8, lead=0.05)
            if hit and hit.lower() != m.group(3).lower():
                out = f"{m.group(1)}{m.group(2)}{hit}{m.group(4)}"
    return out
