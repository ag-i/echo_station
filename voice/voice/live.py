"""Live mode: one open conversation with the Echo, listening all the time, answering at once, searching without
going quiet, remembering across days.  Nothing here touches the network or the Echo directly: the session is given
`services` (speech to text, language model, voice, search, summaries) and two coroutines that send audio and end the
run, so the same code runs against Groq on the Echo and against fakes in tests (tests/test_live.py).

How it fits the Echo (hassmic -D, Wyoming):
  * The Echo's run stays in SPEAKING for the whole session: one audio stream, held open, which also keeps the
    microphone flowing (-D) and keeps hassmic's 30 s pipeline timeout (LISTENING/THINKING only) away.  Playout sends
    that stream at a steady real-time rate: speech when there is some, digital silence between.
  * Sending only ~120 ms ahead of what plays is what makes barge-in work: a Wyoming client cannot flush the Echo's
    playback queue (audio-stop waits behind whatever is queued), so the queue must never be long.  The user's voice
    cuts the reply by emptying this buffer, and what is left to play is a tenth of a second.
  * The Echo's own echo canceller keeps the reply mostly out of the microphone; what is left is far below a person
    talking over it (docs: PLAN.md, "Duplex over Wyoming"), so while we play the VAD wants a much louder, longer sound.
"""
import asyncio
import collections
import json
import logging
import random
import re
import time
from datetime import datetime
from typing import AsyncIterator, Awaitable, Callable, Protocol

import numpy as np

log = logging.getLogger("echo.live")

IN_RATE, OUT_RATE = 16000, 24000          # the Echo's microphone; what the voice is played at (Orpheus's own rate)
FRAME_MS = 20
IN_FRAME = IN_RATE * 2 * FRAME_MS // 1000

# Voice activity, on the stream hassmic has run through Amazon's front end and its own gain (core/turn.py Turn has the
# story of the first 800 ms of zeros and the wake sound).  Two sets of thresholds: while we play, only a person
# talking over the reply may count (radar: echo leftovers p95 0.011-0.032 of full scale = 360-1050 rms; barge-in
# peaks 0.07-0.33 = 2300-10800).
MIN_SPEECH_RMS = 250
FLOOR_FACTOR = 4.0
SPEECH_FRAMES = 3
BARGE_RMS = 1800
BARGE_FRAMES = 8                          # 160 ms of it in a row
MIN_SPEECH_MS = 300
HANGOVER_MS = 700                         # shorter than a one-shot request's: this is a conversation
MAX_UTT_S = 25.0
PRE_ROLL = 15                             # frames of audio kept from before speech was noticed (300 ms)

LEAD_S = 0.12                             # how far ahead of real time the Echo is fed
HOT_S = 0.35                              # after the last speech frame sent, the room may still echo it

SEARCH_TIMEOUT_S = 50.0                  # plain search (<=8 s) then the search AI (~25 s) when the first fails
HIST_MAX = 40
LONE_IDLE_S = 5.0                         # after a question to the house and nothing else ("what's playing?"): not a conversation
MUSIC_IDLE_S = 7.0                        # music is on and nothing of use was said this long: the Echo holds it down meanwhile
MUSIC_LOOK_S = 3.0                        # how often it is asked whether music is on
MODEL_WAIT_S = 25.0                       # the model wrote nothing this long: say so, not a minute of silence
SLOW_S = 4.0                              # the model or a command silent this long: say that it is being worked on
HELD_S = 4.0                              # words wait this long for the rest of them, then count as they are (a TV is on)
PEEK_MS = 800                             # speech needed before a look at whose voice it is (voice/speaker.py)
STRANGE = -1.0                            # a voice print score under this is somebody else, even for a second of speech
CONFIRM_S = 20.0                          # how long a yes counts, from the end of the question
SPARE_TOKENS = 500                        # of the model's context, kept for its answer and for a wrong guess of the sizes
ACKS = ("Let me check that.", "One second, checking.", "Looking that up.", "Let me look.")
BUSY = "My language model is not answering right now. Commands still work. Try again in a minute."
SLOW = ("One moment.", "Give me a second.", "Still on it.")
DEAF = "Sorry, I can't make out speech right now. The speech service is not answering."
BYES = ("Okay, bye for now.", "Alright, talk to you later.", "Okay, take care.")
ROUNDS = 4                                # model <-> tools round trips in one response, at most


# --- phrases -----------------------------------------------------------------------------------------------------
LIVE_RE = re.compile(r"\b(live mode|go live|start live|live conversation|let'?s (talk|chat|have a (chat|conversation))|"
                     r"talk to me|start a (conversation|chat)|have a conversation)\b", re.I)
END_RE = re.compile(r"^(ok(ay)?[, ]+)?(that'?s all|that is all|that'?ll be all|goodbye|good bye|bye( bye)?|good night|"
                    r"we'?re done|i'?m done|all done|end (the )?(live )?(mode|conversation|chat)|"
                    r"(stop|exit|leave|quit) (the )?(live )?(mode|conversation|chat)|talk to you later|"
                    r"(thanks?|thank you)[, ]+(that'?s all|bye|goodbye))[ .!]*$", re.I)
STOP_RE = re.compile(r"^(stop|cancel|stop talking|that'?s enough)[ .!]*$", re.I)           # ends, unless it just cut a reply
PAUSE_RE = re.compile(r"^(wait|hold on|one (second|moment)|just a (second|moment)|quiet|be quiet|shut up|"
                      r"enough|silence|pause|hang on)[ .!]*$", re.I)                       # cuts a reply, stays live
# Learning a voice: what is asked, and the seconds of speech wanted.  Short orders and free talk, as both will come
LEARN = (("Let's learn your voice. Only you should be talking now. Say after me: play some music on the Echo.", 0.5),
         ("Good. Now say: set a timer for ten minutes.", 0.5),
         ("And from where you usually are: stop the music, and turn the volume down.", 0.8),
         ("Now just talk, as you would to a friend. What did you do today?", 2.0),
         ("Tell me about a song or a film you like.", 2.0),
         ("Last one. What are you working on these days?", 2.0))
LEARN_TRIES = 4
# The Echo's name, as speech to text writes it: said inside a session it is a call for attention, not something to answer
_NAME = r"(?:hey |ok |okay )?(?:zigg?[yi]e?|jigg?[yi]|alexa|जिगी|ज़िगी|एलेक्सा|अलेक्सा|ऐलेक्सा)(?!\w)"
NAME_RE = re.compile(rf"^(?:{_NAME}[\s,.!?।]*)+", re.I)
YES_RE = re.compile(r"^(?:(?:ok(?:ay)?|yes|yeah|yep|yup|sure|please|haan?|ji|theek hai|right|correct|absolutely|definitely|of course|"
                    r"do it|go ahead|go for it|go on|confirm(?:ed)?|start it|sounds good|that'?s right|proceed|please do)[ ,.!]*)+$", re.I)
