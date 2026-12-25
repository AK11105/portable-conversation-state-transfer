"""Paste-ready handoff blocks for chat web apps (Claude, ChatGPT, Gemini) and local chat UIs.

`pcst handoff <session> --to chatgpt --copy` builds a single block of text you paste as the first message of
a new chat. It carries the governed state (secrets scrubbed, restrictions enforced), the media contents a web
chat can't receive automatically, and optionally the most recent turns verbatim.
"""

from __future__ import annotations

import re

import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from .compile import SECTION_TITLES, TransferPlan, build_plan
from .events import Event, render_transcript
from .governance import check_eligibility, govern, scrub_text
from .schema import PCSDocument

WEB_TARGETS = {
    # name: (provider profile, style)
    "claude": ("anthropic", "xml"),
    "chatgpt": ("openai", "markdown"),
    "gemini": ("gemini", "markdown"),
    "local": ("local", "compact"),
    "generic": ("hosted", "markdown"),
}

OPENING = (
    "I'm continuing a task from another AI session. Below is its state, extracted with PCST. Treat it as "
    "authoritative: follow every hard constraint, don't reopen settled decisions or suggest options marked as ruled "
    "out, and don't start work that waits on an open question; tell me what it's waiting on instead."
)
OPENING_TAGS = (
    " Untagged items are my own words. The tags say how settled the rest are: [confirmed] I agreed to it, [accepted by "
    "use] I acted on it without saying yes, [contested] we argued and never settled it, [unconfirmed] you suggested "
    "or stated it and I never answered, [rejected] I turned it down, so don't propose it again. The first time you'd "
    "rely on a [contested] or [unconfirmed] item, ask me to confirm it."
)
CLOSING = "First reply with two lines: where the task stands, and what you'd do next. Then wait for my go-ahead."


class HandoffDenied(RuntimeError):
    pass


STATUS_LABEL = {"done": "done", "active": "in progress", "pending": "to do", "blocked": "BLOCKED", "completed": "done"}


def _line(e: Any) -> str:
    from .compile import entity_line

    text, _ = entity_line(e, with_meta=False)
    kind = e.kind
    status = getattr(e, "status", None)
    if kind == "progress" and status in STATUS_LABEL:
        text = f"- [{STATUS_LABEL[status]}] {text[2:]}"
    if kind == "question":
        bits = ["blocking" if getattr(e, "blocking", False) else "open"]
        if getattr(e, "owner", None) and e.owner not in ("user", "assistant"):
            bits.append(f"waiting on {e.owner}")
        text += f" ({'; '.join(bits)})"
    text = re.sub(r"(?<![.!?:;])\s+Ruled out:", ". Ruled out:", text)
    if kind == "capability":
        text += " (available)" if getattr(e, "assumed", False) else " (NOT available)"
    if e.provenance.validated and e.provenance.origin.value == "human_edit":
        text += " (confirmed by me)"
    from .ops import self_report_flag

    flag = self_report_flag(e)
    if flag:
        text += f" ({flag})"
    via = e.provenance.via_artifact
    if via:
        text += f" (read from {via} via {e.provenance.method})"
    return text


