#!/usr/bin/env python3
"""The Echo's own settings page (hassmic web.c, port 28931) from here, for its volumes: an alarm rings at the Echo's
Timer volume (productivity/alarm_volume.py AlarmVolume).

Nothing secret goes over the wire (the page is plain HTTP).  As the page does (web/app.js class Echo):
  login     an X25519 key pair kept in ./.echo_web_key; POST /api/login "<public key hex> <label>" waits for a short
            press of the Echo's action button (the ring shows that a login waits), then the key is approved for good
  requests  X-HM-Pub (our key), X-HM-Ctr (a number above every earlier one: microseconds of the clock, or the last
            one + 1) and X-HM-Mac = BLAKE2b-128 keyed with K over "METHOD\\nPATH\\nCTR\\nBODY", where
            K = BLAKE2b-256 keyed with X25519(our key, the Echo's) over "hassmic web 1" + Echo key + our key
  answers   carry X-HM-Mac = BLAKE2b-128 keyed with K over "RESP\\nCTR\\nBODY", checked here

    .venv/bin/python echoweb.py <echo-ip> login       # once: then press the Echo's action button
    .venv/bin/python echoweb.py <echo-ip> volumes     # what each kind of sound plays at now
"""
import hashlib, json, os, sys, time

import httpx
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives import serialization

PORT = 28931
KEY_FILE = "./.echo_web_key"


class NotApproved(Exception):
    """The Echo has not approved this key (run "echoweb.py <ip> login" and press the action button)."""


def _b2(data: bytes, size: int, key: bytes) -> bytes:
    return hashlib.blake2b(data, digest_size=size, key=key).digest()


def clamp100(v: int) -> int:
    return max(0, min(100, int(v)))


def kind_now(s: dict, kind: str, music: int) -> int:
    """What a kind of sound ("assistant", "timer", ...) plays at: the one volume without separate volumes, the music's
    plus its offset when it follows the music, else its own (main.c kinds[], settings.c *_volume*)"""
    if not s.get("separate_volumes"):
        return clamp100(music)
    if s.get(f"{kind}_volume_linked"):
        return clamp100(music + int(s.get(f"{kind}_volume_offset", 0)))
    return clamp100(s.get(f"{kind}_volume", music))


class EchoWeb:
    def __init__(self, host: str, port: int = PORT, key_file: str = KEY_FILE, label: str = "voice server",
                 timeout: float = 6.0):
        self.base = f"http://{host}:{port}"
        self.key_file, self.label, self.timeout = key_file, label, timeout
        self.echo_pub = None
        self.k = None
        self._load_key()

    # --- our key and counter ------------------------------------------------------------------------------------
    def _load_key(self) -> None:
        try:
            with open(self.key_file) as f:
                d = json.load(f)
            self.sk, self.last_ctr = bytes.fromhex(d["sk"]), int(d.get("ctr", 0))
        except (OSError, ValueError, KeyError):
            self.sk, self.last_ctr = os.urandom(32), 0
            self._save_key()
        self.pub = X25519PrivateKey.from_private_bytes(self.sk).public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)

    def _save_key(self) -> None:
        tmp = self.key_file + ".new"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"sk": self.sk.hex(), "ctr": self.last_ctr}, f)
        os.replace(tmp, self.key_file)

    def _next_ctr(self) -> str:
        self.last_ctr = max(time.time_ns() // 1000, self.last_ctr + 1)
        self._save_key()
        return str(self.last_ctr)

    # --- the Echo -------------------------------------------------------------------------------------------------
    def hello(self) -> dict:
        h = httpx.get(self.base + "/api/hello", timeout=self.timeout).json()
        pub = bytes.fromhex(h["pub"])
        if pub != self.echo_pub:                     # a reset Echo has a new key
            shared = X25519PrivateKey.from_private_bytes(self.sk).exchange(X25519PublicKey.from_public_bytes(pub))
            self.k = _b2(b"hassmic web 1" + pub + self.pub, 32, shared)
            self.echo_pub = pub
        return h

    def login(self) -> str:
        """"approved", "waiting" (for the action button) or "refused" (two logins at once, or it ran out)"""
        r = httpx.post(self.base + "/api/login", content=f"{self.pub.hex()} {self.label}", timeout=self.timeout)
        return r.json().get("login", "?")

    def call(self, method: str, path: str, body: str = "") -> bytes:
        if self.k is None:
            self.hello()
        raw, ctr = body.encode(), self._next_ctr()
        mac = _b2(f"{method}\n{path}\n{ctr}\n".encode() + raw, 16, self.k).hex()
        r = httpx.request(method, self.base + path, content=raw if method == "POST" else None, timeout=self.timeout,
                          headers={"X-HM-Pub": self.pub.hex(), "X-HM-Ctr": ctr, "X-HM-Mac": mac})
        if r.status_code == 401:
            raise NotApproved(f"the Echo at {self.base} has not approved this server: run "
                              f"\"echoweb.py <ip> login\" and press its action button")
        if r.status_code != 200:
            raise RuntimeError(f"{method} {path}: {r.status_code} {r.text[:200]}")
        if r.headers.get("X-HM-Mac") != _b2(f"RESP\n{ctr}\n".encode() + r.content, 16, self.k).hex():
            raise RuntimeError(f"{method} {path}: the answer is not signed by the Echo")
        return r.content

    def state(self) -> dict:
        return json.loads(self.call("GET", "/api/state"))

    def settings(self) -> dict:
        """{"volume": music volume, <setting name>: value, ...}"""
        st = self.state()
        out = {s["name"]: s["value"] for s in st.get("settings", [])}
        out["volume"] = st.get("volume", out.get("volume", 0))
        return out

    def set(self, values: dict) -> int:
        """Settings by name, in the order given; how many the Echo took"""
        body = "".join(f"{k}={int(v)}\n" for k, v in values.items())
        r = json.loads(self.call("POST", "/api/set", body))
        if r.get("errors"):
            raise RuntimeError(f"the Echo refused: {r['errors'].strip()}")
        return int(r.get("applied", 0))

    def volumes(self) -> dict:
        s = self.settings()
        music = int(s.get("volume", 0))
        return {"separate": bool(s.get("separate_volumes")), "music": music,
                **{k: kind_now(s, k, music) for k in ("assistant", "sounds", "timer", "call")},
                "settings": {k: v for k, v in s.items() if "volume" in k}}


def main():
    if len(sys.argv) < 3 or sys.argv[2] not in ("login", "volumes"):
        print(__doc__)
        sys.exit(2)
    w = EchoWeb(sys.argv[1])
    print(f"Echo: {w.hello().get('name')}")
    if sys.argv[2] == "login":
        t0, said = time.monotonic(), ""
        while time.monotonic() - t0 < 600:        # the Echo's own wait is a minute: asked again after it runs out
            got = w.login()
            if got != said:
                print({"waiting": "waiting: press the Echo's action button once (short press)",
                       "approved": "approved", "refused": "refused (another login at the same time?), asking again"
                       }.get(got, got), flush=True)
                said = got
            if got == "approved":
                break
            time.sleep(1)
        else:
            sys.exit("not approved within 10 minutes")
    v = w.volumes()
    print(f"separate volumes: {'on' if v['separate'] else 'off'}; music {v['music']}, voice replies {v['assistant']}, "
          f"timers {v['timer']}, Echo sounds {v['sounds']}, calls {v['call']}")


if __name__ == "__main__":
    main()