NO_RE = re.compile(r"^(?:no|nope|nah|nahi|don'?t|do not|cancel|stop|never ?mind|not now|wait|leave it|forget it)\b", re.I)
JUNK = {"you", "uh", "um", "hmm", "mm", "mhm", "thanks for watching", "thank you for watching", "so", "the"}


# "Let's talk what to do", "what's the status", "what to do buddy", "what's pending", "plan my day": live mode about tasks
TASK_RE = re.compile(r"\b(what(?:'?s| is| are)? (?:to do|todo|pending|left|on (?:for )?today|the (?:status|plan)|my (?:tasks|plan|day))|"
                     r"what (?:do i|should i|i need to|have i got to) do|let'?s talk (?:about )?(?:what to do|tasks|my tasks|the plan)|"
                     r"plan (?:my|the) day|my (?:tasks|to-?do(?: list)?|plan for today)|to-?do list|pending (?:tasks|stuff|work)|"
                     r"(?:task|tasks) (?:mode|status)|status (?:check|update)|what'?s up today|daily (?:plan|review))\b", re.I)


def task_phrase(text: str) -> bool:
    """A short request to talk about tasks (live mode, focus on them)"""
    return len(text.split()) <= 10 and bool(TASK_RE.search(text))


def live_phrase(text: str) -> bool:
    """A short request to start live mode (a long sentence that happens to contain 'talk to me' is not one)."""
    return len(text.split()) <= 8 and bool(LIVE_RE.search(text))


def _norm(text: str) -> str:
    return re.sub(r"[^a-z' ]", "", text.lower()).strip()


# --- audio -------------------------------------------------------------------------------------------------------
def resample(pcm: bytes, src: int, dst: int) -> bytes:
    """16-bit mono, linear interpolation: enough for speech between 22.05 and 24 kHz."""
    if src == dst or not pcm:
        return pcm
    x = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
    n = int(len(x) * dst / src)
    y = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
    return np.clip(y, -32768, 32767).astype("<i2").tobytes()


class Vad:
    """Cuts the microphone stream into utterances, for a session that never stops listening.  `feed` takes what the
    Echo sent and says what happened: ("start",) when speech is certain enough to cut a reply, ("utterance", pcm)
    when the speaker has finished, ("noise",) when something loud ended without being speech."""

    def __init__(self, hangover_ms=HANGOVER_MS, min_rms=MIN_SPEECH_RMS, barge_rms=BARGE_RMS):
        self.hangover_ms, self.min_rms, self.barge_rms = hangover_ms, min_rms, barge_rms
        self.buf = bytearray()
        self.pre = collections.deque(maxlen=PRE_ROLL)
        self.floor = None
        self.utt = None
        self.run = self.speech_ms = self.silence_ms = 0

    def feed(self, audio: bytes, playing: bool) -> list[tuple]:
        out = []
        self.buf += audio
        while len(self.buf) >= IN_FRAME:
            frame = bytes(self.buf[:IN_FRAME]); del self.buf[:IN_FRAME]
            x = np.frombuffer(frame, dtype="<i2").astype(np.float32)
            rms = float(np.sqrt(np.mean(x * x)))
            if self.utt is None:
                self.pre.append(frame)
                if playing:
                    thr, need = max(self.barge_rms, (self.floor or 0) * 8), BARGE_FRAMES
                else:
                    thr, need = max(self.min_rms, (self.floor or 0) * FLOOR_FACTOR), SPEECH_FRAMES
                if rms > thr:
                    self.run += 1
                else:
                    self.run = 0
                    if not playing and rms > 1.0:                  # the lead-in's zeros teach nothing
                        self.floor = rms if self.floor is None else (
                            0.5 * self.floor + 0.5 * rms if rms < self.floor else self.floor + 0.01 * (rms - self.floor))
                if self.run >= need:
                    self.utt = bytearray(b"".join(self.pre)); self.pre.clear()
                    self.speech_ms, self.silence_ms = self.run * FRAME_MS, 0
                    out.append(("start",))
            else:
                self.utt += frame
                thr = max(self.min_rms, (self.floor or 0) * FLOOR_FACTOR)
                if rms > thr:
                    self.speech_ms += FRAME_MS; self.silence_ms = 0
                else:
                    self.silence_ms += FRAME_MS
                over = len(self.utt) > MAX_UTT_S * IN_RATE * 2
                if self.silence_ms >= self.hangover_ms or over:
                    if self.speech_ms >= MIN_SPEECH_MS:
                        out.append(("utterance", bytes(self.utt)))
                    else:
                        out.append(("noise",))
                    self.utt, self.run = None, 0
        return out


class Playout:
    """The Echo's one audio stream, fed at real-time rate: speech from `put`, digital silence otherwise."""

    def __init__(self, write: Callable[[bytes], Awaitable], rate: int = OUT_RATE):
        self.write, self.rate = write, rate
        self.fb = rate * 2 * FRAME_MS // 1000
        self.buf = bytearray()
        self.hot_until = 0.0
        self.paused = False                      # held (someone talks over it on a call): silence goes out, nothing is lost
        self.queued = 0                          # bytes of speech ever put: where a sentence ends, for what was heard
        self.played = 0                          # ... ever sent out (or dropped by clear): heard up to here
        self.on_sound: Callable[[], None] | None = None        # called once, when the next speech goes out

    def put(self, pcm: bytes) -> None:
        self.buf += pcm
        self.queued += len(pcm)

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False

    def clear(self) -> int:
        n = len(self.buf); self.buf.clear()
        self.played += n                         # never to be heard: what is put next is heard after what was sent
        return n

    def playing(self) -> bool:
        """Speech is queued here or may still be sounding in the Echo's queue and the room."""
        return bool(self.buf) or time.monotonic() < self.hot_until

    async def drain(self) -> None:
        while self.playing():
            await asyncio.sleep(0.05)

    async def run(self) -> None:
        t0, n = time.monotonic(), 0
        while True:
            due, now = t0 + n * FRAME_MS / 1000 - LEAD_S, time.monotonic()
            if now - due > 0.3:                          # the loop stalled: start the clock again, never a burst
                t0, n, due = now, 0, now - LEAD_S
            if due > now:
                await asyncio.sleep(due - now)
            if self.buf and not self.paused:
                chunk = bytes(self.buf[:self.fb]).ljust(self.fb, b"\0")
                self.played += min(self.fb, len(self.buf))
                del self.buf[:self.fb]
                self.hot_until = time.monotonic() + HOT_S
                if self.on_sound:
                    told, self.on_sound = self.on_sound, None
                    told()
            else:
                chunk = bytes(self.fb)
            await self.write(chunk)
            n += 1


