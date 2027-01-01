"""The Echo linked without a player role (its "Music Assistant without pairing" setting off) is not "linked": the bridge
says why, plays nothing into it, and dials it again so that the setting turned back on takes effect.

    cd voice/musicbridge && .venv/bin/python tests/test_echo_roles.py
"""
import asyncio
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aiosendspin.models.types import GoodbyeReason  # noqa: E402
from aiosendspin.server.server import ClientConnectedEvent, ClientDisconnectedEvent  # noqa: E402

import netplay  # noqa: E402
from aiosendspin.noise.keys import PSK_SIZE  # noqa: E402
from aiosendspin.noise.pairing_token import PSKPairingToken, encode_psk_token  # noqa: E402
from netplay import ECHO_UNPAIRED_OFF, ECHO_NO_ROLE, Netplay, load_echo_token  # noqa: E402

import base64  # noqa: E402


def _key_id(n: int) -> str:
    return base64.urlsafe_b64encode(bytes([n]) * 32).rstrip(b"=").decode()


ECHO = _key_id(1)                                # the Echo's client id (a public key)


class FakeEcho:
    def __init__(self, admits_unpaired: bool, roles: list[str], paired: bool = False):
        self.is_connected = True
        self.active_role_ids = roles
        self.is_paired = paired
        self.info = SimpleNamespace(unpaired_access=SimpleNamespace(enabled=admits_unpaired))
        self.name = "Echo 2 test"


class FakeServer:
    """Dials the Echo as the real one would: the roles it gets follow the Echo's setting at the hello."""

    def __init__(self, np: Netplay, setting_on: bool):
        self.np, self.setting_on = np, setting_on
        self.client: FakeEcho | None = None
        self.dials = 0
        self.drops = 0

    def get_client(self, cid):
        return self.client if cid == ECHO else None

    def disconnect_from_client(self, url):
        if self.client is not None and self.client.is_connected:
            self.drops += 1
            self.client.is_connected = False
            self.np._on_server_event(self, ClientDisconnectedEvent(client_id=ECHO, goodbye_reason=None))

    async def connect_to_client_and_wait(self, url, for_playback=False):
        self.dials += 1
        paired = ECHO in self.records
        roles = ["player@v1", "controller@v1"] if self.setting_on or paired else []
        self.client = FakeEcho(self.setting_on, roles, paired=paired)
        self.np._on_server_event(self, ClientConnectedEvent(client_id=ECHO))

    # pairing (aiosendspin: SendspinServer.initiate_pairing + the server pairing store)
    records: dict = {}
    pair_ok = True
    pairings = 0

    async def initiate_pairing(self, client_id, attempt):
        self.pairings += 1
        assert attempt.client_id == client_id and len(attempt.pairing_psk) == PSK_SIZE
        if not self.pair_ok:
            self.disconnect_from_client(self.np.echo_url)    # "other failures disconnect"
            raise RuntimeError("the Echo lacks this pairing PSK")
        self.records[client_id] = True
        self.client.is_paired = True                          # the session re-keyed onto the pairing
        self.client.active_role_ids = ["player@v1", "controller@v1"]


class FakeStore:
    def __init__(self, srv):
        self.srv = srv

    async def record_by_client_id(self, cid):
        return {"client_id": cid} if cid in self.srv.records else None


TOKEN = encode_psk_token(PSKPairingToken(client_id=ECHO, pairing_psk=bytes(range(PSK_SIZE))))


def make(setting_on: bool, token: str | None = None) -> tuple[Netplay, FakeServer]:
    np = Netplay("ws://echo:28928/sendspin", "ws://phone:8927/sendspin", Path("/nonexistent"), token=token)
    srv = FakeServer(np, setting_on)
    srv.records, srv.pairings = {}, 0
    np.server = srv
    np.server_store = FakeStore(srv)
    np.player_id = "me"
    np.phone_connected = True

    async def approve(cid):
        return None

    async def outputs(fresh=False):
        return {"phone": False, "players": [{"id": "me", "name": "Echo Dot", "selected": True, "connected": True}]}

    np._approve = approve
    np.outputs = outputs
    return np, srv


