"""Phone calls on the Echo: Asterisk's AudioSocket on one side, the Echo's held-open Wyoming stream on the other.

    the carrier <-> Asterisk (PJSIP) <-> AudioSocket (TCP, 8 kHz s16le, 20 ms frames) <-> PhoneHost <-> the Echo (16 kHz)

Incoming: the dialplan answers and runs AudioSocket(<uuid>,<this PC>:4010).  The Echo rings (a tone and the caller's
number said), the caller hears a ringback tone, and the action button or "<wake word>, answer" picks up; "decline" or an
unanswered ring hangs up.  Outgoing: "call mom" / "call 98xxxxxxxx" / POST /phone/call asks Asterisk over AMI to
originate the call with Application=AudioSocket, so the audio comes back to this PC once the callee answers.

The Echo's side is the one live mode and meeting mode use (voice/live_echo.py, agents/meeting.py): one audio stream held open for the
whole call and fed digital silence at real time by live.Playout, the microphone flowing in meanwhile (hassmic -D).
Under -D the wake word and the action button arrive as events (hassmic-wake, hassmic-button), which is how a call is
answered and ended by hand.

Setup and the dialplan: PHONE.md.

The code is in communication/phone/ (this file keeps the old name: `import phone`).
"""

# What the old module imported stays importable from it: `server.np`, `server.ring_request`...
import asyncio
import collections
import contextlib
import difflib
import json
import logging
import math
import os
import re
import time
import uuid as uuidlib

import numpy as np
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.pipeline import PipelineStage, RunPipeline

from callagent import Brief, CallAgent
from elevenlabs import VoiceOverride
from callagent import report as ai_report
from voice.live import OUT_RATE, Playout, resample

import modshim

from communication.phone.ami import Ami, ami_read  # noqa: F401
from communication.phone.audio import GATE, Agc, down, frame, read_frame, ring_cadence, to_line, tone  # noqa: F401
from communication.phone.call import Call  # noqa: F401
from communication.phone.config import (  # noqa: F401
    AI_MAX_ATTEMPTS,
    AI_MIN_GAP_S,
    AMI_TIMEOUT_S,
    ANSWER_RE,
    AS_AUDIO,
    AS_DTMF,
    AS_ERROR,
    AS_HANGUP,
    AS_RATES,
    AS_UUID,
    BUF_MAX_S,
    DECLINE_RE,
    ECHO_RATE,
    FRAME_MS,
    HANGUP_RE,
    MIC_GAP_S,
    MIC_WAIT_S,
    RESTART_WAIT_S,
    RUN_WAIT_S,
    SOCKET_WAIT_S,
    STOP_MAX_WORDS,
    UUID_RE,
    UUID_WAIT_S,
)
from communication.phone.host import PhoneHost  # noqa: F401
from communication.phone.words import (  # noqa: F401
    AI_RE,
    CALL_RE,
    DIGIT_WORDS,
    EXPLICIT_RE,
    INSTR,
    LEAD,
    NOT_NAMES,
    TAIL_RE,
    clean_name,
    normalize_number,
    say_number,
    spoken_digits,
)

modshim.link(
    __name__,
    "communication.phone.config",
    "communication.phone.words",
    "communication.phone.audio",
    "communication.phone.ami",
    "communication.phone.call",
    "communication.phone.contacts",
    "communication.phone.incoming",
    "communication.phone.echo_stream",
    "communication.phone.dial",
    "communication.phone.ai_calls",
    "communication.phone.intercom",
    "communication.phone.call_audio",
    "communication.phone.events",
    "communication.phone.host",
)