# --- text ---------------------------------------------------------------------------------------------------------
SENT_END = re.compile(r"""(?<=[.!?…])["')\]]*\s+|\n+""")


def clean(text: str) -> str:
    """What may be spoken: no markdown, links or stage directions."""
    text = re.sub(r"https?://\S+|【[^】]*】", "", text)                      # links and a search tool's citation marks
    text = text.replace("\u202f", " ").replace("\u00a0", " ")
    text = re.sub(r"\[[^\]]*\]", "", text)
    text = re.sub(r"[*_#`>~|]+", "", text)
    return " ".join(text.split())


class Splitter:
    """Whole sentences out of a stream of tokens, so the voice can start on the first one while the model writes
    the second.  A short fragment waits for its neighbour; the first chunk may end at a comma once it is long."""

    def __init__(self, eager: bool = False):
        """eager (phone calls): the first chunk may end at any comma once it has a few words ("I'm sorry, ..."), so the
        voice starts on it while the model writes the rest"""
        self.buf, self.first, self.eager = "", True, eager

    def feed(self, text: str) -> list[str]:
        self.buf += text
        out, pos = [], 0
        while True:
            m = SENT_END.search(self.buf, pos)
            if m:
                s = self.buf[:m.end()]
                if len(s.strip()) < 8:
                    pos = m.end(); continue
                out.append(s); self.buf = self.buf[m.end():]; pos = 0; self.first = False
                continue
            if self.first and self.eager and (c := self.buf.find(", ", 10)) > 0 and len(self.buf[:c].split()) >= 2:
                out.append(self.buf[:c + 1]); self.buf = self.buf[c + 2:]; pos = 0; self.first = False
                continue
            if self.first and len(self.buf) > 70 and (c := self.buf.rfind(", ", 0, 90)) > 30:
                out.append(self.buf[:c + 1]); self.buf = self.buf[c + 2:]; pos = 0; self.first = False
                continue
            break
        return [c for c in (clean(s) for s in out) if c]

    def flush(self) -> list[str]:
        s, self.buf = clean(self.buf), ""
        return [s] if s else []


async def _begins(stream):
    """The model's stream, or a TimeoutError when nothing of it came for MODEL_WAIT_S"""
    it = stream.__aiter__()
    try:
        yield await asyncio.wait_for(it.__anext__(), MODEL_WAIT_S)
    except StopAsyncIteration:
        return
    async for x in it:
        yield x


# --- the model's tools -------------------------------------------------------------------------------------------
def _fn(name, description, **props):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": {k: {"type": "string", "description": d}
                                                        for k, d in props.items()},
                       "required": list(props)}}}


TOOLS = [
    _fn("search", "Look something up on the web: news, facts, prices, scores, weather, anything you are not sure of "
                  "or that may have changed. It runs in the background. Say a few words first, like 'Let me check', "
                  "and keep talking: the answer arrives later as a message starting with [search result].",
        query="what to search for, in plain words"),
    _fn("remember", "Keep a lasting fact about the user (name, family, pets, preferences, routines, plans, anything "
                    "they ask you to remember). One short sentence, written so it makes sense alone.",
        fact="the fact"),
    _fn("recall", "Search your memory of past conversations and facts, when the user asks about something they told "
                  "you earlier and it is not in what you already know.", query="words the user would have used"),
    _fn("forget", "Forget a remembered fact the user asks you to drop.", about="words from the fact"),
    _fn("end_conversation", "End live mode, after a short goodbye. Use when the user is done."),
]

CONTROL_TOOL = _fn(
    "control", "Do something on the speaker or in the house. Give one short plain command, like: 'play Kesariya', 'pause the "
               "music', 'next song', 'volume 4', 'set a timer for 10 minutes', 'cancel the timer', 'set an alarm for 6:30 am', "
               "'what song is this', 'is the power on', 'room temperature', 'ring light blue', 'start meeting recording'. "
               "Call it once for each thing they ask for. It answers with what was done.",
    command="the command, in English")


def _fn_opt(name, description, required, **props):
    f = _fn(name, description, **props)
    f["function"]["parameters"]["required"] = list(required)
    return f


TASK_TOOLS = [
    _fn_opt("add_task", "Add something the user needs to do to their to-do list. Use their words, short. Give due only "
                        "when they say a day, time only when they say a time.", ["text"],
            text="the task, short, e.g. 'Call Sam about the budget'",
            due="the day: YYYY-MM-DD, or today / tomorrow / friday / next week", time="the time, e.g. 16:00 or 4 pm",
            priority="high, normal or low", person="the person it is with or for, if any"),
    _fn("list_tasks", "The user's tasks, to answer what is pending, today, tomorrow and so on.",
        which="today (also pending), tomorrow, week, overdue, done_today or all"),
    _fn("complete_task", "Mark a task done when the user says they did it.", which="the user's words for the task, or its id"),
    _fn_opt("update_task", "Change a task: move it to another day, set a time, change its words or priority.", ["which"],
            which="the user's words for the task, or its id", due="the new day", time="the new time",
            text="new words", priority="high, normal or low"),
    _fn("drop_task", "Remove a task the user no longer needs to do.", which="the user's words for the task, or its id"),
    _fn_opt("add_note", "Keep a note the user dictates (an idea, a detail, something to keep), not a task.", ["text"],
            text="the note", about="what or who it is about, if said"),
]

TASK_NAMES = {f["function"]["name"] for f in TASK_TOOLS}
TASK_GUIDE = ("You also keep their to-do list. When they mention something they need to do, call add_task, with due and "
              "time when they say them. When they say something is done, call complete_task with their words; to move "
              "it, update_task. When a tool says several tasks match, ask which one. Never read out the ids in "
              "brackets. Confirm changes in a few words, e.g. 'Added.' or 'Done, two left.'\n")
FOCUS = {
    "tasks": ("This conversation is about their tasks for today. Go through them with them, one thing at a time; ask "
              "what is next when one is settled. Keep it brisk.\n"),
    "review": ("It is the end of their day. Ask about each of today's open tasks in turn, one at a time: done, move to "
               "another day, or drop. When all are settled, sum up in one sentence, say good night and call "
               "end_conversation.\n"),
}


