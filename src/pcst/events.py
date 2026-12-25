"""Canonical event representation and transcript parsers (ingestion + normalization).

Every source format becomes a list of Event. Event ids are stable (e<index>) so provenance
references stay valid across re-ingestion of the same transcript.

Supported inputs (auto-detected by `load_transcript`):
  * PCST/YAML or JSON list of {role, content}
  * OpenAI chat format: {"messages": [{"role", "content"}]} (content may be a list of parts)
  * Anthropic messages format: {"system": ..., "messages": [{"role", "content": [{"type":"text",...}]}]}
  * Plain text: lines starting with "User:", "Assistant:", "Tool:", "System:" (case-insensitive)
  * JSONL with one {role, content} per line
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable, Literal, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field

Role = Literal["user", "assistant", "tool", "system"]

_ROLE_ALIASES = {
    "human": "user",
    "user": "user",
    "assistant": "assistant",
    "ai": "assistant",
    "model": "assistant",
    "claude": "assistant",
    "gpt": "assistant",
    "tool": "tool",
    "function": "tool",
    "tool_result": "tool",
    "system": "system",
    "developer": "system",
}


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str
    index: int
    role: Role
    content: str
    name: Optional[str] = None  # tool name, speaker name
    timestamp: Optional[str] = None
    meta: dict[str, Any] = Field(default_factory=dict)

    @property
    def tokens(self) -> int:
        return estimate_tokens(self.content)


def estimate_tokens(text: str) -> int:
    """Provider-neutral token estimate (~4 chars/token, floor of word count * 1.3).

    Good enough for budgeting comparisons; every condition in the benchmark uses the same estimator.
    """
    if not text:
        return 0
    words = len(text.split())
    return max(int(len(text) / 4), int(words * 1.3))


def _norm_role(raw: str) -> Role:
    role = _ROLE_ALIASES.get(str(raw).strip().lower())
    if role is None:
        raise ValueError(f"unknown role {raw!r}")
    return role  # type: ignore[return-value]


def _content_to_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                if part.get("type") in ("text", "input_text", "output_text") and "text" in part:
                    parts.append(part["text"])
                elif part.get("type") == "tool_result":
                    parts.append(_content_to_text(part.get("content")))
                elif part.get("type") == "tool_use":
                    parts.append(f"[tool call {part.get('name')}: {json.dumps(part.get('input', {}))}]")
                elif "text" in part:
                    parts.append(str(part["text"]))
        return "\n".join(p for p in parts if p)
    if isinstance(content, dict) and "text" in content:
        return str(content["text"])
    return json.dumps(content)


def events_from_messages(messages: Iterable[dict[str, Any]], system: Optional[str] = None) -> list[Event]:
    events: list[Event] = []
    if system:
        events.append(Event(event_id="e0", index=0, role="system", content=_content_to_text(system)))
    for msg in messages:
        role = msg.get("role") or msg.get("speaker") or msg.get("author")
        if isinstance(role, dict):  # ChatGPT export style author: {role: ...}
            role = role.get("role")
        content = _content_to_text(msg.get("content", msg.get("text")))
        # Anthropic: a user message made only of tool_result parts is a tool event
        if role == "user" and isinstance(msg.get("content"), list) and msg["content"] and all(
            isinstance(p, dict) and p.get("type") == "tool_result" for p in msg["content"]
        ):
            role = "tool"
        i = len(events)
        events.append(
            Event(
                event_id=msg.get("id") or f"e{i}",
                index=i,
                role=_norm_role(role),
                content=content,
                name=msg.get("name"),
                timestamp=msg.get("timestamp") or msg.get("created_at"),
            )
        )
    return events


_LINE_ROLE = re.compile(r"^\s*(user|human|assistant|ai|claude|gpt|tool|system)\s*(?:\(([^)]*)\))?\s*:\s?(.*)$", re.I)


def events_from_text(text: str) -> list[Event]:
    events: list[Event] = []
    role: Optional[str] = None
    name: Optional[str] = None
    buf: list[str] = []

    def flush() -> None:
        if role is not None:
            i = len(events)
            events.append(Event(event_id=f"e{i}", index=i, role=_norm_role(role), content="\n".join(buf).strip(), name=name))

    for line in text.splitlines():
        m = _LINE_ROLE.match(line)
        if m:
            flush()
            role, name, rest = m.group(1), m.group(2), m.group(3)
            buf = [rest] if rest else []
        else:
            buf.append(line)
    flush()
    if not events:
        raise ValueError("no 'User:'/'Assistant:' turns found in text transcript")
    return events


def parse_transcript(data: Any) -> list[Event]:
    """Parse an already-loaded object (list/dict/str) into events."""
    if isinstance(data, str):
        stripped = data.strip()
        if stripped.startswith("{") or stripped.startswith("["):
            try:
                return parse_transcript(json.loads(stripped))
            except json.JSONDecodeError:
                lines = [json.loads(line) for line in stripped.splitlines() if line.strip()]
                return events_from_messages(lines)
        return events_from_text(data)
    if isinstance(data, list):
        return events_from_messages(data)
    if isinstance(data, dict):
        if "transcript" in data:
            return parse_transcript(data["transcript"])
        if "messages" in data:
            return events_from_messages(data["messages"], system=data.get("system"))
    raise ValueError("unrecognized transcript format")


def load_transcript(path: str | Path) -> list[Event]:
    p = Path(path)
    raw = p.read_text(encoding="utf-8")
    if p.suffix in (".yaml", ".yml"):
        return parse_transcript(yaml.safe_load(raw))
    if p.suffix == ".jsonl":
        return events_from_messages(json.loads(line) for line in raw.splitlines() if line.strip())
    return parse_transcript(raw)


def render_transcript(events: Iterable[Event]) -> str:
    """Plain transcript rendering, used by the replay baseline."""
    out = []
    for e in events:
        label = e.role.capitalize() + (f" ({e.name})" if e.name else "")
        out.append(f"{label}: {e.content}")
    return "\n\n".join(out)
