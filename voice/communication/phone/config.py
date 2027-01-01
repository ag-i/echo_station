"""AudioSocket's message kinds and sample rates, the waits and limits of a call, and the words that answer, decline or end one."""
import re


# AudioSocket (Asterisk res_audiosocket): 1 byte kind, 2 bytes big-endian length, payload
AS_HANGUP, AS_UUID, AS_DTMF, AS_AUDIO, AS_ERROR = 0x00, 0x01, 0x03, 0x10, 0xFF
AS_RATES = {0x10: 8000, 0x11: 12000, 0x12: 16000, 0x13: 24000, 0x14: 32000, 0x15: 44100, 0x16: 48000}
ECHO_RATE = 16000                         # the Echo's microphone, and what its stream is opened at
FRAME_MS = 20
UUID_WAIT_S = 5.0                         # a connection that names no call by then is not Asterisk's
AI_MIN_GAP_S = 60.0                       # a message is not tried again sooner than this
AI_MAX_ATTEMPTS = 5
SOCKET_WAIT_S = 8.0                       # after we let the dialplan answer: how long its AudioSocket may take to connect
RESTART_WAIT_S = 2.0                      # the run hassmic begins by itself after a button's audio-stop
RUN_WAIT_S = 6.0                         # how long a run-pipeline we asked for may take to begin on the Echo
MIC_WAIT_S = 4.0                          # no microphone after the stream opened: hassmic lacks -D
MIC_GAP_S = 5.0                           # the microphone stopped mid-call
BUF_MAX_S = 0.6                           # more far-end audio than this waiting for the Echo is old: drop the oldest
AMI_TIMEOUT_S = 6.0
STOP_MAX_WORDS = 6                        # a spoken command after the wake word is short

UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
ANSWER_RE = re.compile(r"\b(answer|pick (it |that |the call )?up|accept|take (it|the call)|yes)\b", re.I)
DECLINE_RE = re.compile(r"\b(decline|reject|ignore|dismiss|not now|don'?t answer|no)\b", re.I)
HANGUP_RE = re.compile(r"\b(hang ?up|end (the |this )?call|disconnect|that'?s all|goodbye|bye)\b", re.I)

# --- the intercom: asking the user on the Echo about a call the assistant is on (intercom.py) ---------------------------
IC_LISTEN_S = 12.0                        # how long it waits for the user's answer before asking again (once)
IC_MAX_S = 80.0                           # the longest a caller holds for it
IC_BUSY_WAIT_S = 8.0                      # a request of the user's own going on the Echo: wait this long for it to end
IC_WAKE_RE = re.compile(r"^\W*(?:hey\W+|ok(?:ay)?\W+)?(?:alexa|echo|computer|amazon|jarvis)\b\W*", re.I)
# what the user answers over the intercom (the call is the subject, so plain words are enough)
IC_TELL_RE = re.compile(r"\b(?:tell|say to|inform|ask|let)\s+(?:him|her|them|the caller|\w+)\b(?!\s+(?:talk|speak))\W*(?:that\s+|know\s+(?:that\s+)?)?\w", re.I)
IC_ASK_TEXT_RE = re.compile(r"\b(?:give|pass|send)\s+(?:him|her|them|the caller)?\s*(?:a|the|my)\s+message\b|\bmessage (?:for|to) (?:him|her|them)\b", re.I)
IC_CONNECT_RE = re.compile(r"\b(put (?:\w+\s+){0,3}through|connect|patch|i'?ll (?:talk|take|speak|answer)|let me (?:talk|speak)|"
                           r"(?:give|pass|hand) me (?:the )?(?:call|phone)|take (?:the|that|this|his|her|their) call|answer (?:it|the call)|"
                           r"pick (?:it )?up|baat (?:karta|karunga|karungi|karti|kara)|de do)\b", re.I)
IC_DECLINE_RE = re.compile(r"\b(no|nope|not now|nahi|nahin|busy|decline|reject|can'?t|cannot|later|take a message|don'?t|"
                           r"not available|ignore|baad mein|abhi nahi)\b", re.I)
IC_YES_RE = re.compile(r"\b(yes|yeah|yep|yup|sure|ok(?:ay)?|haan|han|ha|ji|go ahead|why not|alright|fine|of course)\b", re.I)
IC_WHO_RE = re.compile(r"\b(who(?:'?s| is)? (?:it|this|that|calling)|what (?:does|do) (?:he|she|they) want|what(?:'?s| is) (?:it|this|that) about|"
                       r"what happened|kaun|kya (?:hua|chahiye|baat))\b", re.I)
# what the user says to the Echo, in a request of his own, about a call the assistant is on: it has to name the call
SAY_CONNECT_RE = re.compile(r"\b(put (?:him|her|them|it|the call|the caller|\w+) through|connect (?:me|the call|the caller|him|her|them|it)\b|"
                            r"patch (?:me|it|him|her|them|the call)|(?:take|answer|pick up) (?:the|that|this) call|"
                            r"i'?ll (?:take|answer) (?:it|the call)|let me (?:talk|speak) to (?:him|her|them|the caller))", re.I)
SAY_TELL_RE = re.compile(r"\b(?:tell|say to|inform|let) (?:the caller|him|her|them)\b(?:\s+know)?\W+\w", re.I)
SAY_DECLINE_RE = re.compile(r"\b(i'?m (?:busy|not available)|i can'?t (?:talk|take (?:it|the call))|take a message)\b", re.I)
SAY_WHO_RE = re.compile(r"\b(who(?:'?s| is) (?:calling|on the (?:phone|line|call))|who (?:is it|called)|what does (?:he|she|the caller|they) want|"
                        r"what(?:'?s| is) the call about|what are they saying)\b", re.I)
SAY_HANGUP_RE = re.compile(r"\b(hang up|end (?:the|this) call|disconnect (?:the|this) call|cut the call)\b", re.I)
