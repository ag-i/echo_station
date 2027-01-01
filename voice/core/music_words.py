"""Spoken ways of asking for music and volume, matched before the language model sees the words."""
import re


# Spoken ways of asking for music.  Checked before the language model sees the words, so a request
# to play something never turns into a chat answer about playing something.


# Said before the real request ("can you play X"): stripped until nothing matches, so the words
# that follow are what to search for.  Without this, "Can you play some deep sleep music?" reached
# the language model, which answered that it had started playing - it had not (seen 2026-11-21).
POLITE = ("hey ", "ok ", "okay ", "please ", "can you ", "could you ", "would you ", "will you ",
          "i want to ", "i would like to ", "i'd like to ", "i wanna ", "let's ", "lets ",
          # what the recogniser puts in front of "play" (2026-11-23: "Sir, play...", "The play set fire to the
          # rain", "Alexa, play ...", "This is set fire..."): stripped for the match only, the LLM still gets all
          "sir ", "alexa ", "the ", "a ", "so ", "and ", "um ", "uh ", "yeah ", "yes ", "hi ", "hello ",
          "this is ", "it's ", "now ")
TRAILING = (" please", " thanks", " thank you", " now", " for me", " alexa", " sir")
PLAY_WORDS = ("play ", "put on ", "put ", "start ", "listen to ")
MUSIC_FILLER = ("the song ", "the track ", "some ", "me ", "music by ", "song ", "a song ",
                "songs ", "music of ", "to ", "my music ", "my song ", "my ", "the ", "music ")

# Matched anywhere in what was said, not as the whole sentence: "stop music please" and "can you
# pause the song" both failed when these were exact phrases (seen in the log 2026-11-22).
STOP_RE = re.compile(r"\b(stop|shut up|be quiet|silence|turn (it|the music) off|turn off)\b")
PAUSE_RE = re.compile(r"\bpause\b|\bhold on\b")
RESUME_RE = re.compile(r"\b(resume|unpause|continue|carry on|keep playing|play again|"
                       r"go on)\b|\bplay\b\s*$")
NEXT_RE = re.compile(r"\b(next|skip|another song|another one|change the song|different song)\b")
PREV_RE = re.compile(r"\b(previous|last song|go back|before this|play it again from the start)\b")
# Radio: after the song asked for, the bridge carries on with related ones (YouTube Music's mix) while this is on
RADIO_ON_RE = re.compile(r"\b(?:radio|auto ?play|autoplay)\s+on\b|\bturn on (?:the )?(?:radio|auto ?play|autoplay)\b"
                         r"|\bkeep playing (?:similar|related|more|songs)\b|\bplay (?:similar|related) songs\b"
                         r"|\bauto ?next\b|\bdon'?t stop after\b")
RADIO_OFF_RE = re.compile(r"\b(?:radio|auto ?play|autoplay)\s+off\b|\bturn off (?:the )?(?:radio|auto ?play|autoplay)\b"
                          r"|\bstop after (?:this|the) song\b|\bonly (?:this|that) song\b|\bno more songs after\b")
# Repeat: loop the song that plays until told otherwise
REPEAT_ON_RE = re.compile(r"\b(?:repeat|loop)\b(?!\s+(?:off|stop))|\bplay (?:it|this|that|this song|that song) (?:again and again|on repeat|in a loop|over and over)\b"
                          r"|\bon (?:repeat|loop)\b|\bkeep (?:repeating|looping)\b")
REPEAT_OFF_RE = re.compile(r"\b(?:stop|no more|turn off|disable|cancel)\s+(?:the\s+)?(?:repeat(?:ing)?|loop(?:ing)?)\b"
                           r"|\b(?:repeat|loop)\s+(?:off|stop)\b|\bdon'?t (?:repeat|loop)\b")
