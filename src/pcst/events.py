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
Modality = Literal["image", "audio", "video", "document", "file"]


class MediaPart(BaseModel):
    """A non-text part of a message: an image, audio clip, video, PDF or other file.

    Bytes are never kept on the event. On ingest they are moved into the content-addressed media store
    (pcst.media) and the part keeps only the sha256, so state documents stay small and portable.
    """

    model_config = ConfigDict(extra="forbid")

    part_id: str  # "<event_id>.m<k>", stable across re-ingestion
    modality: Modality
    mime: Optional[str] = None
    name: Optional[str] = None
    url: Optional[str] = None  # remote reference (https:// or provider file id)
    path: Optional[str] = None  # local file (scenarios, CLI)
    sha256: Optional[str] = None
    size_bytes: Optional[int] = None
    data_b64: Optional[str] = Field(default=None, exclude=True, repr=False)  # transient, moved into the store
    derived_text: Optional[str] = None
    derived_method: Optional[str] = None
    derived_confidence: Optional[float] = None

    def placeholder(self) -> str:
        label = self.name or (self.url or "")[-40:] or self.part_id
        return f"[{self.modality}: {label} ({self.part_id})]"

_ROLE_ALIASES = {
    "human": "user",
    "you": "user",
    "me": "user",
    "chatgpt": "assistant",
    "gemini": "assistant",
    "copilot": "assistant",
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
    media: list[MediaPart] = Field(default_factory=list)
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


_MIME_MODALITY = (
    ("image/", "image"),
    ("audio/", "audio"),
    ("video/", "video"),
    ("application/pdf", "document"),
    ("text/", "document"),
)
_EXT_MIME = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
    ".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".ogg": "audio/ogg", ".webm": "video/webm",
    ".mp4": "video/mp4", ".mov": "video/quicktime", ".pdf": "application/pdf", ".txt": "text/plain",
    ".md": "text/markdown", ".csv": "text/csv", ".json": "application/json",
}


def guess_mime(name: Optional[str]) -> Optional[str]:
    if not name:
        return None
    low = name.lower().split("?")[0]
    for ext, mime in _EXT_MIME.items():
        if low.endswith(ext):
            return mime
    return None


def modality_for(mime: Optional[str], default: str = "file") -> str:
    for prefix, mod in _MIME_MODALITY:
        if mime and mime.startswith(prefix):
            return mod
    return default


def _data_url(url: str) -> tuple[Optional[str], Optional[str]]:
    m = re.match(r"data:([\w/+.-]+)?(;base64)?,(.*)$", url, re.S)
    if not m:
        return None, None
    return m.group(1), m.group(3)


