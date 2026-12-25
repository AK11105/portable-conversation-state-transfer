"""Importers for the official chat exports, so you never have to hand-convert a conversation.

  ChatGPT     Settings > Data controls > Export data. A .zip containing conversations.json (plus your uploaded
              images and files). Pass the .zip or the conversations.json.
  Claude.ai   Settings > Privacy > Export data. A .zip containing conversations.json. Pass either.
  Gemini      Google Takeout > "My Activity" > Gemini Apps (JSON). Pass the .zip or MyActivity.json.
              Takeout stores prompt/response pairs without conversation ids, so they are grouped into
              conversations by time (a gap over 30 minutes starts a new one). Best effort.
  Anything    API message lists (OpenAI/Anthropic), JSONL, YAML, or plain text, including text copied from
              a chat page ("You said:" / "ChatGPT said:" markers are understood). Unlabelled text becomes one turn.

Every importer returns Conversation objects: an id, a title, a time and canonical Events (with media parts
where the export includes files).
"""

from __future__ import annotations

import base64
import html
import json
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from .events import Event, guess_mime, load_transcript, modality_for, parse_transcript


@dataclass
class Conversation:
    id: str
    title: str
    source: str  # chatgpt | claude | gemini | transcript
    created: Optional[str] = None
    events: list[Event] = field(default_factory=list)

    @property
    def turns(self) -> int:
        return len(self.events)


def _iso(ts: Any) -> Optional[str]:
    if ts is None:
        return None
    if isinstance(ts, (int, float)):
        return datetime.fromtimestamp(ts, tz=timezone.utc).replace(microsecond=0).isoformat()
    return str(ts)


