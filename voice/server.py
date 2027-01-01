#!/usr/bin/env python3
"""Voice assistant for a hassmic Echo, without Home Assistant.

This file starts it (`python server.py <echo-ip> ...`) and keeps the old names (`import server`) for the tests and the
tools.  The code is in core/ (the Wyoming link, a request's turn, the Brain, start-up) and productivity/ (timers, alarms).
"""

# What the old module imported stays importable from it: `server.np`, `server.ring_request`...
import argparse, asyncio, io, json, logging, os, re, time, wave
from datetime import datetime, timedelta
import numpy as np
import httpx

from http.server import BaseHTTPRequestHandler

from wyoming.client import AsyncTcpClient
from wyoming.event import Event
from wyoming.info import Describe, Info
from wyoming.satellite import RunSatellite
from wyoming.asr import Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.pipeline import RunPipeline
from wyoming.snd import Played

from voice.live import live_phrase
from productivity.quicktask import answer as quick_answer, quick_task_request, talk_phrase
from voice.live_echo import LiveHost
from phone import PhoneHost
from agents.meeting import MeetingRecorder, meeting_phrase
from productivity.notes import Notes
from voice import heardfix
from memory.store import Store
from productivity.alarms import Alarms, voice as alarm_voice
from productivity.tasks import Tasks
from memory.recall import Recall
from productivity.planner import Planner
from integrations.bluetooth import COMMANDS as BT_COMMANDS, Bluetooth, bt_request
from voice.wakeword import WakeWords, change_request as wake_change, list_request as wake_list
from integrations.ring import Ring, ring_request
from voice.live_groq import GroqServices
from memory.facts import Memory

import modshim

from core.brain import Brain  # noqa: F401
from core.clock import keep_time, posix_tz  # noqa: F401
from core.config import (  # noqa: F401
    FLOOR_FACTOR,
    FRAME_BYTES,
    FRAME_MS,
    HANGOVER_MS,
    HISTORY_IDLE_S,
    HISTORY_TURNS,
    ISOLATED_MIN_SPEECH_RMS,
    MAX_TURN_S,
    MIN_SPEECH_MS,
    MIN_SPEECH_RMS,
    NO_SPEECH_S,
    PLAY_REPLY_RE,
    RATE,
    SPEECH_FRAMES,
    SYSTEM_PROMPT,
    WIDTH,
)
from core.control import Control  # noqa: F401
from core.actions import play_song  # noqa: F401
from core.handle import handle  # noqa: F401
from core.keypool import KeyPool  # noqa: F401
from core.link import PONG_S, QUIET_S, heartbeat, session  # noqa: F401
from core.main import main  # noqa: F401
from core.music_words import (  # noqa: F401
    DOWN_RE,
    MUSIC_FILLER,
    NEXT_RE,
    NOWPLAYING_RE,
    PAUSE_RE,
    PLAY_WORDS,
    POLITE,
    PREV_RE,
    RADIO_OFF_RE,
    RADIO_ON_RE,
    RESUME_RE,
    STOP_RE,
    TRAILING,
    UP_RE,
    VOLUME_RE,
    VOLUME_WORDS,
    VOL_NUM_RE,
    music_request,
    volume_request,
)
from core.reply import send_reply, speak_plain  # noqa: F401
from core.serve import _serve  # noqa: F401
from core.sounds import SOUND_AGAIN_S, SOUND_WORDS, _sound_said, sound_heard  # noqa: F401
from core.turn import Turn  # noqa: F401
from productivity.alarm_ring import (  # noqa: F401
    alarm_round,
    alarm_words,
    music_hold,
    music_release,
    ring_alarm,
    stop_alarm,
)
from productivity.alarm_tone import (  # noqa: F401
    ALARM_LEAD_S,
    ALARM_QUIET_STOP_RE,
    ALARM_STOP_RE,
    ALARM_STOP_WORDS_S,
    ALARM_TONE,
    ALARM_TONE_FALLBACK,
    SNOOZE_RE,
    SOUNDS_DIR,
    alarm_tone,
)
from productivity.alarm_volume import AlarmVolume  # noqa: F401
from productivity.announce import announce, timer_done  # noqa: F401
from productivity.timer_words import (  # noqa: F401
    UNITS,
    WORD_NUM,
    parse_clock,
    parse_duration,
    say_duration,
    spoken_number,
    timer_request,
)
from productivity.timers import Timers, beeps  # noqa: F401

modshim.link(
    __name__,
    "core.config",
    "core.keypool",
    "core.turn",
    "core.speech",
    "core.brain",
    "core.music_words",
    "core.sounds",
    "core.reply",
    "core.clock",
    "core.link",
    "core.serve",
    "core.actions",
    "core.handle",
    "core.control",
    "core.cli",
    "core.main",
    "productivity.timer_words",
    "productivity.timers",
    "productivity.alarm_tone",
    "productivity.alarm_volume",
    "productivity.alarm_ring",
    "productivity.announce",
)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