def system_prompt(name: str, profile: str, tasks: str = "", focus: str | None = None, control: bool = False) -> str:
    now = datetime.now().strftime("%A %d %B %Y, %H:%M")
    return (
        f"You are {name}, the user's personal voice assistant, in a live spoken conversation through a speaker. "
        "They hear your words read aloud, so: one or two short, simple sentences, under 30 words, plain everyday "
        "words. No markdown, lists, emoji or links. Never read out a URL. Be warm and direct, like a friend who is "
        "good at their job.\n"
        "Never leave them in silence while you work. For anything you are not sure of or that may have changed "
        "(news, prices, scores, weather, facts), first say a few words such as 'Let me check that', and call "
        "search in the same turn; then carry on talking if they speak. The answer arrives as a message starting "
        "with [search result]: give it in a sentence or two, the answer first, and do not search for it again. If "
        "they have moved on and it no longer matters, say nothing about it.\n"
        "You remember them across days. When they tell you something lasting about themselves, people they know, "
        "likes, routines or plans, or ask you to remember something, call remember at once and confirm in two or "
        "three words. Use recall only when they ask about something from before that is not listed below.\n"
        "When they say they are done, say a short goodbye and call end_conversation.\n"
        + ("You can play and control music, set the volume, timers and alarms, record a meeting, and read the power and "
           "temperature, all with control. When they want one of these, or complain of something it can fix (too loud, a "
           "bad song), call control at once and write nothing with it: its answer is read out to them. Never offer, promise "
           "or guess a result instead of calling it. You cannot make phone calls here.\n"
           if control else "You cannot control devices, play music or set timers in this mode; say so if asked.\n")
        + (TASK_GUIDE if tasks else "") + FOCUS.get(focus or "", "") +
        f"Right now it is {now}.\n" + (profile + "\n" if profile else "") + (tasks + "\n" if tasks else "")
    )


def tokens(text: str) -> int:
    """About how many of the model's tokens a text is: four English letters each, fewer of any other script"""
    other = sum(1 for c in text if ord(c) > 127)
    return (len(text) - other) // 4 + other // 2 + 1


def fit(system: str, hist: list[dict], tools: list[dict], context: int | None) -> list[dict]:
    """The latest part of the conversation that fits the model's context with the instructions and the tools.  Ollama cuts
    what does not fit without a word, and the instructions are what a long talk would lose"""
    if not context:
        return list(hist)
    left = context - SPARE_TOKENS - tokens(system) - tokens(json.dumps(tools))
    n = len(hist)
    while n > 0:
        m = hist[n - 1]
        left -= tokens((m.get("content") or "") + (json.dumps(m["tool_calls"]) if m.get("tool_calls") else "")) + 6
        if left < 0 and n < len(hist):                 # the last message always goes
            break
        n -= 1
    out = hist[n:]
    while len(out) > 1 and out[0]["role"] == "tool":   # its call was cut off
        out = out[1:]
    return out


# --- the services a session needs ---------------------------------------------------------------------------------
class Services(Protocol):
    async def transcribe(self, pcm16k: bytes) -> str: ...
    def llm_stream(self, messages: list[dict], tools: list[dict]) -> AsyncIterator[tuple]: ...
    """yields ("text", str) as the model writes and ("tool", {"id", "name", "arguments"}) once each call is whole"""
    async def speak(self, text: str) -> bytes: ...          # 16-bit mono PCM at OUT_RATE
    async def brief(self, query: str) -> str: ...           # a search, in one or two spoken sentences
    async def summarise(self, transcript: str) -> str: ...


_background: set[asyncio.Task] = set()


def _spawn(coro) -> asyncio.Task:
    t = asyncio.ensure_future(coro)
    _background.add(t)
    t.add_done_callback(_background.discard)
    return t


