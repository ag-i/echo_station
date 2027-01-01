"""ElevenLabs text to speech for the assistant's phone calls (only those: the Echo's own voice stays Groq's / Piper).

A pool of accounts (one key a line in .elevenlabs_keys, mode 600), used in rotation: each request goes to the next account
that is usable, and an account that says no (bad key, no credits left, rate limited, down) is set aside for a while and
the request goes on to the next.  The voice (a library voice: it must be saved to an account before a free account may
use it through the API) is checked and saved on every account by `check`:

    .venv/bin/python elevenlabs.py check            # each account: plan, credits, voice saved, a short test speech
    .venv/bin/python elevenlabs.py say "Hello"      # one request through the rotation, to sounds/elevenlabs_test.wav

Audio is requested as raw 16-bit 24 kHz mono PCM, what the assistant's voice pipeline (live.OUT_RATE) already speaks.  Only
the words to be spoken leave this PC.  Keys are never logged: an account is "key 3 (…b7a1)".
"""
import asyncio
import hashlib
import json
import logging
import os
import sys
import time
import wave

import httpx

log = logging.getLogger("echo.eleven")

API = "https://api.elevenlabs.io"
DEFAULT_VOICE = "9SsFrOutdZkCkU5hIoQm"            # Akshita (a Hindi library voice, free users allowed)
DEFAULT_MODEL = "eleven_flash_v2_5"               # the fast one: a phone call waits for it
RATE = 24000
PCM = "pcm_24000"
COOLDOWN = {401: 6 * 3600, 402: 3600, 429: 30.0}   # seconds an account rests after this answer (others: 20 s)
HERE = os.path.dirname(os.path.abspath(__file__))


class ElevenError(RuntimeError):
    pass


def read_keys(path: str) -> list[str]:
    try:
        with open(path) as f:
            keys = [ln.strip() for ln in f if ln.strip() and not ln.lstrip().startswith("#")]
    except OSError:
        return []
    return list(dict.fromkeys(keys))                # no doubles


class Account:
    def __init__(self, n: int, key: str):
        self.n, self.key = n, key
        self.tag = f"key {n} (…{key[-4:]})"
        self.voice = ""                              # the voice id on this account ("" until checked)
        self.ok = True                               # False: set aside for the session (a key that does not work)
        self.ready = None                            # None: not checked yet; True: a test speech worked; False: it did not
        self.rest_until = 0.0
        self.left = None                             # characters left this month, as last told
        self.tier = ""
        self.used = 0

    def usable(self) -> bool:
        return self.ok and self.ready is not False and time.monotonic() >= self.rest_until


