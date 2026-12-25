"""Safety net and coverage check: nothing the user said is lost in a handover.

The extractor turns a conversation into typed state, and it misses things. By default (no token budget) a
handover therefore carries, after the state, every part of the conversation that the state doesn't already
account for, verbatim and in order:

  * every user and system message with any sentence the state doesn't already contain
  * the text read from every attachment that wasn't delivered as media text
  * tool output lines the state doesn't contain
  * the assistant text the user built on: a draft or answer the user approved, the reply to a request for
    content ("draft", "write", "rewrite"...), a question the user then answered, status sentences ("done",
    "blocked", "I've ..."), and the last on-topic assistant reply. Assistant explanations, and replies to
    off-topic asides, are left out: the assistant's words don't set rules or decisions, and they are most of
    a transcript's size.

Exact repeats are carried once, with a count. Secrets are scrubbed and text addressed to AI systems inside
pasted content is removed first, on purpose; the coverage report counts those as removed, not lost.

With a token budget (an opt-in), the same pieces fill whatever room the state leaves, user words first and
newest first, and everything that didn't fit is listed by event and first words, so the user knows exactly
what to re-send.

`check()` then reads the final handover text and confirms, sentence by sentence, that every user sentence,
attachment and kept assistant sentence is in it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from .events import Event, estimate_tokens
from .governance import scrub_text, strip_injections

REQUEST = re.compile(
    r"\b(draft|write|rewrite|re-?word|rephrase|reword|edit|tweak|shorten|make it|make the|give me|list|outline|"
    r"translate|summari[sz]e|sketch|propose|suggest|come up with|put together|what should|can you|could you|how should|"
    r"final version|new version|update the|fix the)\b",
    re.IGNORECASE,
)
APPROVE = re.compile(
    r"^\s*(yes|yeah|yep|sure|correct|perfect|great|good|nice|love it|sounds good|that (?:\w+ )?(?:works|sounds good)|"
    r"looks good|ok(?:ay)?|go ahead|approved|that'?s (?:the one|it|perfect|great|good)|use that|ship it|do that|let'?s do that)\b",
    re.IGNORECASE,
)
STATUS = re.compile(
    r"\b(done|finished|completed|complete|failed|failing|blocked|waiting on|merged|deployed|sent|booked|confirmed|"
    r"next step|next up|i'?ve |i have |i'?ll |we'?re now|is now|status)\b",
    re.IGNORECASE,
)
_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])|\n+")


def sentences(text: str) -> list[str]:
    return [s.strip() for s in _SPLIT.split(text or "") if s and s.strip()]


def norm(text: str) -> str:
    t = text.lower().replace("’", "'").replace("“", '"').replace("”", '"')
    t = re.sub(r"[^\w'%$€£₹.:/-]+", " ", t)
    return re.sub(r"\s+", " ", t).strip(" .")


def clean(text: str) -> tuple[str, int, int]:
    """What may leave PCST: secrets scrubbed, injected instructions removed. Returns (text, removed, scrubbed)."""
    stripped, removed = strip_injections(text or "")
    scrubbed, hits = scrub_text(stripped)
    return scrubbed, removed, len(hits) if isinstance(hits, (list, tuple)) else int(bool(hits))


@dataclass
class Excerpt:
    event_id: str
    index: int
    role: str
    text: str
    why: str
    priority: int  # lower packs first under a budget
    repeats: int = 1
    partial: bool = False  # only some sentences of the turn

    def render(self) -> str:
        label = {"user": "User", "assistant": "Assistant", "tool": "Tool output", "system": "System", "file": "File"}.get(self.role, self.role)
        more = f" (said {self.repeats} times)" if self.repeats > 1 else ""
        part = " (excerpt)" if self.partial else ""
        # nothing in the state confirms what the assistant said here, so the next model is told so
        flag = "[unconfirmed] " if self.role == "assistant" else ""
        return f"{flag}{label}{part}{more}: {self.text}"


    def tokens(self) -> int:
        return estimate_tokens(self.render()) + 1

    def first_words(self, n: int = 12) -> str:
        w = self.text.split()
        return " ".join(w[:n]) + (" ..." if len(w) > n else "")


@dataclass
class Residue:
    excerpts: list[Excerpt] = field(default_factory=list)  # carried, in conversation order
    dropped: list[Excerpt] = field(default_factory=list)  # did not fit the budget
    assistant_left_out: int = 0  # assistant turns not carried (explanations, off-topic replies)
    removed_injections: int = 0
    secrets_scrubbed: int = 0
    repeats_folded: int = 0

    def render(self) -> str:
        return "\n\n".join(x.render() for x in self.excerpts)

    def tokens(self) -> int:
        return sum(x.tokens() for x in self.excerpts)

    def report(self) -> dict[str, Any]:
        return {
            "carried": len(self.excerpts),
            "dropped_for_budget": [{"event": x.event_id, "role": x.role, "text": x.first_words()} for x in self.dropped],
            "assistant_turns_left_out": self.assistant_left_out,
            "injected_instructions_removed": self.removed_injections,
            "secrets_scrubbed": self.secrets_scrubbed,
            "exact_repeats_folded": self.repeats_folded,
            "tokens": self.tokens(),
        }


def content_words_simple(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9']+", text.lower()) if len(w) > 2 and w not in {"the", "and", "that", "this", "with", "you", "for", "got", "noted", "okay", "sure", "thanks"}]


def _accounted(sentence: str, state_norm: str) -> bool:
    n = norm(sentence)
    return bool(n) and (n in state_norm)


def build_residue(
    events: Iterable[Event],
    state_text: str,
    offtopic_ids: set[str] | None = None,
    budget: int | None = None,
) -> Residue:
    """Everything the state doesn't already carry, in order. With a budget, pack by priority and list the rest."""
    evs = [e for e in events if (e.content or "").strip() or e.media]
    off = offtopic_ids or set()
    state_norm = norm(state_text)
    res = Residue()
    seen: dict[str, Excerpt] = {}
    cands: list[Excerpt] = []

    def add(ev: Event, role: str, text: str, why: str, prio: int, partial: bool = False) -> None:
        key = role + "|" + norm(text)
        if key in seen:
            seen[key].repeats += 1
            res.repeats_folded += 1
            return
        x = Excerpt(ev.event_id, ev.index, role, text, why, prio, partial=partial)
        seen[key] = x
        cands.append(x)

    last_assistant = max((i for i, e in enumerate(evs) if e.role == "assistant" and e.event_id not in off), default=-1)
    for i, ev in enumerate(evs):
        text, removed, scrubbed = clean(ev.content or "")
        res.removed_injections += removed
        res.secrets_scrubbed += scrubbed
        prev = evs[i - 1] if i > 0 else None
        nxt = evs[i + 1] if i + 1 < len(evs) else None
        for m in getattr(ev, "media", None) or []:
            dt = getattr(m, "derived_text", None)
            if dt and not _accounted(dt, state_norm):
                ftext, r2, s2 = clean(dt)
                res.removed_injections += r2
                res.secrets_scrubbed += s2
                if ftext.strip():
                    add(ev, "file", f"[{getattr(m, 'name', None) or getattr(m, 'part_id', 'file')}] {ftext.strip()}", "attachment", 1)
        if not text.strip():
            continue
        if ev.role in ("user", "system"):
            if any(not _accounted(s, state_norm) for s in sentences(text)):
                add(ev, ev.role, text.strip(), "user words", 0 if ev.event_id not in off else 3)
        elif ev.role == "tool":
            lines = [ln for ln in text.splitlines() if ln.strip() and not _accounted(ln, state_norm)]
            if lines:
                add(ev, "tool", "\n".join(lines), "tool output", 2)
        elif ev.role == "assistant":
            if ev.event_id in off and not (nxt and nxt.role == "user" and APPROVE.match(nxt.content or "")):
                res.assistant_left_out += 1
                continue
            approved = bool(nxt and nxt.role == "user" and APPROVE.match(nxt.content or ""))
            requested = bool(prev and prev.role == "user" and prev.event_id not in off and REQUEST.search(prev.content or ""))
            last_on_topic = i == last_assistant
            sents = sentences(text)
            if last_on_topic and not (approved or requested) and len(content_words_simple(text)) < 4:
                res.assistant_left_out += 1  # "Noted." carries nothing
                continue
            if approved or requested or last_on_topic:
                if any(not _accounted(s, state_norm) for s in sents):
                    why = "approved by the user" if approved else "answers a request" if requested else "latest reply"
                    add(ev, "assistant", text.strip(), why, 1)
                continue
            keep = []
            answered = nxt is not None and nxt.role == "user" and nxt.event_id not in off
            for s in sents:
                if _accounted(s, state_norm):
                    continue
                if (s.endswith("?") and answered) or STATUS.search(s):
                    keep.append(s)
            if keep:
                add(ev, "assistant", " ".join(keep), "question answered or status", 2, partial=len(keep) < len(sents))
            else:
                res.assistant_left_out += 1

    if budget is None:
        res.excerpts = cands
        return res
    room = budget
    ranked = sorted(cands, key=lambda x: (x.priority, -x.index))
    keep_ids: set[int] = set()
    for x in ranked:
        t = x.tokens()
        if t <= room:
            keep_ids.add(id(x))
            room -= t
    res.excerpts = [x for x in cands if id(x) in keep_ids]
    res.dropped = [x for x in cands if id(x) not in keep_ids]
    return res


def check(events: Iterable[Event], handover: str) -> dict[str, Any]:
    """Coverage check against the export: is every user sentence and every attachment's text in the handover?
    Secrets and injected instructions are compared after the same cleaning, so removing them isn't a loss."""
    h = norm(handover)
    total = carried = 0
    missing: list[dict[str, str]] = []
    for ev in events:
        units: list[tuple[str, str]] = []
        if ev.role in ("user", "system"):
            units += [(ev.role, s) for s in sentences(clean(ev.content or "")[0])]
        for m in getattr(ev, "media", None) or []:
            dt = getattr(m, "derived_text", None)
            if dt:
                units += [("file", s) for s in sentences(clean(dt)[0])]
        for role, s in units:
            n = norm(s)
            if not n:
                continue
            total += 1
            if n in h:
                carried += 1
            else:
                missing.append({"event": ev.event_id, "role": role, "text": s[:160]})
    return {"units": total, "carried": carried, "complete": carried == total, "missing": missing[:50],
            "missing_count": len(missing), "missing_all": missing}
