"""Asterisk's manager interface (AMI): originating a call and watching its events."""
import asyncio, logging
import time
import uuid as uuidlib

from communication.phone.config import AMI_TIMEOUT_S

log = logging.getLogger("echo.phone")


# --- Asterisk's manager interface ----------------------------------------------------------------------------------
async def ami_read(reader) -> dict:
    msg = {}
    while True:
        raw = await reader.readline()
        if not raw:                                              # closed: a blank line is "\r\n", never ""
            raise ConnectionError("AMI closed the connection")
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if not line:
            if msg:
                return msg
            continue
        if ":" in line:
            k, _, v = line.partition(":")
            msg[k.strip()] = v.strip()


class Ami:
    """One short connection per action: log in, send, read the answer (and, for an Originate, the event that says how it
    came out).  Nothing is held open: an Asterisk restart costs nothing here"""

    def __init__(self, host: str, port: int, user: str, secret: str):
        self.host, self.port, self.user, self.secret = host, port, user, secret

    async def _open(self):
        r, w = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), AMI_TIMEOUT_S)
        await asyncio.wait_for(r.readline(), AMI_TIMEOUT_S)                     # "Asterisk Call Manager/x.y.z"
        w.write(f"Action: Login\r\nUsername: {self.user}\r\nSecret: {self.secret}\r\n\r\n".encode())
        ans = await asyncio.wait_for(ami_read(r), AMI_TIMEOUT_S)
        if ans.get("Response") != "Success":
            w.close()
            raise PermissionError(f"AMI login: {ans.get('Message', ans)}")
        return r, w

    @staticmethod
    def _wire(fields: dict) -> bytes:
        for k, v in fields.items():
            if "\r" in str(v) or "\n" in str(v):
                raise ValueError(f"newline in AMI field {k}")                   # never let a value open a new action
        return ("".join(f"{k}: {v}\r\n" for k, v in fields.items()) + "\r\n").encode()

    async def action(self, fields: dict) -> dict:
        r, w = await self._open()
        try:
            aid = uuidlib.uuid4().hex
            w.write(self._wire({**fields, "ActionID": aid}))
            while True:
                m = await asyncio.wait_for(ami_read(r), AMI_TIMEOUT_S)
                if m.get("ActionID") == aid and "Response" in m:
                    return m
        finally:
            w.close()

    async def originate(self, fields: dict, wait_s: float) -> dict:
        """An Async Originate and its OriginateResponse: {"Response": "Success"|"Failure", "Reason": code, ...}"""
        r, w = await self._open()
        try:
            aid = uuidlib.uuid4().hex
            w.write(self._wire({"Action": "Originate", **fields, "Async": "true", "ActionID": aid}))
            end = time.monotonic() + wait_s
            while True:
                m = await asyncio.wait_for(ami_read(r), max(0.1, end - time.monotonic()))
                if m.get("ActionID") != aid:
                    continue
                if m.get("Event") == "OriginateResponse":
                    return m
                if m.get("Response") == "Error":
                    return {"Response": "Failure", "Reason": m.get("Message", "error")}
        finally:
            w.close()

    async def setvar(self, name: str, value: str) -> None:
        """A global variable of the dialplan (no Channel): how the dialplan is told to answer or turn the caller away"""
        m = await self.action({"Action": "Setvar", "Variable": name, "Value": value})
        if m.get("Response") != "Success":
            raise RuntimeError(f"Setvar {name}: {m.get('Message', m)}")

    async def watch(self, on_user_event) -> None:
        """Hold one connection open and hand every UserEvent to on_user_event(dict) until it breaks (the caller starts it
        again).  The dialplan's UserEvent(EchoIncoming|EchoEnded, Uuid: ...) is how an unanswered call is announced"""
        r, w = await self._open()
        try:
            w.write(self._wire({"Action": "Events", "EventMask": "user"}))
            log.info("phone: AMI events on (the dialplan's EchoIncoming / EchoEnded)")
            while True:
                try:
                    m = await asyncio.wait_for(ami_read(r), 30.0)
                except asyncio.TimeoutError:                              # quiet: is it still there?
                    w.write(self._wire({"Action": "Ping"}))
                    continue
                if m.get("Event") == "UserEvent":
                    on_user_event(m)
        finally:
            w.close()

    async def getvar(self, name: str) -> str | None:
        m = await self.action({"Action": "Getvar", "Variable": name})
        v = m.get("Value")
        return v or None