class ElevenTts:
    def __init__(self, keys: list[str], voice: str = DEFAULT_VOICE, model: str = DEFAULT_MODEL, state: str | None = None,
                 timeout: float = 15.0, base: str = API):
        self.accounts = [Account(i + 1, k) for i, k in enumerate(keys)]
        self.voice, self.model, self.timeout, self.base = voice, model, timeout, base.rstrip("/")
        self.state = state
        self.next = 0
        self.client = httpx.Client(timeout=timeout)
        self.last_ms = 0.0
        self._load_state()

    # --- what a check found, kept across restarts ---------------------------------------------------------------
    @staticmethod
    def _id(key: str) -> str:
        return hashlib.sha256(key.encode()).hexdigest()[:16]

    def _load_state(self) -> None:
        try:
            with open(self.state) as f:
                saved = json.load(f)
        except (OSError, TypeError, ValueError):
            return
        for a in self.accounts:
            s = saved.get(self._id(a.key))
            if s and s.get("voice_for") == self.voice:
                a.voice, a.ok, a.left, a.tier, a.ready = s.get("voice", ""), s.get("ok", True), s.get("left"), s.get("tier", ""), s.get("ready")

    def save_state(self) -> None:
        if not self.state:
            return
        data = {self._id(a.key): {"n": a.n, "ok": a.ok, "voice": a.voice, "voice_for": self.voice, "left": a.left, "tier": a.tier, "ready": a.ready,
                                  "checked": time.strftime("%Y-%m-%d %H:%M")} for a in self.accounts}
        tmp = self.state + ".part"
        with open(tmp, "w") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, self.state)

    # --- a request -----------------------------------------------------------------------------------------------
    def _headers(self, a: Account) -> dict:
        return {"xi-api-key": a.key}

    def _post_tts(self, a: Account, text: str) -> httpx.Response:
        return self.client.post(f"{self.base}/v1/text-to-speech/{a.voice or self.voice}", params={"output_format": PCM},
                                headers=self._headers(a), json={"text": text, "model_id": self.model})

    def speak(self, text: str) -> bytes:
        """The text as 16-bit mono PCM at 24 kHz, from the next usable account; each is tried once at most"""
        text = " ".join(text.split())
        if not text:
            return b""
        usable = [a for a in self.accounts if a.usable()]
        if not usable:
            raise ElevenError("no ElevenLabs account is usable right now")
        start = self.next % len(self.accounts)
        order = sorted(usable, key=lambda a: (a.n - 1 - start) % len(self.accounts))      # rotation, starting at the next one
        last = "no account answered"
        for a in order:
            t = time.monotonic()
            try:
                r = self._post_tts(a, text)
            except httpx.HTTPError as e:
                a.rest_until = time.monotonic() + 20.0
                last = f"{a.tag}: {type(e).__name__}"
                log.warning("elevenlabs: %s", last)
                continue
            if r.status_code == 200 and len(r.content) > 400:
                self.next = a.n % len(self.accounts)                                          # the next one after this
                self.last_ms = (time.monotonic() - t) * 1000
                a.used += len(text)
                if a.left is not None:
                    a.left = max(0, a.left - len(text))
                return r.content
            detail = self._why(r)
            a.rest_until = time.monotonic() + COOLDOWN.get(r.status_code, 20.0)
            if r.status_code == 401 and "quota" not in detail.lower():
                a.ok = False                                                                  # a key that is no good
            last = f"{a.tag}: HTTP {r.status_code} {detail}"
            log.warning("elevenlabs: %s: set aside", last)
        raise ElevenError(last)

    @staticmethod
    def _why(r: httpx.Response) -> str:
        try:
            d = r.json().get("detail", r.json())
            return (d.get("message") or d.get("status") or str(d))[:160] if isinstance(d, dict) else str(d)[:160]
        except Exception:
            return r.text[:160].replace("\n", " ")

    async def aspeak(self, text: str) -> bytes:
        return await asyncio.to_thread(self.speak, text)

    # --- checking the accounts and saving the voice on each --------------------------------------------------------
    def check(self, a: Account, test: str = "Hello, this is a short test.") -> dict:
        """One account: its plan and credits, the voice saved on it (added from the library when missing), a test speech"""
        out = {"n": a.n, "tag": a.tag, "key": False, "tier": "", "left": None, "voice": False, "added": False, "speech": False, "error": ""}
        h = self._headers(a)
        try:
            r = self.client.get(f"{self.base}/v1/user/subscription", headers=h)
            if r.status_code != 200:
                out["error"] = f"key refused: HTTP {r.status_code} {self._why(r)}"
                a.ok, a.ready = False, False
                return out
            sub = r.json()
            out.update(key=True, tier=sub.get("tier", ""), left=max(0, sub.get("character_limit", 0) - sub.get("character_count", 0)))
            a.tier, a.left, a.ok = out["tier"], out["left"], True
            r = self.client.get(f"{self.base}/v1/voices/{self.voice}", headers=h)
            if r.status_code == 200:
                out["voice"] = True
            else:                                                                           # not on this account: save it
                out["added"] = self._add_voice(a, out)
                out["voice"] = out["added"]
            a.voice = self.voice if out["voice"] else ""
            if out["voice"] and out["left"] and out["left"] > len(test):
                r = self._post_tts(a, test)
                if r.status_code == 200 and len(r.content) > 4000:
                    out["speech"], out["pcm"], out["secs"] = True, r.content, round(len(r.content) / (RATE * 2), 1)
                else:
                    out["error"] = f"speech failed: HTTP {r.status_code} {self._why(r)}"
                    if r.status_code == 402:
                        out["error"] = "a free plan cannot use a library voice through the API (402)"
                    elif r.status_code == 401:
                        out["error"] = f"the account is blocked: {self._why(r)}"
            elif out["voice"]:
                out["error"] = "no credits left this month"
        except httpx.HTTPError as e:
            out["error"] = f"{type(e).__name__}: {e}"
        a.ok = bool(out["key"])
        a.ready = bool(out["speech"])
        if not out["speech"] and out["key"] and a.left == 0:
            a.rest_until = time.monotonic() + 3600
        return out

    def _add_voice(self, a: Account, out: dict) -> bool:
        """The voice from the shared library into this account's own (a free account may use library voices only so)"""
        h = self._headers(a)
        r = self.client.get(f"{self.base}/v1/shared-voices", headers=h, params={"search": self.voice, "page_size": 5})
        owner = next((v.get("public_owner_id") for v in (r.json().get("voices", []) if r.status_code == 200 else [])
                      if v.get("voice_id") == self.voice), None)
        if not owner:
            out["error"] = f"the voice is not in the shared library (HTTP {r.status_code})"
            return False
        r = self.client.post(f"{self.base}/v1/voices/add/{owner}/{self.voice}", headers=h, json={"new_name": "Akshita"})
        if r.status_code != 200:
            out["error"] = f"could not save the voice: HTTP {r.status_code} {self._why(r)}"
            return False
        new = r.json().get("voice_id") or self.voice
        r = self.client.get(f"{self.base}/v1/voices/{new}", headers=h)
        if r.status_code == 200 and new != self.voice:                                     # saved under an id of its own
            out["error"] = f"saved as {new}"
            a.voice = new
        return r.status_code == 200

    def check_all(self, test: str = "Hello, this is a short test.") -> list[dict]:
        res = [self.check(a, test) for a in self.accounts]
        self.save_state()
        return res


