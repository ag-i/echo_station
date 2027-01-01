"""Network play: DeskStation's music on the Echo.

    phone (Prism, Sendspin server ws://<phone>:8927/sendspin)
        └── this bridge joins it as a player ("Echo Dot", player@v1 + metadata@v1, PCM)
              └── re-sends the audio as a Sendspin server to the Echo's player (ws://<echo>:28928/sendspin)

The phone plays on one output at a time, chosen on the phone ("Play on") or here with `sendspin.select` through the
DeskStation agent (deskstation.py).  Handing the music to the Echo = selecting this bridge's player; handing it back =
selecting what was selected before (or the phone's own speaker).  The bridge stays joined to the phone all the time, so
choosing "Echo Dot" on the phone itself also works.

Timing: the Echo plays each chunk `lead` seconds after it arrives here (default 2 s), on this bridge's own clock, which
rides out the Echo's Wi-Fi pauses (~1.2 s).  When the audio falls under 0.3 s of lead (a gap upstream) the timeline is
re-anchored, which costs one short gap.

Trust with the Echo: the bridge pairs with it once, with the Echo's Sendspin pairing token (`--token`,
$ECHO_SENDSPIN_TOKEN or echo-sendspin.token), and both sides keep that pairing, so the Echo plays it after any restart
whatever its "Music Assistant without pairing" setting says.  Without a token (or while pairing has not happened yet)
the Echo plays the bridge only while that setting is on.
"""
import asyncio
import json
import logging
import time
from pathlib import Path

from aiosendspin.audio.format import AudioFormat as PcmFormat
from aiosendspin.client import SendspinClient as PhoneLink
from aiosendspin.models.core import DeviceInfo
from aiosendspin.models.player import ClientHelloPlayerSupport, SupportedAudioFormat
from aiosendspin.models.types import AudioCodec, GoodbyeReason, PairMethod, Roles
from aiosendspin.noise import decode_psk_token
from aiosendspin.noise.keys import Identity
from aiosendspin.noise.pairing import PairingAttempt
from aiosendspin.noise.trust_store import FileClientPairingStore, FileServerPairingStore, UnpairedApproval
from aiosendspin.server import SendspinServer
from aiosendspin.server.push_stream import StreamStoppedError
from aiosendspin.server.server import ClientConnectedEvent, ClientDisconnectedEvent

import deskstation

log = logging.getLogger("bridge.netplay")

PLAYER_NAME = "Echo Dot"          # how this bridge is listed among the phone's outputs
SOURCE_NAME = "DeskStation"
MIN_LEAD_US = 300_000             # under this much lead the Echo's timeline is re-anchored
STREAMING_WINDOW_S = 2.0          # audio within this long = "streaming"
ECHO_REDIAL_S = 20                # how often to try the Echo again while it is not linked
PHONE_REDIAL_S = 5                # how often to try the phone again while it is not joined (a phone or Prism restart)
PAIR_TIMEOUT_S = 30
TOKEN_FILE = "echo-sendspin.token"  # the Echo's Sendspin pairing token (secret, 0600), when not given otherwise
ROLELESS_REDIAL_S = 60            # how often to dial again a link on which the Echo gave no player role
OUTPUTS_CACHE_S = 2.0
PLAYER_ROLE = "player@v1"
# The Echo (hassmic) admits a server that is not paired with it only while this setting is on; off, it still takes the
# connection but activates no role, so nothing it is sent plays.  Turning it off drops the link (pairing_required).
ECHO_UNPAIRED_OFF = ('the Echo refuses music servers that are not paired with it: turn on "Music Assistant without '
                     'pairing" (sendspin_unpaired) in the Echo\'s settings')
ECHO_NO_ROLE = "the Echo is linked but gave this bridge no player role, so it plays nothing"


def load_echo_token(state_dir: Path, given: str | None = None, env: dict | None = None) -> str | None:
    """The Echo's Sendspin pairing token ("SP:0..."): `given` (--token), else $ECHO_SENDSPIN_TOKEN, else the file
    echo-sendspin.token in `state_dir`.  None when there is none."""
    import os
    for value in (given, (env if env is not None else os.environ).get("ECHO_SENDSPIN_TOKEN")):
        if value and value.strip():
            return value.strip()
    try:
        return (state_dir / TOKEN_FILE).read_text().strip() or None
    except OSError:
        return None


