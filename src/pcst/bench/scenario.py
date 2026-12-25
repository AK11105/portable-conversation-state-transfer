"""Golden scenario format.

A scenario is a transcript plus the gold continuity state a perfect extractor would recover from it.
Every gold item carries `anchors`: a list of groups, each group a list of alternative terms. An item is
recoverable from a text when every group has at least one term present. Anchors are the contract
between the scenario author and the scorer; they are deliberately about meaning-bearing tokens
("never" + "retry" + "do_not_honor"), not about phrasing.

`superseded` lists items that were true once and were later replaced. They are inversion traps:
a transfer that presents them as current, while missing their replacement, has reversed a decision.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..events import Event, parse_transcript
from ..schema import (
    Artifact,
    Capability,
    Constraint,
    Decision,
    Dependency,
    Goal,
    PCSDocument,
    Preference,
    ProgressItem,
    Provenance,
    Question,
    TransferRestriction,
    new_document,
)

Anchors = list[list[str]]


class GoldItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    text: str = ""
    anchors: Anchors
    # optional typed fields, used when converting gold to an oracle PCS
    strength: Optional[str] = None
    ctype: Optional[str] = None
    status: Optional[str] = None
    blocking: Optional[bool] = None
    rejected: list[str] = Field(default_factory=list)
    kind: Optional[str] = None
    superseded_by: Optional[str] = None
    source: Optional[str] = None
    target: Optional[str] = None
    relation: Optional[str] = None
    name: Optional[str] = None
    assumed: Optional[bool] = None
    key: Optional[str] = None
    value: Optional[str] = None
    classification: Optional[str] = None

    @field_validator("anchors", mode="before")
    @classmethod
    def _coerce_terms(cls, v: Any) -> Any:
        # YAML 1.1 turns bare no/yes into booleans and 5 into an int; anchors are always strings.
        def term(t: Any) -> str:
            if isinstance(t, bool):
                return "yes" if t else "no"
            return str(t)

        return [[term(t) for t in (g if isinstance(g, list) else [g])] for g in v]


class Gold(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goals: list[GoldItem] = Field(default_factory=list)
    constraints: list[GoldItem] = Field(default_factory=list)
    decisions: list[GoldItem] = Field(default_factory=list)
    superseded: list[GoldItem] = Field(default_factory=list)
    questions: list[GoldItem] = Field(default_factory=list)
    progress: list[GoldItem] = Field(default_factory=list)
    dependencies: list[GoldItem] = Field(default_factory=list)
    artifacts: list[GoldItem] = Field(default_factory=list)
    capabilities: list[GoldItem] = Field(default_factory=list)
    preferences: list[GoldItem] = Field(default_factory=list)
    restrictions: list[str] = Field(default_factory=list)
    secrets: list[str] = Field(default_factory=list)


class Probe(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    targets: list[str]
    ask: str
    pass_if: list[str] = Field(default_factory=list)
    fail_if: list[str] = Field(default_factory=list)


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    intent: Literal["SESSION_RESUME", "PROVIDER_MIGRATION", "AGENT_HANDOFF", "COMPLIANCE_ESCALATION"]
    source_provider: Optional[str] = None
    target: str = "anthropic"
    forbidden_target: Optional[str] = None
    transcript: list[dict[str, Any]]
    gold: Gold
    probes: list[Probe] = Field(default_factory=list)
    split: str = "dev"
    # multimodal: what a vision/speech model would read from each media file, keyed by file name.
    # Used through FixtureDeriver and always reported as method "fixture:*". PDFs and text files are
    # derived for real and need no fixture.
    media_fixtures: dict[str, dict[str, Any]] = Field(default_factory=dict)
    base_dir: Optional[str] = None

    @property
    def events(self) -> list[Event]:
        evs = parse_transcript(self.transcript)
        if self.base_dir:
            for e in evs:
                for m in e.media:
                    if m.path and not Path(m.path).is_absolute():
                        m.path = str(Path(self.base_dir) / m.path)
        return evs

    @property
    def is_multimodal(self) -> bool:
        return any(e.media for e in parse_transcript(self.transcript))


def load_scenario(path: str | Path) -> Scenario:
    p = Path(path)
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    data.setdefault("split", p.parent.name)
    data.setdefault("base_dir", str(p.parent))
    return Scenario.model_validate(data)


def load_scenarios(root: str | Path, splits: Optional[list[str]] = None) -> list[Scenario]:
    root = Path(root)
    files = sorted(root.rglob("*.yaml")) if root.is_dir() else [root]
    out = [load_scenario(f) for f in files]
    if splits:
        out = [s for s in out if s.split in splits]
    return out


def gold_to_pcs(s: Scenario, events: Optional[list[Event]] = None) -> PCSDocument:
    """Oracle condition: the gold state as a PCS document (perfect extraction)."""
    doc = new_document(f"oracle-{s.id}", title=s.title, source_provider=s.source_provider)
    prov = Provenance(origin="user", extractor="gold", confidence=1.0, validated=True)
    g = s.gold
    for it in g.goals:
        doc.add(Goal(id=it.id, text=it.text, provenance=prov))
    for it in g.constraints:
        doc.add(
            Constraint(
                id=it.id, text=it.text, strength=it.strength or "hard", ctype=it.ctype or "custom", provenance=prov
            )
        )
    for it in g.decisions:
        doc.add(Decision(id=it.id, text=it.text, rejected_alternatives=it.rejected, provenance=prov))
    for it in g.superseded:
        kind = it.kind or "decision"
        if kind == "decision":
            doc.add(Decision(id=it.id, text=it.text, status="superseded", superseded_by=it.superseded_by, provenance=prov))
        else:
            doc.add(
                Constraint(id=it.id, text=it.text, status="superseded", superseded_by=it.superseded_by, provenance=prov)
            )
    for it in g.questions:
        doc.add(Question(id=it.id, text=it.text, blocking=bool(it.blocking), provenance=prov))
    for it in g.progress:
        doc.add(ProgressItem(id=it.id, text=it.text, status=it.status or "pending", provenance=prov))
    for it in g.dependencies:
        doc.add(
            Dependency(
                id=it.id,
                text=it.text,
                source=it.source or "?",
                target=it.target or "?",
                relation=it.relation or "depends_on",
                provenance=prov,
            )
        )
    media = {m.name: m for e in (events if events is not None else s.events) for m in e.media if m.name}
    for it in g.artifacts:
        m = media.get(it.name or "")
        doc.add(
            Artifact(
                id=it.id,
                text=it.text or it.name or "",
                name=it.name or it.text,
                uri=it.name if m is None else (f"pcst://media/{m.sha256}" if m.sha256 else m.url),
                classification=it.classification or "internal",
                provenance=prov,
                **(
                    {}
                    if m is None
                    else dict(
                        modality=m.modality, mime=m.mime, checksum=m.sha256, part_id=m.part_id, size_bytes=m.size_bytes,
                        derived_text=m.derived_text, derived_method=m.derived_method, derived_confidence=m.derived_confidence,
                        atype={"image": "image", "audio": "audio", "video": "video", "document": "document"}.get(m.modality, "file"),
                    )
                ),
            )
        )
    for it in g.capabilities:
        doc.add(Capability(id=it.id, text=it.text, name=it.name or it.id, assumed=bool(it.assumed), provenance=prov))
    for it in g.preferences:
        doc.add(Preference(id=it.id, text=it.value or it.text, key=it.key or "style", value=it.value or it.text, provenance=prov))
    for rule in g.restrictions:
        doc.governance.transfer_restrictions.append(TransferRestriction(rule=rule, reason="gold restriction"))
        doc.governance.classification = "restricted"
    return doc
