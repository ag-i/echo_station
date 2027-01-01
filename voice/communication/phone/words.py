"""What is said to place a call (who and what to tell them), and names and numbers read, cleaned and spoken."""
import re


# What comes before the verb is the wake word's remains and politeness: "Ssar, make a call to admin" (the wake word
# heard badly), "Alexa, can you please call mom", "I want to call Dr Rao": up to four words
LEAD = r"^\W*(?:\w+\W+){0,4}?"
EXPLICIT_RE = re.compile(LEAD + r"(?:make|place|give|do|start)\W+(?:me\W+)?(?:a\W+)?(?:phone\W+|voice\W+)?call\W+(?:to\W+|for\W+|with\W+)?(.+?)\W*$", re.I)
CALL_RE = re.compile(LEAD + r"(?:call|phone|dial|ring)\W+(?:up\W+)?(.+?)\W*$", re.I)
INSTR = r"(?:tell|say|let|inform|ask|pass|deliver|message|remind|notify|convey|wish|invite|check|give\W+(?:him|her|them)|get\W+(?:me|his|her|their))"
# "call Rahul and tell him I will be late", "make a call to mom to say happy birthday": a call with something to say
AI_RE = re.compile(LEAD + r"(?:(?:make|place|do)\W+(?:a\W+)?(?:phone\W+)?call\W+(?:to\W+)?|call\W+(?:up\W+)?|phone\W+|ring\W+|dial\W+)"
                   r"(.+?)\W+(?:and\W+(?:then\W+)?|then\W+|to\W+|so\W+(?:that\W+)?)?(" + INSTR + r"\b.*?)\W*$", re.I)
# "Did you call Arjun?", "why did you call him", "have you call Rahul": asked about a call, not one to make (2026-12-09:
# "Did you call Arjun?" rang him).  "Can you call", "could you please call" are still requests
ASKED_RE = re.compile(r"^\W*(?:[\w']+\W+){0,3}?(?:did|didn'?t|have|haven'?t|has|hasn'?t|had|was|were)"
                      r"\W+(?:[\w']+\W+){0,2}?(?:call|phone|dial|ring|rang|called|phoned|dialled|dialed)\b", re.I)
# ... and the call it asks about: "did you call Arjun", "have you called Rahul", "what did Arjun say"
STATUS_RE = re.compile(r"^\W*(?:[\w']+\W+){0,2}?(?:did|have|has|had)\W+(?:you|u)\W+(?:\w+\W+)?(?:call|called|phone|phoned|"
                       r"ring|rang|dial|dialled|dialed|reach|reached)\W+(?:up\W+)?(.+?)\W*$|"
                       r"^\W*(?:[\w']+\W+){0,2}?what\W+did\W+(.+?)\W+(?:say|said|tell|reply|answer)\b", re.I)
NOT_NAMES = {"it", "that", "this", "me", "you", "us", "them", "him", "her", "a", "an", "some", "one", "up", "back", "off", "out", "on"}
TAIL_RE = re.compile(r"\W+(?:please|now|right now|for me|thanks|thank you)$", re.I)
DIGIT_WORDS = {"zero": "0", "oh": "0", "o": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
               "six": "6", "seven": "7", "eight": "8", "nine": "9"}


# --- numbers -------------------------------------------------------------------------------------------------------
def clean_name(name: str, number: str = "") -> str:
    """A calling name the network sent, as something safe to say and show: letters, digits and a few marks, 40 characters;
    empty when it is only the number again, or says "anonymous", "unknown" and the like"""
    name = re.sub(r"[^\w .,'&\-]", "", name or "", flags=re.U)[:40].strip()
    low = name.lower()
    if not name or re.fullmatch(r"[+\d\s().\-]*", name) or low in ("anonymous", "unknown", "unavailable", "private", "restricted", "null"):
        return ""
    return name.title() if name.isupper() else name                 # "RAHUL SHARMA" is read as a name, not spelled out


def normalize_number(text: str, country: str = "91") -> str | None:
    """"90000 12345", "09000012345", "+91 90000-12345", "0091..." as E.164 ("+919000012345"); None if it is no number a
    call may go to (too short: no 112 or 100 from here, whatever the trunk would do with it)"""
    s = text.strip()
    plus = s.startswith("+")
    d = re.sub(r"\D", "", s)
    if plus:
        pass
    elif d.startswith("00"):
        d = d[2:]
    elif d.startswith("0") and len(d) == 11:
        d = country + d[1:]
    elif len(d) == 10:
        d = country + d
    elif d.startswith(country) and len(d) == len(country) + 10:
        pass
    else:
        return None
    return "+" + d if 11 <= len(d) <= 15 else None


def spoken_digits(text: str) -> str | None:
    """"nine zero zero zero ..." or "90000 12345" as digits; None when it is not a number"""
    out = []
    for w in re.findall(r"[A-Za-z]+|\d+", text):
        if w.isdigit():
            out.append(w)
        elif w.lower() in DIGIT_WORDS:
            out.append(DIGIT_WORDS[w.lower()])
        else:
            return None
    s = "".join(out)
    return s if len(s) >= 10 else None


def say_number(num: str) -> str:
    """+919000012345 as digits a voice reads one by one"""
    return " ".join(re.sub(r"\D", "", num))
