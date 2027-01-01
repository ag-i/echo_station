"""The assistant on the telephone: a call it makes for the user (to deliver a message) or takes when someone calls back.

Nothing here touches the network or Asterisk: the agent is given `services` (speech to text, language model, voice, as
live mode's) and a coroutine that sends audio, is fed the other person's voice with on_mic(), and run() returns what came
of the call.  phone.py puts it on an AudioSocket line (8 kHz there, 16 kHz in, 24 kHz out).

What it does, in order, as the user asked: greets the person by first name and asks whether they have two minutes; if so,
says it is an AI assistant calling on behalf of the user (the owner) and gives the message; listens to what they say back;
thanks them, says goodbye and ends, with the outcome and a short account of what they said.  It is honest about being an
AI whenever it is asked, makes no promises or commitments for the owner, and hangs up on a refusal.

Tests: tests/test_callagent.py (fake services, a scripted caller).

The code is in agents/callagent/ (this file keeps the old name: `import callagent`).
"""

# What the old module imported stays importable from it: `server.np`, `server.ring_request`...
import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field

from voice.live import FRAME_MS, OUT_RATE, JUNK, PAUSE_RE, Playout, Splitter, Vad, _fn, _norm

import modshim

from agents.callagent.agent import CallAgent  # noqa: F401
from agents.callagent.brief import (  # noqa: F401
    Brief,
    fallback_message,
    message_prompt,
    opening,
    report,
    system_prompt,
)
from agents.callagent.classify import before_message, classify  # noqa: F401
from agents.callagent.config import (  # noqa: F401
    AFFIRM,
    AFFIRM_CORE,
    BUSY_RE,
    BYE_FALLBACK,
    EVIDENCE,
    FINISH,
    FINISH_EARLY,
    GREET,
    IDLE_S,
    ID_RE,
    MAX_S,
    NEGATIVE,
    OPEN_DELAY_S,
    OUTCOMES,
    REFUSE_RE,
    ROUNDS,
    VOICEMAIL_RE,
    WRONG_RE,
    _SUMMARY,
)

modshim.link(
    __name__,
    "agents.callagent.config",
    "agents.callagent.classify",
    "agents.callagent.brief",
    "agents.callagent.dialogue",
    "agents.callagent.respond",
    "agents.callagent.agent",
)
