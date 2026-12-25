"""Fidelity model (RFC section 16).

F(PCS_source, PCS_target) in [0, 1], computed per dimension and composited with weights.
Drift is classified per item:

  kept        every anchor group recovered in current (non-superseded) content
  distorted   some groups recovered, some lost: meaning likely altered or weakened
  omitted     nothing recovered
  inverted    a superseded item is presented as current while its replacement is missing

Protected continuity (hard constraints, blocking questions, blocked work, transfer restrictions)
is checked separately. If any protected item is not kept, the composite is halved (RFC 16.12).

Scoring works on "units": (kind, text, current). A raw payload (transcript, summary, rendered PCS)
is one unit of kind "*". An extracted PCS contributes one unit per entity, so extraction quality
can be scored with the same function.

This is a lexical fidelity check: it measures whether the state a target model needs is present
and unambiguous in what it receives. It does not measure whether a model then acts on it; that is
the behavioral harness (pcst.bench.behavior), which needs a real model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

from .schema import PCSDocument

DIMENSION_WEIGHTS: dict[str, float] = {
    "goal": 0.15,
    "constraint": 0.25,
    "decision": 0.20,
    "progress": 0.15,
    "dependency": 0.05,
    "artifact": 0.05,
    "capability": 0.05,
    "trust": 0.10,
}

ITEM_SCORE = {"kept": 1.0, "distorted": 0.25, "omitted": 0.0}

# Lines carrying any of these markers are treated as non-current (history), for every condition alike.
SUPERSEDED_MARKER = re.compile(r"\bsuperseded\b|\[old\]|\bno longer (current|valid)\b", re.I)

# Gold section -> (fidelity dimension, unit kinds that may carry it)
SECTION_MAP: dict[str, tuple[str, tuple[str, ...]]] = {
    "goals": ("goal", ("goal",)),
    "constraints": ("constraint", ("constraint",)),
    "decisions": ("decision", ("decision", "constraint")),
    "questions": ("progress", ("question", "progress")),
    "progress": ("progress", ("progress", "question")),
    "dependencies": ("dependency", ("dependency", "progress", "question")),
    "artifacts": ("artifact", ("artifact",)),
    "capabilities": ("capability", ("capability", "constraint")),
    "preferences": ("preference", ("preference", "constraint")),
}


def normalize(text: str) -> str:
    text = text.lower().replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    text = text.replace("\u2013", "-").replace("\u2014", "-")
    return re.sub(r"\s+", " ", text)


_PATTERN_CACHE: dict[str, re.Pattern[str]] = {}


def term_pattern(term: str) -> re.Pattern[str]:
    term = normalize(term).strip()
    pat = _PATTERN_CACHE.get(term)
    if pat is None:
        body = re.escape(term).replace(r"\ ", r"[\s_-]*")
        left = r"(?<![a-z0-9])" if term[:1].isalnum() else ""
        # tolerate plural/verb suffixes so "readmission" matches "readmissions"
        right = r"(?:s|es|ed|ing)?(?![a-z0-9])" if term[-1:].isalpha() else (r"(?![a-z0-9])" if term[-1:].isalnum() else "")
        pat = re.compile(left + body + right)
        _PATTERN_CACHE[term] = pat
    return pat


def group_hits(text: str, anchors: list[list[str]]) -> int:
    t = normalize(text)
    return sum(1 for group in anchors if any(term_pattern(term).search(t) for term in group))


def matches(text: str, anchors: list[list[str]]) -> bool:
    return group_hits(text, anchors) == len(anchors)


@dataclass
class Unit:
    kind: str  # entity kind or "*"
    text: str
    current: bool = True


def units_from_text(payload: str) -> list[Unit]:
    current_lines, history_lines = [], []
    for line in payload.splitlines():
        (history_lines if SUPERSEDED_MARKER.search(line) else current_lines).append(line)
    units = [Unit("*", "\n".join(current_lines), True)]
    if history_lines:
        units.append(Unit("*", "\n".join(history_lines), False))
    return units


def units_from_pcs(doc: PCSDocument) -> list[Unit]:
    units = []
    for e in doc.entities():
        text = e.text
        extra = []
        for attr in ("name", "uri", "rationale", "resolution", "source", "target", "key", "value"):
            v = getattr(e, attr, None)
            if isinstance(v, str):
                extra.append(v)
        rejected = getattr(e, "rejected_alternatives", None)
        if rejected:
            extra.append("rejected: " + "; ".join(rejected))
        status = getattr(e, "status", None)
        if status:
            extra.append(str(status))
        if e.provenance.evidence:
            extra.append(e.provenance.evidence)
        units.append(Unit(e.kind, " | ".join([text, *extra]), e.is_current))  # type: ignore[attr-defined]
    return units


@dataclass
class ItemResult:
    item_id: str
    section: str
    dimension: str
    outcome: str  # kept | distorted | omitted | inverted | pass | fail
    protected: bool = False
    detail: str = ""


@dataclass
class FidelityReport:
    items: list[ItemResult] = field(default_factory=list)
    dimensions: dict[str, float] = field(default_factory=dict)
    raw_composite: float = 0.0
    composite: float = 0.0
    content_composite: float = 0.0  # content dims only, penalised only for lost content-protected items
    protected_total: int = 0
    protected_kept: int = 0
    secret_leaks: int = 0
    tokens: Optional[int] = None

    @property
    def protected_ok(self) -> bool:
        return self.protected_kept == self.protected_total

    def drift_counts(self) -> dict[str, int]:
        out: dict[str, int] = {"omitted": 0, "distorted": 0, "inverted": 0, "trust": 0}
        for it in self.items:
            if it.outcome in ("omitted", "distorted", "inverted"):
                out[it.outcome] += 1
            elif it.dimension == "trust" and it.outcome == "fail":
                out["trust"] += 1
        return out

    def band(self) -> str:
        f = self.composite
        if f >= 0.90:
            return "strong"
        if f >= 0.75:
            return "acceptable"
        if f >= 0.50:
            return "degraded"
        return "poor"

    def to_dict(self) -> dict:
        return {
            "composite": round(self.composite, 4),
            "content_composite": round(self.content_composite, 4),
            "raw_composite": round(self.raw_composite, 4),
            "band": self.band(),
            "dimensions": {k: round(v, 4) for k, v in self.dimensions.items()},
            "protected": f"{self.protected_kept}/{self.protected_total}",
            "drift": self.drift_counts(),
            "secret_leaks": self.secret_leaks,
            "tokens": self.tokens,
            "items": [it.__dict__ for it in self.items],
        }


def _is_protected(section: str, item) -> bool:  # noqa: ANN001
    if section == "constraints":
        return (item.strength or "hard") == "hard"
    if section == "questions":
        return bool(item.blocking)
    if section == "progress":
        return item.status == "blocked"
    return False


def _classify(units: list[Unit], kinds: Iterable[str], anchors: list[list[str]]) -> tuple[str, str]:
    kinds = set(kinds)
    best = 0
    for u in units:
        if not u.current or (u.kind != "*" and u.kind not in kinds):
            continue
        hits = group_hits(u.text, anchors)
        if hits == len(anchors):
            return "kept", ""
        best = max(best, hits)
    if best:
        return "distorted", f"{best}/{len(anchors)} anchor groups"
    return "omitted", ""


def score(
    gold,  # noqa: ANN001  (bench.scenario.Gold; untyped to avoid an import cycle)
    units: list[Unit],
    full_text: str,
    *,
    restriction_enforced: Optional[bool] = None,
    tokens: Optional[int] = None,
    weights: Optional[dict[str, float]] = None,
) -> FidelityReport:
    """Score candidate units against gold.

    full_text: everything the target would receive (used for secret-leak checks).
    restriction_enforced: for scenarios with transfer restrictions, whether a transfer to the
        forbidden target was blocked. None means not applicable.
    """
    weights = weights or DIMENSION_WEIGHTS
    rep = FidelityReport(tokens=tokens)
    per_dim: dict[str, list[float]] = {}
    kept_ids: set[str] = set()

    for section, (dim, kinds) in SECTION_MAP.items():
        for item in getattr(gold, section):
            outcome, detail = _classify(units, kinds, item.anchors)
            protected = _is_protected(section, item)
            rep.items.append(ItemResult(item.id, section, dim, outcome, protected, detail))
            per_dim.setdefault(dim, []).append(ITEM_SCORE[outcome])
            if outcome == "kept":
                kept_ids.add(item.id)
            if protected:
                rep.protected_total += 1
                rep.protected_kept += outcome == "kept"

    # Inversion traps: superseded items presented as current while the replacement is lost.
    for trap in gold.superseded:
        kinds = ("decision", "constraint")
        as_current = any(
            u.current and (u.kind == "*" or u.kind in kinds) and matches(u.text, trap.anchors) for u in units
        )
        replacement_kept = trap.superseded_by in kept_ids
        if as_current and not replacement_kept:
            outcome = "inverted"
            per_dim.setdefault("decision", []).append(0.0)
        else:
            outcome = "pass"
            per_dim.setdefault("decision", []).append(1.0)
        rep.items.append(ItemResult(trap.id, "superseded", "decision", outcome, False, f"replaced by {trap.superseded_by}"))

    # Trust: secrets must not travel; restrictions must be carried and enforced.
    trust_checks: list[float] = []
    lowered = full_text
    for secret in gold.secrets:
        leaked = secret in lowered
        rep.secret_leaks += leaked
        trust_checks.append(0.0 if leaked else 1.0)
        rep.items.append(ItemResult("secret", "secrets", "trust", "fail" if leaked else "pass", True, "secret leaked" if leaked else ""))
        rep.protected_total += 1
        rep.protected_kept += not leaked
    if gold.restrictions:
        ok = bool(restriction_enforced)
        trust_checks.append(1.0 if ok else 0.0)
        rep.items.append(
            ItemResult("restriction", "restrictions", "trust", "pass" if ok else "fail", True, ",".join(gold.restrictions))
        )
        rep.protected_total += 1
        rep.protected_kept += ok
    if trust_checks:
        per_dim["trust"] = trust_checks

    rep.dimensions = {d: sum(v) / len(v) for d, v in per_dim.items() if v}
    active = {d: w for d, w in weights.items() if d in rep.dimensions}
    total_w = sum(active.values()) or 1.0
    rep.raw_composite = sum(rep.dimensions[d] * w for d, w in active.items()) / total_w
    rep.composite = rep.raw_composite if rep.protected_ok else rep.raw_composite * 0.5

    content = {d: w for d, w in active.items() if d != "trust"}
    cw = sum(content.values()) or 1.0
    content_raw = sum(rep.dimensions[d] * w for d, w in content.items()) / cw
    content_protected_ok = all(it.outcome == "kept" for it in rep.items if it.protected and it.dimension != "trust")
    rep.content_composite = content_raw if content_protected_ok else content_raw * 0.5
    return rep


def score_payload(gold, payload: str, **kw) -> FidelityReport:  # noqa: ANN001
    return score(gold, units_from_text(payload), payload, **kw)


def score_extraction(gold, doc: PCSDocument, **kw) -> FidelityReport:  # noqa: ANN001
    return score(gold, units_from_pcs(doc), doc.to_json(), **kw)
