"""Model access, stdlib only. A model is `provider:name`, with a family used for the cross-family rules.

  anthropic:<model>    ANTHROPIC_API_KEY
  openai:<model>       OPENAI_API_KEY (OPENAI_BASE_URL to override)
  gemini:<model>       GEMINI_API_KEY, through Google's OpenAI-compatible endpoint
  local:<model>        any OpenAI-compatible server: CROSSHAND_LOCAL_BASE_URL (default http://localhost:11434/v1, Ollama)
  sidecar:<model>      a Sidecar gateway on this computer (SIDECAR_URL, default http://127.0.0.1:8788; SIDECAR_TOKEN),
                       e.g. sidecar:claude-code/sonnet, sidecar:codex/default, sidecar:local/qwen3. Sidecar's own answer
                       cache is always off; the backend and model that answered are recorded with every reply.
  mock:<a|b|c>         deterministic stand-ins for CI and dry runs; every number they produce is labelled mock

Replies that stop at the token cap, come back empty or are refusals are retried once, then returned with
status "error". They never count as a method's failure. Every real call is cached on disk by a hash of the
request, so a rerun costs nothing and gives the same replies.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional, Union

LOCAL_FAMILIES = {
    "qwen": "alibaba", "llama": "meta", "mistral": "mistral", "mixtral": "mistral", "gemma": "google", "phi": "microsoft",
    "deepseek": "deepseek", "granite": "ibm", "olmo": "ai2", "command": "cohere", "gpt-oss": "openai", "smollm": "huggingface",
}


@dataclass
class Reply:
    text: str
    status: str = "ok"  # ok | error
    error: Optional[str] = None
    cached: bool = False
    meta: Optional[dict] = None  # who answered, measured time and usage, when the provider reports them


@dataclass
class Model:
    provider: str
    name: str
    family: str
    effort: Optional[str] = None  # anthropic output_config.effort / openai reasoning_effort

    @property
    def id(self) -> str:
        return f"{self.provider}:{self.name}"

    @property
    def is_mock(self) -> bool:
        return self.provider == "mock"


def parse_model(spec: str, family: Optional[str] = None) -> Model:
    if ":" not in spec:
        raise ValueError(f"model must be provider:name, got {spec!r}")
    provider, name = spec.split(":", 1)
    if provider not in ("anthropic", "openai", "gemini", "local", "sidecar", "mock"):
        raise ValueError(f"unknown provider {provider!r}")
    if family is None:
        if provider in ("anthropic", "openai"):
            family = provider
        elif provider == "gemini":
            family = "google"
        elif provider == "mock":
            family = f"mock-{name}"
        elif provider == "sidecar":
            route, _, rest = name.partition("/")
            family = {"claude-code": "anthropic", "codex": "openai", "gemini": "google"}.get(route) or next(
                (f for k, f in LOCAL_FAMILIES.items() if rest.lower().startswith(k)), f"sidecar-{route}")
        else:
            family = next((f for k, f in LOCAL_FAMILIES.items() if name.lower().startswith(k)), f"local-{name.split(':')[0]}")
    return Model(provider, name, family)


class ProviderError(RuntimeError):
    pass


class UsageLimit(ProviderError):
    """The provider is paused at a plan's usage limit for longer than is worth waiting: stop the run, resume later."""


def _post(url: str, body: dict[str, Any], headers: dict[str, str], timeout: float = 180.0) -> dict[str, Any]:
    data = json.dumps(body).encode()
    for attempt in range(4):
        req = urllib.request.Request(url, data=data, headers={"content-type": "application/json", **headers}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:400]
            if e.code in (429, 500, 502, 503, 529) and attempt < 3:
                time.sleep(3 * (attempt + 1))
                continue
            raise ProviderError(f"HTTP {e.code}: {detail}") from None
        except urllib.error.URLError as e:
            if attempt < 3:
                time.sleep(2)
                continue
            raise ProviderError(f"cannot reach {url}: {e.reason}") from None
    raise ProviderError("request failed")


Msgs = Union[str, list]


