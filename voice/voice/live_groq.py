"""voice/live.py's services on what this box already has: Groq (speech to text, the language model, Orpheus's voice, through
core/keypool.py's key pool) and the search-api service for the web.  The whole "agent" is a model with tools: `search` here
is two steps (a plain web search, then a model turn that boils the results down to what can be said in a breath).
"""
import asyncio
import collections
import logging
import threading
from datetime import datetime

from voice.live import OUT_RATE, resample

log = logging.getLogger("echo.live")

SHORT_CHARS, SHORT_KEPT = 60, 64          # phrases this short are kept as sound, this many of them (about 4 MB)

PREFERRED = ["llama-3.3-70b-versatile", "openai/gpt-oss-20b", "llama-3.1-8b-instant"]

BRIEF_SYSTEM = (
    "Today is {today}. Trust the search results over what you remember: the world has moved on since your training. "
    "You answer a spoken question from web search results, for a smart speaker. Reply in one or two short, simple "
    "sentences, under 35 words, the answer first, plain words, no links, no markdown. Use only what the results say; "
    "if they do not answer it, say that briefly. Give a date or source only when it matters."
)
SUMMARY_SYSTEM = (
    "Summarise this conversation between a user and their voice assistant in two or three short sentences, written "
    "to help the assistant next time: what was talked about, anything the user decided or asked to be reminded of, "
    "and anything about their life that came up. Plain text, no preamble."
)


def brief_system(extra: str = "") -> str:
    return BRIEF_SYSTEM.format(today=datetime.now().strftime("%A %d %B %Y")) + extra


