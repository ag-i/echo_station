"""voice/live.py's services with no public AI API (2026-12-09: "use gemma4:12b ollama for everything, no public api"):
the language model is Ollama's --llm (gemma4:12b on 172.16.99.251), speech to text is --stt (the API at
172.16.99.200:8899, with no Groq fallback), the voice is --tts (Kokoro).  Used by live mode and by phone calls.

Ollama's own /api/chat, not its OpenAI-style endpoint: only the native one takes keep_alive (the 12B stays loaded for
the rest of the assistant, and a reload costs 4-7 s) and think=false.  gemma4 thinks by default: 4.4 s to the first
word on a call, against 0.2 s without (measured 2026-12-09).  The context is Ollama's default, the same as
core/brain.py's: a request with another num_ctx would make Ollama load the model again.
"""
import asyncio
import json
import logging

import httpx

from voice.live_groq import SUMMARY_SYSTEM, GroqServices, brief_system

log = logging.getLogger("echo.live")


def native_messages(messages: list[dict]) -> list[dict]:
    """OpenAI-style history (as voice/live.py and agents/callagent keep it) in Ollama's form: a tool call's arguments as
    an object, a tool's answer named by the tool rather than by the call's id"""
    names: dict[str, str] = {}
    out = []
    for m in messages:
        m = dict(m)
        if m.get("tool_calls"):
            calls = []
            for c in m["tool_calls"]:
                f = c.get("function") or {}
                names[c.get("id") or ""] = f.get("name") or ""
                args = f.get("arguments")
                if isinstance(args, str):
                    try:
                        args = json.loads(args or "{}")
                    except ValueError:
                        args = {}
                calls.append({"function": {"name": f.get("name") or "", "arguments": args or {}}})
            m["tool_calls"] = calls
        if m.get("role") == "tool":
            m = {"role": "tool", "content": m.get("content") or "", "tool_name": names.get(m.get("tool_call_id") or "", "")}
        if m.get("content") is None:
            m["content"] = ""
        out.append(m)
    return out


class OllamaServices(GroqServices):
    """GroqServices' speech and voice (the brain's: --stt and --tts), with the model on Ollama"""
    context = 4096                       # tokens: Ollama's default, what `ollama ps` shows for the loaded model (live.fit)

    def __init__(self, brain, args):
        super().__init__(brain, args)
        live = getattr(args, "live_llm", "auto") or "auto"
        self.model = args.llm if live == "auto" or "/" in live or live.startswith("llama-3") else live
        self.url = args.ollama.rstrip("/")
        self.timeout = httpx.Timeout(getattr(args, "llm_timeout", 60.0), connect=5.0)

    async def pick_model(self) -> str:
        return self.model

    def _body(self, messages, tools=None, *, stream: bool, temperature: float, max_tokens: int) -> dict:
        body = {"model": self.model, "messages": native_messages(messages), "stream": stream, "think": False,
                "keep_alive": self.a.keep_alive, "options": {"temperature": temperature, "num_predict": max_tokens}}
        if tools:
            body["tools"] = tools
        return body

    async def llm_stream(self, messages, tools):
        """("text", str) as the model writes, then ("tool", {"id", "name", "arguments"}) for each call it made.  A cut
        reply (the generator closed) closes the request, and Ollama stops writing"""
        calls = []
        body = self._body(messages, tools, stream=True, temperature=0.4, max_tokens=300)
        async with httpx.AsyncClient(timeout=self.timeout) as c:
            async with c.stream("POST", f"{self.url}/api/chat", json=body) as r:
                if r.status_code != 200:
                    raise RuntimeError(f"ollama {r.status_code}: {(await r.aread())[:200]!r}")
                async for line in r.aiter_lines():
                    if not line.strip():
                        continue
                    d = json.loads(line)
                    if d.get("error"):
                        raise RuntimeError(f"ollama: {d['error']}")
                    msg = d.get("message") or {}
                    if msg.get("content"):
                        yield "text", msg["content"]
                    for tc in msg.get("tool_calls") or []:
                        f = tc.get("function") or {}
                        calls.append({"id": tc.get("id") or f"call_{len(calls)}", "name": f.get("name") or "",
                                      "arguments": json.dumps(f.get("arguments") or {})})
                    if d.get("done"):
                        break
        for call in calls:
            if call["name"]:
                yield "tool", call

    async def _complete(self, system: str, user: str, max_tokens: int = 160) -> str:
        body = self._body([{"role": "system", "content": system}, {"role": "user", "content": user}],
                          stream=False, temperature=0.2, max_tokens=max_tokens)
        async with httpx.AsyncClient(timeout=self.timeout) as c:
            r = await c.post(f"{self.url}/api/chat", json=body)
            r.raise_for_status()
            return ((r.json().get("message") or {}).get("content") or "").strip()

    def _have_search_api(self) -> bool:
        if self._search_api is None:
            import search_api_client as sac
            try:
                sac._load_key()
                self._search_api = True
            except Exception:
                self._search_api = False
                log.info("live: no search-api key (SEARCH_API_KEY): no web search")
        return self._search_api

    async def brief(self, query: str) -> str:
        """A web search boiled down by the model: the search service's plain DuckDuckGo results, else its AI search
        (duck.ai with web search, ~25 s) when plain search fails upstream or finds nothing. No Groq."""
        if not self._have_search_api():
            return "I can't search the web from here: there is no search service set up."
        import search_api_client as sac
        rows = []
        try:
            rows = await asyncio.to_thread(sac.web_search, query, 5, timeout=8)
        except Exception as e:
            log.warning("live: web search failed (%s): asking the search AI", e)
        if isinstance(rows, list) and rows:
            ctx = "\n".join(f"- {r.get('title', '')}: {r.get('snippet', '')} ({r.get('domain', '')})" for r in rows[:5])
            return await self._complete(brief_system(), f"Question: {query}\n\nSearch results:\n{ctx}")
        try:
            text = await asyncio.to_thread(sac.ai_search, query, timeout=38)
        except Exception as e:
            log.warning("live: search AI failed too (%s)", e)
            return "The web search isn't working right now."
        if not (isinstance(text, str) and text.strip()):
            return "I couldn't find anything on that."
        return await self._complete(brief_system(), f"Question: {query}\n\nAnswer found:\n{text}")

    async def summarise(self, transcript: str) -> str:
        return await self._complete(SUMMARY_SYSTEM, transcript, 200)
