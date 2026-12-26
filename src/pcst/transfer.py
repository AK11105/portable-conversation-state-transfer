"""TRANSFER(PCS, E_target, Policy) -> TransferResult (RFC 12).

Lifecycle: REQUEST -> ELIGIBILITY -> RETRIEVAL/OPTIMIZATION -> ADAPTATION -> VALIDATION -> DELIVERY.
Failures are explicit (INV-006): a denied or invalid transfer returns status DENIED / FAILED with
reasons and no payload.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .adapters import ProviderPayload, render
from .compile import build_plan
from .events import Event
from .governance import check_eligibility, govern
from .schema import ContinuityClass, PCSDocument

# Capability envelope (RFC 14.3): which modalities each target reads natively. Override per request.
TARGET_CAPABILITIES: dict[str, set[str]] = {
    "anthropic": {"image", "document"},
    "openai": {"image", "document"},
    "gemini": {"image", "document", "audio", "video"},
    "local": set(),
    "ollama": set(),
    "vllm": set(),
    "json": set(),
}

TARGET_PROFILES = {
    "anthropic": "hosted",
    "openai": "hosted",
    "gemini": "hosted",
    "local": "local",
    "ollama": "local",
    "vllm": "local",
    "json": "local",
}


@dataclass
class TransferRequest:
    target: str
    intent: str = "SESSION_RESUME"
    budget: Optional[int] = None  # opt-in. None: no limit, and the safety net carries everything the state misses
    user_message: Optional[str] = None
    allow_overflow: bool = True
    tail_turns: int = 0
    fill_with_transcript: bool = False  # legacy: recent turns with leftover budget, instead of the safety net
    safety_net: bool = True  # with events: add, verbatim, every part of the conversation the state doesn't cover
    capabilities: Optional[set[str]] = None  # override the target's modality envelope, e.g. {"image"} for a local VLM
    media_store: Any = None  # pcst.media.MediaStore, to attach originals
    model: Optional[str] = None
    target_profile: Optional[str] = None  # override: hosted | local | same_environment
    # how the text is written: "sections" (the state by kind, with ids, provenance and agreement tags) or, opt-in,
    # "brief" (instructions first, turned-down options fenced off, word-for-word rest in an appendix; see pcst.brief).
    # The brief measured about even with sections on small models' unseen tasks and loses agreement labels, so
    # sections stays the default. Local target only for now
    style: str = "sections"


@dataclass
class TransferResult:
    status: str  # DELIVERED | DELIVERED_WITH_MODIFICATION | DENIED | FAILED
    eligibility: str
    reasons: list[str] = field(default_factory=list)
    payload: Optional[ProviderPayload] = None
    accepted_scope: list[str] = field(default_factory=list)
    rejected_scope: list[str] = field(default_factory=list)
    degradation: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status.startswith("DELIVERED")

    def report(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "eligibility": self.eligibility,
            "reasons": self.reasons,
            "accepted_scope": self.accepted_scope,
            "rejected_scope": self.rejected_scope,
            "degradation": self.degradation,
            "tokens": self.payload.tokens if self.payload else 0,
        }


def _availability(store: Any):  # noqa: ANN202
    def available(a: Any) -> bool:
        sha = getattr(a, "checksum", None)
        if store is not None and sha and store.has(sha):
            return True
        return (getattr(a, "uri", "") or "").startswith("http")

    return available


def transfer(doc: PCSDocument, req: TransferRequest, events: Optional[list[Event]] = None) -> TransferResult:
    doc = doc.model_copy(deep=True)
    govern(doc)  # governance precedes external transfer (INV-002)

    profile = req.target_profile or TARGET_PROFILES.get(req.target, "hosted")
    elig = check_eligibility(doc, req.target, profile)
    if elig.outcome == "DENY":
        doc.log("transfer_denied", actor="governance", target=req.target, reasons=elig.reasons)
        return TransferResult("DENIED", elig.outcome, elig.reasons)
    if elig.outcome == "ESCALATE":
        return TransferResult("FAILED", elig.outcome, elig.reasons + ["manual review required"])

    plan = build_plan(
        doc,
        req.intent,
        req.budget,
        withhold_ids=elig.drop_ids,
        tail_events=events,
        tail_turns=req.tail_turns,
        fill_events=events if req.fill_with_transcript else None,
        residue_events=events if (req.safety_net and events and not req.fill_with_transcript) else None,
        capabilities=req.capabilities if req.capabilities is not None else TARGET_CAPABILITIES.get(req.target, set()),
        media_available=_availability(req.media_store),
    )

    # validation (RFC 12.7): protected continuity preserved, budget respected or explicitly overflowed
    protected = {e.id for e in doc.by_class(ContinuityClass.PROTECTED)}
    missing = sorted(protected - set(plan.included) - set(plan.withheld))
    if missing:
        return TransferResult("FAILED", elig.outcome, [f"protected items missing from plan: {missing}"])
    if plan.over_budget and not req.allow_overflow:
        return TransferResult(
            "FAILED",
            elig.outcome,
            [f"protected continuity needs {plan.tokens} tokens, budget is {req.budget}: fidelity violation"],
            degradation=plan.degradation_report(),
        )

    kw: dict[str, Any] = {"model": req.model} if req.model else {}
    style = req.style
    if style != "sections" and req.target == "local":
        kw["style"] = style
        kw["events"] = events
    if req.media_store is not None:
        kw["media_store"] = req.media_store
    payload = render(req.target, plan, req.user_message, **kw)
    degradation = plan.degradation_report()
    if events:
        from .coverage import check as coverage_check

        cov = coverage_check(events, payload.text)
        if not cov["complete"] and req.budget is None and plan.residue is not None and req.safety_net:
            # the promise with no limit is that every sentence you wrote travels. If anything slipped through (a
            # sentence the state seemed to hold but the final text doesn't), carry those turns word for word too
            from .coverage import Excerpt, clean

            by_id = {e.event_id: e for e in events}
            have = {x.event_id for x in plan.residue.excerpts}
            for eid in dict.fromkeys(m["event"] for m in cov["missing_all"]):
                ev = by_id.get(eid)
                if ev is not None and eid not in have:
                    plan.residue.excerpts.append(Excerpt(eid, ev.index, "user" if ev.role == "user" else ev.role,
                                                         clean(ev.content or "")[0].strip(), "not otherwise carried", 0))
            plan.residue.excerpts.sort(key=lambda x: x.index)
            payload = render(req.target, plan, req.user_message, **kw)
            degradation = plan.degradation_report()
            cov = coverage_check(events, payload.text)
            cov["fallback_used"] = True
        cov.pop("missing_all", None)
        degradation["coverage"] = cov
        payload.degradation = degradation
    lost = bool(plan.residue is not None and plan.residue.dropped)
    status = "DELIVERED_WITH_MODIFICATION" if (elig.outcome == "ALLOW_WITH_MODIFICATION" or plan.dropped or lost) else "DELIVERED"
    doc.log("transfer", actor="pcst", target=req.target, intent=req.intent, status=status, tokens=payload.tokens)
    return TransferResult(
        status,
        elig.outcome,
        elig.reasons,
        payload,
        accepted_scope=plan.included,
        rejected_scope=plan.dropped + plan.withheld,
        degradation=degradation,
    )
