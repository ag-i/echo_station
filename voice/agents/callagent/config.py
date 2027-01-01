"""Limits and outcomes of a call the assistant makes, and the words that tell how the person answered."""
import re

from voice.live import _fn


OUTCOMES = ("delivered", "not_free", "wrong_person", "refused", "voicemail", "no_response", "connected", "other")
# A call the assistant answered for the user (mode "screen"): what came of it
SCREEN_OUTCOMES = ("message", "no_message", "connected", "spam", "voicemail", "no_response", "other")
MAX_S = 240.0                             # no call goes on longer
IDLE_S = 12.0                             # quiet this long after we spoke: "are you still there?", then hang up
OPEN_DELAY_S = 0.7                        # a person who picks up says "hello?" first: let them
ROUNDS = 3
SCREEN_MAX_S = 300.0                      # a call the assistant answered: time on hold does not count
HOLD_EVERY_S = 14.0                       # a caller on hold hears that we are still checking this often
HOLD_LINES = ("Thanks for holding, I'm still checking.", "Still checking, please stay on the line.")
MAX_INTERCOMS = 2                         # times one call may ask the user over the intercom
VOICEMAIL_RE = re.compile(r"(leave (a|your) message|after the (beep|tone)|not available|not reachable|switched off|out of "
                          r"(coverage|network)|currently busy|please try again|voice ?mail|answering (machine|service)|"
                          r"record your message|subscriber)", re.I)
# The callee's own phone or network announcing that the call is recorded (common in India; #15 on 2026-12-08 hung up on
# it as voicemail): not a machine and not the person.  Ignored: the person speaks after it.
RECORDING_RE = re.compile(r"\b(this |the |your )?(call|conversation) (is|will be|may be|is now|is being|will now be)( now)?"
                          r"( being)? (recorded|monitored)\b", re.I)
BYE_FALLBACK = "Thank you for your time. Goodbye."
# Something the person says that cannot wait: the assistant puts them on hold and asks the user over the intercom at once,
# without waiting for the model to decide (a caller on 2026-12-09's wish list: "if any urgent emergent, an intercom")
EMERGENCY_RE = re.compile(r"\b(emergency|accident|ambulance|hospital|police|bleeding|unconscious|heart attack|stroke|"
                          r"(caught|on) fire|fire brigade|died|passed away|urgent(ly)?|immediately|asap|critical|"
                          r"help me|zaroori|jaldi|turant)\b", re.I)
# The person has finished (the assistant may end a call it answered): a goodbye, thanks, "that's all", a plain no or okay
CLOSE_RE = re.compile(r"\b(bye|goodbye|thank(s| you)|that'?s (all|it)|nothing( else| more)?|no|nope|ok(ay)?|alright|fine|"
                      r"sure|done|cool|great|perfect|got it|haan|theek|thik|accha|achha|chalo|shukriya|dhanyavaad|bas)\b", re.I)
# "Hold on" / "one second" before the message: they are moving somewhere to talk; the message waits for their next words
HOLD_RE = re.compile(r"^\W*(?:\w+\W+){0,2}?(hold on|hang on|wait|one (sec|second|minute|moment)|just a (sec|second|minute|moment)|"
                     r"give me a (sec|second|minute|moment)|ek (minute|second|min)|ruko|rukiye)\b", re.I)

_SUMMARY = ("short: what the person said back, in their words as they confirmed it, without 'they said' in front (questions "
            "they asked, when to call back, anything for "
            "the owner); if you asked them questions, every question with its answer ('Q: ... A: ...'); 'nothing' if they "
            "said nothing")
# Before the message is delivered the model may only end the call for a reason that stops it (it does not decide when the
# message is given: the code does, once the person agrees); afterwards it may end it as delivered
FINISH_EARLY = _fn("finish_call", "End the call WITHOUT giving the message, because it cannot go on. Call it right after "
                                  "your goodbye, in the same turn.",
                   outcome="not_free (busy, wants a call later), wrong_person, refused (asks not to be called), voicemail "
                           "(a machine or recording), no_response (silence), or other", summary=_SUMMARY)
FINISH = _fn("finish_call", "End the call. Call it right after your goodbye (in the same turn), once you have heard the "
                            "person's reply to the message, or when the call cannot go on.",
             outcome="delivered, not_free (busy, wants a call later), wrong_person, refused (asks not to be called), "
                     "voicemail (a machine or recording), no_response (silence), or other", summary=_SUMMARY)

AFFIRM = {"yes", "yeah", "yep", "yup", "yea", "sure", "okay", "ok", "alright", "fine", "haan", "han", "ha", "ji", "go", "ahead",
          "shoot", "tell", "me", "speak", "please", "of", "course", "free", "i'm", "im", "i", "am", "have", "time", "two", "2",
          "minutes", "minute", "for", "you", "now", "can", "talk", "yes,", "sir", "madam", "bolo", "boliye", "go on", "on", "it",
          "is", "that", "right", "correct", "speaking", "this",
          # how people address a caller they know ("Yes baby." on 2026-12-09 was asked twice whether he was free)
          "baby", "babe", "bro", "brother", "bhai", "bhaiya", "dear", "buddy", "boss", "yaar", "beta", "didi", "dude", "man",
          "darling", "jaan", "sis", "sister", "uncle", "aunty", "ma'am", "mam", "sure,", "haan,", "ji,"}