class GroqServices:
    def __init__(self, brain, args):
        self.brain, self.a = brain, args
        self.model = None
        self.listed: set[str] = set()
        self.spoken: collections.OrderedDict[str, bytes] = collections.OrderedDict()      # short phrases, as sound
        self._search_api = None                 # whether search-api has a key here: asked once

    # --- model choice ------------------------------------------------------------------------------------------
    async def pick_model(self) -> str:
        """The first of --live-llm / PREFERRED that Groq lists for these keys (models come and go)."""
        if self.model:
            return self.model
        want = [self.a.live_llm] if self.a.live_llm != "auto" else PREFERRED
        try:
            listed = await asyncio.to_thread(
                lambda: {m.id for m in self.brain.groq.call("models", lambda c: c.models.list()).data})
        except Exception as e:
            log.warning("live: could not list Groq's models (%s): trying %s", e, want[0])
            listed = set(want)
        self.listed = listed
        for m in want:
            if m in listed:
                self.model = m
                break
        else:
            raise RuntimeError(f"none of {want} is available on these Groq keys")
        log.info("live: language model %s", self.model)
        return self.model

    def _extra(self) -> dict:
        return {"reasoning_effort": "low"} if "gpt-oss" in (self.model or "") else {}

    # --- Services ----------------------------------------------------------------------------------------------
    async def transcribe(self, pcm: bytes) -> str:
        return await asyncio.to_thread(self.brain.remote_stt, self.brain._wav(pcm, 16000))      # --stt api, or Groq

    async def readings(self, pcm: bytes) -> tuple[str, str] | None:
        """Two readings of call speech from the HTTP API (--stt api), asked at once: its own guess of the language, and
        English (agents/callagent/readings.py says why).  None without that API.  One that fails is ""; both: an error"""
        api = getattr(self.brain, "api_stt", None)
        if api is None:
            return None
        from voice.stt import record_utterance
        wav = self.brain._wav(pcm, 16000)
        auto, en = await asyncio.gather(asyncio.to_thread(api.transcribe, wav, None, False),
                                        asyncio.to_thread(api.transcribe, wav, "en", False), return_exceptions=True)
        if isinstance(auto, BaseException) and isinstance(en, BaseException):
            raise auto
        auto = "" if isinstance(auto, BaseException) else auto
        en = "" if isinstance(en, BaseException) else en
        record_utterance(wav, auto, {"en": en})
        return auto, en

    async def speak(self, text: str) -> bytes:
        if text in self.spoken:                 # "One moment.", "Volume 4.": said often, and worth having at once
            self.spoken.move_to_end(text)
            return self.spoken[text]
        rate, pcm = await asyncio.to_thread(self.brain.speak, text)
        pcm = resample(pcm, rate, OUT_RATE)
        if len(text) <= SHORT_CHARS:
            self.spoken[text] = pcm
            while len(self.spoken) > SHORT_KEPT:
                self.spoken.popitem(last=False)
        return pcm

    async def llm_stream(self, messages, tools):
        model = await self.pick_model()
        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue()
        stop = threading.Event()
        emit = lambda item: loop.call_soon_threadsafe(q.put_nowait, item)

        def create(client, use_tools):
            kw = dict(self._extra())
            if use_tools:
                kw.update(tools=tools, tool_choice="auto")
            return client.chat.completions.create(model=model, messages=messages, stream=True, temperature=0.4,
                                                  max_completion_tokens=300, **kw)

        def go(client):
            try:
                stream = create(client, True)
            except Exception as e:                       # llama sometimes writes a call as text and Groq refuses it
                if "tool" not in str(e).lower() or "fail" not in str(e).lower():
                    raise
                log.warning("live: tool call refused (%s): answering without tools", str(e)[:120])
                stream = create(client, False)
            calls: dict[int, dict] = {}
            try:
                for chunk in stream:
                    if stop.is_set():
                        break
                    if not chunk.choices:
                        continue
                    d = chunk.choices[0].delta
                    if d.content:
                        emit(("text", d.content))
                    for tc in d.tool_calls or []:
                        c = calls.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
                        c["id"] = tc.id or c["id"]
                        if tc.function:
                            c["name"] = tc.function.name or c["name"]
                            c["arguments"] += tc.function.arguments or ""
            finally:
                close = getattr(stream, "close", None)
                if close:
                    close()
            for i in sorted(calls):
                if calls[i]["name"] and not stop.is_set():
                    calls[i]["id"] = calls[i]["id"] or f"call_{i}"
                    emit(("tool", calls[i]))

        def work():
            try:
                self.brain.groq.call("live llm", go)
                emit(("end", None))
            except BaseException as e:                   # reported to the consumer; a thread has nowhere else
                emit(("error", e))

        fut = loop.run_in_executor(None, work)
        try:
            while True:
                kind, val = await q.get()
                if kind == "end":
                    break
                if kind == "error":
                    raise val
                yield kind, val
        finally:
            stop.set()                                   # a cut reply: the thread stops reading at the next chunk
            del fut

    async def _complete(self, system: str, user: str, max_tokens: int = 160) -> str:
        model = await self.pick_model()
        r = await asyncio.to_thread(self.brain.groq.call, "live brief", lambda c: c.chat.completions.create(
            model=model, temperature=0.2, max_completion_tokens=max_tokens, **self._extra(),
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}]))
        return (r.choices[0].message.content or "").strip()

    def _have_search_api(self) -> bool:
        if self._search_api is None:
            import search_api_client as sac
            try:
                sac._load_key()
                self._search_api = True
            except Exception:
                self._search_api = False
                log.info("live: no search-api key (SEARCH_API_KEY): searching with Groq's own browser tool")
        return self._search_api

    async def brief(self, query: str) -> str:
        """A search boiled down to what can be said: search-api's DuckDuckGo results and a model turn when this box
        has its key (about 2 s), else the model's own browser tool on Groq (gpt-oss, server side, several seconds)."""
        if self._have_search_api():
            try:
                return await self._brief_search_api(query)
            except Exception as e:
                log.warning("live: search-api failed (%s): trying Groq's browser tool", e)
        return await self._brief_browser(query)

    async def _brief_search_api(self, query: str) -> str:
        import search_api_client as sac
        rows = []
        try:
            rows = await asyncio.to_thread(sac.web_search, query, 5, timeout=15)
        except Exception as e:
            log.warning("live: web search failed (%s): asking the search AI", e)
        if isinstance(rows, list) and rows:
            ctx = "\n".join(f"- {r.get('title', '')}: {r.get('snippet', '')} ({r.get('domain', '')})" for r in rows[:5])
            return await self._complete(brief_system(), f"Question: {query}\n\nSearch results:\n{ctx}")
        text = await asyncio.to_thread(sac.ai_search, query, timeout=22)
        return await self._complete(brief_system(), f"Question: {query}\n\nAnswer found:\n{text}")

    async def _brief_browser(self, query: str) -> str:
        await self.pick_model()
        model = next((m for m in ("openai/gpt-oss-120b", "openai/gpt-oss-20b") if m in self.listed), None)
        if not model:
            raise RuntimeError("no gpt-oss model on these Groq keys for browser search")
        r = await asyncio.to_thread(self.brain.groq.call, "live search", lambda c: c.chat.completions.create(
            model=model, temperature=0.3, max_completion_tokens=600, reasoning_effort="low",
            tools=[{"type": "browser_search"}], tool_choice="required",
            messages=[{"role": "system", "content": brief_system(" Search the web first.").replace("from web search results", "after searching")},
                      {"role": "user", "content": query}]))
        return (r.choices[0].message.content or "").strip()

    async def summarise(self, transcript: str) -> str:
        return await self._complete(SUMMARY_SYSTEM, transcript, 200)
