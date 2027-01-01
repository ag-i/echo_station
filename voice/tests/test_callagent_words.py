"""The call agent's words, without a call: the message carries the request, a yes with a word of address is a yes, a
recording notice is not voicemail.  .venv/bin/python tests/test_callagent_words.py"""
import os, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agents.callagent.brief import Brief, fallback_message, message_ok, message_prompt
from agents.callagent.classify import classify
from agents.callagent.config import EVIDENCE, RECORDING_RE, VOICEMAIL_RE


def ok(cond, what):
    if not cond:
        raise SystemExit(f"FAIL {what}")
    print("ok  ", what)


night = Brief("Vivek Nair", instruction="tell him good night")
ok(not message_ok("I'm an AI assistant calling for Alex Morgan. Alex Morgan says he will be late.", night),
   "the prompt's old example (2026-12-09: 'good night' came out as 'he will be late') is not said")
ok(message_ok("Alex Morgan says good night to you. Would you like to pass anything back?", night), "the real message is")
ok("good night" in fallback_message(night), "the plain version keeps the request")
ok("will be late" not in message_prompt(night), "the prompt has no sample message to copy")
meet = Brief("Rahul", instruction="ask him if he is free for the meeting tomorrow at 5")
ok(message_ok("Alex Morgan wants to know if you are free for the meeting tomorrow at 5.", meet), "a question kept")
ok(not message_ok("Alex Morgan says he will be late.", meet), "a question replaced is not")
ok(message_ok("anything at all", Brief("X", instruction="tell him")), "an empty request leaves the wording to the model")

for said, want in [("Yes baby.", "yes"), ("Haan bhai bolo", "yes"), ("yes bro go ahead", "yes"), ("Yes, who is this?", "yes"),
                   ("Yes but later", "other"), ("No baby", "other"), ("Hello?", "greet")]:
    ok(classify(said) == want, f"{said!r} is {want}")

for said in ("This call is now being recorded.", "Your call may be recorded", "this conversation will be recorded"):
    ok(RECORDING_RE.search(said) and not VOICEMAIL_RE.search(said), f"{said!r}: a recording notice, not voicemail")
ok(not EVIDENCE["voicemail"].search("This call is now being recorded."), "the model may not end on a recording notice")
ok(EVIDENCE["voicemail"].search("Please leave your message after the tone"), "a real voicemail still ends it")
print("PASS")
