"""Speech to text through an OpenAI-compatible HTTP API (POST <url>/audio/transcriptions, multipart: file, language,
response_format).  Here that is the Wispr Flow proxy at http://172.16.99.200:8899/v1 (its /openapi.json): a bearer key,
`model`, `prompt` and `temperature` are ignored by it, so the spelling hints Groq takes (song names, contacts) do nothing
there.  Nothing but the audio of one utterance is sent.

    st = ApiStt("http://172.16.99.200:8899/v1", key, language="en")
    text = st.transcribe(wav_bytes)         # raises SttError; the caller decides about a fallback
"""
import io
import json
import logging
import threading
import time
import uuid
import wave
from pathlib import Path

import httpx

from core.paths import ROOT

log = logging.getLogger("echo.stt")


class SttError(RuntimeError):
    pass


REC_DIR = Path(ROOT) / "recording"        # <uuid>.wav of every utterance sent to the API
REC_META = Path(ROOT) / "recording-metadata.jsonl"
_rec_lock = threading.Lock()


def record_utterance(wav: bytes, text: str, extra: dict | None = None) -> None:
    """Keep the audio sent to the API as recording/<uuid>.wav and one line about it in recording-metadata.jsonl."""
    try:
        name = str(uuid.uuid4())
        try:
            with wave.open(io.BytesIO(wav)) as w:
                dur = round(w.getnframes() / float(w.getframerate()), 2)
        except (wave.Error, EOFError, ZeroDivisionError):
            dur = 0
        REC_DIR.mkdir(exist_ok=True)
        (REC_DIR / f"{name}.wav").write_bytes(wav)
        line = json.dumps({"text": text, "file_name": name, "path": f"./recording/{name}.wav",
                           "audio_duration": dur, **(extra or {})}, ensure_ascii=False)
        with _rec_lock, open(REC_META, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception as e:                                    # recording must never break speech recognition
        log.warning("recording the utterance: %s", e)


class ApiStt:
    def __init__(self, url: str, key: str, language: str | None = None, timeout: float = 15.0):
        self.url = url.rstrip("/") + "/audio/transcriptions"
        self.language, self.timeout = language, timeout
        self.client = httpx.Client(headers={"Authorization": f"Bearer {key}"}, timeout=timeout)
        self.last_ms = 0.0

    def transcribe(self, wav: bytes, language: str | None = None, record: bool = True) -> str:
        """The words in a WAV (16-bit mono PCM), "" for silence.  One retry for a dropped connection or a 5xx"""
        data = {"model": "whisper-1", "response_format": "text"}
        lang = language or self.language
        if lang:
            data["language"] = lang
        last = None
        for attempt in (1, 2):
            t = time.monotonic()
            try:
                r = self.client.post(self.url, data=data, files={"file": ("utt.wav", wav, "audio/wav")})
            except httpx.HTTPError as e:
                last = SttError(f"{type(e).__name__}: {e}")
                continue
            self.last_ms = (time.monotonic() - t) * 1000
            if r.status_code == 200:
                text = r.text
                if r.headers.get("content-type", "").startswith("application/json"):
                    try:
                        text = r.json().get("text", "")
                    except ValueError:
                        text = ""
                text = " ".join(text.split())
                if record:
                    record_utterance(wav, text)
                return text
            msg = r.text[:200].replace("\n", " ")
            if r.status_code in (400, 401, 413):                       # not worth a second try: the request itself is wrong
                raise SttError(f"HTTP {r.status_code}: {msg}")
            last = SttError(f"HTTP {r.status_code}: {msg}")
        raise last

    def close(self) -> None:
        self.client.close()