# Network play: the Echo plays what the phone plays (the bridge dials the phone's Sendspin, bridge_netplay.py)
NETPLAY_RE = re.compile(r"\b(?:play|stream|cast|connect|listen)\b.*\b(?:from|on|through|via|to)\s+(?:my |the )?(?:phone|mobile|music station|tv box)\b"
                        r"|\bnetwork play\b|\bphone(?:'s)? music\b|\bmusic (?:from|on) (?:my |the )?(?:phone|mobile|music station|tv box)\b")
# Where the music plays: the Echo, or DeskStation's own speaker
WHERE_RE = re.compile(r"\bwhere(?:'?s| is| are)? (?:the |my )?(?:music|song|songs|it|sound|audio|desk ?station|phone)?\s*(?:is )?"
                      r"(?:playing|coming from|being played|play(?:s|ing)? from)\b|\bwhich (?:device|speaker) is (?:it |the music )?playing\b"
                      r"|\b(?:is|what'?s) (?:desk ?station|the desk|my system) playing\b")
NOWPLAYING_RE = re.compile(r"what('s| is) (this|playing|the song)|what song|who (sings|is singing)|"
                           r"name of (this|the) song")

# Volume, the way Alexa takes it: a step from 0 to 10, words, or up and down.
VOLUME_WORDS = {"mute": 0, "muted": 0, "silent": 0, "minimum": 10, "lowest": 10, "very low": 10,
                "low": 20, "quiet": 20, "soft": 25, "medium": 50, "normal": 50, "half": 50,
                "high": 80, "loud": 80, "very loud": 90, "full": 100, "maximum": 100, "max": 100,
                "loudest": 100, "all the way up": 100}
VOLUME_RE = re.compile(r"\b(volume|loudness|sound)\b|\b(louder|quieter|turn (it )?(up|down))\b")
VOL_NUM_RE = re.compile(r"\b(?:to\s+)?(\d{1,3})\b")
UP_RE = re.compile(r"\b(louder|up|increase|raise|more)\b")
DOWN_RE = re.compile(r"\b(quieter|down|decrease|lower|less|softer)\b")


def volume_request(text: str):
    """("set", 0-100) / ("step", +-n) / ("mute", bool) / ("ask", None) / None."""
    t = text.strip().strip(".!?").lower()
    if not VOLUME_RE.search(t):
        if re.fullmatch(r"(un)?mute( the (music|echo|speaker))?", t):
            return ("mute", not t.startswith("un"))
        return None
    if re.search(r"\bwhat|\bhow loud\b", t):
        return ("ask", None)
    if re.search(r"\bunmute\b", t):
        return ("mute", False)
    if re.search(r"\bmute\b", t):
        return ("mute", True)
    for word in sorted(VOLUME_WORDS, key=len, reverse=True):
        if re.search(rf"\b{re.escape(word)}\b", t):
            return ("set", VOLUME_WORDS[word])
    m = VOL_NUM_RE.search(t)
    if m:
        n = int(m.group(1))
        return ("set", n if n > 10 else n * 10)       # "volume 3" is Alexa's 0-10 scale
    if UP_RE.search(t):
        return ("step", +20)
    if DOWN_RE.search(t):
        return ("step", -20)
    return ("ask", None)


# Where the phone's stream plays: on the Echo (the bridge joins it, bridge_netplay.py) or on DeskStation, the desk system's
# player (the bridge leaves it, so the phone plays there alone).  "play it on the echo", "switch to my system", "play
# tum hi ho on the echo".  The recogniser writes "DeskStation" many ways ("desk station", "dex station", and "that
# station", which searched YouTube and played "Moorgate Station", 2026-12-08): any one word and "station" is the desk,
# but for stations that are places (a radio, a train...)
DESK_NAME = "DeskStation"
_DESK = (r"(?:(?!(?:radio|train|railway|metro|bus|gas|petrol|police|fire|space|tv|power|weather)\b)[a-z']+[ -]?)?"
         r"stations?|desktop|desk|system|computer|pc|laptop")