def _messages(user: Msgs) -> list[dict[str, str]]:
    """One user message, or a whole conversation; consecutive turns of one role are merged, as APIs require."""
    if isinstance(user, str):
        return [{"role": "user", "content": user}]
    out: list[dict[str, str]] = []
    for m in user:
        if out and out[-1]["role"] == m["role"]:
            out[-1] = {"role": m["role"], "content": out[-1]["content"] + "\n\n" + m["content"]}
        else:
            out.append({"role": m["role"], "content": m["content"]})
    return out


def _anthropic(m: Model, system: str, user: Msgs, max_tokens: int) -> tuple[str, str]:
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise ProviderError("ANTHROPIC_API_KEY is not set")
    base = os.environ.get("CROSSHAND_ANTHROPIC_BASE_URL", "https://api.anthropic.com").rstrip("/")
    # no temperature: current Claude models reject sampling parameters; thinking counts against max_tokens
    body: dict[str, Any] = {"model": m.name, "max_tokens": max_tokens, "messages": _messages(user)}
    if system:
        body["system"] = system
    if m.effort:
        body["output_config"] = {"effort": m.effort}
    out = _post(f"{base}/v1/messages", body, {"x-api-key": key, "anthropic-version": "2023-06-01"})
    text = "".join(p.get("text", "") for p in out.get("content", []) if p.get("type") == "text")
    return text, {"max_tokens": "max_tokens", "refusal": "refusal"}.get(out.get("stop_reason") or "", "ok")


def _openai_compatible(m: Model, system: str, user: Msgs, max_tokens: int, base: str, key: Optional[str], hosted: bool) -> tuple[str, str]:
    msgs = ([{"role": "system", "content": system}] if system else []) + _messages(user)
    body: dict[str, Any] = {"model": m.name, "messages": msgs}
    if hosted:
        body["max_completion_tokens"] = max_tokens  # includes reasoning tokens; no temperature (reasoning models reject it)
        if m.effort:
            body["reasoning_effort"] = m.effort
    else:
        body["max_tokens"] = max_tokens
        body["temperature"] = 0
    out = _post(f"{base.rstrip('/')}/chat/completions", body, {"authorization": f"Bearer {key}"} if key else {})
    try:
        ch = out["choices"][0]
        text = ch["message"].get("content") or ""
    except (KeyError, IndexError, AttributeError):
        raise ProviderError(f"unexpected response: {json.dumps(out)[:300]}") from None
    return text, {"length": "max_tokens", "content_filter": "refusal"}.get(ch.get("finish_reason") or "", "ok")


SIDECAR_TEMPERATURE = 0  # one fixed answer per input on servers that take it; Claude Code and Codex can't (x-sidecar-ignored)
SIDECAR_WAIT_LIMIT = 900  # seconds; a longer pause stops the run, and a rerun picks up where it stopped


def _sidecar(m: Model, system: str, user: Msgs, max_tokens: int) -> tuple[str, str, dict]:
    """Claude Messages format to Sidecar. Its answer cache is off; Claude Code runs with its own prompt and tools off."""
    token = os.environ.get("SIDECAR_TOKEN")
    if not token:
        raise ProviderError("SIDECAR_TOKEN is not set (sidecar token prints it)")
    base = os.environ.get("SIDECAR_URL", "http://127.0.0.1:8788").rstrip("/")
    body: dict[str, Any] = {"model": m.name, "max_tokens": max_tokens, "messages": _messages(user),
                            "sidecar": {"use_cache": False}, "temperature": SIDECAR_TEMPERATURE}
    if system:
        body["system"] = system
    data = json.dumps(body).encode()
    hdrs = {"content-type": "application/json", "x-api-key": token, "anthropic-version": "2023-06-01"}
    for attempt in range(6):
        t0 = time.time()
        req = urllib.request.Request(f"{base}/v1/messages", data=data, headers=hdrs, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=1800) as resp:
                out = json.loads(resp.read().decode())
                h = {k.lower(): v for k, v in resp.headers.items()}
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:400]
            if e.code == 429:
                wait = int(e.headers.get("retry-after") or 30)
                if wait > SIDECAR_WAIT_LIMIT or attempt == 5:
                    raise UsageLimit(f"{m.name} is paused for about {wait // 60} minutes: {detail}") from None
                time.sleep(wait + 1)
                continue
            if e.code in (502, 500) and attempt < 2:
                time.sleep(5)
                continue
            raise ProviderError(f"HTTP {e.code}: {detail}") from None
        except urllib.error.URLError as e:
            raise ProviderError(f"cannot reach Sidecar at {base}: {e.reason}; is it running (sidecar status)?") from None
        if h.get("x-sidecar-cache") == "hit":
            raise ProviderError("Sidecar answered from its cache, which this benchmark never asks for")
        text = "".join(p.get("text", "") for p in out.get("content", []) if p.get("type") == "text")
        meta = {"adapter": h.get("x-sidecar-adapter"), "served_model": h.get("x-sidecar-model") or out.get("model"),
                "ignored": h.get("x-sidecar-ignored"), "usage": out.get("usage"), "seconds": round(time.time() - t0, 2)}
        return text, {"max_tokens": "max_tokens", "refusal": "refusal"}.get(out.get("stop_reason") or "", "ok"), meta
    raise ProviderError("request failed")