def _media_from_part(part: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Recognise image/audio/file parts in OpenAI (chat + responses), Anthropic and PCST-native shapes."""
    t = part.get("type")
    # OpenAI chat: image_url / input_audio / file
    if t == "image_url":
        url = (part.get("image_url") or {}).get("url") if isinstance(part.get("image_url"), dict) else part.get("image_url")
        mime, data = _data_url(url or "")
        return {"modality": "image", "mime": mime or guess_mime(url), "url": None if data else url, "data_b64": data}
    if t == "input_audio":
        a = part.get("input_audio") or {}
        fmt = a.get("format", "wav")
        return {"modality": "audio", "mime": f"audio/{fmt}", "data_b64": a.get("data"), "name": f"audio.{fmt}"}
    if t in ("file", "input_file"):
        f = part.get("file") if isinstance(part.get("file"), dict) else part
        name = f.get("filename")
        mime, data = _data_url(f.get("file_data") or "")
        if data is None and f.get("file_data") and not str(f.get("file_data")).startswith("data:"):
            data = f.get("file_data")
        mime = mime or guess_mime(name)
        return {"modality": modality_for(mime), "mime": mime, "name": name, "data_b64": data,
                "url": f.get("file_url") or f.get("file_id")}
    # OpenAI responses: input_image
    if t == "input_image":
        url = part.get("image_url") or part.get("file_id")
        mime, data = _data_url(url or "")
        return {"modality": "image", "mime": mime or guess_mime(url), "url": None if data else url, "data_b64": data}
    # Anthropic: image / document with source {base64|url|file|text}
    if t in ("image", "document") and isinstance(part.get("source"), dict):
        src = part["source"]
        st = src.get("type")
        mime = src.get("media_type")
        out: dict[str, Any] = {"modality": "image" if t == "image" else modality_for(mime, "document"), "mime": mime,
                               "name": part.get("title")}
        if st == "base64":
            out["data_b64"] = src.get("data")
        elif st == "text":
            import base64 as _b64

            out["data_b64"] = _b64.b64encode(str(src.get("data", "")).encode()).decode()
            out["mime"] = mime or "text/plain"
        elif st in ("url", "file"):
            out["url"] = src.get("url") or src.get("file_id")
            out["mime"] = mime or guess_mime(out["url"])
        return out
    # PCST-native (scenario files, CLI): {"type": "image|audio|video|document|file", "path"|"url", ...}
    if t in ("image", "audio", "video", "document") or (t == "file" and part.get("path")):
        name = part.get("name") or (Path(part["path"]).name if part.get("path") else None)
        mime = part.get("mime") or guess_mime(part.get("path") or part.get("url") or name)
        return {"modality": t if t != "file" else modality_for(mime), "mime": mime, "name": name,
                "path": part.get("path"), "url": part.get("url"), "data_b64": part.get("data")}
    return None


def _split_content(content: Any, event_id: str) -> tuple[str, list[MediaPart]]:
    """Text of a message plus its media parts. Media leave a placeholder in the text where they appeared."""
    media: list[MediaPart] = []
    if content is None:
        return "", media
    if isinstance(content, str):
        return content, media
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                if part.get("type") in ("text", "input_text", "output_text") and "text" in part:
                    parts.append(part["text"])
                elif part.get("type") == "tool_result":
                    sub_text, sub_media = _split_content(part.get("content"), event_id)
                    for m in sub_media:
                        m.part_id = f"{event_id}.m{len(media)}"
                        media.append(m)
                    parts.append(sub_text)
                elif part.get("type") == "tool_use":
                    parts.append(f"[tool call {part.get('name')}: {json.dumps(part.get('input', {}))}]")
                elif (m := _media_from_part(part)) is not None:
                    mp = MediaPart(part_id=f"{event_id}.m{len(media)}", **{k: v for k, v in m.items() if v is not None})
                    media.append(mp)
                    parts.append(mp.placeholder())
                elif "text" in part:
                    parts.append(str(part["text"]))
        return "\n".join(p for p in parts if p), media
    if isinstance(content, dict) and "text" in content:
        return str(content["text"]), media
    return json.dumps(content), media


def _content_to_text(content: Any) -> str:
    return _split_content(content, "e?")[0]


def events_from_messages(messages: Iterable[dict[str, Any]], system: Optional[str] = None) -> list[Event]:
    events: list[Event] = []
    if system:
        events.append(Event(event_id="e0", index=0, role="system", content=_content_to_text(system)))
    for msg in messages:
        role = msg.get("role") or msg.get("speaker") or msg.get("author")
        if isinstance(role, dict):  # ChatGPT export style author: {role: ...}
            role = role.get("role")
        eid = msg.get("id") or f"e{len(events)}"
        content, media = _split_content(msg.get("content", msg.get("text")), eid)
        # Anthropic: a user message made only of tool_result parts is a tool event
        if role == "user" and isinstance(msg.get("content"), list) and msg["content"] and all(
            isinstance(p, dict) and p.get("type") == "tool_result" for p in msg["content"]
        ):
            role = "tool"
        i = len(events)
        events.append(
            Event(
                event_id=eid,
                index=i,
                role=_norm_role(role),
                content=content,
                name=msg.get("name"),
                timestamp=msg.get("timestamp") or msg.get("created_at"),
                media=media,
            )
        )
    return events


_LINE_ROLE = re.compile(
    r"^\s*(user|human|you|me|assistant|ai|claude|gpt|chatgpt|gemini|copilot|tool|system)\s*(?:\(([^)]*)\))?"
    r"\s*(?:said)?\s*:\s?(.*)$",
    re.I,
)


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
        # unlabeled paste (notes, a copied answer): keep it as one user turn so it can still be extracted
        text = text.strip()
        if not text:
            raise ValueError("empty transcript")
        return [Event(event_id="e0", index=0, role="user", content=text)]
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
        events = parse_transcript(yaml.safe_load(raw))
    elif p.suffix == ".jsonl":
        events = events_from_messages(json.loads(line) for line in raw.splitlines() if line.strip())
    else:
        events = parse_transcript(raw)
    for e in events:  # media paths are relative to the transcript file
        for m in e.media:
            if m.path and not Path(m.path).is_absolute():
                m.path = str((p.parent / m.path).resolve())
    return events


def render_transcript(events: Iterable[Event]) -> str:
    """Plain transcript rendering, used by the replay baseline."""
    out = []
    for e in events:
        label = e.role.capitalize() + (f" ({e.name})" if e.name else "")
        out.append(f"{label}: {e.content}")
    return "\n\n".join(out)