_ECHO = r"echo(?: dot)?"
OUTPUT_RE = re.compile(r"^(?P<verb>play|switch|move|send|transfer|put|cast|stream|output|go|sound|keep playing|resume)\b"
                       r"(?:\s+(?P<what>.*?))?\s+(?:back\s+)?(?:on|to|through|via|in|onto|over|out of)\s+(?:the |my |this )?"
                       rf"(?P<dev>{_DESK}|{_ECHO})$")
# Said between the verb and the place when it is the stream that moves, not a song to find
_MOVE_WHAT = re.compile(r"(?:it|this|that|back|everything|playback|(?:the |my )?(?:music|songs?|audio|sound|stream)"
                        r"|(?:the |my )?(?:phone|mobile)(?:'?s)?(?: stream| music| audio| songs?)?"
                        r"|(?:it |the music |music |songs? )?from (?:my |the )?(?:phone|mobile)|(?:it |music )?back)?")


# "reset", "reset the music", "reset to desk station": the same as "play on DeskStation" (the Echo leaves network play)
RESET_RE = re.compile(rf"^(?:reset|restore|revert)(?:\s+(?:it|everything|playback|(?:the |my )?(?:music|audio|sound|stream)))?"
                      rf"(?:\s+(?:back\s+)?(?:on|to|onto)\s+(?:the |my )?(?:{_DESK}))?$")


def _clean(text: str):
    """What was said without what is said first ("can you please") or last ("thanks"): (as said, lower case)"""
    said = re.sub(r"\s*,\s*", " ", text).strip().strip(".!?")   # "Sir, play X" -> "Sir play X"
    again = True                                   # "can you please play X"
    while again:
        again = False
        for w in POLITE:
            if said.lower().startswith(w):
                said, again = said[len(w):].strip(), True
    low = said.lower()
    for tail in TRAILING:                              # "stop music please"
        while low.endswith(tail):
            said, low = said[:-len(tail)].strip(), low[:-len(tail)].strip()
    return said, low


def output_request(text: str):
    """("echo" | "desk", None) to move the phone's stream there; ("echo" | "desk", song) for a song asked for there."""
    said, low = _clean(text)
    if RESET_RE.match(low):
        return ("desk", None)
    m = OUTPUT_RE.match(low)
    if not m:
        return None
    dev = "echo" if m.group("dev").startswith("echo") else "desk"
    what = (m.group("what") or "").strip()
    if _MOVE_WHAT.fullmatch(what) or m.group("verb") != "play":
        return (dev, None) if _MOVE_WHAT.fullmatch(what) else None
    query = said[m.start("what"):m.end("what")].strip()
    again = True                                       # "play the song X on the echo"
    while again:
        again = False
        for f in MUSIC_FILLER:
            if query.lower().startswith(f):
                query, again = query[len(f):].strip(), True
    return (dev, query) if query else (dev, None)


def music_request(text: str):
    """("play", query) / ("stop", None) / ("netplay", None) / ... / None, from what was said."""
    said, low = _clean(text)
    t = low
    if WHERE_RE.search(t):
        return ("where", None)
    if NOWPLAYING_RE.search(t):
        return ("what", None)
    if PREV_RE.search(t):
        return ("previous", None)
    if NEXT_RE.search(t):
        return ("next", None)
    if PAUSE_RE.search(t):
        return ("pause", None)
    if NETPLAY_RE.search(t) and not STOP_RE.search(t):   # before resume: "network play" ends in "play"
        return ("netplay", None)
    if RESUME_RE.search(t) and not re.search(r"\bplay\s+\S", t):
        return ("resume", None)
    if STOP_RE.search(t):
        return ("stop", None)
    for w in PLAY_WORDS:
        if t.startswith(w):
            q = said[len(w):].strip()
            again = True                      # "play me the song X": one pass leaves "the song X"
            while again:
                again = False
                for f in MUSIC_FILLER:
                    if q.lower().startswith(f):
                        q, again = q[len(f):].strip(), True
            q = q.strip(" .!?")
            return ("play", q) if q else None
    return None