async def linked_without_role(np: Netplay, srv: FakeServer) -> None:
    await srv.connect_to_client_and_wait(np.echo_url)
    np._linked_at = time.monotonic() - 10        # linked a while ago: its roles are not merely on their way


async def main() -> None:
    netplay.asyncio.sleep = _fast_sleep          # link_echo waits 1.5 s for a refusal; not here
    fails = 0

    def check(what: str, ok: bool, got=None):
        nonlocal fails
        print(("ok  " if ok else "FAIL") + f"  {what}" + ("" if ok else f"  (got {got!r})"))
        fails += not ok

    # 1. the state the Echo was in: linked, setting off, no role
    np, srv = make(setting_on=False)
    await linked_without_role(np, srv)
    st = await np.status()
    check("roleless Echo: not linked", st["echo_linked"] is False, st["echo_linked"])
    check("roleless Echo: the note names the setting", st["echo_note"] == ECHO_UNPAIRED_OFF, st["echo_note"])
    np.last_audio, np.stream = time.monotonic(), object()
    check("roleless Echo: not streaming even while the phone sends", (await np.status())["streaming"] is False)
    check("roleless Echo: echo_client() is None", np.echo_client() is None)

    # 2. "play on the Echo" dials again, and says why it cannot play
    dials = srv.dials
    r = await np.turn_on()
    check("play on the Echo with the setting off: refused", r["ok"] is False, r)
    check("... with the setting named", r.get("reason") == ECHO_UNPAIRED_OFF, r.get("reason"))
    check("... after dialing the Echo again", srv.dials == dials + 1 and srv.drops >= 1, (srv.dials, srv.drops))

    # 3. the keeper does not redial a roleless link more often than ROLELESS_REDIAL_S
    np._linked_at = time.monotonic() - 10
    dials = srv.dials
    ok = await np.link_echo()
    check("keeper within ROLELESS_REDIAL_S: no new dial", ok is False and srv.dials == dials, (ok, srv.dials))

    # 4. the setting turned back on: the next forced dial gets the player role
    srv.setting_on = True
    ok = await np.link_echo(force=True)
    st = await np.status()
    check("setting back on: linked", ok is True and st["echo_linked"] is True, (ok, st["echo_linked"]))
    check("setting back on: no note", st["echo_note"] is None, st["echo_note"])
    np.last_audio, np.stream = time.monotonic(), object()   # the relay starts a stream at the next chunk
    st = await np.status()
    check("setting back on: streaming", st["streaming"] is True, st["streaming"])

    # 5. ... and the keeper redials on its own once ROLELESS_REDIAL_S has passed
    np, srv = make(setting_on=False)
    await linked_without_role(np, srv)
    await np.link_echo()                         # first sight of the roleless link: dials at once
    srv.setting_on = True
    np._linked_at = time.monotonic() - 10
    ok = await np.link_echo()
    check("keeper right after a roleless dial: waits", ok is False)
    np._roleless_dial_at -= netplay.ROLELESS_REDIAL_S + 1
    ok = await np.link_echo()
    check("keeper after ROLELESS_REDIAL_S: dials and links", ok is True, ok)

    # 6. a link that has its role is left alone
    dials = srv.dials
    ok = await np.link_echo(force=True)
    check("linked with the player role: no dial", ok is True and srv.dials == dials, (ok, srv.dials))

    # 7. the Echo turning the setting off on a live link (goodbye pairing_required)
    np, srv = make(setting_on=True)
    await srv.connect_to_client_and_wait(np.echo_url)
    srv.client.is_connected = False
    np._on_server_event(srv, ClientDisconnectedEvent(client_id=ECHO, goodbye_reason=GoodbyeReason.PAIRING_REQUIRED))
    check("goodbye pairing_required: the note names the setting", np.echo_note == ECHO_UNPAIRED_OFF, np.echo_note)

    # 8. a roleless link that admits unpaired servers (some other cause) is not blamed on the setting
    np, srv = make(setting_on=False)
    await linked_without_role(np, srv)
    srv.client.info.unpaired_access.enabled = True
    st = await np.status()
    check("roleless for another reason: the generic note", st["echo_note"] == ECHO_NO_ROLE, st["echo_note"])

    # 9. just linked (roles on their way): no redial, and no blame yet
    np, srv = make(setting_on=False)
    await srv.connect_to_client_and_wait(np.echo_url)
    dials = srv.dials
    ok = await np.link_echo(force=True)
    check("just linked: waits for the roles", ok is False and srv.dials == dials, (ok, srv.dials))

    # ---- pairing with the Echo's token: then its "without pairing" setting does not matter
    # P1. setting off, not paired, token: "play on the Echo" pairs on the roleless link and plays
    np, srv = make(setting_on=False, token=TOKEN)
    await linked_without_role(np, srv)
    r = await np.turn_on()
    check("token, setting off: play on the Echo pairs and links", r["ok"] is True and np.paired and srv.pairings == 1,
          (r.get("ok"), r.get("reason"), np.paired, srv.pairings))
    st = await np.status()
    check("... status says paired, linked, no note", st["echo_paired"] and st["echo_linked"] and st["echo_note"] is None,
          (st["echo_paired"], st["echo_linked"], st["echo_note"]))
    # ... and after any restart of the Echo (a new link) it plays at once, the setting still off
    srv.disconnect_from_client(np.echo_url)
    ok = await np.link_echo()
    check("paired, Echo back after a restart, setting off: linked with no new pairing", ok and srv.pairings == 1,
          (ok, srv.pairings))

    # P2. linked (setting on) and music playing: pairing waits for a quiet moment
    np, srv = make(setting_on=True, token=TOKEN)
    await srv.connect_to_client_and_wait(np.echo_url)
    np.last_audio, np.stream = time.monotonic(), object()
    await np._try_pair()
    check("music plays on the Echo: no pairing now", srv.pairings == 0 and not np.paired, srv.pairings)
    np.last_audio = 0.0
    await np._try_pair()
    check("quiet: pairs", srv.pairings == 1 and np.paired, (srv.pairings, np.paired))

    # P3. a token the Echo refuses: said, the unpaired way goes on, not tried again
    np, srv = make(setting_on=True, token=TOKEN)
    srv.pair_ok = False
    await srv.connect_to_client_and_wait(np.echo_url)
    await np._try_pair()
    check("refused token: noted", not np.paired and "failed" in (np.pair_note or ""), np.pair_note)
    await srv.connect_to_client_and_wait(np.echo_url)
    await np._try_pair()
    check("refused token: not tried again", srv.pairings == 1, srv.pairings)
    srv.pair_ok = True

    # P4. a token for another Echo: not tried
    other = encode_psk_token(PSKPairingToken(client_id=_key_id(2), pairing_psk=bytes(PSK_SIZE)))
    np, srv = make(setting_on=True, token=other)
    await srv.connect_to_client_and_wait(np.echo_url)
    await np._try_pair()
    check("token for another Echo: not tried, noted", srv.pairings == 0 and "another Echo" in (np.pair_note or ""),
          (srv.pairings, np.pair_note))

    # P5. no token / a bad one: the setting is named
    np, _ = make(setting_on=True)
    check("no token: noted", "no pairing token" in (np.pair_note or ""), np.pair_note)
    np, _ = make(setting_on=True, token="SP:0NOTATOKEN")
    check("bad token: noted", np.echo_token is None and "does not decode" in (np.pair_note or ""), np.pair_note)

    # P6. where the token comes from: --token, then $ECHO_SENDSPIN_TOKEN, then echo-sendspin.token
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / netplay.TOKEN_FILE).write_text("SP:0FILE\n")
        check("token: --token first", load_echo_token(Path(d), "SP:0ARG", {"ECHO_SENDSPIN_TOKEN": "SP:0ENV"}) == "SP:0ARG")
        check("token: then the environment", load_echo_token(Path(d), None, {"ECHO_SENDSPIN_TOKEN": "SP:0ENV"}) == "SP:0ENV")
        check("token: then the file", load_echo_token(Path(d), None, {}) == "SP:0FILE")
        check("token: none", load_echo_token(Path(d) / "x", None, {}) is None)

    print("all passed" if not fails else f"{fails} failed")
    sys.exit(1 if fails else 0)


_real_sleep = asyncio.sleep


async def _fast_sleep(s):
    await _real_sleep(0)


if __name__ == "__main__":
    asyncio.run(main())