class VoiceOverride:
    """Services for one call: speech to text and the model as they are, the voice ElevenLabs's (Groq's/Piper's when it fails)"""

    def __init__(self, base, tts: ElevenTts):
        self.base, self.tts = base, tts

    def __getattr__(self, name):
        return getattr(self.base, name)

    async def speak(self, text: str) -> bytes:
        try:
            return await self.tts.aspeak(text)
        except Exception as e:
            log.warning("elevenlabs failed (%s): the usual voice for this one", e)
            return await self.base.speak(text)


def main(argv: list[str]) -> int:
    keys_file = os.path.join(HERE, ".elevenlabs_keys")
    tts = ElevenTts(read_keys(keys_file), state=os.path.join(HERE, ".elevenlabs_state.json"))
    if not tts.accounts:
        print(f"no keys in {keys_file}")
        return 1
    if argv[:1] == ["check"]:
        sample = None
        for r in tts.check_all():
            line = f"{r['tag']:<16} " + ("key ok" if r["key"] else "KEY REFUSED") + f", {r['tier'] or '-':<5} "
            line += f"{r['left'] if r['left'] is not None else '-':>6} credits, voice " + ("saved now" if r["added"] else "present" if r["voice"] else "MISSING")
            line += ", speech " + (f"ok ({r['secs']} s)" if r["speech"] else "FAILED") + (f"  [{r['error']}]" if r["error"] else "")
            print(line)
            if r["speech"] and sample is None:
                sample = r["pcm"]
        ok = [a for a in tts.accounts if a.ok and a.ready]
        print(f"\n{len(ok)} of {len(tts.accounts)} accounts can speak with this voice; credits left in them: {sum(a.left or 0 for a in ok)}")
        if sample:
            path = os.path.join(HERE, "sounds", "elevenlabs_test.wav")
            with wave.open(path, "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE); w.writeframes(sample)
            print("a sample of the voice:", path)
        return 0 if ok else 2
    if argv[:1] == ["say"] and len(argv) > 1:
        pcm = tts.speak(" ".join(argv[1:]))
        path = os.path.join(HERE, "sounds", "elevenlabs_test.wav")
        with wave.open(path, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE); w.writeframes(pcm)
        print(f"{len(pcm) / (RATE * 2):.1f} s of speech in {tts.last_ms:.0f} ms through {[a.tag for a in tts.accounts if a.used][-1]} -> {path}")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
