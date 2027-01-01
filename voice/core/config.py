"""What the Echo sends, the voice detector's thresholds, the conversation kept for the language model, and its prompt."""
import re


RATE, WIDTH = 16000, 2                    # what the Echo sends (proto_wyoming.c)
FRAME_MS = 20
FRAME_BYTES = RATE * WIDTH * FRAME_MS // 1000

# VAD, on the stream hassmic has already run through Amazon's front end and its own AGC.  Every run
# opens with 800 ms of digital silence (main.c lead_in, issue #80), so silence before speech is
# normal and must not end the turn.
MIN_SPEECH_RMS = 250                      # absolute floor, out of 32768
FLOOR_FACTOR = 4.0                        # ... or this much over the quietest frame seen
ISOLATED_MIN_SPEECH_RMS = 100             # with --isolate: the noise is gone, and some of the speech's level with it
SPEECH_FRAMES = 3                         # frames over the threshold before we call it speech
MIN_SPEECH_MS = 300                       # speech in total before silence may end the turn: the Echo's own
                                          # wake sound is in the mic stream (earsup is off by default) and a
                                          # ~150 ms beep used to end the turn before the person had started
HANGOVER_MS = 900                         # silence after speech that ends the turn
NO_SPEECH_S = 5.0                         # nothing said at all: give up (lead-in included)
MAX_TURN_S = 20.0
HISTORY_TURNS = 6                         # conversation kept for the LLM
HISTORY_IDLE_S = 300


SYSTEM_PROMPT = (
    "You are a voice assistant in a smart speaker. The user speaks to you and hears your answer read "
    "aloud, so answer in one or two short spoken sentences, under 40 words. No markdown, no lists, no "
    "emoji, no stage directions. If you do not know something, say so briefly. You cannot set timers or "
    "control anything in the house yourself: never claim that you have done so. What you hear comes from "
    "speech recognition, which often drops or mishears the word \"play\" (as \"please\", \"the\", \"this is\"). "
    "If the user seems to be asking for a song, an artist or some music, reply with exactly one line: "
    "PLAY: <the song and artist as they said it> and nothing else, for example PLAY: set fire to the rain."
)
PLAY_REPLY_RE = re.compile(r"^\s*PLAY:\s*(.+?)\s*$", re.I | re.S)
