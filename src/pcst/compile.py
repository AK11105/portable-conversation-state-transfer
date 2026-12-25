"""Retrieval, ranking and budgeted compilation of a PCS into a transfer plan (RFC 17, 18).

The planner decides *what* goes to the target; adapters (pcst.adapters) decide *how it looks*.

Rules:
  * protected continuity (Class I) is always included. If it alone exceeds the budget the plan is
    marked `over_budget` and the transfer layer fails explicitly unless the caller allows overflow.
  * high-value items are ranked by intent priority, then confidence, then recency
  * opportunistic items fill remaining space
  * superseded decisions are not carried as current state; their replacement carries a
    "do not reopen" note with the rejected alternatives instead (decision-regression guard)
  * everything dropped or truncated is listed in the degradation report (RFC 18.9)
  * safety net (pcst.coverage): with the conversation's events, everything the state doesn't already carry is
    added verbatim after it. With no budget (the default) all of it; with a budget, what fits, user words first,
    and the rest is listed by event in the report
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .events import Event, estimate_tokens, render_transcript
from .schema import ContinuityClass, Entity, PCSDocument

INTENTS = ("SESSION_RESUME", "PROVIDER_MIGRATION", "AGENT_HANDOFF", "COMPLIANCE_ESCALATION")

# section order and per-kind priority by transfer intent (RFC 12.4 / 17.4)
INTENT_ORDER: dict[str, list[str]] = {
    "SESSION_RESUME": ["goal", "constraint", "progress", "question", "decision", "attempt", "contested", "rejected", "dependency", "fact", "artifact", "capability", "preference", "unconfirmed"],
    "PROVIDER_MIGRATION": ["goal", "constraint", "decision", "attempt", "contested", "rejected", "capability", "progress", "question", "dependency", "fact", "artifact", "preference", "unconfirmed"],
    "AGENT_HANDOFF": ["goal", "constraint", "progress", "dependency", "question", "decision", "attempt", "contested", "rejected", "fact", "artifact", "capability", "preference", "unconfirmed"],
    "COMPLIANCE_ESCALATION": ["constraint", "goal", "decision", "attempt", "contested", "rejected", "progress", "question", "dependency", "capability", "fact", "artifact", "preference", "unconfirmed"],
}

SECTION_TITLES = {
    "goal": "Goals",
    "constraint": "Hard constraints (must be followed)",
    "decision": "Settled decisions (do not reopen unless the user does)",
    "contested": "Contested: argued and never settled (ask the user before relying on these)",
    "unconfirmed": "Unconfirmed: suggested or stated by the assistant, never answered (check before relying on these)",
    "rejected": "Rejected by the user (do not propose these again)",
    "progress": "Progress",
    "question": "Open questions and blockers",
    "dependency": "Dependencies",
    "artifact": "Artifacts (references)",
    "capability": "Capability assumptions",
    "preference": "User preferences",
    "fact": "Facts (names, numbers, dates and limits the work depends on)",
    "attempt": "Tried and failed (do not repeat without a change)",
}


@dataclass
class PlanItem:
    entity: Entity
    text: str
    tokens: int
    truncated: bool = False


# rough per-item token cost when an original is sent natively (provider-specific in reality; documented estimate)
NATIVE_COST = {"image": 1100, "audio": 1200, "video": 3000, "document": 1500, "file": 1500}


@dataclass
class MediaDelivery:
    artifact: Entity
    mode: str  # native | derived_text | reference
    tokens: int
    reason: str
    text: str = ""  # derived text when mode == derived_text

    def report(self) -> dict:
        a = self.artifact
        return {
            "artifact": a.id,
            "modality": getattr(a, "modality", None),
            "delivered": self.mode,
            "method": getattr(a, "derived_method", None),
            "confidence": getattr(a, "derived_confidence", None),
            "reason": self.reason,
        }


@dataclass
class TransferPlan:
    intent: str
    sections: dict[str, list[PlanItem]] = field(default_factory=dict)
    restrictions: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    tail: list[Event] = field(default_factory=list)
    included: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    truncated: list[str] = field(default_factory=list)
    withheld: list[str] = field(default_factory=list)
    budget: Optional[int] = None
    tokens: int = 0
    over_budget: bool = False
    media: list[MediaDelivery] = field(default_factory=list)
    residue: Any = None  # pcst.coverage.Residue when the safety net ran
    dropped_text: list[str] = field(default_factory=list)  # what each dropped item said, for the report
    dropped_unconfirmed: list[str] = field(default_factory=list)  # dropped items the user never answered

    def degradation_report(self) -> dict:
        return {
            "safety_net": self.residue.report() if self.residue is not None else None,
            "media": [m.report() for m in self.media],
            "included": len(self.included),
            "dropped": self.dropped,
            "dropped_text": self.dropped_text,
            "truncated": self.truncated,
            "withheld_by_policy": self.withheld,
            "over_budget": self.over_budget,
            "budget": self.budget,
            "tokens": self.tokens,
        }


def _status(e: Entity) -> str:
    return str(getattr(e, "status", "") or "")


def section_of(e: Entity) -> str:
    """Decisions the user never agreed to get their own sections, so nothing unconfirmed sits under 'settled'."""
    a = getattr(e, "agreement", None)
    if e.kind in ("decision", "fact") and a in ("contested", "unacknowledged", "rejected"):  # type: ignore[attr-defined]
        return {"contested": "contested", "unacknowledged": "unconfirmed", "rejected": "rejected"}[a]
    return e.kind  # type: ignore[attr-defined]


def entity_line(e: Entity, max_chars: Optional[int] = None, with_meta: bool = True) -> tuple[str, bool]:
    from .agreement import tag

    kind = e.kind  # type: ignore[attr-defined]
    text = e.text.strip() if "in-chat-code" in e.tags else e.text.strip().replace("\n", " ")
    if getattr(e, "agreement", None) == "contested" and getattr(e, "stances", None):
        text += " (last stances: " + "; ".join(f"{k}: {v[:120]}" for k, v in e.stances.items()) + ")"
    t = tag(e)
    if t:
        text = f"{t} {text}"
    extra = []
    if kind == "constraint":
        extra.append(getattr(e, "strength", ""))
    if kind in ("progress", "question", "goal") and _status(e):
        extra.append(_status(e))
    if kind == "question" and getattr(e, "blocking", False):
        extra.append("BLOCKING")
    if kind == "capability":
        extra.append("available" if getattr(e, "assumed", False) else "NOT available")
    if kind == "artifact":
        uri = getattr(e, "uri", None) or getattr(e, "name", "")
        if uri and uri not in text:
            text = f"{text} ({uri})"
    if kind == "dependency":
        text = f"{text} [{getattr(e, 'source', '?')} -> {getattr(e, 'relation', '')} -> {getattr(e, 'target', '?')}]"
    rejected = getattr(e, "rejected_alternatives", None)
    if rejected:
        text = f"{text} Ruled out: {'; '.join(rejected)}."
    truncated = False
    if max_chars and len(text) > max_chars:
        text = text[: max_chars - 3].rstrip() + "..."
        truncated = True
    if with_meta:
        p = e.provenance
        meta = f"{e.id}|{'/'.join(x for x in extra if x)}|conf {p.confidence:.2f}|from {p.origin.value} {','.join(p.source_refs[:3])}"
        return f"- [{meta}] {text}", truncated
    return f"- {text}", truncated


def _priority(e: Entity, intent: str, order_idx: dict[str, int], recency: dict[str, int]) -> tuple:
    kind = e.kind  # type: ignore[attr-defined]
    boost = 0
    if intent == "SESSION_RESUME" and kind == "progress" and _status(e) in ("active", "blocked"):
        boost = -2
    if intent == "AGENT_HANDOFF" and kind in ("progress", "dependency"):
        boost = -1
    # under a budget, what the assistant suggested or said and the user never answered goes after everything the
    # user said or agreed to (it is still listed, by count, among what didn't fit)
    sec = section_of(e)
    rank = len(order_idx) + 1 if sec == "unconfirmed" else order_idx.get(sec, 99)
    return (rank + boost, -e.provenance.confidence, -recency.get(e.id, 0))



def build_plan(
    doc: PCSDocument,
    intent: str = "SESSION_RESUME",
    budget: Optional[int] = None,
    *,
    withhold_ids: Optional[list[str]] = None,
    with_meta: bool = True,
    tail_events: Optional[list[Event]] = None,
    tail_turns: int = 0,
    fill_events: Optional[list[Event]] = None,
    capabilities: Optional[set[str]] = None,
    media_available: Optional[Any] = None,
    overhead_tokens: int = 120,
    residue_events: Optional[list[Event]] = None,
) -> TransferPlan:
    """fill_events: after packing state, spend whatever budget is left on verbatim turns
    (first user turn, then the most recent turns). A safety net for extraction misses."""
    if intent not in INTENT_ORDER:
        raise ValueError(f"unknown intent {intent}; expected one of {INTENTS}")
    plan = TransferPlan(intent=intent, budget=budget)
    withhold = set(withhold_ids or [])
    order = INTENT_ORDER[intent]
    order_idx = {k: i for i, k in enumerate(order)}
    recency = {e.id: i for i, e in enumerate(doc.entities())}

    plan.restrictions = [f"{r.rule}: {r.reason}" for r in doc.governance.transfer_restrictions]
    plan.conflicts = [
        f"{c.get('a')} vs {c.get('b')} ({c.get('class')}): {c.get('resolution', 'unresolved')}" for c in doc.governance.conflicts
    ]

    current = [e for e in doc.entities() if e.is_current]
    for e in current:
        if e.id in withhold:
            plan.withheld.append(e.id)
    current = [e for e in current if e.id not in withhold]

    protected = [e for e in current if e.continuity_class == ContinuityClass.PROTECTED]
    # an artifact that a protected fact was read from travels with it (at least as a reference)
    source_ids = {e.provenance.via_artifact for e in protected if e.provenance.via_artifact}
    protected += [e for e in current if e.id in source_ids and e not in protected]
    protected_ids = {e.id for e in protected}
    high = sorted(
        [e for e in current if e.continuity_class == ContinuityClass.HIGH_VALUE and e.id not in protected_ids],
        key=lambda e: _priority(e, intent, order_idx, recency),
    )
    opp = sorted(
        [e for e in current if e.continuity_class == ContinuityClass.OPPORTUNISTIC and e.id not in protected_ids],
        key=lambda e: _priority(e, intent, order_idx, recency),
    )

    used = overhead_tokens + sum(estimate_tokens(x) for x in plan.restrictions + plan.conflicts)

    # optional verbatim tail of recent turns (safety net for extraction misses)
    if tail_turns and tail_events:
        tail = list(tail_events[-tail_turns:])
        tail_tokens = estimate_tokens(render_transcript(tail))
        if budget is None or used + tail_tokens <= budget * 0.5:
            plan.tail = tail
            used += tail_tokens

    chosen: list[PlanItem] = []

    def add(e: Entity, max_chars: Optional[int] = None) -> int:
        line, trunc = entity_line(e, max_chars=max_chars, with_meta=with_meta)
        t = estimate_tokens(line)
        chosen.append(PlanItem(e, line, t, trunc))
        if trunc:
            plan.truncated.append(e.id)
        return t

    for e in protected:  # never dropped
        used += add(e)
    if budget is not None and used > budget:
        plan.over_budget = True

    # with +fill, opportunistic items (asides, soft notes, unanswered questions) may not eat the last quarter of the
    # budget: verbatim turns there usually carry more than they do
    opp_cap = None if budget is None or not fill_events else int(budget * 0.75)
    # what the assistant said that nobody answered is packed last, after media the user shared
    unconf = [e for e in opp if section_of(e) == "unconfirmed"]
    opp = [e for e in opp if section_of(e) != "unconfirmed"]

    def pack(tiers: tuple) -> None:
        nonlocal used
        for tier, max_chars in tiers:
            for e in tier:
                line, _ = entity_line(e, max_chars=max_chars, with_meta=with_meta)
                t = estimate_tokens(line)
                cap = budget if tier is high or opp_cap is None else opp_cap
                if budget is None or used + t <= cap:
                    used += add(e, max_chars)
                elif budget is not None and used + 40 <= budget and tier is high:
                    # compress: truncate the text to fit what is left
                    room = max(60, (budget - used) * 4 - 60)
                    used += add(e, max_chars=int(room))
                else:
                    plan.dropped.append(e.id)

    pack(((high, None), (opp, 220)))

    caps = capabilities or set()
    available = media_available or (lambda a: (getattr(a, "uri", "") or "").startswith("http"))
    for pi in chosen:
        a = pi.entity
        mod = getattr(a, "modality", None)
        if a.kind != "artifact" or not mod:  # type: ignore[attr-defined]
            continue
        derived = getattr(a, "derived_text", None)
        room = None if budget is None else budget - used
        cost = NATIVE_COST.get(mod, 1500)
        secret = bool(a.extensions.get("pcst.dev/secret_in_media"))
        if mod in caps and available(a) and not secret and (room is None or cost <= room):
            plan.media.append(MediaDelivery(a, "native", cost, f"target reads {mod}"))
            used += cost
            continue
        why = ("original shows a secret; sending redacted text instead" if secret and mod in caps else
               f"target cannot read {mod}" if mod not in caps else
               "original not available" if not available(a) else "no budget for the original")
        if derived:
            text = derived
            t = estimate_tokens(text)
            if room is not None and t > max(room, 0):
                text = text[: max(0, room) * 4].rstrip() + " ..."
                t = estimate_tokens(text)
            if text.strip(" ."):
                plan.media.append(MediaDelivery(a, "derived_text", t, why, text))
                used += t
                continue
        plan.media.append(MediaDelivery(a, "reference", 0, why + ("; no derived text" if not derived else "; no budget left")))

    pack(((unconf, 220),))

    if fill_events:
        events = list(fill_events)
        room = None if budget is None else budget - used
        picked: list[Event] = []
        if room is None:
            picked = events
        elif room > 40:
            first_user = next((e for e in events if e.role == "user"), None)
            cand = ([first_user] if first_user else []) + [e for e in reversed(events) if e is not first_user]
            for e in cand:
                t = estimate_tokens(render_transcript([e])) + 1
                if t <= room:
                    picked.append(e)
                    room -= t
                elif e is not first_user:
                    break
            picked.sort(key=lambda e: e.index)
        if picked:
            plan.tail = picked
            used += estimate_tokens(render_transcript(picked))

    if residue_events:
        from .coverage import build_residue
        from .extract.rules import _offtopic

        state_text = "\n".join([pi.text for pi in chosen] + [m.text for m in plan.media if m.text] + plan.restrictions)
        room = None if budget is None else max(0, budget - used)
        plan.residue = build_residue(residue_events, state_text, offtopic_ids=_offtopic(list(residue_events)), budget=room)
        used += plan.residue.tokens()

    for kind in order:
        items = [pi for pi in chosen if section_of(pi.entity) == kind]
        if items:
            plan.sections[kind] = items
    plan.included = [pi.entity.id for pi in chosen]
    by_id = {e.id: e for e in current}
    plan.dropped_text = [f"{i}: {by_id[i].text.strip()[:200]}" for i in plan.dropped if i in by_id]
    plan.dropped_unconfirmed = [i for i in plan.dropped if i in by_id and section_of(by_id[i]) == "unconfirmed"]
    plan.tokens = used
    return plan
