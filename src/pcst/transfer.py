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
    budget: Optional[int] = None
    user_message: Optional[str] = None
    allow_overflow: bool = True
    tail_turns: int = 0
    fill_with_transcript: bool = False
    model: Optional[str] = None
    target_profile: Optional[str] = None  # override: hosted | local | same_environment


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

    kw = {"model": req.model} if req.model else {}
    payload = render(req.target, plan, req.user_message, **kw)
    status = "DELIVERED_WITH_MODIFICATION" if (elig.outcome == "ALLOW_WITH_MODIFICATION" or plan.dropped) else "DELIVERED"
    doc.log("transfer", actor="pcst", target=req.target, intent=req.intent, status=status, tokens=payload.tokens)
    return TransferResult(
        status,
        elig.outcome,
        elig.reasons,
        payload,
        accepted_scope=plan.included,
        rejected_scope=plan.dropped + plan.withheld,
        degradation=plan.degradation_report(),
    )