class LiveSession:
    def __init__(self, svc, mem, send_audio: Callable[[bytes], Awaitable], send_stop: Callable[[], Awaitable], *,
                 name="Echo", idle_s=30.0, mic_wait_s=4.0, tasks=None, recall=None, focus=None, command=None, sure=None,
                 mend=None, turn_model=None, voice=None, music=None):
        """command: async fn(text) -> core.actions.Said or None, the house's commands; sure: fn(text) -> bool, whether what
        was said is a command and nothing else; mend: fn(text) -> text, the recogniser's known mistakes put right;
        turn_model: voice.smart_turn.SmartTurn, or None for a fixed silence at the end of a turn; voice:
        voice.speaker.Speaker, who may be the only one listened to; music: async fn() -> bool, whether the Echo plays music"""
        from voice.turns import TurnTaker              # it takes its levels from this module
        self.command, self.sure, self.mend = command, sure or (lambda text: False), mend
        self.svc, self.mem, self.name, self.idle_s, self.mic_wait_s = svc, mem, name, idle_s, mic_wait_s
        self.tasks, self.recaller, self.focus = tasks, recall, focus          # tasks.Tasks, recall.Recall: optional
        self.send_stop = send_stop
        self.playout = Playout(send_audio)
        self.taker = TurnTaker(self._on_turn_event, self._hear, turn_model, min_rms=MIN_SPEECH_RMS, barge_rms=BARGE_RMS,
                               hangover_ms=HANGOVER_MS)
        self.voice = voice
        self.music, self.music_on = music, False
        self.useful = time.monotonic()                      # when something was last said, by them or to them, that counts
        self.hushed = False                                 # the reply being made is held back (_hush)
        self.woken = -99.0                                  # when the wake word was last heard inside the session
        self.learning: list[bytes] | None = None            # their speech so far, while a voice is being learned
        self.tries = 0
        self.peek_ms, self.strange = PEEK_MS, 0             # the next look at whose voice is talking; looks that said another's
        self.peeking: asyncio.Task | None = None
        self.held: list[str] = []                           # words of someone who went on talking: the rest is coming
        self.held_at = 0.0
        self.confirm: tuple | None = None                   # (coroutine function, until): waits for a spoken yes
        self.lone = False                                   # a command was all that was said so far
        self.saying: asyncio.Future | None = None           # the sentence being made into sound
        self.end_as = "model"                               # why it ends, when the answer under way is the last
        self.q: asyncio.Queue = asyncio.Queue()
        self.hist: list[dict] = []
        self.notes: list[tuple[str, str]] = []              # search results waiting for a quiet moment
        self.searches: set[asyncio.Task] = set()
        self.resp: asyncio.Task | None = None
        self.user_talking = False
        self.ending = False
        self.cut_at = -99.0
        self.activity = time.monotonic()
        self.mic_seen = 0.0
        self.reason = ""
        self.ep = 0
        self._ended = asyncio.Event()

    # --- from the Echo -------------------------------------------------------------------------------------------
    def on_mic(self, pcm: bytes) -> None:
        self.mic_seen = time.monotonic()
        self.taker.feed(pcm, self.playout.playing())
        t = self.taker.turn
        if t and self._guarding() and t.speech_ms() >= self.peek_ms and not (self.peeking and not self.peeking.done()):
            self.peek_ms = t.speech_ms() + 1000
            self.peeking = _spawn(self._peek(t))

    def on_wake(self) -> None:
        """The wake word, said while this is open: it cuts a reply, as their voice does, and asks for nothing by itself"""
        self.woken = time.monotonic()
        if self.playout.playing():
            self._cut()

    def _only_called(self, turn, text: str) -> bool:
        """Whether a turn was the Echo's name and nothing else.  Speech to text makes many words of it ("जी"), so one unknown
        word said while the Echo heard its wake word is that too"""
        if not NAME_RE.sub("", text).strip():
            return True
        return (len(text.split()) == 1 and turn.speech_ms() <= 900 and turn.started - 1.0 <= self.woken
                and not any(r.match(text) for r in (STOP_RE, END_RE, PAUSE_RE, YES_RE, NO_RE)) and not self.sure(text))

    async def _watch_music(self) -> None:
        while True:
            try:
                self.music_on = bool(await self.music())
            except Exception as e:
                log.debug("live: is music on? %s", e)
                self.music_on = False
            await asyncio.sleep(MUSIC_LOOK_S)

    # --- one voice only ------------------------------------------------------------------------------------------
    def _guarding(self) -> bool:
        return bool(self.voice and self.voice.guarding and self.learning is None)

    async def _peek(self, turn) -> None:
        """Whose voice is this, while it is still talking: theirs cuts a reply (nobody else's does); and once they are done,
        a TV that goes on must not keep their turn open"""
        pcm = turn.audio()
        score, _ = await asyncio.to_thread(self.voice.score, pcm[-2 * IN_RATE * 2:] if turn.theirs else pcm)
        if self.taker.turn is not turn:
            return
        if not turn.theirs:
            if score >= self.voice.MINE:
                self._theirs(turn)
            else:
                self.user_talking = False
        elif score < STRANGE:
            self.strange += 1
            if self.strange >= 2:
                self.taker.end("another voice")
        else:
            self.strange = 0

    def _theirs(self, turn) -> None:
        turn.theirs = self.user_talking = True
        self.activity = time.monotonic()
        self._hush()

    def learn(self) -> str:
        """Begin learning a voice: the first thing to ask"""
        self.learning, self.tries, self.lone = [], 0, False
        return LEARN[0][0]

    async def _learn(self, turn) -> None:
        """One answer while learning a voice"""
        try:
            text = (await turn.text()).strip()
        except Exception:
            text = ""                                           # their voice is what counts here
        self.activity = time.monotonic()
        if END_RE.match(text) or STOP_RE.match(text) or NO_RE.match(text):
            self.learning = None
            await self._say_hist("Okay. I have not changed anything."); return
        pcm, (ask, secs) = turn.audio(), LEARN[len(self.learning)]
        why = "A little more, please. " if turn.speech_ms() < secs * 1000 else ""
        if not why and len(self.learning) >= 3 and not await asyncio.to_thread(self.voice.same, self.learning, pcm):
            why = "That sounded like somebody else. Again, please. "
        if why:
            self.tries += 1
            if self.tries >= LEARN_TRIES:
                self.learning = None
                await self._say_hist("I could not learn your voice this time. Try again when it is quiet."); return
            await self._say_now(why + ask.split(". ", 1)[-1] if len(self.learning) == 0 else why + ask); return
        self.learning.append(pcm)
        if len(self.learning) < len(LEARN):
            await self._say_now(LEARN[len(self.learning)][0]); return
        samples, self.learning = self.learning, None
        await asyncio.to_thread(self.voice.learn, samples)
        log.info("live: a voice learned")
        await self._say_now("Done. I only listen to you now. To change that, say: listen to everyone.")
        self.finish("command")

    def _on_turn_event(self, ev: tuple) -> None:
        if ev[0] == "start":
            self.user_talking = True
            self.peek_ms, self.strange = PEEK_MS, 0
            if self._guarding():
                return                                          # whose voice?  _peek, or _on_turn for a short one
            self.activity = time.monotonic()
            self._hush()
        elif ev[0] == "turn":
            self.q.put_nowait(("turn", ev[1]))
        else:
            self.user_talking = False
            self.q.put_nowait(("noise",))

    async def _hear(self, pcm: bytes) -> str:
        return await self.svc.transcribe(pcm)

    def finish(self, reason: str) -> None:
        if not self._ended.is_set():
            self.reason = reason
            self._ended.set()

    # --- the session ---------------------------------------------------------------------------------------------
    async def run(self, greeting: str | None = None) -> str:
        """Until it ends; returns why: user, model, idle, no-mic, button, run, link, api."""
        self.ep = self.mem.begin()
        started = time.monotonic()
        self.mic_seen = 0.0
        play = asyncio.ensure_future(self.playout.run())
        brain = asyncio.ensure_future(self._loop(started))
        look = asyncio.ensure_future(self._watch_music()) if self.music else None
        for t, why in ((play, "link"), (brain, "error")):
            t.add_done_callback(lambda t, why=why: self._died(t, why))
        try:
            if greeting:
                await self._say_now(greeting)
            await self._ended.wait()
            if self.reason in ("user", "idle", "music", "command"):
                await self.playout.drain()                  # the goodbye is already queued: let it finish
        finally:
            self.taker.close()
            for t in (brain, play, look, self.resp, *self.searches):
                if t:
                    t.cancel()
            self.playout.clear()
            # run: a run already began under this stream, and a stop now would end that one; meeting: the recording goes on in it
            if self.reason not in ("run", "meeting"):
                try:
                    await self.send_stop()
                except Exception as e:
                    log.debug("live: stop not sent: %s", e)
            _spawn(self._summarise(self.ep))
        log.info("live: ended (%s)", self.reason or "cancelled")
        return self.reason

    def _died(self, task: asyncio.Task, why: str) -> None:
        """A task the session cannot go on without ended on its own: the Echo's link (sending), or a bug (the loop)."""
        if not task.cancelled() and task.exception():
            log.error("live: %s", task.exception(), exc_info=task.exception())
            self.finish(why)

    async def _loop(self, started: float) -> None:
        while True:
            try:
                ev = await asyncio.wait_for(self.q.get(), 0.25)
            except asyncio.TimeoutError:
                ev = None
            now = time.monotonic()
            if self.held and not ev and (now - self.held_at > HELD_S or (self._guarding() and not self.user_talking)):
                self.user_talking = False
                await self._on_text("")
            if ev:
                if ev[0] == "turn":
                    await self._on_turn(ev[1])
                elif ev[0] == "noise":
                    if self.held and not self.user_talking:
                        await self._on_text("")                 # it was not the rest of their words: go with what there is
                elif ev[0] == "note":
                    self.notes.append((ev[1], ev[2]))
            if not self.mic_seen and now - started > self.mic_wait_s:
                log.error("live: no microphone audio after %.1f s: hassmic needs -D (duplex) in its ARGS", self.mic_wait_s)
                await self._goodbye("Live mode needs the duplex option switched on in this Echo.", "no-mic"); return
            if self.hushed and not self.user_talking and not self.held and self.q.empty():
                log.info("live: that was nothing, the answer goes on")
                self._unhush()
            idle = self._idle()
            if (self.resp and not self.resp.done()) or self.playout.playing() or self.searches or self.held or self.confirm \
                    or self.learning is not None:
                self.useful = now
            if idle and self.notes:
                self._deliver_notes()
            elif idle and self.lone and not self.confirm and not self.searches and now - self.activity > LONE_IDLE_S:
                self.finish("done"); return                      # the command was it: no goodbye needed
            elif idle and self.music_on and now - self.useful > MUSIC_IDLE_S:
                log.info("live: music is on and nothing was asked for")
                self.finish("quiet"); return                     # without a word: they are listening to it
            elif idle and not self.searches and now - self.activity > self.idle_s:
                log.info("live: %.0f s of quiet", self.idle_s)
                await self._goodbye("I'll be here if you need me.", "idle"); return

    def _idle(self) -> bool:
        """Nothing is being said, thought or heard."""
        return not ((self.resp and not self.resp.done()) or self.user_talking or self.playout.playing() or
                    not self.q.empty())

    def _hush(self) -> None:
        """Something was heard.  A reply that sounds stops; one still being thought of is only held back until it is known
        whether that was words: a noise, or the music, must not cost them their answer (2026-12-23)"""
        if self.resp and not self.resp.done() and not self.playout.playing():
            self.hushed = True
            self.playout.pause()
        else:
            self._cut()

    def _unhush(self) -> None:
        self.hushed = False
        self.playout.resume()

    def _cut(self) -> None:
        """The user's voice: stop the reply at once.  What is left of it in the Echo's queue is LEAD_S."""
        self._unhush()
        self.ending, self.end_as = False, "model"             # a goodbye in the middle of being said: they are not done
        busy = (self.resp and not self.resp.done()) or self.playout.playing()
        if busy:
            self.cut_at = time.monotonic()
            log.info("live: barge-in, %d bytes of reply dropped", self.playout.clear())
            if self.resp and not self.resp.done():
                self.resp.cancel()

    async def _on_turn(self, turn) -> None:
        """They finished: the words (most of them already on their way, voice/turns.py), then what to do with them"""
        self.user_talking = self.taker.turn is not None         # they may be at it again already
        if self.learning is not None:
            await self._learn(turn); return
        try:
            if self._guarding():
                v = await asyncio.to_thread(self.voice.judge, turn.audio())
                if not v.mine:
                    for p in turn.parts:
                        p.cancel()
                    return                                      # as if nothing was said; words held go on by themselves
                if not turn.theirs:
                    self._theirs(turn)
                    self.user_talking = self.taker.turn is not None
                if v.pcm:                                       # somebody talked over them: their voice alone
                    for p in turn.parts:
                        p.cancel()
                    turn.parts = [asyncio.ensure_future(self._hear(v.pcm))]
            text = (await turn.text()).strip()
            if text and self._only_called(turn, text):
                log.info('live: "%s": only called', text)
                text = ""
        except Exception as e:
            log.warning("live: speech to text failed: %s", e)
            self.held.clear()
            await self._say_now(DEAF)
            return
        self.activity = heard = time.monotonic()
        await self._on_text(text, turn.spoke, heard)

    async def _on_text(self, text: str, spoke: float = 0.0, heard: float = 0.0) -> None:
        if _norm(text) in JUNK or (text and not re.search(r"\w", text)):
            text = ""
        if self.held:
            text = " ".join([*self.held, text]).strip()
        text = NAME_RE.sub("", text)                           # "Ziggy, volume three"
        if not text:
            log.info("live: heard nothing usable")
            return
        if self.user_talking or any(e[0] == "turn" for e in self.q._queue):
            # they went on while the words were being recognised ("set a timer for... ten minutes"): one request, not two
            self.held, self.held_at = [text], self.held_at if self.held else time.monotonic()
            log.info('live: heard "%s", and they are still talking', text)
            return
        self.held.clear()
        if self.hushed:                                        # words: they are answered now, with what was asked before
            self._cut()
        self.useful = time.monotonic()
        if self.mend:
            text = await asyncio.to_thread(self.mend, text)
        log.info('live: heard "%s"%s', text, f" ({heard - spoke:.1f} s after they stopped)" if spoke else "")
        if spoke:
            def first() -> None:
                if (took := time.monotonic() - spoke) < 15:      # else it is not the answer to this
                    log.info("live: first sound %.1f s after they stopped", took)
            self.playout.on_sound = first
        self.mem.log(self.ep, "user", text)
        if self.confirm:
            (act, until), self.confirm = self.confirm, None
            if YES_RE.match(text) and time.monotonic() < until:
                self.hist.append({"role": "user", "content": text})
                await self._say_hist(await act()); return
            if NO_RE.match(text):
                self.hist.append({"role": "user", "content": text})
                await self._say_hist("Okay, I won't."); return
            # anything else is a new thing to say: what was asked is off, and a yes later is not for it
        if PAUSE_RE.match(text):
            self._cut(); return
        just_cut = time.monotonic() - self.cut_at < 8.0
        self.cut_at = -99.0                                    # one cut explains one "stop", not the next
        if STOP_RE.match(text) and just_cut:
            return                                             # it was a reply being stopped: the cut did that
        if END_RE.match(text) or STOP_RE.match(text):
            await self._goodbye("Okay, bye for now.", "user"); return
        if self.command and self.sure(text):
            said = await self._command(text)
            if said is not None:
                self.lone = self.lone or not self.hist
                self.hist.append({"role": "user", "content": text})
                await self._done(said)
                return
        self.lone = False
        self.hist.append({"role": "user", "content": text})
        self._respond_now()

    # --- commands and yes/no --------------------------------------------------------------------------------------
    async def _command(self, text: str):
        """One of the house's commands, done; a word in between when it takes long (a song is searched for first)"""
        task = asyncio.ensure_future(self.command(text))
        done, _ = await asyncio.wait({task}, timeout=SLOW_S / 2)
        if not done:
            await self._say_now(random.choice(SLOW))
        try:
            return await task
        except Exception as e:
            log.error("live: command %r: %s", text, e)
            return None

    async def _done(self, said) -> None:
        """A command was done: its words, and the end of the session when something else needs the speaker or microphone"""
        self.activity = time.monotonic()
        log.info('live: %s %s: "%s"', said.kind, said.what, said.words)
        self.hist.append({"role": "assistant", "content": said.words or "Done."})
        if said.kind == "voice" and said.what == "learn" and said.ok:
            await self._say_now(self.learn()); return
        if said.words and not said.heard:
            await self._say_now(said.words)
        if why := self._over([said]):
            self.finish(why)

    def _over(self, dones: list) -> str:
        """Why these commands end the session, "" when they do not.  Orders do, also in the middle of a conversation (the
        user's wish, 2026-12-23): the Echo holds music down until it is over.  A question ("what's playing?") does not"""
        if any(d.kind == "meeting" and d.ok for d in dones):
            return "meeting"
        if any(d.starts_music for d in dones):
            return "music"
        return "command" if all(d.ends for d in dones) and not self.searches and not self.confirm else ""

    async def ask(self, question: str, act: Callable[[], Awaitable[str]]) -> None:
        """Say `question` and run `act` only if the next thing they say is a yes; its answer is spoken.  Code decides, not
        the model: nothing it writes, and nothing a search or a job sends back, can say yes"""
        self.confirm = None
        await self._say_hist(question)
        self.confirm = (act, time.monotonic() + len(self.playout.buf) / (OUT_RATE * 2) + CONFIRM_S)

    async def _say_hist(self, text: str) -> None:
        self.hist.append({"role": "assistant", "content": text})
        await self._say_now(text)
        self.activity = time.monotonic()

    def _respond_now(self) -> None:
        if self.resp and not self.resp.done():
            self.resp.cancel()
        self.resp = asyncio.ensure_future(self._respond())

    def _deliver_notes(self) -> None:
        notes, self.notes = self.notes, []
        body = "\n".join(f"[search result for '{q}']: {t}" for q, t in notes)
        self.hist.append({"role": "user", "content": body + "\n(Tell the user in a sentence or two, answer first.)"})
        self._respond_now()

    async def _say_now(self, text: str) -> None:
        try:
            self.playout.put(await self.svc.speak(text))
        except Exception as e:
            log.warning("live: voice failed: %s", e)
        self.mem.log(self.ep, "assistant", text)

    async def announce(self, text: str) -> None:
        """Words that are not the model's (a timer going off), in the same stream, after what is being said."""
        await self._say_now(text)

    async def _goodbye(self, text: str, reason: str) -> None:
        if self.resp and not self.resp.done():
            self.resp.cancel()
        self.playout.clear()
        await self._say_now(text)
        self.finish(reason)

    # --- one answer ----------------------------------------------------------------------------------------------
    async def _respond(self) -> None:
        """The model's answer to what was last said: sentences go to the voice as they are written, tool calls are
        run (a search in the background), and the model gets another turn when it needs a tool's answer."""
        tts_q: asyncio.Queue = asyncio.Queue()
        worker = asyncio.ensure_future(self._tts_worker(tts_q))
        said: list[str] = []                                  # this round's sentences, until they are in the history
        spoke_any = False
        try:
            for _ in range(ROUNDS):
                spoke, calls = await self._round(tts_q, said)
                spoke_any = spoke_any or spoke
                if not calls:
                    if said:
                        self.hist.append({"role": "assistant", "content": " ".join(said)})
                    said.clear()
                    break
                dones = [await self._control(c) if c["name"] == "control" else None for c in calls]
                results = [(c, (d.words or "done") if d else self._tool(c)) for c, d in zip(calls, dones)]    # no awaits
                self.hist.append({"role": "assistant", "content": " ".join(said) or None, "tool_calls": [
                    {"id": c["id"], "type": "function",
                     "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}} for c in calls]})
                self.hist.extend({"role": "tool", "tool_call_id": c["id"], "content": r} for c, r in results)
                said.clear()
                if all(dones):                                  # commands and nothing else: what was done is the answer
                    if spoke:                                   # written before the tool answered, so a guess ("it is 22
                        self._unsay(tts_q)                      # degrees", gemma4 2026-12-23): never let it be heard
                        self.hist[-1 - len(calls)]["content"] = None
                    words = " ".join(d.words for d in dones if d.words and not d.heard)
                    if words:
                        tts_q.put_nowait(asyncio.ensure_future(self.svc.speak(words)))
                        self.hist.append({"role": "assistant", "content": words})
                        self.mem.log(self.ep, "assistant", words)
                    if why := self._over(dones):
                        self.ending, self.end_as = True, why
                    spoke_any = True
                    break
                if not spoke and all(c["name"] == "search" for c in calls):
                    # the model went straight to the tool (gpt-oss does, whatever it is told): never leave them in
                    # silence, and no second model call just for "let me check" (measured: 0.3 s more before a word)
                    ack = random.choice(ACKS)
                    tts_q.put_nowait(asyncio.ensure_future(self.svc.speak(ack)))
                    self.hist.append({"role": "assistant", "content": ack})
                    self.mem.log(self.ep, "assistant", ack)
                    spoke = spoke_any = True
                if self.ending or (spoke and all(c["name"] == "search" for c in calls)):
                    break
            await tts_q.put(None)
            await worker
            if self.ending:
                if not spoke_any:                              # end_conversation without a word (gpt-oss): never hang up silently
                    await self._say_now(random.choice(BYES))
                await self.playout.drain()
                self.finish(self.end_as)
        except asyncio.CancelledError:
            self._drop_voice(worker, tts_q)
            if said:                                           # what was said before the voice cut it off
                self.hist.append({"role": "assistant", "content": " ".join(said)})
            raise
        except Exception as e:
            log.error("live: the model failed: %s", e)
            self._drop_voice(worker, tts_q)
            await self._say_now(BUSY if isinstance(e, asyncio.TimeoutError) else
                                "Sorry, I lost my train of thought. Say that again?")
        finally:
            self.activity = time.monotonic()
            self._trim()

    def _unsay(self, tts_q: asyncio.Queue) -> None:
        """Takes back what was given to the voice and not heard yet"""
        while not tts_q.empty():
            tts_q.get_nowait().cancel()
        if self.saying:
            self.saying.cancel()
        self.playout.clear()

    @staticmethod
    def _drop_voice(worker: asyncio.Task, q: asyncio.Queue) -> None:
        worker.cancel()
        while not q.empty():
            if (fut := q.get_nowait()) is not None:
                fut.cancel()

    async def _round(self, tts_q, said: list[str]) -> tuple[bool, list[dict]]:
        profile = self.recaller.profile() if self.recaller else self.mem.profile()
        system = system_prompt(self.name, profile, self.tasks.profile() if self.tasks else "", self.focus, bool(self.command))
        tools = TOOLS + ([CONTROL_TOOL] if self.command else []) + (TASK_TOOLS if self.tasks else [])
        msgs = [{"role": "system", "content": system}, *fit(system, self.hist, tools, getattr(self.svc, "context", None))]
        split, calls, text, spoke = Splitter(), [], "", False

        def say(sentence: str):
            nonlocal spoke
            spoke = True
            said.append(sentence)
            tts_q.put_nowait(asyncio.ensure_future(self.svc.speak(sentence)))

        slow = asyncio.get_running_loop().call_later(
            SLOW_S, lambda: tts_q.put_nowait(asyncio.ensure_future(self.svc.speak(random.choice(SLOW)))))
        try:
            async for kind, val in _begins(self.svc.llm_stream(msgs, tools)):
                slow.cancel()
                if kind == "text":
                    text += val
                    for s in split.feed(val):
                        say(s)
                else:
                    calls.append(val)
        finally:
            slow.cancel()
        for s in split.flush():
            say(s)
        if text.strip():
            self.mem.log(self.ep, "assistant", text.strip())
        return spoke, calls

    async def _tts_worker(self, q: asyncio.Queue) -> None:
        while (fut := await q.get()) is not None:
            self.saying = fut
            try:
                self.playout.put(await fut)
            except asyncio.CancelledError:
                if not fut.cancelled() or asyncio.current_task().cancelling():
                    raise                                      # this worker is being stopped, not one sentence taken back
            except Exception as e:
                log.warning("live: voice failed: %s", e)
            finally:
                self.saying = None

    # --- tools ---------------------------------------------------------------------------------------------------
    async def _control(self, call: dict):
        """The control tool: a command in the model's words.  None: not one (`_tool` tells the model)"""
        try:
            text = str(json.loads(call["arguments"] or "{}").get("command") or "").strip()
        except (ValueError, AttributeError):
            return None
        if not text or not self.command:
            return None
        log.info('live: control "%s"', text)
        task = _spawn(self.command(text))
        try:
            return await asyncio.shield(task)                  # their voice cuts the answer, not a command half done
        except asyncio.CancelledError:
            task.add_done_callback(lambda t: t.cancelled() or t.exception() or not t.result() or self.hist.append(
                {"role": "assistant", "content": t.result().words or "Done."}))
            raise
        except Exception as e:
            log.error("live: control %r: %s", text, e)
            return None

    def _tool(self, call: dict) -> str:
        name = call["name"]
        try:
            args = json.loads(call["arguments"] or "{}")
        except ValueError:
            return "error: the arguments were not valid JSON"
        try:
            if name == "search":
                q = str(args.get("query", "")).strip()
                if not q:
                    return "error: no query"
                t = _spawn(self._search(q)); self.searches.add(t); t.add_done_callback(self.searches.discard)
                log.info('live: searching "%s"', q)
                return ("searching in the background; the result will reach you as a message starting with "
                        "[search result]. Do not wait: say a few words and carry on.")
            if name == "remember":
                fact = str(args.get("fact", ""))
                new = self.mem.remember(fact)
                log.info('live: remember "%s"%s', fact, "" if new else " (known)")
                return "saved" if new else "already known"
            if name == "recall":
                q = str(args.get("query", ""))
                lines = self.recaller.search(q) if self.recaller else self.mem.recall(q)
                return "\n".join(lines) if lines else "nothing found"
            if self.tasks and name in TASK_NAMES:
                return self._task_tool(name, args)
            if name == "forget":
                n = self.mem.forget(str(args.get("about", "")))
                return f"forgot {n}" if n else "nothing matched"
            if name == "control":
                return "error: that was not understood or failed, nothing was done. Tell the user, or try simpler words."
            if name == "end_conversation":
                self.ending = True
                return "ok"
        except Exception as e:
            log.warning("live: tool %s failed: %s", name, e)
            return f"error: {e}"
        return f"error: no tool called {name}"

    def _task_tool(self, name: str, args: dict) -> str:
        from productivity.tasks import run_tool
        return run_tool(self.tasks, self.mem, name, args)

    async def _search(self, query: str) -> None:
        t0 = time.monotonic()
        try:
            text = await asyncio.wait_for(self.svc.brief(query), SEARCH_TIMEOUT_S)
        except Exception as e:
            log.warning("live: search failed: %s", e)
            text = "The search failed or took too long. Tell the user briefly."
        log.info('live: search "%s" answered in %.1f s', query, time.monotonic() - t0)
        self.q.put_nowait(("note", query, text))

    # --- housekeeping --------------------------------------------------------------------------------------------
    def _trim(self) -> None:
        del self.hist[:-HIST_MAX]
        while self.hist and (self.hist[0]["role"] == "tool"):
            self.hist.pop(0)

    async def _summarise(self, ep: int) -> None:
        """The conversation in a few sentences for the next one's memory.  After the run has ended: never held up."""
        try:
            transcript = self.mem.transcript(ep)
            if sum(1 for ln in transcript.splitlines() if ln.startswith("User:")) < 2:
                self.mem.end(ep)
                return
            self.mem.end(ep, (await self.svc.summarise(transcript)).strip() or None)
        except Exception as e:
            log.warning("live: no summary: %s", e)
            try:
                self.mem.end(ep)
            except Exception as e2:                          # the file itself is the trouble: nothing more to do
                log.warning("live: episode not closed: %s", e2)
