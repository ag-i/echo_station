"""Minimal stdlib-only client for the search-api service (see SKILL.md).

Copy this file into another project or import it:

    from search_api_client import ai_search, web_search

    print(ai_search("What landed in Python 3.14?"))
    for r in web_search("gentoo openrc restart service"):
        print(r["title"], r["url"])

Config resolution order:
- base URL:  $SEARCH_API_BASE, else https://chat.example.com (chat-api,
             its /openapi.json; it replaced ai-search.example.com, 2026-12-12)
- API key:   $SEARCH_API_KEY, else .search_api_key next to this file (one line,
             git-ignored), else /etc/echo-station/search.env (never printed)

The server serializes each provider behind a lock — keep callers to one
in-flight request per provider or latencies will stack.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

KEY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".search_api_key")
ENV_FILE = "/etc/echo-station/search.env"
DEFAULT_BASE = "https://chat.example.com"
DEFAULT_CHAT_MODEL = "duckduckgo/gpt-5.4-mini"


class SearchApiError(RuntimeError):
    def __init__(self, status: int, type_: str, message: str):
        super().__init__(f"HTTP {status} {type_}: {message}")
        self.status = status
        self.type = type_


def _load_key() -> str:
    key = os.environ.get("SEARCH_API_KEY")
    if key:
        return key
    try:
        with open(KEY_FILE, encoding="utf-8") as fh:
            key = fh.read().strip()
        if key:
            return key
    except OSError:
        pass
    with open(ENV_FILE, encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("SEARCH_API_KEY="):
                return line.split("=", 1)[1].strip().strip("'\"")
    raise SearchApiError(0, "no_key", f"SEARCH_API_KEY not set and not found in {KEY_FILE} or {ENV_FILE}")


def _request(method: str, path: str, *, params: dict | None = None,
             body: dict | None = None, timeout: float = 30.0) -> dict:
    base = os.environ.get("SEARCH_API_BASE", DEFAULT_BASE).rstrip("/")
    url = base + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {_load_key()}",
        **({"Content-Type": "application/json"} if data else {}),
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read())
        except Exception:
            payload = {}
        err = payload.get("error", {})
        raise SearchApiError(exc.code, err.get("type", "error"),
                             err.get("message", str(exc))) from exc


def models() -> list[dict]:
    """Catalogue entries: id, provider, web_search, capabilities."""
    return _request("GET", "/v1/models")["data"]


def ai_search(prompt: str, model: str = DEFAULT_CHAT_MODEL, *,
              stream: bool = False, timeout: float = 120.0) -> str | dict:
    """Chat with web search; returns assistant text (or the raw JSON body if stream)."""
    payload = _request("POST", "/v1/chat/completions", timeout=timeout, body={
        "model": model, "web_search": True, "stream": stream,
        "messages": [{"role": "user", "content": prompt}],
    })
    if stream:
        return payload
    return payload["choices"][0]["message"]["content"]


def web_search(query: str, count: int = 5, *, kind: str = "organic",
               timeout: float = 30.0) -> list | dict:
    """Plain DuckDuckGo search. organic -> [{title, url, domain, snippet}]."""
    return _request("GET", "/search", timeout=timeout,
                    params={"q": query, "count": count, "kind": kind})["results"]


def rotate(provider: str) -> dict:
    """Advance the egress IP pool for one provider (manual fallback)."""
    return _request("POST", f"/v1/rotate?provider={urllib.parse.quote(provider)}",
                    timeout=60.0)


def logs(limit: int = 200, offset: int = 0, *, timeout: float = 30.0) -> list[dict]:
    """Recent request rows, newest first. Contains query text — handle as sensitive."""
    return _request("GET", "/api/logs", timeout=timeout,
                    params={"limit": limit, "offset": offset})["requests"]


def usage(window: str = "1d", *, timeout: float = 30.0) -> dict:
    """Usage aggregates for window 1h|1d|1w|1m|all."""
    return _request("GET", "/api/metrics", timeout=timeout, params={"window": window})


def prometheus(*, timeout: float = 30.0) -> str:
    """Raw Prometheus text exposition from GET /metrics."""
    base = os.environ.get("SEARCH_API_BASE", DEFAULT_BASE).rstrip("/")
    req = urllib.request.Request(base + "/metrics")  # open route: no auth
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode()
