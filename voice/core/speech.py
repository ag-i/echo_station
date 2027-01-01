"""Speech to text for the Brain: WAV helpers, the recogniser's spelling hints, local or remote transcription."""
import io, logging, re, time, wave
import httpx

from voice import heardfix

from core.config import RATE
from core.turn import Turn

log = logging.getLogger("echo")


class SpeechMixin:
    """Turns what the Echo heard into words."""

    @staticmethod
    def _wav_pcm(data: bytes):
        """(rate, channels, pcm) from a WAV, trusting the chunks rather than the sizes: Groq streams
        its speech with a placeholder length in the header (it claimed 89478 s for 2 s of audio)."""
        if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
            raise ValueError("not a WAV")
        i, rate, ch, bits = 12, 24000, 1, 16
        while i + 8 <= len(data):
            cid, size, body = data[i:i + 4], int.from_bytes(data[i + 4:i + 8], "little"), i + 8
            if cid == b"fmt " and body + 16 <= len(data):
                ch = int.from_bytes(data[body + 2:body + 4], "little")
                rate = int.from_bytes(data[body + 4:body + 8], "little")
                bits = int.from_bytes(data[body + 14:body + 16], "little")
            elif cid == b"data":
                end = body + size if 0 < size <= len(data) - body else len(data)
                if bits != 16:
                    raise ValueError(f"{bits}-bit audio, expected 16")
                return rate, ch, data[body:end]
            step = size + (size & 1)
            i = body + step if 0 < step <= len(data) - body else len(data)
        raise ValueError("no data chunk in the WAV")

    @staticmethod
    def _wav(pcm: bytes, rate: int) -> bytes:
        """Groq wants a file, not raw samples."""
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
            w.writeframes(pcm)
        return buf.getvalue()

    def stt_hint(self) -> str:
        """Everything the recogniser should be told to spell right: song names and the phone contacts' names ("Admin" was
        heard as "Aur Main" on 2026-11-27)"""
        names = self.phone.contact_hint() if getattr(self, "phone", None) else ""
        return " ".join(x for x in (self.song_hint(), names) if x)

    def song_hint(self) -> str:
        """Recently played titles and artists, as a spelling hint for the recogniser: it wrote "Jaigo Gill" as
        "Jigogil", "Jiggy Gil" and "Jigyo Gil" (2026-11-23).  From the bridge's /history, fetched at most each 2 min."""
        if not self.a.music:
            return ""
        t, hint = getattr(self, "_hint", (0.0, ""))
        if time.monotonic() - t < 120:
            return hint
        names = []
        try:
            for h in httpx.get(f"{self.a.music}/history", timeout=1.5).json().get("history", [])[:15]:
                title = re.sub(r"\s*[\(\[|].*$", "", h.get("title") or "").strip()    # "(Official Video)", "| ..."
                artist = re.sub(r"\s*-\s*Topic$|VEVO$", "", h.get("artist") or "").strip()
                for n in (title, artist):
                    if n and n.lower() not in (x.lower() for x in names):
                        names.append(n)
        except Exception:
            names = []
        hint = f"{self.HINT_HEAD} {', '.join(names[:20])}." if names else ""
        self._hint = (time.monotonic(), hint)
        self._titles = names[:20]
        return hint

    def fix_heard(self, text: str) -> str:
        """What the recogniser wrote, with the play verb, a contact's name and a recent title mended where it is clear
        (voice/heardfix.py): the Wispr API takes no spelling hints, so names and Hindi titles come back wrong"""
        try:
            self.stt_hint()                               # refreshes the recent titles (cached for 2 min)
            ph = getattr(self, "phone", None)
            contacts = [ph.names.get(k, k) for k in ph.contacts] if ph else []
            fixed = heardfix.fix(text, contacts, getattr(self, "_titles", []))
        except Exception as e:                            # never lose what was said over a failed correction
            log.warning("fix_heard: %s", e)
            return text
        if fixed != text:
            log.info('heard "%s" -> mended to "%s"', text, fixed)
        return fixed

    def remote_stt(self, wav: bytes, hint: str = "") -> str:
        """A WAV to words through the HTTP API (--stt api), or Groq: the API first, and if it fails Groq's (when there is a key),
        so a slow or down API costs one request, not the assistant.  The API ignores the hint (Groq takes it)"""
        if self.api_stt is not None:
            try:
                return self.api_stt.transcribe(wav)
            except Exception as e:
                if self.groq is None:
                    raise
                log.warning("stt api failed (%s): Groq for this one", e)
        kw = {"language": self.a.stt_language} if self.a.stt_language else {}
        if hint:
            kw["prompt"] = hint
        r = self.groq.call("stt", lambda c: c.audio.transcriptions.create(
            file=("turn.wav", wav), model=self.a.stt_model, response_format="text", temperature=0, **kw))
        return (r if isinstance(r, str) else getattr(r, "text", "")).strip()

    def transcribe(self, turn: Turn) -> str:
        hint = self.stt_hint()
        if self.a.stt in ("groq", "api"):
            text = self.remote_stt(self._wav(bytes(turn.pcm), RATE), hint)
        else:
            segs, _ = self.stt.transcribe(turn.samples(), language="en", beam_size=1,
                                          condition_on_previous_text=False, initial_prompt=hint or None)
            text = " ".join(s.text.strip() for s in segs).strip()
        if hint and any(h in text.lower() for h in (self.HINT_HEAD.lower().rstrip(":"), "contacts:")):
            return ""                     # Whisper reading its hint back over near-silence, not something said
        return text
