"""Outgoing calls: ringing the Echo, the ringback tone, and asking Asterisk to originate."""
import asyncio, logging
import time
import uuid as uuidlib

from communication.phone.audio import frame, ring_cadence
from communication.phone.call import Call
from communication.phone.config import AS_AUDIO, ECHO_RATE, FRAME_MS, MIC_GAP_S, MIC_WAIT_S
from communication.phone.words import normalize_number

log = logging.getLogger("echo.phone")


class DialMixin:
    """Placing a call."""

    async def _ring_echo(self, call: Call) -> None:
        """The Echo rings, and says who, until the call is answered, declined, missed or hung up"""
        try:
            await self.say(f"Call from {call.who()}. Press the action button to answer.")
            cad = ring_cadence(ECHO_RATE)
            end = time.monotonic() + self.cfg.ring_s
            while self.call is call and call.state == "ringing":
                if time.monotonic() > end:
                    return await self.end("missed")
                if not self.playout.playing():
                    self.playout.put(cad)
                await asyncio.sleep(0.25)
        except asyncio.CancelledError:
            pass

    async def _ringback(self, call: Call) -> None:
        """What the caller hears while the Echo rings (the dialplan answered before AudioSocket)"""
        cad = ring_cadence(8000, (400, 450))
        fb = 8000 * 2 * FRAME_MS // 1000
        try:
            n = 0
            t0 = time.monotonic()
            while self.call is call and call.state in ("ringing", "answering") and call.writer:
                i = (n * fb) % len(cad)
                call.writer.write(frame(AS_AUDIO, cad[i:i + fb].ljust(fb, b"\0")))
                n += 1
                await asyncio.sleep(max(0.0, t0 + n * FRAME_MS / 1000 - time.monotonic()))
        except (asyncio.CancelledError, ConnectionError):
            pass

    async def _watch(self, call: Call) -> None:
        while self.call is call:
            await asyncio.sleep(0.25)
            now = time.monotonic()
            if not self.mic_seen and now - self.started > MIC_WAIT_S:
                log.error("phone: no microphone audio after %.1f s: hassmic needs -D (duplex) in its ARGS", MIC_WAIT_S)
                return await self.end("no-mic")
            if self.mic_seen and now - self.last_mic > MIC_GAP_S:
                log.warning("phone: the microphone stopped %.0f s ago", now - self.last_mic)
                return await self.end("mic-stopped")
            limit = min(self.cfg.max_min * 60, getattr(self.cfg, "limit_s", 0) or 1e9)
            if call.answered and now - call.answered > limit:
                return await self.end("limit" if limit < self.cfg.max_min * 60 else "max")

    # --- the call's life -----------------------------------------------------------------------------------------
    async def dial(self, number: str, name: str = "", in_run: bool = False) -> tuple[bool, str]:
        """Start a call to number (E.164 or 10 digits): (True, "") once it rings, else (False, why, as words)"""
        b = self.brain
        num = normalize_number(number or "", self.cfg.country)
        if not num:
            return False, "That is not a number I can call."
        if self.ami is None:
            return False, "Calling out is not set up."
        if self.client is None:
            return False, "The Echo is not connected."
        if self.call or (b.live and b.live.active()) or (b.meeting and b.meeting.active()):
            return False, "I am on a call already." if self.call else "I am busy right now."
        call = self.call = Call("out", num, name or self.name_of(num), str(uuidlib.uuid4()))
        try:
            await self._open(call, in_run)
        except Exception as e:
            self.call = None
            log.error("phone: could not open the Echo's stream: %s", e)
            return False, "I could not start the call."
        self.pending[call.uid] = call
        log.info("phone: calling %s", num)
        self._event(f"calling {call.name or num}", number=num)
        self.tasks.append(asyncio.ensure_future(self._originate(call)))
        self.tasks.append(asyncio.ensure_future(self._ring_out(call)))
        return True, ""

    async def _originate(self, call: Call) -> None:
        cfg = self.cfg
        fields = {"Channel": cfg.dial.format(number=call.number), "Application": "AudioSocket",
                  "Data": f"{call.uid},{cfg.advertise}", "CallerID": cfg.callerid,
                  "Timeout": int(cfg.ring_s * 1000)}
        try:
            m = await self.ami.originate(fields, cfg.ring_s + 10)
        except Exception as e:
            # name the failure: a timeout has no message (2026-12-09 logged "phone: originate: " and nothing more)
            why = (f"no OriginateResponse from Asterisk in {cfg.ring_s + 10:.0f} s" if isinstance(e, asyncio.TimeoutError)
                   else f"{type(e).__name__}: {e}")
            log.error("phone: originate %s via AMI %s failed: %s", call.number, getattr(self.ami, "host", "?"), why)
            return await self.end("failed")
        if m.get("Response") != "Success" and self.call is call and call.state == "dialing":
            log.info("phone: not answered: %s", m)
            await self.end("no-answer" if m.get("Reason") in ("3", "5", "8") else "failed")   # no answer, busy, congestion

    async def _ring_out(self, call: Call) -> None:
        """Ringback in the Echo while the number rings (Asterisk's audio only starts once it is answered)"""
        try:
            await self.say(f"Calling {call.who()}.")
            cad = ring_cadence(ECHO_RATE)
            while self.call is call and call.state == "dialing":
                if not self.playout.playing():
                    self.playout.put(cad)
                await asyncio.sleep(0.25)
        except asyncio.CancelledError:
            pass

    async def _connected(self, call: Call) -> None:
        self.pending.pop(call.uid, None)
        call.state, call.answered = "active", time.monotonic()
        if self.playout:
            self.playout.clear()
        log.info("phone: connected with %s", call.who())
        self._event(f"call connected with {call.who()}", number=call.number)
        if call.ai_id:
            self._start_agent(call)