def _call(m: Model, system: str, user: Msgs, max_tokens: int) -> tuple[str, str, dict]:
    if m.provider == "sidecar":
        return _sidecar(m, system, user, max_tokens)
    t0 = time.time()
    text, stop = _call_api(m, system, user, max_tokens)
    return text, stop, {"adapter": m.provider, "served_model": m.name, "seconds": round(time.time() - t0, 2)}


def _call_api(m: Model, system: str, user: Msgs, max_tokens: int) -> tuple[str, str]:
    if m.provider == "anthropic":
        return _anthropic(m, system, user, max_tokens)
    if m.provider == "openai":
        key = os.environ.get("OPENAI_API_KEY")
        if not key:
            raise ProviderError("OPENAI_API_KEY is not set")
        return _openai_compatible(m, system, user, max_tokens, os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"), key, True)
    if m.provider == "gemini":
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise ProviderError("GEMINI_API_KEY is not set")
        return _openai_compatible(m, system, user, max_tokens, "https://generativelanguage.googleapis.com/v1beta/openai", key, True)
    if m.provider == "local":
        base = os.environ.get("CROSSHAND_LOCAL_BASE_URL", "http://localhost:11434/v1")
        return _openai_compatible(m, system, user, max_tokens, base, os.environ.get("CROSSHAND_LOCAL_API_KEY"), False)
    raise ProviderError(f"no client for {m.provider}")


class Client:
    """Calls models with an on-disk cache. `mock` handles provider 'mock' (see mock.py)."""

    def __init__(self, cache_dir: Optional[str | Path] = None, mock: Optional[Callable[[Model, str, str, dict], str]] = None) -> None:
        self.cache = Path(cache_dir) if cache_dir else None
        if self.cache:
            self.cache.mkdir(parents=True, exist_ok=True)
        self.mock = mock
        self.calls = 0

    def chat(self, m: Model, system: str, user: Msgs, max_tokens: int = 4000, ctx: Optional[dict] = None) -> Reply:
        if m.is_mock:
            if self.mock is None:
                raise ProviderError("mock model without a mock responder")
            return Reply(self.mock(m, system, user, ctx or {}))
        parts = [m.id, m.effort, system, user, max_tokens] + ([f"temperature={SIDECAR_TEMPERATURE}"] if m.provider == "sidecar" else [])
        key = hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()
        path = self.cache / f"{key}.json" if self.cache else None
        if path and path.exists():
            d = json.loads(path.read_text())
            return Reply(d["text"], d["status"], d.get("error"), cached=True, meta=d.get("meta"))
        reply = Reply("", "error", "not called")
        for _ in range(2):  # one retry for incomplete replies
            self.calls += 1
            try:
                text, stop, meta = _call(m, system, user, max_tokens)
            except UsageLimit:
                raise
            except ProviderError as e:
                reply = Reply("", "error", str(e)[:300])
                break
            if stop == "ok" and text.strip():
                reply = Reply(text, meta=meta)
                break
            reply = Reply(text, "error", "empty" if stop == "ok" else stop, meta=meta)
        if path and reply.status == "ok":  # errors are never cached, so a rerun retries them
            path.write_text(json.dumps({"model": m.id, "text": reply.text, "status": reply.status, "error": reply.error,
                                        "meta": reply.meta}))
        return reply
