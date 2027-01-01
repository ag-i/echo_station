"""Incoming calls: Asterisk's AudioSocket connections, their AMI events, and ringing the Echo."""
import asyncio, logging
import contextlib
import re
import time
import uuid as uuidlib

from communication.phone.audio import frame, read_frame
from communication.phone.call import Call
from communication.phone.config import AS_HANGUP, AS_UUID, UUID_RE, UUID_WAIT_S
from communication.phone.words import clean_name

log = logging.getLogger("echo.phone")


class IncomingMixin:
    """Listening for calls and taking the ones that come in."""

    # --- in: Asterisk --------------------------------------------------------------------------------------------
    async def listen(self) -> None:
        host, port = self.cfg.listen
        self.server = await asyncio.start_server(self._accept, host, port)
        if self.ami:
            self.ev_task = asyncio.ensure_future(self._ami_events())
        log.info("phone: AudioSocket on %s:%d%s", host, port, f", dialling through AMI {self.cfg.ami[0]}" if self.ami else
                 " (no AMI: incoming calls only)")

    async def _accept(self, reader, writer) -> None:
        peer = writer.get_extra_info("peername") or ("?", 0)
        if self.cfg.allow and peer[0] not in self.cfg.allow:
            log.warning("phone: refused a connection from %s", peer[0])
            writer.close()
            return
        try:
            kind, payload = await asyncio.wait_for(read_frame(reader), UUID_WAIT_S)
            if kind != AS_UUID or len(payload) != 16:
                raise ValueError("no call id first")
            uid = str(uuidlib.UUID(bytes=payload))
        except Exception as e:
            log.warning("phone: %s sent no call id: %s", peer[0], e)
            writer.close()
            return
        call = self.pending.pop(uid, None)
        if call is None and uid in self.dead:
            log.info("phone: %s answered a call nobody waits for any more", uid)
            writer.write(frame(AS_HANGUP))
            writer.close()
            return
        if call is None and self.call is not None and self.call.uid == uid and self.call.waiting:
            call = self.call                                  # the dialplan answered once we said so: here is its audio
            call.reader, call.writer = reader, writer
            if call.sock is not None and not call.sock.done():
                call.sock.set_result(True)
            if call.ai_id:                                        # the assistant's own: nobody presses anything
                await self._connected(call)
            await self._pump(call)
            return
        if call is None:
            call = await self._incoming(uid)
            if call is None:
                with contextlib.suppress(Exception):
                    writer.write(frame(AS_HANGUP))
                    await writer.drain()
                writer.close()
                return
        call.reader, call.writer = reader, writer
        if call.direction == "out" or call.ai_id:
            await self._connected(call)
        elif getattr(self.cfg, "auto_answer", False):
            log.info("phone: answered by itself")
            await self._connected(call)                       # no ring on the Echo, no ringback: the line is open
        else:
            call.ringback = asyncio.ensure_future(self._ringback(call))
        await self._pump(call)

    async def _ami_events(self) -> None:
        was = None
        while True:
            try:
                await self.ami.watch(self._on_ami_event)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                if str(e) != was:                                     # once for each kind of trouble, not every 5 s
                    log.warning("phone: AMI events: %s: retrying", e)
                    was = str(e)
            await asyncio.sleep(5)

    def _on_ami_event(self, m: dict) -> None:
        uid = (m.get("Uuid") or "").lower()
        if not UUID_RE.fullmatch(uid):
            return
        if m.get("UserEvent") == "EchoIncoming":
            asyncio.ensure_future(self._incoming_event(uid))
        elif m.get("UserEvent") == "EchoEnded":                       # the caller hung up (while it rang, or after)
            c = self.call
            if c and c.uid == uid and c.waiting and c.writer is None:
                log.info("phone: the caller gave up")
                asyncio.ensure_future(self.end("missed"))

    async def _refuse(self, uid: str, waiting: bool, why: str) -> None:
        log.info("phone: call %s refused: %s", uid, why)
        if self.on_call:
            self.on_call({"ts": time.time(), "direction": "in", "number": "", "name": "", "seconds": 0.0,
                          "ended": "refused", "answered": False})
        self._event("a call came in and could not ring (busy or the Echo is off the network)")
        if waiting:
            await self._release(uid, False)
        return None

    async def _incoming_event(self, uid: str) -> None:
        """A call the dialplan holds unanswered (Ringing): ring the Echo, answer the caller only when it is picked up"""
        try:
            call = await self._incoming(uid, waiting=True)
            if call and not call.ai_id and getattr(self.cfg, "auto_answer", False):
                await self.answer()
        except Exception as e:
            log.exception("phone: %s", e)

    async def _release(self, uid: str, answer: bool) -> None:
        """Tell the dialplan: answer and connect the audio (1), or turn the caller away (0)"""
        try:
            await self.ami.setvar("ANS_" + uid, "1" if answer else "0")
        except Exception as e:
            log.error("phone: could not tell Asterisk to %s the call: %s", "answer" if answer else "refuse", e)

    async def _incoming(self, uid: str, waiting: bool = False) -> Call | None:
        b = self.brain
        if self.call:
            return await self._refuse(uid, waiting, "busy")
        number = ""
        if self.ami:
            try:
                number = await self.ami.getvar("CID_" + uid) or ""
            except Exception as e:
                log.warning("phone: caller id: %s", e)
        raw = number
        number = re.sub(r"[^\d+]", "", number)
        own = re.sub(r"\D", "", getattr(self.cfg, "callerid", "") or "")[-10:]
        if number and own and re.sub(r"\D", "", number)[-10:] == own:
            # Asterisk handed over the number that was dialled, not the caller's: no name to find, none to read out
            log.warning("phone: the caller id is our own number (%s): Asterisk is not passing on who is calling", raw)
            number = ""
        name = self.name_of(number) if number else ""
        if number and not name and self.ami:
            # The network's own calling name (CNAP, CALLERID(name)), for a number that is no contact.  It comes from outside:
            # kept to plain characters and a short length before it is spoken or shown
            try:
                name = clean_name(await self.ami.getvar("CNM_" + uid) or "", number)
            except Exception as e:
                log.warning("phone: caller name: %s", e)
        task = self.store.ai_pending_for(number) if (number and self.store and self.ai_svc) else None
        if task:                                                  # they are calling back about a message: the assistant answers
            return await self._callback(uid, number, name or task["name"] or "", task, waiting)
        if self.screens(number):                                  # the assistant answers for the user; the Echo does not ring
            return await self._screen(uid, number, name, waiting)
        if self.client is None or (b.meeting and b.meeting.active()) or (b.live and b.live.active()):
            return await self._refuse(uid, waiting, "busy" if self.client else "the Echo is not connected")
        call = self.call = Call("in", number, name, uid)
        if waiting:
            call.waiting, call.sock = True, asyncio.get_running_loop().create_future()
        log.info("phone: incoming from %s%s", number or "(unknown)", f" (caller id {raw!r})" if raw and raw != number else "")
        self._event(f"incoming call from {call.name or number or 'unknown'}", number=number)
        try:
            await self._open(call)
        except Exception as e:
            log.error("phone: could not open the Echo's stream: %s", e)
            self.call = None
            if waiting:
                await self._release(uid, False)
            return None
        if not getattr(self.cfg, "auto_answer", False):
            self.tasks.append(asyncio.ensure_future(self._ring_echo(call)))
        return call