class _Source:
    """A zip or a directory or a single file, read uniformly."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.zip = zipfile.ZipFile(path) if zipfile.is_zipfile(path) else None

    def names(self) -> list[str]:
        if self.zip:
            return self.zip.namelist()
        if self.path.is_dir():
            return [str(p.relative_to(self.path)) for p in self.path.rglob("*") if p.is_file()]
        return [self.path.name]

    def read(self, name: str) -> bytes:
        if self.zip:
            return self.zip.read(name)
        if self.path.is_dir():
            return (self.path / name).read_bytes()
        return self.path.read_bytes()

    def find(self, suffix: str) -> Optional[str]:
        cands = [n for n in self.names() if n.replace("\\", "/").lower().endswith(suffix.lower())]
        return sorted(cands, key=len)[0] if cands else None


# ----------------------------------------------------------------------------- ChatGPT


def _chatgpt_conversations(src: _Source, data: list[dict[str, Any]]) -> list[Conversation]:
    names = src.names()
    out = []
    for conv in data:
        mapping = conv.get("mapping") or {}
        node_id = conv.get("current_node")
        chain = []
        while node_id and node_id in mapping:
            chain.append(mapping[node_id])
            node_id = mapping[node_id].get("parent")
        chain.reverse()
        if not chain:  # no current_node: fall back to create_time order
            chain = sorted(mapping.values(), key=lambda n: ((n.get("message") or {}).get("create_time") or 0))
        msgs: list[dict[str, Any]] = []
        for node in chain:
            m = node.get("message")
            if not m:
                continue
            role = (m.get("author") or {}).get("role")
            meta = m.get("metadata") or {}
            if meta.get("is_visually_hidden_from_conversation") or role not in ("user", "assistant", "tool", "system"):
                continue
            content = m.get("content") or {}
            ctype = content.get("content_type")
            if ctype in ("user_editable_context", "model_editable_context"):
                continue  # custom instructions / memory, not the conversation
            parts: list[dict[str, Any]] = []
            if ctype in ("text", "multimodal_text", None):
                for p in content.get("parts") or []:
                    if isinstance(p, str):
                        if p.strip():
                            parts.append({"type": "text", "text": p})
                    elif isinstance(p, dict) and p.get("content_type") == "image_asset_pointer":
                        ptr = str(p.get("asset_pointer", ""))
                        fid = ptr.split("://")[-1]
                        match = next((n for n in names if fid and fid in n), None)
                        part: dict[str, Any] = {"type": "image", "name": Path(match).name if match else fid}
                        if match:
                            part["data"] = base64.b64encode(src.read(match)).decode()
                            part["mime"] = guess_mime(match) or "image/png"
                        else:
                            part["url"] = ptr
                        parts.append(part)
                    elif isinstance(p, dict) and p.get("content_type") == "audio_transcription":
                        parts.append({"type": "text", "text": p.get("text", "")})
            elif ctype in ("code", "execution_output", "tether_quote", "tether_browsing_display", "system_error"):
                txt = content.get("text") or content.get("result") or ""
                if txt:
                    parts.append({"type": "text", "text": txt})
            for att in meta.get("attachments") or []:
                fid, aname = att.get("id", ""), att.get("name") or att.get("id", "file")
                match = next((n for n in names if fid and fid in n), None)
                if any(pp.get("name") == aname for pp in parts):
                    continue
                mime = att.get("mime_type") or guess_mime(aname)
                part = {"type": modality_for(mime) if mime else "file", "name": aname, "mime": mime}
                if part["type"] == "file":
                    part["path"] = aname  # reference only
                if match:
                    part["data"] = base64.b64encode(src.read(match)).decode()
                parts.append(part)
            if not parts:
                continue
            msgs.append({"role": role, "content": parts, "timestamp": _iso(m.get("create_time")),
                         "name": (m.get("author") or {}).get("name")})
        cid = conv.get("conversation_id") or conv.get("id") or str(len(out))
        out.append(Conversation(cid, conv.get("title") or "Untitled", "chatgpt", _iso(conv.get("create_time")),
                                _events(msgs)))
    return out


# ----------------------------------------------------------------------------- Claude.ai


def _claude_conversations(data: list[dict[str, Any]]) -> list[Conversation]:
    out = []
    for conv in data:
        msgs = []
        for m in conv.get("chat_messages") or []:
            role = {"human": "user", "assistant": "assistant"}.get(m.get("sender"), "user")
            parts: list[dict[str, Any]] = []
            content = m.get("content")
            if isinstance(content, list) and content:
                for c in content:
                    if c.get("type") == "text" and c.get("text"):
                        parts.append({"type": "text", "text": c["text"]})
                    elif c.get("type") == "tool_use":
                        parts.append({"type": "text", "text": f"[tool call {c.get('name')}]"})
                    elif c.get("type") == "tool_result":
                        inner = c.get("content")
                        txt = " ".join(x.get("text", "") for x in inner if isinstance(x, dict)) if isinstance(inner, list) else str(inner or "")
                        if txt:
                            parts.append({"type": "text", "text": txt})
            elif m.get("text"):
                parts.append({"type": "text", "text": m["text"]})
            for att in m.get("attachments") or []:
                text = att.get("extracted_content")
                name = att.get("file_name") or "attachment.txt"
                if text:
                    parts.append({"type": "document", "name": name, "mime": "text/plain",
                                  "data": base64.b64encode(text.encode()).decode()})
            for f in m.get("files") or []:
                name = f.get("file_name") or f.get("file_uuid") or "file"
                mime = guess_mime(name)
                parts.append({"type": modality_for(mime, "image") if mime else "image", "name": name, "path": name})
            if parts:
                msgs.append({"role": role, "content": parts, "timestamp": m.get("created_at")})
        out.append(Conversation(conv.get("uuid") or str(len(out)), conv.get("name") or "Untitled", "claude",
                                conv.get("created_at"), _events(msgs)))
    return out


# ----------------------------------------------------------------------------- Gemini (Takeout)


def _strip_html(s: str) -> str:
    s = re.sub(r"<br\s*/?>|</p>|</li>|</h\d>", "\n", s, flags=re.I)
    s = re.sub(r"<li[^>]*>", "- ", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    return html.unescape(re.sub(r"\n{3,}", "\n\n", s)).strip()


def _gemini_conversations(data: list[dict[str, Any]], gap_minutes: int = 30) -> list[Conversation]:
    entries = []
    for it in data:
        title = it.get("title") or ""
        if not title.startswith("Prompted"):
            continue
        prompt = title[len("Prompted"):].strip()
        resp = "\n".join(_strip_html(h.get("html", "")) for h in it.get("safeHtmlItem") or [])
        t = it.get("time")
        try:
            ts = datetime.fromisoformat(str(t).replace("Z", "+00:00"))
        except ValueError:
            ts = None
        entries.append((ts, prompt, resp, t))
    entries.sort(key=lambda e: e[0] or datetime.min.replace(tzinfo=timezone.utc))
    groups: list[list[tuple]] = []
    for e in entries:
        if groups and e[0] and groups[-1][-1][0] and (e[0] - groups[-1][-1][0]).total_seconds() <= gap_minutes * 60:
            groups[-1].append(e)
        else:
            groups.append([e])
    out = []
    for i, g in enumerate(groups):
        msgs = []
        for ts, prompt, resp, t in g:
            msgs.append({"role": "user", "content": prompt, "timestamp": t})
            if resp:
                msgs.append({"role": "assistant", "content": resp, "timestamp": t})
        title = (g[0][1][:60] + ("..." if len(g[0][1]) > 60 else "")) or "Gemini conversation"
        out.append(Conversation(f"gemini-{i}", title, "gemini", g[0][3], _events(msgs)))
    return out


# ----------------------------------------------------------------------------- common


def _events(msgs: list[dict[str, Any]]) -> list[Event]:
    if not msgs:
        return []
    return parse_transcript(msgs)


def detect(path: str | Path) -> str:
    p = Path(path)
    if str(path) == "-":
        return "text"
    if p.name.endswith(".pcs.json"):
        return "pcs"
    src = _Source(p)
    if src.zip or p.is_dir():
        if src.find("myactivity.json") and any("gemini" in n.lower() for n in src.names()):
            return "gemini"
        name = src.find("conversations.json")
        if name:
            sample = json.loads(src.read(name))
            return "chatgpt" if sample and isinstance(sample, list) and "mapping" in sample[0] else "claude"
        return "unknown"
    if p.suffix == ".json":
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return "transcript"
        if isinstance(data, list) and data and isinstance(data[0], dict):
            if "mapping" in data[0]:
                return "chatgpt"
            if "chat_messages" in data[0]:
                return "claude"
            if str(data[0].get("title", "")).startswith("Prompted") or data[0].get("header") == "Gemini Apps":
                return "gemini"
        if isinstance(data, dict) and "schema_version" in data and "state" in data:
            return "pcs"
    return "transcript"


def load_conversations(path: str | Path, text: Optional[str] = None) -> list[Conversation]:
    """All conversations in an export file, or the single conversation in a transcript / pasted text."""
    if text is not None or str(path) == "-":
        import sys

        raw = text if text is not None else sys.stdin.read()
        return [Conversation("paste", _title_from(raw), "text", None, parse_transcript(raw))]
    p = Path(path)
    kind = detect(p)
    if kind in ("chatgpt", "claude", "gemini"):
        src = _Source(p)
        name = src.find("myactivity.json") if kind == "gemini" else src.find("conversations.json")
        data = json.loads(src.read(name)) if name else json.loads(p.read_text(encoding="utf-8"))
        if kind == "chatgpt":
            return _chatgpt_conversations(src, data)
        if kind == "claude":
            return _claude_conversations(data)
        return _gemini_conversations(data)
    if kind == "unknown":
        raise ValueError(f"{p} is an archive, but not a ChatGPT, Claude or Gemini export (no conversations.json or MyActivity.json)")
    events = load_transcript(p)
    return [Conversation(p.stem, _title_from(events[0].content if events else p.stem), "transcript", None, events)]


def _title_from(text: str) -> str:
    first = re.sub(r"^\s*(user|human|you)\s*(said)?\s*:\s*", "", text.strip().splitlines()[0] if text.strip() else "", flags=re.I)
    first = re.split(r"(?<=[.!?])\s", first)[0]
    return (first[:70] + "...") if len(first) > 70 else (first or "Untitled")


def pick(conversations: list[Conversation], selector: Optional[str]) -> list[Conversation]:
    """Select by exact id, by 1-based index from `pcst capture --list`, or by case-insensitive title substring."""
    if selector is None:
        if len(conversations) == 1:
            return conversations
        raise ValueError(f"this export has {len(conversations)} conversations: use --list, then --pick <number|id|title words>, or --all")
    if selector.isdigit() and 1 <= int(selector) <= len(conversations):
        return [conversations[int(selector) - 1]]
    exact = [c for c in conversations if c.id == selector]
    if exact:
        return exact
    hits = [c for c in conversations if selector.lower() in c.title.lower()]
    if not hits:
        raise ValueError(f"no conversation matches {selector!r}")
    return hits


def slug(title: str, taken: Iterable[str] = ()) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "session"
    taken = set(taken)
    out, i = s, 2
    while out in taken:
        out, i = f"{s}-{i}", i + 1
    return out
