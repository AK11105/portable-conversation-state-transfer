"""Minimal provider clients (stdlib only). Used by the LLM extractor and the behavioral harness.

  anthropic   ANTHROPIC_API_KEY, optional PCST_ANTHROPIC_BASE_URL (default https://api.anthropic.com)
  openai      OPENAI_API_KEY, optional OPENAI_BASE_URL (default https://api.openai.com/v1)
  local       OpenAI-compatible server (Ollama, vLLM, llama.cpp): PCST_LOCAL_BASE_URL
              (default http://localhost:11434/v1), optional PCST_LOCAL_API_KEY
  mock        deterministic, offline; for tests

Each client takes a ProviderPayload.request (as built by pcst.adapters) and returns the reply text.

Current models think before they answer, and on Anthropic's 5.x models the thinking counts against
`max_tokens` and can't be turned off; sampling parameters such as `temperature` are rejected there,
and OpenAI's reasoning models reject a non-default temperature too. So no client forces a temperature
on a hosted model, and a reply that stops at the token cap, comes back empty or is a refusal raises
`IncompleteReply` instead of being returned as if it were an answer. Benchmarks count those as errors,
never as failures of the method under test.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Optional


class ProviderError(RuntimeError):
    pass


class IncompleteReply(ProviderError):
    """The model stopped at the token cap, refused, or returned no text."""

    def __init__(self, reason: str, text: str = "") -> None:
        super().__init__(f"incomplete reply ({reason})")
        self.reason = reason
        self.text = text


# Defaults checked on 25 Dec 2026. OpenAI shut down gpt-5 on 11 Dec 2026 and names gpt-6.2-sol as its replacement
# (https://developers.openai.com/api/docs/deprecations). Override with --model or PCST_<PROVIDER>_MODEL.
DEFAULT_MODELS: dict[str, str] = {
    "anthropic": "claude-sonnet-5-6",
    "openai": "gpt-6.2-sol",
    "local": "qwen2.5:7b-instruct",
}


def default_model(provider: str) -> str:
    key = "local" if provider in ("local", "ollama", "vllm") else provider
    return os.environ.get(f"PCST_{key.upper()}_MODEL") or DEFAULT_MODELS.get(key, DEFAULT_MODELS["local"])


def _post(url: str, body: dict[str, Any], headers: dict[str, str], timeout: float = 120.0, retries: int = 2) -> dict[str, Any]:
    data = json.dumps(body).encode()
    last: Optional[Exception] = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, headers={"content-type": "application/json", **headers}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:500]
            if e.code in (429, 500, 502, 503, 529) and attempt < retries:
                time.sleep(2 * (attempt + 1))
                last = ProviderError(f"{e.code}: {detail}")
                continue
            raise ProviderError(f"HTTP {e.code} from {url}: {detail}") from None
        except urllib.error.URLError as e:
            last = ProviderError(f"cannot reach {url}: {e.reason}")
            if attempt < retries:
                time.sleep(1)
                continue
    raise last or ProviderError("request failed")


def _check(text: str, stop: Optional[str], cap_stops: tuple[str, ...], refusal_stops: tuple[str, ...]) -> str:
    if stop in refusal_stops:
        raise IncompleteReply("refusal", text)
    if stop in cap_stops:
        raise IncompleteReply("max_tokens", text)
    if not text.strip():
        raise IncompleteReply("empty", text)
    return text


def call_anthropic(request: dict[str, Any]) -> str:
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise ProviderError("ANTHROPIC_API_KEY is not set")
    base = os.environ.get("PCST_ANTHROPIC_BASE_URL", "https://api.anthropic.com").rstrip("/")
    # temperature only if the caller set it: current Claude models reject sampling parameters
    body = {k: v for k, v in request.items() if k in ("model", "max_tokens", "system", "messages", "temperature", "output_config")}
    body.setdefault("max_tokens", 4096)
    out = _post(f"{base}/v1/messages", body, {"x-api-key": key, "anthropic-version": "2023-06-01"})
    text = "".join(part.get("text", "") for part in out.get("content", []) if part.get("type") == "text")
    return _check(text, out.get("stop_reason"), ("max_tokens",), ("refusal",))


def _call_openai_compatible(request: dict[str, Any], base: str, key: Optional[str]) -> str:
    messages = []
    for m in request.get("messages", []):
        role = m["role"]
        messages.append({"role": "system" if role == "developer" and "openai.com" not in base else role, "content": m["content"]})
    body: dict[str, Any] = {"model": request.get("model"), "messages": messages}
    hosted = "openai.com" in base
    if hosted:
        # reasoning models reject a non-default temperature; max_completion_tokens includes reasoning tokens
        if request.get("max_tokens"):
            body["max_completion_tokens"] = request["max_tokens"]
        if request.get("reasoning_effort"):
            body["reasoning_effort"] = request["reasoning_effort"]
    else:
        body["temperature"] = request.get("temperature", 0)
        if request.get("max_tokens"):
            body["max_tokens"] = request["max_tokens"]
    headers = {"authorization": f"Bearer {key}"} if key else {}
    out = _post(f"{base.rstrip('/')}/chat/completions", body, headers)
    try:
        choice = out["choices"][0]
        text = choice["message"].get("content") or ""
    except (KeyError, IndexError, AttributeError) as e:
        raise ProviderError(f"unexpected response: {json.dumps(out)[:300]}") from e
    return _check(text, choice.get("finish_reason"), ("length",), ("content_filter",))


def call_openai(request: dict[str, Any]) -> str:
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise ProviderError("OPENAI_API_KEY is not set")
    return _call_openai_compatible(request, os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"), key)


def call_local(request: dict[str, Any]) -> str:
    base = os.environ.get("PCST_LOCAL_BASE_URL", "http://localhost:11434/v1")
    return _call_openai_compatible(request, base, os.environ.get("PCST_LOCAL_API_KEY"))


class MockProvider:
    """Deterministic stand-in. `responder(request) -> str`; default echoes the last user message."""

    def __init__(self, responder: Optional[Callable[[dict[str, Any]], str]] = None) -> None:
        self.responder = responder or (lambda req: (req.get("messages") or [{"content": ""}])[-1]["content"])
        self.calls: list[dict[str, Any]] = []

    def __call__(self, request: dict[str, Any]) -> str:
        self.calls.append(request)
        return self.responder(request)


CLIENTS: dict[str, Callable[[dict[str, Any]], str]] = {
    "anthropic": call_anthropic,
    "openai": call_openai,
    "local": call_local,
    "ollama": call_local,
    "vllm": call_local,
}


def available_providers() -> list[str]:
    out = []
    if os.environ.get("ANTHROPIC_API_KEY"):
        out.append("anthropic")
    if os.environ.get("OPENAI_API_KEY"):
        out.append("openai")
    if os.environ.get("PCST_LOCAL_BASE_URL"):
        out.append("local")
    return out


def complete(provider: str, request: dict[str, Any]) -> str:
    try:
        return CLIENTS[provider](request)
    except KeyError:
        raise ProviderError(f"unknown provider {provider!r}") from None