AFFIRM_CORE = {"yes", "yeah", "yep", "yup", "yea", "sure", "okay", "ok", "alright", "fine", "haan", "han", "ji", "ahead", "shoot",
               "free", "bolo", "boliye", "go", "speaking"}
GREET = {"hello", "hi", "hey", "hallo", "hullo", "namaste", "namaskar", "good", "morning", "afternoon", "evening", "who", "is", "this"}
NEGATIVE = {"no", "not", "busy", "later", "can't", "cant", "cannot", "don't", "dont", "wrong", "meeting", "driving", "nahi", "nahin", "who",
            "what", "why", "which", "sorry", "call", "back", "tomorrow", "minute?"}


INTERCOM = _fn("intercom", "Put the caller on hold and ask the owner over the intercom (the speaker in his room) whether he "
                           "will take the call now. Use it when the matter is urgent or an emergency, or when they insist on "
                           "talking to him themselves. In the same turn, first tell them to hold on while you check.",
               caller="who is calling, as they said: name, and relation or company if they said it",
               reason="what it is about and why it cannot wait, in one short sentence for him to hear")
FINISH_SCREEN = _fn("finish_call", "End the call you answered for the owner. Call it right after your goodbye (in the same "
                                   "turn), once they have nothing more to say.",
                    outcome="message (they left a message or a question for him), no_message (nothing to pass on), spam "
                            "(sales, a robot, a scam), voicemail, no_response (silence), or other",
                    caller="who called, as they said: name, and relation or company if they said it; 'unknown' if they did not say",
                    summary="their message or what they wanted, in their words, short, for the owner; 'nothing' if none")


# What the person has to have said before the model may end the call without giving the message: on 2026-11-27 it answered
# "Yes, who is this?" with finish_call(wrong_person) and no word at all, twice
BUSY_RE = re.compile(r"\b(busy|later|not free|can'?t talk|cannot talk|can'?t speak|no time|in a meeting|driving|call (me )?back|"
                     r"not now|not a good time|tomorrow|nahi|abhi nahi|baad mein)\b|^\W*no\W*$", re.I)
WRONG_RE = re.compile(r"\b(wrong (number|person)|not (him|her|me|the person)|don'?t know (him|her|you|any)|no one (by|named|here)|"
                      r"nobody|there is no|isn'?t here|no such|galat number)\b", re.I)
REFUSE_RE = re.compile(r"\b(stop calling|don'?t call|do not call|not interested|leave me alone|harass|report you|never call|"
                       r"block|mat karo|tang)\b", re.I)
ID_RE = re.compile(r"\b(who('?s| is| are| am)?|what (is|was) (this|it|that) (about|regarding)|what happened|what do you want|"
                   r"what'?s (this|it) about|why (are you )?call(ing)?|kaun|kya hua|kya baat|kisne)\b", re.I)
# Before the message only an outright wrong number stops it: the people called are the user's own saved contacts
# ("trust the person", 2026-12-09), so "who is this?", "not him?" and the like are answered by the message itself
WRONG_STRONG_RE = re.compile(r"\b(wrong (number|person)|galat number|no (one|body) (by|named|called)|there is no(body| one) "
                             r"(by|named|called|here)|no such (person|name))\b", re.I)
EVIDENCE = {"not_free": BUSY_RE, "wrong_person": WRONG_RE, "refused": REFUSE_RE, "voicemail": VOICEMAIL_RE}

# Talking over the assistant (2026-12-09: "it can work as calling and interruptible").  The voice is held at once; this much
# speech and it is dropped (they are saying something); less, and it goes on where it stopped ("mm-hmm", a cough).  A short
# one that is then heard as more than a backchannel ("no", "wait") stops it after all.
BARGE_COMMIT_MS = 500
BACKCHANNEL_RE = re.compile(r"^\W*(ok(ay)?|ok(ay)? ok(ay)?|yes|yeah|yep|ya+|yup|hm+|mm+|m+[- ]?hm+|uh[- ]huh|right|sure|"
                            r"alright|all right|i see|got it|fine|(haa*n|han|ha|ji)( (ji|haa*n|han))?|acc?h+a+|theek( hai)?|thik( hai)?|"
                            r"हाँ|हां|जी|अच्छा|ठीक है)\W*$", re.I)
# The model saying it fetches the user without calling the intercom (gemma4 does, about one answer in four, 2026-12-09):
# on a call answered for him the intercom is started for it, or the caller would hold for nothing
FETCH_RE = re.compile(r"\b(connect(ing)? you|put(ting)? you through|patch(ing)? you|get(ting)? \w+ (for you|on the (line|phone)|"
                      r"right away|immediately|now)|let me get \w+|(check|see)(ing)? if \w+ (is available|is free|can (talk|take|"
                      r"come))|ask(ing)? \w+ (now|right away|immediately))\b", re.I)