def _identity(path: Path) -> Identity:
    """A key kept in `path` (0600), made on first use: the phone and the Echo know this bridge by it."""
    if path.exists():
        return Identity.from_private_bytes(bytes.fromhex(path.read_text().strip()))
    ident = Identity.generate()
    path.write_text(ident.private_bytes.hex() + "\n")
    path.chmod(0o600)
    return ident


class Netplay:
    def __init__(self, echo_url: str, phone_url: str, state_dir: Path, lead_s: float = 2.0, token: str | None = None):
        self.echo_url = echo_url
        self.phone_url = phone_url
        self.dir = state_dir
        self.lead_us = int(lead_s * 1_000_000)
        # pairing with the Echo (its Sendspin pairing token): after it, the Echo's "without pairing" setting does not matter
        self.echo_token = None
        self.pair_note: str | None = None if token else "no pairing token: the Echo plays only while its setting \"Music Assistant without pairing\" is on"
        if token:
            try:
                self.echo_token = decode_psk_token(token)
            except ValueError as e:
                self.pair_note = f"the pairing token does not decode ({e}): the Echo plays only while \"without pairing\" is on"
        self.paired = False                 # the pairing record with the Echo is held (echo-pairing.json)
        self._pairing = False
        self._pair_failed = False           # a token that failed is not tried again until a restart
        # the Echo side
        self.server: SendspinServer | None = None
        self.echo_id: str | None = None
        self.echo_note: str | None = "not linked yet"
        self._echo_linked = asyncio.Event()
        self._link_lock = asyncio.Lock()    # one dial at a time (the keeper, "play on the Echo", a stream starting)
        self._redialing = False             # the bridge itself is replacing a link without a player role
        self._roleless_dial_at = 0.0
        self._linked_at = 0.0
        self.stream = None
        self._next_us: int | None = None
        self.late = 0                       # re-anchors: times the audio ran too close to its play time
        # the phone side
        self._fmt = None                    # the source's last audio format (the test tone uses it)
        self.meter = {"relayed_bytes": 0, "relayed_chunks": 0, "chunks": 0, "bytes": 0, "silent_chunks": 0, "peak_recent": 0.0, "peak_max": 0}
        self.phone: PhoneLink | None = None
        self.player_id: str | None = None
        self.phone_connected = False
        self.last_audio = 0.0
        self.phone_streaming = False        # between the phone's stream/start and stream/end
        self.song: dict | None = None
        self.song_at = 0.0
        self.since: float | None = None
        self._chunks: asyncio.Queue = asyncio.Queue(maxsize=400)
        # the handoff
        self.restore: dict | None = None    # what the phone played on before the Echo was chosen here
        try:
            self.restore = json.loads((state_dir / "netplay-restore.json").read_text())
        except (OSError, ValueError):
            pass
        self._outputs: dict | None = None
        self._outputs_at = 0.0
        self._outputs_err: str | None = None
        self.paused_here = False
        self._tasks: list[asyncio.Task] = []

    # ------------------------------------------------------------------ start / stop
    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        self.server_store = await FileServerPairingStore.open(self.dir / "echo-pairing.json")
        await self._check_paired()
        if self.paired:
            log.info("paired with the Echo: it plays this bridge whatever its \"without pairing\" setting says")
        elif self.pair_note:
            log.warning("%s", self.pair_note)
        self.server = SendspinServer(loop, _identity(self.dir / "echo-server.key"), "Echo music bridge",
                                     pairing_store=self.server_store)
        self.server.add_event_listener(self._on_server_event)
        ident = _identity(self.dir / "netplay.key")
        self.player_id = ident.peer_id
        fmts = [SupportedAudioFormat(codec=AudioCodec.PCM, channels=2, sample_rate=48000, bit_depth=16),
                SupportedAudioFormat(codec=AudioCodec.PCM, channels=2, sample_rate=44100, bit_depth=16)]
        self.phone = PhoneLink(ident, PLAYER_NAME, [Roles.PLAYER, Roles.METADATA],
                               pairing_store=await FileClientPairingStore.open(self.dir / "netplay-pairing.json"),
                               device_info=DeviceInfo(product_name="Echo music bridge", manufacturer="echo_station"),
                               player_support=ClientHelloPlayerSupport(supported_formats=fmts,
                                                                       buffer_capacity=4_000_000))
        # Prism activates a player only when its hello offers unpaired access (it pairs nobody yet; PLAN-music-server.md).
        # The bridge has no microphone or source role, so there is nothing to expose.
        await self.phone.set_unpaired_access(enabled=True)
        self.phone.add_audio_chunk_listener(self._on_chunk)
        self.phone.add_stream_start_listener(self._on_stream_start)
        self.phone.add_stream_end_listener(self._on_stream_end)
        self.phone.add_stream_clear_listener(lambda m: self._clear_echo("phone cleared its stream"))
        self.phone.add_metadata_listener(self._on_metadata)
        self.phone.add_disconnect_listener(self._on_phone_gone)
        self._tasks = [asyncio.create_task(self._phone_keeper(), name="phone"),
                       asyncio.create_task(self._echo_keeper(), name="echo"),
                       asyncio.create_task(self._relay(), name="relay")]
        log.info("this bridge is %r on %s (player id %s)", PLAYER_NAME, self.phone_url, self.player_id)

    async def close(self) -> None:
        for t in self._tasks:
            t.cancel()
        if self.phone:
            # not USER_REQUEST: the phone pauses Prism when a chosen player says that
            await self.phone.disconnect(GoodbyeReason.SHUTDOWN)
        if self.server:
            await self.server.close()

    # ------------------------------------------------------------------ the phone
    async def _phone_keeper(self) -> None:
        said = None
        while True:
            if not self.phone_connected:
                try:
                    await asyncio.wait_for(self.phone.connect(self.phone_url), 15)
                    # the player's first client/state: until it says it is available the phone counts it not ready
                    # and sends it no audio.  Full volume: the Echo's own volume is set on the Echo's side.
                    await self.phone.send_player_state(available=True, volume=100, muted=False)
                    self.phone_connected = True
                    said = None
                    log.info("joined %s as a player", self.phone_url)
                except Exception as e:  # noqa: BLE001 - keep trying, whatever went wrong
                    msg = f"phone {self.phone_url}: {e or type(e).__name__}"
                    if msg != said:                 # once, not every few seconds while the phone is away
                        log.warning("%s; trying again every %d s", msg, PHONE_REDIAL_S)
                        said = msg
            await asyncio.sleep(PHONE_REDIAL_S)

    def _on_phone_gone(self) -> None:
        if self.phone_connected:
            log.warning("the phone's Sendspin server went away")
        self.phone_connected = False
        self.phone_streaming = False
        self._clear_echo("phone gone", end=True)

    def _on_stream_start(self, msg) -> None:
        self.phone_streaming = True
        log.info("phone stream starts")

    def _on_stream_end(self, roles) -> None:
        if roles is None or "player" in str(roles):
            self.phone_streaming = False
            log.info("phone stream ends (paused or moved elsewhere)")
            self._clear_echo("phone stream ended", end=True)

    def _on_metadata(self, state) -> None:
        md = getattr(state, "metadata", None) if state is not None else None
        if md is None or not hasattr(md, "title"):
            return
        p = md.progress
        self.song = {"title": md.title, "artist": md.artist, "album_artist": md.album_artist, "album": md.album,
                     "year": md.year, "track": md.track, "artwork": md.artwork_url,
                     "progress": ({"position": round(p.track_progress / 1000, 1),
                                   "duration": round(p.track_duration / 1000, 1),
                                   "paused": p.playback_speed == 0} if p else None)}
        self.song_at = time.monotonic()

    def _on_chunk(self, ts: int, data: bytes, fmt, send_ahead: int) -> None:
        self.last_audio = time.monotonic()
        self._fmt = fmt
        self._meter(data)
        if self.since is None:
            self.since = time.time()
        try:
            self._chunks.put_nowait((data, fmt))
        except asyncio.QueueFull:
            self.meter["dropped"] = self.meter.get("dropped", 0) + 1
            log.warning("relay is behind: a chunk dropped")

    async def tone(self, seconds: float = 3.0, hz: float = 440.0) -> dict:
        """A test tone through the same relay as the music, without the source: if it is heard, the Echo and this link
        are fine and the trouble is upstream; if not, it is the Echo (volume, output).  Pause the source first."""
        import math
        import struct
        fmt = self._fmt
        if fmt is None or self.echo_client() is None:
            return {"ok": False, "reason": "needs the Echo linked and the source to have played once"}
        self.paused_here = False
        rate, ch = fmt.pcm_format.sample_rate, fmt.pcm_format.channels
        per = rate // 50                                  # 20 ms chunks
        n = 0
        for i in range(int(seconds * 50)):
            samples = bytearray()
            for k in range(per):
                v = int(9000 * math.sin(2 * math.pi * hz * (n + k) / rate))
                samples += struct.pack("<h", v) * ch
            n += per
            await self._chunks.put((bytes(samples), fmt))
            await asyncio.sleep(0.02)
        return {"ok": True, "seconds": seconds, "hz": hz}

    def _meter(self, data: bytes) -> None:
        """What arrives from the source, for GET /debug "audio": is it sound or silence (a box that sends silence
        looks exactly like a healthy stream)."""
        m = self.meter
        m["chunks"] += 1
        m["bytes"] += len(data)
        try:
            peak = max(map(abs, memoryview(data[:len(data) // 2 * 2]).cast("h")), default=0)
        except (TypeError, ValueError):
            return
        m["peak_recent"] = max(m["peak_recent"] * 0.995, peak)       # decays: ~ the last few seconds
        m["peak_max"] = max(m["peak_max"], peak)
        if peak < 8:
            m["silent_chunks"] += 1

    # ------------------------------------------------------------------ the Echo
    def _on_server_event(self, server, event) -> None:
        # the bridge's own redials of a link without a player role log quietly: _echo_keeper says what came of them
        say = log.debug if self._redialing else None
        if isinstance(event, ClientConnectedEvent):
            self.echo_id = event.client_id
            self._echo_linked.set()
            self._linked_at = time.monotonic()
            self.echo_note = None
            c = server.get_client(event.client_id)
            (say or log.info)("Echo linked: %s", c.name if c else event.client_id)
            asyncio.get_running_loop().create_task(self._approve(event.client_id))
        elif isinstance(event, ClientDisconnectedEvent):
            self._echo_linked.clear()
            self.stream = None
            reason = event.goodbye_reason.value if event.goodbye_reason else "connection lost"
            if reason == "concurrent_attempt":
                self.echo_note = ("the Echo's music player is held by another Sendspin server "
                                  "(it takes one at a time)")
            elif reason == "user_request":
                self.echo_note = "the Echo said stop"
            elif reason == "pairing_required":
                self.echo_note = ECHO_UNPAIRED_OFF
            else:
                self.echo_note = f"Echo link ended: {reason}"
            (say or log.warning)("%s", self.echo_note)

    async def _approve(self, client_id: str) -> None:
        """Let the Echo play without pairing.  The library activates no role of an unpaired client (so it gets no
        audio) until the operator approves it; this server only ever dials the Echo's own address and listens for
        nobody, so the client it reaches there is the Echo.  Kept in echo-pairing.json; the roles are activated now."""
        try:
            if await self.server_store.unpaired_approval(client_id) is None:
                await self.server_store.add_unpaired_approval(UnpairedApproval(client_id=client_id))
                log.info("Echo %s approved for unpaired playback", client_id)
            c = self.server.get_client(client_id)
            conn = c.connection if c else None
            if conn is not None:
                await conn.refresh_unpaired_approval()
                (log.debug if self._redialing else log.info)("Echo roles: %s", c.active_role_ids)
        except Exception as e:  # noqa: BLE001
            log.warning("approving the Echo: %s", e)

    def _echo_conn(self):
        """The Echo's live connection, whether or not it may play on it."""
        if not self.server or not self.echo_id:
            return None
        c = self.server.get_client(self.echo_id)
        return c if c is not None and c.is_connected else None

    def echo_client(self):
        """The Echo's connection when it can play: linked, and the player role active.  A link without that role takes
        the audio and plays none of it."""
        c = self._echo_conn()
        return c if c is not None and PLAYER_ROLE in c.active_role_ids else None

    @staticmethod
    def _no_role_note(c) -> str:
        """Why a linked Echo plays nothing, from its client/hello."""
        try:
            refuses = not c.is_paired and not c.info.unpaired_access.enabled
        except Exception:  # noqa: BLE001 - no hello yet
            return ECHO_NO_ROLE
        return ECHO_UNPAIRED_OFF if refuses else ECHO_NO_ROLE

    async def _check_paired(self) -> bool:
        tok = self.echo_token
        self.paired = bool(tok and await self.server_store.record_by_client_id(tok.client_id) is not None)
        if self.paired:
            self.pair_note = None
        return self.paired

    async def _try_pair(self, now_ok: bool = False) -> bool:
        """Pair with the Echo with its pairing token, once: both sides keep it (echo-pairing.json here), so the Echo plays
        this bridge after any restart of either, whatever its "without pairing" setting says.  True when paired now.
        Not while music plays to the Echo (a failed attempt closes the link), unless `now_ok` (the Echo plays nothing
        anyway).  A token that failed is not tried again until the bridge restarts."""
        tok = self.echo_token
        if tok is None or self._pairing or self._pair_failed:
            return self.paired
        if await self._check_paired():
            return True
        c = self._echo_conn()
        if c is None:
            return False
        if self.echo_id != tok.client_id:
            self.pair_note = "the pairing token is for another Echo than the one at this address"
            return False
        if not now_ok and self.echo_client() is not None and self.streaming():
            return False                            # music plays on the Echo now: pair at a quiet moment
        self._pairing = True
        try:
            attempt = PairingAttempt(method=PairMethod.PAIRING_PSK, pairing_psk=tok.pairing_psk,
                                     client_id=tok.client_id)
            await asyncio.wait_for(self.server.initiate_pairing(tok.client_id, attempt), PAIR_TIMEOUT_S)
        except Exception as e:  # noqa: BLE001
            self._pair_failed = True
            self.pair_note = (f"pairing with the Echo's token failed ({type(e).__name__}: {e}): the Echo plays only "
                              "while its setting \"Music Assistant without pairing\" is on")
            log.warning("%s", self.pair_note)
            return False
        finally:
            self._pairing = False
        if await self._check_paired():
            log.info("paired with the Echo: it plays this bridge whatever its \"without pairing\" setting says")
            return True
        self._pair_failed = True
        self.pair_note = "pairing with the Echo ended without a pairing record"
        log.warning("%s", self.pair_note)
        return False

    async def link_echo(self, timeout: float = 10, force: bool = False) -> bool:
        """Link the Echo so that it can play.  Dial it when it is not linked.  When it is linked without a player role,
        dial it again (it reads its "without pairing" setting at each hello, so one turned back on takes effect) at
        most every ROLELESS_REDIAL_S, or now with `force`."""
        if self.echo_client():
            return True
        async with self._link_lock:
            if self.echo_client():
                return True
            c = self._echo_conn()
            if c is not None:
                if time.monotonic() - self._linked_at < 3:
                    return False                    # just linked: its roles are on their way
                if not self.paired and await self._try_pair(now_ok=True):
                    for _ in range(30):             # paired just now: the role follows on this link, or after a dial
                        if self.echo_client():
                            return True
                        await asyncio.sleep(0.1)
                    force = True
                self.echo_note = self._no_role_note(c)
                if not force and time.monotonic() - self._roleless_dial_at < ROLELESS_REDIAL_S:
                    return False
                self._roleless_dial_at = time.monotonic()
                self._redialing = True
            try:
                self.server.disconnect_from_client(self.echo_url)  # forget a dial that ended for good, or the roleless link
                for _ in range(30):                 # the old link closes before the new one is dialed
                    if self._echo_conn() is None:
                        break
                    await asyncio.sleep(0.1)
                try:
                    await asyncio.wait_for(self.server.connect_to_client_and_wait(self.echo_url, for_playback=True),
                                           timeout)
                except Exception as e:  # noqa: BLE001
                    self.echo_note = f"Echo not reachable at {self.echo_url}: {e or type(e).__name__}"
                    return False
                await asyncio.sleep(1.5)            # a refusal (goodbye) comes right after the hello
            finally:
                self._redialing = False
            c = self._echo_conn()
            if c is not None and self.echo_client() is None:
                self.echo_note = self._no_role_note(c)
            return self.echo_client() is not None

    async def _echo_keeper(self) -> None:
        was = None
        while True:
            ok = await self.link_echo()
            if not self.paired and self._echo_conn() is not None:
                await self._try_pair()
            now = (ok, None if ok else self.echo_note)
            if now != was:
                (log.info if ok else log.warning)("Echo %s", "linked" if ok else f"not linked: {self.echo_note}")
                was = now
            await asyncio.sleep(ECHO_REDIAL_S)

    def _clear_echo(self, why: str, end: bool = False) -> None:
        """Drop what the Echo has buffered (seek, skip); `end` also ends its stream (silence until audio comes)."""
        s = self.stream
        if end:
            self.stream = None
        self._next_us = None
        if s is not None and not s.is_stopped:
            try:
                s.clear()
                if end:
                    s.stop()
            except Exception as e:  # noqa: BLE001
                log.debug("clear (%s): %s", why, e)

    async def _relay(self) -> None:
        while True:
            data, fmt = await self._chunks.get()
            client = self.echo_client()
            if client is None or self.paused_here or fmt.codec is not AudioCodec.PCM:
                if self.stream is not None:
                    self._clear_echo("not relaying", end=True)
                continue
            pf = fmt.pcm_format
            try:
                if self.stream is None or self.stream.is_stopped:
                    self.stream = client.group.start_stream()
                    self.stream.set_live_source(True)
                    self._next_us = None
                    log.info("streaming to the Echo (%d Hz, %d-bit, %d ch, %.1f s lead)",
                             pf.sample_rate, pf.bit_depth, pf.channels, self.lead_us / 1e6)
                now = self.server.clock.now_us()
                if self._next_us is None or self._next_us < now + MIN_LEAD_US:
                    if self._next_us is not None:
                        self.late += 1
                        log.info("audio came late: lead set again to %.1f s", self.lead_us / 1e6)
                    self._next_us = now + self.lead_us
                frames = len(data) // (pf.channels * pf.bit_depth // 8)
                self.stream.prepare_audio(data, PcmFormat(sample_rate=pf.sample_rate, bit_depth=pf.bit_depth,
                                                          channels=pf.channels))
                await self.stream.commit_audio(play_start_us=self._next_us)
                self.meter["relayed_bytes"] += len(data)
                self.meter["relayed_chunks"] += 1
                if self._next_us is not None:   # a clear (seek, skip) during the send starts the timeline again
                    self._next_us += frames * 1_000_000 // pf.sample_rate
            except StreamStoppedError:
                self.stream = None
            except Exception as e:  # noqa: BLE001
                log.warning("relay: %s", e)
                self.stream = None

    # ------------------------------------------------------------------ the handoff
    async def outputs(self, fresh: bool = False) -> dict | None:
        if fresh or self._outputs is None or time.monotonic() - self._outputs_at > OUTPUTS_CACHE_S:
            try:
                self._outputs = await deskstation.outputs()
                self._outputs_at = time.monotonic()
                if self._outputs_err:
                    log.info("outputs: the phone answers again")
                    self._outputs_err = None
            except deskstation.PhoneError as e:
                if str(e) != self._outputs_err:
                    log.warning("outputs: %s", e)
                    self._outputs_err = str(e)
                return None
        return self._outputs

    def _me(self, outs: dict | None) -> dict | None:
        return next((p for p in (outs or {}).get("players", []) if p.get("id") == self.player_id), None)

    def selected_here(self, outs: dict | None) -> bool:
        """The Echo is the phone's chosen output (or, without the agent, audio is flowing here)."""
        if outs is None:
            return self.streaming()
        me = self._me(outs)
        return bool(me and me.get("selected"))

    def streaming(self) -> bool:
        return time.monotonic() - self.last_audio < STREAMING_WINDOW_S

    async def turn_on(self) -> dict:
        """The phone's music to the Echo."""
        self.paused_here = False
        if not self.phone_connected:
            return {"ok": False, "reason": f"not joined to the phone's Sendspin server ({self.phone_url})"}
        if not await self.link_echo(force=True):
            return {"ok": False, "reason": self.echo_note}
        outs = await self.outputs(fresh=True)
        if outs is None:
            return {"ok": False, "reason": "the DeskStation agent did not answer (is the phone attached?)"}
        if not self.selected_here(outs):
            was = {"ids": [p["id"] for p in outs.get("players", []) if p.get("selected") and p["id"] != self.player_id],
                   "phone": bool(outs.get("phone"))}
            if was["ids"] or was["phone"]:
                self._save_restore(was)
            await deskstation.select([self.player_id], phone=False)
            self._outputs = None
            log.info("handoff: phone -> Echo (was on %s)", self._names(outs, was))
        self.since = time.time()
        return {"ok": True, **await self.status()}

    async def turn_off(self) -> dict:
        """The phone's music back to DeskStation: where it played before the Echo took it, if that is online; else
        another connected player (the desktop's "Desk PC"); else the phone's own speaker.  Never to an offline player,
        which would leave the music playing nowhere."""
        outs = await self.outputs(fresh=True)
        if outs is None:
            return {"ok": False, "reason": "the DeskStation agent did not answer (is the phone attached?)"}
        moved_to = None
        if self.selected_here(outs):
            back = self._back_to(outs)
            await deskstation.select(back["ids"], phone=back["phone"])
            self._outputs = None
            moved_to = self._names(outs, back)
            log.info("handoff: Echo -> %s", moved_to)
        self._clear_echo("netplay off", end=True)
        return {"ok": True, "moved_to": moved_to, **await self.status()}

    def _back_to(self, outs: dict) -> dict:
        players = [p for p in outs.get("players", []) if p["id"] != self.player_id]
        online = {p["id"] for p in players if p.get("connected")}
        was = self.restore or {"ids": [], "phone": False}
        ids = [i for i in was["ids"] if i in online]
        if ids or was["phone"]:
            return {"ids": ids, "phone": bool(was["phone"]) and not ids}
        others = [p["id"] for p in players if p["id"] in online and p.get("kind", "sendspin") == "sendspin"]
        if others:
            return {"ids": others[:1], "phone": False}
        return {"ids": [], "phone": True}

    def _save_restore(self, sel: dict) -> None:
        """Remembered across restarts (netplay-restore.json): where the phone played before the Echo took over."""
        self.restore = sel
        try:
            (self.dir / "netplay-restore.json").write_text(json.dumps(sel) + "\n")
        except OSError as e:
            log.warning("restore: %s", e)

    @staticmethod
    def _names(outs: dict, sel: dict) -> str:
        names = [p.get("name") or p["id"][:8] for p in outs.get("players", []) if p["id"] in sel["ids"]]
        return ", ".join(names + (["the phone's speaker"] if sel.get("phone") else [])) or "nothing"

    # ------------------------------------------------------------------ status
    def phone_state(self) -> str | None:
        if not self.phone_connected:
            return None
        if self.streaming():
            return "playing"
        prog = (self.song or {}).get("progress")
        if prog and not prog["paused"] and time.monotonic() - self.song_at < 30:
            return "playing"
        return "paused" if self.song else None

    async def status(self) -> dict:
        outs = await self.outputs()
        joined = self.selected_here(outs)
        host = self.phone_url.split("//")[-1].split(":")[0]
        echo = self.echo_client()
        conn = self._echo_conn()
        if echo is not None:
            note = None
        elif conn is not None and time.monotonic() - self._linked_at >= 3:
            note = self._no_role_note(conn)
        else:
            note = self.echo_note
        return {
            "source": SOURCE_NAME, "address": host,
            "playing_on": "echo" if joined else "deskstation", "echo_joined": joined,
            "players_note": "one output at a time: when the Echo is chosen on the phone, nothing else plays",
            # streaming: audio goes on to an Echo that can play it (not only: the phone sends audio here)
            "sync": False, "late": self.late,
            "streaming": self.streaming() and self.stream is not None and echo is not None,
            "paused_here": self.paused_here, "state": self.phone_state(), "since": self.since,
            "song": self.song if joined else None,
            "song_note": None if self.song or not joined else "the phone sent no song details yet",
            "remote": {"paired": True, "url": "DeskStation agent (127.0.0.1:47800)"},
            "phone_joined": self.phone_connected, "echo_linked": echo is not None,
            "echo_note": note, "echo_paired": self.paired, "pair_note": self.pair_note,
            "player": {"id": self.player_id, "name": PLAYER_NAME},
            "outputs": None if outs is None else {
                "phone": outs.get("phone"),
                "selected": [p.get("name") for p in outs.get("players", []) if p.get("selected")]},
        }

    def debug(self) -> dict:
        """The Echo link as the Sendspin library sees it, for GET /debug."""
        def safe(f):
            try:
                return f()
            except Exception as e:  # noqa: BLE001
                return f"<{type(e).__name__}: {e}>"
        out = {"echo_id": self.echo_id, "echo_note": self.echo_note, "paired": self.paired,
               "pair_note": self.pair_note, "token_for": self.echo_token.client_id if self.echo_token else None,
               "stream": None,
               "relay_queue": self._chunks.qsize(), "next_us_ahead_ms": None, "clients": [],
               "audio": {**self.meter, "peak_recent": round(self.meter["peak_recent"]),
                         "last_chunk_age_s": round(time.monotonic() - self.last_audio, 1)}}
        if self.server:
            now = self.server.clock.now_us()
            if self._next_us is not None:
                out["next_us_ahead_ms"] = (self._next_us - now) // 1000
            for c in self.server.clients:
                r = c.role("player@v1")
                out["clients"].append({
                    "id": c.client_id, "name": safe(lambda: c.name), "connected": c.is_connected,
                    "available": safe(lambda: c.available), "paired": safe(lambda: c.is_paired),
                    "admits_unpaired": safe(lambda: c.info.unpaired_access.enabled),
                    "negotiated": safe(lambda: c.negotiated_role_ids), "active": safe(lambda: c.active_role_ids),
                    "group_state": safe(lambda: str(c.group.playback_state)),
                    "group_stream": safe(lambda: c.group.has_active_stream),
                    "player": None if r is None else {
                        "stream_started": safe(lambda: r.stream_started), "volume": safe(lambda: r.volume),
                        "muted": safe(lambda: r.muted), "format": safe(lambda: str(r.preferred_format)),
                        "lead_ms": safe(lambda: r.required_lead_time_ms), "min_buffer_ms": safe(lambda: r.min_buffer_ms)},
                })
        if self.stream is not None:
            out["stream"] = {"stopped": self.stream.is_stopped, "live": self.stream.is_live}
        return out

    # ------------------------------------------------------------------ the Echo's volume
    def _player_role(self):
        c = self.echo_client()
        return c.role("player@v1") if c else None

    def volume(self) -> tuple[int | None, bool | None]:
        r = self._player_role()
        if r is None:
            return None, None
        try:
            return r.volume, r.muted
        except Exception:  # noqa: BLE001 - no state from the Echo yet
            return None, None

    def set_volume(self, percent: int | None = None, mute: bool | None = None) -> None:
        r = self._player_role()
        if r is None:
            raise RuntimeError(self.echo_note or "Echo not linked")
        if percent is not None:
            r.set_volume(max(0, min(100, int(percent))))
        if mute is not None:
            r.set_mute(bool(mute))
