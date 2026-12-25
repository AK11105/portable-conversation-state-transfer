"""Governance (RFC 15, TDS 11), kept light for single-user use.

* secret detection and redaction on every entity before anything is stored or transferred
* conflict detection between current hard constraints / decisions
* deterministic arbitration: policy > explicit user authority > validated > confidence > recency
* transfer eligibility: ALLOW, ALLOW_WITH_MODIFICATION, DENY, ESCALATE
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from .schema import Entity, Origin, PCSDocument, Redaction

# --------------------------------------------------------------------------- secrets

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("stripe_key", re.compile(r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}\b")),
    ("openai_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_\-]{20,}\b")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}\b")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z ]*PRIVATE KEY-----")),
    (
        "assignment",
        # also env-style names such as STRIPE_API_KEY=..., AWS_SECRET_ACCESS_KEY=..., GITHUB_TOKEN=...
        re.compile(
            r"(?i)\b([a-z0-9_]*(?:password|passwd|secret|api[_-]?key|token|access[_-]?key)[a-z0-9_]*)\s*[:=]\s*['\"]?([^\s'\"]{8,})"
        ),
    ),
    ("connection_string", re.compile(r"\b[a-z+]+://[^\s:/@]+:[^\s@/]{6,}@[^\s]+")),
]


def scrub_text(text: str) -> tuple[str, list[str]]:
    kinds: list[str] = []
    for kind, pat in SECRET_PATTERNS:
        def _sub(m: re.Match[str], kind: str = kind) -> str:
            kinds.append(kind)
            if kind == "assignment":
                return f"{m.group(1)}=[REDACTED:{kind}]"
            return f"[REDACTED:{kind}]"

        text = pat.sub(_sub, text)
    return text, kinds


_TEXT_FIELDS = ("text", "rationale", "resolution", "name", "uri", "value", "derived_text")
SECRET_IN_MEDIA = "pcst.dev/secret_in_media"


def scrub_document(doc: PCSDocument) -> int:
    """Redact secrets in place across every entity. Returns number of redactions."""
    total = 0
    for e in doc.entities():
        for f in _TEXT_FIELDS:
            v = getattr(e, f, None)
            if isinstance(v, str):
                new, kinds = scrub_text(v)
                if kinds:
                    setattr(e, f, new)
                    total += len(kinds)
                    if f == "derived_text":
                        # the original still shows the secret: it must never be sent natively
                        e.extensions[SECRET_IN_MEDIA] = True
                    for k in set(kinds):
                        doc.governance.redactions.append(Redaction(entity_id=e.id, kind=k, count=kinds.count(k)))
        if e.provenance.evidence:
            new, kinds = scrub_text(e.provenance.evidence)
            if kinds:
                e.provenance.evidence = new
                total += len(kinds)
    if total:
        doc.log("redact", actor="governance", count=total)
    return total


# --------------------------------------------------------------------------- conflicts

_NEGATION = re.compile(r"\b(not|never|no|don't|do not|must not|can't|cannot|without)\b", re.I)


def same_polarity(a: str, b: str) -> bool:
    """True when both texts are negated or neither is ("deploy on Fridays" vs "never deploy on Fridays")."""
    return bool(_NEGATION.search(a)) == bool(_NEGATION.search(b))


def _key_terms(text: str) -> set[str]:
    from .extract.rules import content_words

    return content_words(_NEGATION.sub(" ", text))


def detect_conflicts(doc: PCSDocument, threshold: float = 0.6) -> list[dict]:
    """Flag pairs of current constraints/decisions that talk about the same thing with opposite polarity,
    or preferences with the same key and different values."""
    conflicts: list[dict] = []
    items: list[Entity] = [e for e in list(doc.state.constraints) + list(doc.state.decisions) if e.is_current]
    for i, a in enumerate(items):
        for b in items[i + 1 :]:
            ta, tb = _key_terms(a.text), _key_terms(b.text)
            if not ta or not tb:
                continue
            sim = len(ta & tb) / min(len(ta), len(tb))
            if sim >= threshold and bool(_NEGATION.search(a.text)) != bool(_NEGATION.search(b.text)):
                conflicts.append({"a": a.id, "b": b.id, "class": "semantic_contradiction", "similarity": round(sim, 2)})
    prefs = [p for p in doc.state.preferences if p.is_current]
    for i, a in enumerate(prefs):
        for b in prefs[i + 1 :]:
            if a.key == b.key and a.value != b.value:
                conflicts.append({"a": a.id, "b": b.id, "class": "preference_conflict", "similarity": 1.0})
    return conflicts


def _rank(e: Entity, order: int) -> tuple:
    authority = {Origin.HUMAN_EDIT: 3, Origin.USER: 2, Origin.SYSTEM: 2, Origin.TOOL: 1, Origin.ASSISTANT: 0}
    return (authority.get(e.provenance.origin, 0), e.provenance.validated, e.provenance.confidence, order)


def arbitrate(doc: PCSDocument, conflicts: Optional[list[dict]] = None) -> list[dict]:
    """Resolve preference conflicts by authority > validation > confidence > recency (newer wins).

    Constraint/decision contradictions are never auto-resolved: they are recorded on the document
    and surfaced in every rendered payload so the target model and the user can see them.
    """
    conflicts = detect_conflicts(doc) if conflicts is None else conflicts
    order = {e.id: i for i, e in enumerate(doc.entities())}
    resolved = []
    for c in conflicts:
        a, b = doc.get(c["a"]), doc.get(c["b"])
        if a is None or b is None:
            continue
        if c["class"] == "preference_conflict":
            winner, loser = (a, b) if _rank(a, order[a.id]) > _rank(b, order[b.id]) else (b, a)
            loser.superseded_by = winner.id
            winner.supersedes.append(loser.id)
            c = {**c, "resolution": f"{winner.id} wins (authority > validated > confidence > recency)"}
        else:
            c = {**c, "resolution": "unresolved: surfaced to target and user"}
        resolved.append(c)
    doc.governance.conflicts = resolved
    return resolved


# --------------------------------------------------------------------------- eligibility

HOSTED_PROVIDERS = {"anthropic", "openai", "gemini", "google", "azure-openai", "bedrock", "mistral-api"}


@dataclass
class Eligibility:
    outcome: str  # ALLOW | ALLOW_WITH_MODIFICATION | DENY | ESCALATE
    reasons: list[str] = field(default_factory=list)
    drop_ids: list[str] = field(default_factory=list)


def check_eligibility(doc: PCSDocument, target_provider: str, target_profile: str = "hosted") -> Eligibility:
    hosted = target_profile == "hosted" or target_provider in HOSTED_PROVIDERS
    reasons: list[str] = []
    for r in doc.governance.transfer_restrictions:
        if r.rule in ("no_hosted_providers", "local_only") and hosted:
            return Eligibility("DENY", [f"restriction {r.rule}: {r.reason}"])
        if r.rule == "no_external_transfer" and target_profile != "same_environment":
            return Eligibility("DENY", [f"restriction {r.rule}: {r.reason}"])
    drop = []
    if hosted:
        for a in doc.state.artifacts:
            if a.classification in ("restricted", "confidential"):
                drop.append(a.id)
                reasons.append(f"artifact {a.id} is {a.classification}: reference withheld from hosted target")
    if doc.governance.conflicts and any("unresolved" in c.get("resolution", "") for c in doc.governance.conflicts):
        reasons.append("unresolved conflicts are carried and flagged")
    if drop:
        return Eligibility("ALLOW_WITH_MODIFICATION", reasons, drop)
    return Eligibility("ALLOW", reasons)


def govern(doc: PCSDocument) -> PCSDocument:
    """Run the governance pipeline in place: scrub, detect and arbitrate conflicts."""
    scrub_document(doc)
    arbitrate(doc)
    return doc
