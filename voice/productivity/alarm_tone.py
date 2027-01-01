"""The alarm's tone and the words that stop or snooze a ringing alarm."""
import logging, os, re, wave

from core.paths import ROOT

log = logging.getLogger("echo")


# The alarm's tone (--alarm-sound, 16-bit mono WAV, looped): sounds/alarm.wav, a plain beep.
# An alarm rings in rounds of --alarm-ring-s until "<wake word>, stop", the action button or the dashboard's Stop; a
# round nobody stopped is followed by --alarm-snooze-s of quiet and another round ("<wake word>, snooze" does the same),
# until --alarm-give-up-s.  While it rings the music is paused and the Echo plays it at its own Timer volume
# (AlarmVolume).  The tone is sent a little ahead of real time (ALARM_LEAD_S), so a stop is heard at once.
SOUNDS_DIR = os.path.join(ROOT, "sounds")
ALARM_TONE = os.path.join(SOUNDS_DIR, "alarm.wav")
ALARM_TONE_FALLBACK = os.path.join(SOUNDS_DIR, "alarm.wav")
ALARM_LEAD_S = 1.0
ALARM_STOP_WORDS_S = 20.0                 # after a wake word stopped the ring: this long for the words that say why
ALARM_STOP_RE = re.compile(r"\b(stop|off|enough|dismiss|ok(ay)?|thanks?|thank you|i'?m (up|awake))\b")
# between rounds only words about the alarm end it: a request ("turn off the light") goes on as one
ALARM_QUIET_STOP_RE = re.compile(r"\b(stop|dismiss|enough|i'?m (up|awake))\b|\balarm\b.*\b(off|stop|cancel)|"
                                 r"\b(off|stop|cancel)\b.*\balarm\b")
SNOOZE_RE = re.compile(r"\bsnooze\b|\b(few|five|ten|\d+) more minutes\b")


def alarm_tone():
    if not hasattr(alarm_tone, "pcm"):
        err = None
        for path in dict.fromkeys((ALARM_TONE, ALARM_TONE_FALLBACK)):
            try:
                with wave.open(path) as w:
                    if w.getsampwidth() != 2 or w.getnchannels() != 1:
                        raise ValueError(f"{path}: not 16-bit mono")
                    alarm_tone.pcm = (w.getframerate(), w.readframes(w.getnframes()))
                alarm_tone.path = path
                break
            except Exception as e:
                log.error("alarm tone %s: %s", path, e)
                err = e
        else:
            raise err
    return alarm_tone.pcm
