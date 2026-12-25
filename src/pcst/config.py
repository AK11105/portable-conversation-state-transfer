"""User configuration and first-run setup.

Everything lives under one home directory (default ~/.pcst, override with PCST_HOME):

  ~/.pcst/config.json      extractor, provider, model, default target and budget
  ~/.pcst/pcst.sqlite      sessions, versions, events, transfer log
  ~/.pcst/media/           content-addressed media and derivation cache

`pcst init` detects what is available (ANTHROPIC_API_KEY, OPENAI_API_KEY, a local Ollama server) and picks
real LLM extraction when it can, with the offline rule extractor as the fallback. Every LLM extraction that
fails (no network, bad key, invalid JSON) falls back to the rule extractor and says so; nothing is lost.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional


def home() -> Path:
    h = os.environ.get("PCST_HOME")
    p = Path(h).expanduser() if h else Path.home() / ".pcst"
    p.mkdir(parents=True, exist_ok=True)
    return p


@dataclass
class Config:
    extractor: str = "auto"  # auto | llm | rules
    provider: Optional[str] = None  # anthropic | openai | local
    model: Optional[str] = None
    media_provider: Optional[str] = None  # for image captions/OCR
    default_target: str = "claude"
    default_budget: Optional[int] = None  # no limit: every fact is carried. Set one only if a target needs it
    fill: bool = True  # the safety net: carry, verbatim, everything the extracted state doesn't already cover
    local_base_url: Optional[str] = None
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def path(cls) -> Path:
        return home() / "config.json"

    @classmethod
    def load(cls) -> "Config":
        p = cls.path()
        if not p.exists():
            return cls()
        data = json.loads(p.read_text())
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known)

    def save(self) -> Path:
        p = self.path()
        p.write_text(json.dumps(asdict(self), indent=2))
        return p

    def apply_env(self) -> None:
        if self.local_base_url and not os.environ.get("PCST_LOCAL_BASE_URL"):
            os.environ["PCST_LOCAL_BASE_URL"] = self.local_base_url


def detect_ollama(base: str = "http://localhost:11434") -> Optional[list[str]]:
    """Return installed Ollama model names, or None if no server answers."""
    try:
        with urllib.request.urlopen(f"{base}/api/tags", timeout=1.5) as r:
            return [m["name"] for m in json.loads(r.read().decode()).get("models", [])]
    except Exception:  # noqa: BLE001
        return None


def detect() -> dict[str, Any]:
    found: dict[str, Any] = {
        "anthropic": bool(os.environ.get("ANTHROPIC_API_KEY")),
        "openai": bool(os.environ.get("OPENAI_API_KEY")),
        "ollama": detect_ollama(os.environ.get("PCST_OLLAMA_URL", "http://localhost:11434")),
    }
    try:
        import pypdf  # noqa: F401

        found["pdf"] = True
    except ImportError:
        found["pdf"] = False
    return found


PREFERRED_OLLAMA = ("qwen2.5:7b-instruct", "qwen2.5:7b", "llama3.1:8b", "mistral", "qwen2.5:3b")


def recommend(found: dict[str, Any]) -> Config:
    cfg = Config()
    if found.get("anthropic"):
        cfg.extractor, cfg.provider, cfg.media_provider = "llm", "anthropic", "anthropic"
    elif found.get("openai"):
        cfg.extractor, cfg.provider, cfg.media_provider = "llm", "openai", "openai"
    elif found.get("ollama"):
        models = found["ollama"]
        pick = next((m for m in PREFERRED_OLLAMA if m in models), models[0] if models else None)
        if pick:
            cfg.extractor, cfg.provider, cfg.model = "llm", "local", pick
            cfg.local_base_url = os.environ.get("PCST_OLLAMA_URL", "http://localhost:11434") + "/v1"
    if cfg.provider is None:
        cfg.extractor = "rules"
    return cfg


class FallbackExtractor:
    """Try the LLM extractor; on any failure, use the rule extractor and record why."""

    def __init__(self, primary: Any, fallback: Any, warn: bool = True) -> None:
        self.primary, self.fallback, self.warn = primary, fallback, warn
        self.name = primary.name
        self.used = primary.name
        self.error: Optional[str] = None

    def extract(self, events: Any, base: Any = None, session_id: str = "session") -> Any:
        try:
            doc = self.primary.extract(events, base=base, session_id=session_id)
            self.used = self.primary.name
            return doc
        except Exception as e:  # noqa: BLE001
            self.error = f"{type(e).__name__}: {e}"[:300]
            if self.warn:
                print(f"pcst: LLM extraction failed ({self.error}); using the offline rule extractor", file=sys.stderr)
            self.used = self.fallback.name
            self.name = self.fallback.name
            return self.fallback.extract(events, base=base, session_id=session_id)


def make_extractor(kind: Optional[str] = None, provider: Optional[str] = None, model: Optional[str] = None,
                   cfg: Optional[Config] = None) -> Any:
    from .extract.rules import RuleExtractor

    cfg = cfg or Config.load()
    cfg.apply_env()
    kind = kind or cfg.extractor
    provider = provider or cfg.provider
    model = model or cfg.model
    if kind == "auto":
        kind = "llm" if provider else "rules"
    if kind == "rules":
        return RuleExtractor()
    from .extract.llm import LLMExtractor

    if not provider:
        raise SystemExit("LLM extraction needs a provider: run `pcst init`, or pass --provider anthropic|openai|local")
    return FallbackExtractor(LLMExtractor(provider=provider, model=model), RuleExtractor())
