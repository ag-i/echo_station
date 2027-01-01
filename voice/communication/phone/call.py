"""One call's state."""
import asyncio
import time

from agents.callagent.agent import CallAgent

from communication.phone.config import AS_AUDIO
from communication.phone.words import say_number


# --- the call ------------------------------------------------------------------------------------------------------
class Call:
    def __init__(self, direction: str, number: str, name: str, uid: str):
        self.direction, self.number, self.name, self.uid = direction, number, name, uid
        self.state = "dialing" if direction == "out" else "ringing"     # dialing | ringing | active
        self.reader = self.writer = None
        self.kind, self.rate = AS_AUDIO, 8000                           # what Asterisk sends; what we send back
        self._rates: dict = {}                                          # audio.Rate converters, one per direction
        self.started = time.monotonic()
        self.ts = time.time()                                           # the wall clock, for the call history
        self.answered = 0.0
        self.rx = self.tx = 0
        self.ai_id: int | None = None                                   # the AI call task this call is for (ai_calls)
        self.callback = False                                           # they called us back about it
        self.agent: CallAgent | None = None
        self.agent_task: asyncio.Task | None = None
        self.waiting = False                                            # rings on the Echo, the caller not yet answered
        self.sock: asyncio.Future | None = None                         # its AudioSocket, once the dialplan answers
        self.brief = None                                               # callagent.Brief, once the assistant is on the line
        self.ringback = None                                            # the task playing the caller its ringback
        self.txbuf = bytearray()                                        # the Echo's audio short of a whole frame
        self.screen = False                                             # a call to the user that the assistant answered
        self.known = False                                              # the other person is a saved contact
        self.patched = False                                            # the assistant's call, put through to the Echo
        self.agent_result: dict | None = None                           # what the agent made of it before it left the line

    def who(self) -> str:
        return self.name or (say_number(self.number) if self.number else "an unknown number")

    def convert(self, name: str, pcm: bytes, src: int, dst: int) -> bytes:
        """pcm from src to dst Hz, through this call's own converter for that direction (its filter state carries on)"""
        from communication.phone.audio import Rate
        r = self._rates.get(name)
        if r is None or r.src != src or r.dst != dst:
            r = self._rates[name] = Rate(src, dst)
        return r(pcm)