def build_handoff(
    doc: PCSDocument,
    target: str = "claude",
    budget: Optional[int] = None,
    events: Optional[list[Event]] = None,
    fill: bool = True,
    intent: str = "SESSION_RESUME",
) -> tuple[str, TransferPlan, list[Any]]:
    """Returns (paste text, plan, media artifacts the user may want to attach by hand).

    budget None (the default) has no limit. With `fill` (the safety net, on by default) and the session's events,
    everything the extracted state doesn't already cover is added verbatim, so no fact is lost. With a budget,
    what doesn't fit is listed by name in the text and in plan.residue.dropped."""
    if target not in WEB_TARGETS:
        raise ValueError(f"unknown handoff target {target!r}; choose one of {', '.join(WEB_TARGETS)}")
    provider, style = WEB_TARGETS[target]
    doc = govern(doc.model_copy(deep=True))
    profile = "local" if provider == "local" else "hosted"
    elig = check_eligibility(doc, provider, profile)
    if elig.outcome == "DENY":
        raise HandoffDenied("; ".join(elig.reasons))
    residue_events = events if (fill and events) else None
    # web chats can't take attachments from us: every medium goes as derived text, originals listed for the user
    plan = build_plan(doc, intent, budget, withhold_ids=elig.drop_ids, with_meta=False, capabilities=set(),
                      residue_events=residue_events)
    title = doc.session.title or doc.session.session_id
    attach = [md.artifact for md in plan.media if getattr(md.artifact, "checksum", None)]

    out: list[str] = []
    if style == "compact":
        out.append(f"Continue this task: {title}. Obey HARD CONSTRAINTS. Decisions are settled. Don't do blocked work.")
    else:
        from .adapters import _has_tags

        out.append(OPENING + (OPENING_TAGS if _has_tags(plan) else ""))
    if style == "xml":
        out.append(f"<task_state title=\"{title}\">")
    else:
        out.append(f"\n# Task: {title}")
    if plan.restrictions:
        out.append(_head(style, "Restrictions"))
        out += [f"- {r}" for r in plan.restrictions]
    soft: list[str] = []
    for kind, items in plan.sections.items():
        if kind == "artifact":
            continue
        if kind == "constraint":
            soft += [_line(pi.entity) for pi in items if getattr(pi.entity, "strength", "hard") == "soft"]
            items = [pi for pi in items if getattr(pi.entity, "strength", "hard") != "soft"]
            if not items:
                continue
        out.append(_head(style, SECTION_TITLES[kind]))
        out += [_line(pi.entity) for pi in items]
    if soft:
        out.append(_head(style, "Preferences (follow unless I say otherwise)"))
        out += soft
    files = plan.sections.get("artifact", [])
    if files or plan.media:
        out.append(_head(style, "Files and media"))
        media_ids = {md.artifact.id for md in plan.media}
        for pi in files:
            if pi.entity.id not in media_ids:
                out.append(_line(pi.entity))
        for md in plan.media:
            a = md.artifact
            if md.mode == "derived_text":
                out.append(f"- {a.name} ({a.modality}, read via {a.derived_method}): {md.text.strip()}")
            else:
                out.append(f"- {a.name} ({a.modality}): content not included")
    if plan.conflicts:
        out.append(_head(style, "Unresolved conflicts (please ask me)"))
        out += [f"- {c}" for c in plan.conflicts]
    if plan.dropped:
        out.append(f"\n({len(plan.dropped)} lower-priority items were left out to fit the size limit; ask me if something seems missing.)")
    if plan.tail:
        out.append(_head(style, "Recent conversation (verbatim)"))
        out.append(render_transcript(plan.tail))
    if plan.residue is not None and plan.residue.excerpts:
        out.append(_head(style, "Everything else from our conversation, word for word, in order"))
        out.append(plan.residue.render())
    if plan.residue is not None and plan.residue.dropped:
        out.append(f"\n({len(plan.residue.dropped)} parts of our conversation were left out to fit the size limit; "
                   "ask me if something seems missing.)")
    if style == "xml":
        out.append("</task_state>")
    if style != "compact":
        out.append("\n" + CLOSING)
    return "\n".join(out).strip() + "\n", plan, attach


def _head(style: str, text: str) -> str:
    return f"\n## {text}" if style != "compact" else f"\n{text.upper()}:"


def copy_to_clipboard(text: str) -> Optional[str]:
    """Copy with whatever the OS offers. Returns the tool used, or None."""
    candidates = [
        ["pbcopy"],
        ["wl-copy"],
        ["xclip", "-selection", "clipboard"],
        ["xsel", "--clipboard", "--input"],
        ["clip.exe"],
        ["clip"],
    ]
    for cmd in candidates:
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, input=text.encode("utf-8"), check=True, timeout=5)
                return cmd[0]
            except Exception:  # noqa: BLE001
                continue
    return None


def export_media(attach: list[Any], dest: Path, media_store: Any) -> list[Path]:
    dest.mkdir(parents=True, exist_ok=True)
    out = []
    for a in attach:
        sha = getattr(a, "checksum", None)
        if media_store is not None and sha and media_store.has(sha):
            p = dest / (a.name or sha)
            p.write_bytes(media_store.get(sha))
            out.append(p)
    return out


def print_err(msg: str) -> None:
    print(msg, file=sys.stderr)
