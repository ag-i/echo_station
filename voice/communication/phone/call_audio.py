"""A connected call: answering, pumping audio both ways, recording, and ending."""
import asyncio, logging
import contextlib
import time

from wyoming.audio import AudioChunk, AudioStart, AudioStop

from voice.live import resample

from communication.phone.audio import frame, read_frame
from communication.phone.call import Call
from communication.phone.config import AS_AUDIO, AS_ERROR, AS_HANGUP, AS_RATES, BUF_MAX_S, ECHO_RATE, SOCKET_WAIT_S

log = logging.getLogger("echo.phone")


class CallAudioMixin:
    """Audio of a call that is up."""

    async def answer(self, flushed: bool = False) -> bool:
        """Pick up.  flushed: by the action button, which the Echo took for a barge-in and dropped the audio for"""
        c = self.call
        if not c or c.direction != "in" or c.state != "ringing":
            return False
        c.state = "answering"                                   # the ring stops; the caller still hears the network's ringback
        if flushed:
            try:
                await self._reopen(c)
            except Exception as e:
                log.error("phone: %s", e)
                await self.end("failed")
                return False
        if c.waiting and c.writer is None:                      # not answered yet: now it is, and its audio comes
            await self._release(c.uid, True)
            try:
                await asyncio.wait_for(asyncio.shield(c.sock), SOCKET_WAIT_S)
            except asyncio.TimeoutError:
                log.error("phone: Asterisk answered but its AudioSocket did not connect within %.0f s", SOCKET_WAIT_S)
                await self.end("failed")
                return False
        if self.call is not c:                                  # the caller hung up meanwhile
            return False
        await self._connected(c)
        return True

    async def _pump(self, call: Call) -> None:
        """Asterisk's frames until it hangs up"""
        why = "remote"
        try:
            while self.call is call:
                kind, payload = await read_frame(call.reader)
                if kind == AS_AUDIO or kind in AS_RATES:
                    if not call.rx:
                        log.info("phone: first audio from Asterisk: kind 0x%02x, %d bytes (%d Hz)", kind, len(payload),
                                 AS_RATES.get(kind, 8000))
                    call.kind, call.rate = kind, AS_RATES.get(kind, 8000)
                    call.rx += len(payload)
                    if call.agent is not None:
                        call.agent.on_mic(call.convert("agent", payload, call.rate, 16000))
                    elif call.state == "active" and self.playout:
                        self.playout.put(call.convert("echo", payload, call.rate, ECHO_RATE))
                        cap = int(ECHO_RATE * 2 * BUF_MAX_S)
                        if len(self.playout.buf) > cap:
                            del self.playout.buf[:len(self.playout.buf) - cap]
                elif kind == AS_HANGUP:
                    break
                elif kind == AS_ERROR:
                    log.warning("phone: AudioSocket error %s", payload.hex())
                    why = "error"
                    break
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        except Exception as e:
            log.exception("phone: %s", e)
            why = "error"
        if self.call is call:
            await self.end(why)

    async def end(self, why: str) -> None:
        call = self.call
        if call is None:
            return
        self.call, self.cmd = None, None                        # active() is False from here: the mic goes back to server.py
        if self.pending.pop(call.uid, None) is not None:
            self.dead.append(call.uid)
        if call.waiting and call.writer is None:                # still unanswered: turn the caller away, and never ring for it again
            self.dead.append(call.uid)
            asyncio.ensure_future(self._release(call.uid, False))
        ring = getattr(self.brain, "ring", None)
        if ring:
            ring.layer("phone", False)
        me = asyncio.current_task()
        ic, self.ic = self.ic, None                              # the user was being asked about it on the Echo
        if ic is not None:
            ic.decide("unavailable", why="the call ended")
            for t in (ic.talk, ic.play):
                if t is not None and t is not me:
                    t.cancel()
        result = call.agent_result                              # put through to the Echo: what the agent made of it
        if call.agent is not None:                              # what came of the call, also when it was cut short
            call.agent.finish("remote" if why == "remote" else why)
            result = call.agent.result()
        if call.screen and not call.name and result:            # an unknown caller who said who they are
            said = " ".join(str(result.get("caller") or "").split())[:60]
            if said and said.lower() not in ("unknown", "none", "caller"):
                call.name = said
        for t in self.tasks + [call.ringback, call.agent_task]:
            if t is not None and t is not me:
                t.cancel()
        self.tasks, self.playout = [], None
        if call.writer:
            with contextlib.suppress(Exception):
                call.writer.write(frame(AS_HANGUP))
                call.writer.close()
        secs = (time.monotonic() - call.answered) if call.answered else 0.0
        log.info("phone: ended (%s) after %.0f s, %s; audio from Asterisk %d bytes (%.1f s), to Asterisk %d bytes",
                 why, secs, call.who(), call.rx, call.rx / (call.rate * 2), call.tx)
        self.last = {"number": call.number, "direction": call.direction, "seconds": round(secs, 1), "ended": why}
        self._event(f"call with {call.who()} ended ({why})" + (f" after {round(secs)} s" if secs else ""),
                    number=call.number, seconds=round(secs, 1), ended=why)
        self._record(call, secs, why)
        if call.ai_id:
            asyncio.ensure_future(self._ai_finish(call, result, why))
        client, self.sc = self.sc, None
        words = {"missed": f"Missed call from {call.who()}.", "declined": "", "no-answer": f"{call.who()} did not answer.",
                 "failed": "The call did not go through.", "no-mic": "Calls need the duplex option switched on in this Echo.",
                 }.get(why, "")
        if ic is not None and why == "remote":
            words = f"Sorry, {call.who()} hung up."                      # while the user was being asked about it
        if why not in ("link", "run") and client is not None and not (ic is not None and ic.lost):
            try:                                                        # run: the Echo began one of its own: no audio-stop
                async with self.wlock:
                    await client.write_event(AudioStop().event())
                if words:
                    await self._speak_alone(client, words)
            except Exception as e:
                log.warning("phone: the Echo's link: %s", e)
        if ic is not None and ic.paused_music:
            await self._resume_music()

    def _record(self, call: Call, secs: float, why: str) -> None:
        if self.on_call:
            try:
                self.on_call({"ts": call.ts, "direction": call.direction, "number": call.number, "name": call.name,
                              "seconds": round(secs, 1), "ended": why, "answered": bool(call.answered),
                              "ai_id": call.ai_id})
            except Exception as e:
                log.warning("phone: call history: %s", e)

    async def _speak_alone(self, client, words: str) -> None:
        rate, pcm = await asyncio.to_thread(self.brain.speak, words)
        await client.write_event(AudioStart(rate=rate, width=2, channels=1).event())
        for i in range(0, len(pcm), 2048):
            await client.write_event(AudioChunk(rate=rate, width=2, channels=1, audio=pcm[i:i + 2048]).event())
        await client.write_event(AudioStop().event())

    def stop(self, why: str) -> None:
        if why == "run" and self.ic is not None and self.call and not self.call.patched:
            # the Echo began a run of its own under the intercom's stream: it moved on, the caller is still on the line
            self.ic.lost = True
            self.ic.decide("unavailable", why="the Echo began a request of its own")
            return
        if self.call:
            asyncio.ensure_future(self.end(why))
