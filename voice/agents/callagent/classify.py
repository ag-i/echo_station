"""The person's answer to "are you free for two minutes?": yes, a greeting, or something else."""
import re

from agents.callagent.config import (AFFIRM, AFFIRM_CORE, BUSY_RE, GREET, HOLD_RE, ID_RE, NEGATIVE, REFUSE_RE, WRONG_RE,
                                     WRONG_STRONG_RE)


def classify(text: str) -> str:
    """The person's answer to "are you free for two minutes?": yes (give the message), greet (a hello, ask again), other
    (a question, a no, anything the model should handle)"""
    toks = re.findall(r"[\w']+", text.lower())
    if not toks or len(toks) > 8:
        return "other"
    if any(t in NEGATIVE for t in toks):
        # "yes, who is this?" / "who is this?" / "what happened?": the message begins with who is calling and for whom, and
        # it is what they want to hear, unless they also say they are busy
        if ID_RE.search(text) and not BUSY_RE.search(text) and not WRONG_RE.search(text) and not REFUSE_RE.search(text):
            return "yes"
        return "other"
    if any(t in AFFIRM_CORE for t in toks) and all(t in AFFIRM for t in toks):
        return "yes"
    if all(t in GREET for t in toks):
        return "greet"
    return "other"


def before_message(text: str, questions: bool = False) -> str:
    """What to do with what the person said before the message was given (the opening asked whether they are free).

    The people called are the user's saved contacts, and on the phone they say anything at all ("Yes baby.", "What, me,
    Daddy?", "Haan bolo", a garbled line): so whatever they say gets the message (it begins with who is calling and for
    whom, which answers "who is this?" too), except for:
      "model"  they refuse ("stop calling"), say outright it is a wrong number, or are busy when there are questions to
               ask: the model answers and may end the call (it needs their words as evidence, respond._tool);
      "quick"  they are busy: a plain message is still given, short, and the call ends (2026-12-09: "don't cut the call
               until the request is processed");
      "wait"   "hold on", "one second": they are getting somewhere to talk; the message waits for their next words;
      "hello"  only a greeting: they did not hear the opening (ask again, once);
      "deliver" anything else."""
    t = (text or "").strip()
    if REFUSE_RE.search(t) or WRONG_STRONG_RE.search(t):
        return "model"
    if HOLD_RE.search(t) and len(t.split()) <= 8:
        return "wait"
    if BUSY_RE.search(t):
        return "model" if questions else "quick"
    toks = re.findall(r"[\w']+", t.lower())
    if toks and all(x in GREET for x in toks) and not ID_RE.search(t):
        return "hello"
    return "deliver"
