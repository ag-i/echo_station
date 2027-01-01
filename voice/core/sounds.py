"""What the Echo's sound detection hears (smoke alarm, glass breaking...): kept in the history and, if asked, said."""
import logging, time

from core.brain import Brain
from productivity.announce import announce

log = logging.getLogger("echo")


# What the Echo's sound detection names (main.c core_sound_events), as said, and whether it is said out loud
SOUND_WORDS = {"smoke_or_co_alarm": "a smoke or carbon monoxide alarm", "glass_break": "glass breaking",
               "dog_bark": "a dog barking", "baby_cry": "a baby crying", "snoring": "snoring", "cough": "coughing",
               "water": "running water", "beeping_appliance": "an appliance beeping"}
SOUND_AGAIN_S = 120                       # the same sound is announced again only after this long
_sound_said: dict[str, float] = {}


async def sound_heard(client, brain: Brain, name: str) -> None:
    """hassmic-sound: kept in the history; the ones in --sound-announce said on the Echo, once in SOUND_AGAIN_S"""
    words = SOUND_WORDS.get(name, name.replace("_", " "))
    log.info("sound: %s", words)
    brain.event("sound", f"heard {words}", sound=name)
    if name not in brain.a.sound_announce.split(","):
        return
    now = time.monotonic()
    if now - _sound_said.get(name, -1e9) < SOUND_AGAIN_S:
        return
    _sound_said[name] = now
    if brain.ring and name in ("smoke_or_co_alarm", "glass_break"):
        brain.ring.layer("alarm", True, 10)
    if (brain.meeting and brain.meeting.active()) or (brain.live and brain.live.active()) \
            or (brain.phone and brain.phone.active()):
        return                                 # in the history, not said over a recording or a conversation
    await announce(client, brain, f"I heard {words}.")
