"""Canonical IR for Portable Conversational State (PCS).

PCS := (G, C, D, Q, P, X, A, K, T)

  G goals            C constraints       D decisions
  Q open questions   P progress          X dependencies
  A artifacts        K capability assumptions
  T trust/governance metadata (provenance on every entity + GovernanceState)

Design rules taken from the RFC/TDS:
  * provider neutral (INV-001): nothing here knows about any vendor format
  * every entity carries provenance and confidence (SI-003, SI-005)
  * supersession is explicit, never destructive overwrite (TDS 10.9)
  * every entity has a continuity class (RFC 11.3) that adapters must respect
  * rationale summaries only, never raw reasoning traces (TDS 7.8)
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Iterator, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA_VERSION = "0.4.0"  # 0.4.0: fact and attempt kinds; 0.3.0: agreement fields; 0.2.0: multimodal (all additive)


def utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class ContinuityClass(str, Enum):
    """RFC 11.3. Protected items may never be dropped silently."""

    PROTECTED = "protected"  # Class I: hard constraints, blockers, restrictions
    HIGH_VALUE = "high_value"  # Class II: goals, decisions, progress
    OPPORTUNISTIC = "opportunistic"  # Class III: soft preferences, aux context


class Origin(str, Enum):
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"
    SYSTEM = "system"
    HUMAN_EDIT = "human_edit"


class Provenance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_refs: list[str] = Field(default_factory=list, description="Event ids the claim came from")
    origin: Origin = Origin.USER
    extractor: str = "manual"
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    validated: bool = False
    evidence: Optional[str] = Field(default=None, description="Short quote that supports the claim")
    via_artifact: Optional[str] = Field(
        default=None, description="Artifact id when the claim was read from media (screenshot, voice note, PDF)"
    )
    method: Optional[str] = Field(default=None, description="How it was read from media, e.g. vision:anthropic, asr:whisper-1")


class Entity(BaseModel):
    """Common fields for every PCS entity."""

    model_config = ConfigDict(extra="forbid")

    id: str
    text: str
    continuity_class: ContinuityClass = ContinuityClass.HIGH_VALUE
    provenance: Provenance = Field(default_factory=Provenance)
    supersedes: list[str] = Field(default_factory=list)
    superseded_by: Optional[str] = None
    tags: list[str] = Field(default_factory=list)
    # 0.3.0: how settled the item is (pcst.agreement), and what showed it
    agreement: Optional[Literal["stated", "confirmed", "accepted_by_use", "contested", "rejected", "unacknowledged"]] = Field(
        default=None, description="stated (user's own words), confirmed (user said yes), accepted_by_use (user acted on it), "
        "contested (argued, unsettled), rejected (user said no), unacknowledged (never answered)")
    agreement_evidence: list[str] = Field(default_factory=list, description="Event id and quote that decided the status")
    stances: dict[str, str] = Field(default_factory=dict, description="Contested items: last stance of the user and the assistant")
    extensions: dict[str, Any] = Field(
        default_factory=dict, description="Namespaced extension fields, e.g. 'vendor.example/x'"
    )

    @model_validator(mode="after")
    def _check_extensions(self) -> "Entity":
        for key in self.extensions:
            if "/" not in key:
                raise ValueError(f"extension key {key!r} must be namespaced like 'org.example/field'")
        return self

    @property
    def is_current(self) -> bool:
        status = getattr(self, "status", None)
        return self.superseded_by is None and status not in {
            "superseded",
            "deprecated",
            "expired",
            "abandoned",
            "resolved",
        }


class Goal(Entity):
    kind: Literal["goal"] = "goal"
    priority: Literal["low", "medium", "high", "critical"] = "high"
    status: Literal["active", "completed", "blocked", "abandoned"] = "active"


class Constraint(Entity):
    kind: Literal["constraint"] = "constraint"
    ctype: Literal[
        "security", "compliance", "performance", "cost", "quality", "style", "scope", "process", "custom"
    ] = "custom"
    strength: Literal["hard", "soft"] = "hard"
    status: Literal["active", "superseded", "expired"] = "active"

    @model_validator(mode="after")
    def _class_from_strength(self) -> "Constraint":
        # Hard constraints are Class I by definition (RFC 11.3). Soft ones are opportunistic
        # unless the caller raised them explicitly.
        if self.strength == "hard":
            self.continuity_class = ContinuityClass.PROTECTED
        elif "continuity_class" not in self.model_fields_set or self.continuity_class == ContinuityClass.PROTECTED:
            self.continuity_class = ContinuityClass.OPPORTUNISTIC
        return self


class Decision(Entity):
    kind: Literal["decision"] = "decision"
    rationale: Optional[str] = None
    rejected_alternatives: list[str] = Field(
        default_factory=list, description="Options that were considered and ruled out; do not reopen"
    )
    status: Literal["accepted", "superseded", "deprecated"] = "accepted"


class Question(Entity):
    kind: Literal["question"] = "question"
    status: Literal["open", "resolved", "abandoned"] = "open"
    blocking: bool = False
    owner: Optional[str] = Field(default=None, description="Who must answer: user, assistant, external")
    resolution: Optional[str] = None

    @model_validator(mode="after")
    def _blocking_is_protected(self) -> "Question":
        if self.blocking and self.status == "open":
            self.continuity_class = ContinuityClass.PROTECTED
        return self


class ProgressItem(Entity):
    kind: Literal["progress"] = "progress"
    status: Literal["done", "active", "pending", "blocked"] = "pending"
    blocked_by: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _blocked_is_protected(self) -> "ProgressItem":
        if self.status == "blocked":
            self.continuity_class = ContinuityClass.PROTECTED
        return self


class Dependency(Entity):
    kind: Literal["dependency"] = "dependency"
    source: str
    target: str
    relation: Literal["depends_on", "blocks", "enables", "derived_from"] = "depends_on"


class Artifact(Entity):
    kind: Literal["artifact"] = "artifact"
    name: str
    uri: Optional[str] = None
    atype: Literal["file", "code", "document", "dataset", "api_response", "url", "image", "audio", "video", "custom"] = "file"
    checksum: Optional[str] = None
    classification: Literal["public", "internal", "restricted", "confidential"] = "internal"
    accessible: bool = Field(default=True, description="False means reference only; content not carried")
    # multimodal (0.2.0)
    modality: Optional[Literal["image", "audio", "video", "document", "file"]] = None
    mime: Optional[str] = None
    size_bytes: Optional[int] = None
    part_id: Optional[str] = Field(default=None, description="Source media part, e.g. e4.m0")
    derived_text: Optional[str] = Field(default=None, description="Text form derived once (OCR/caption, transcript, PDF text)")
    derived_method: Optional[str] = None
    derived_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)


class Capability(Entity):
    kind: Literal["capability"] = "capability"
    name: str = Field(description="e.g. internet_access, code_execution, file_upload, tool:search")
    assumed: bool = Field(description="Whether the work assumed this affordance is available")


class Preference(Entity):
    kind: Literal["preference"] = "preference"
    key: str
    value: str
    continuity_class: ContinuityClass = ContinuityClass.OPPORTUNISTIC


class Fact(Entity):
    """Something true about the task's world that later work depends on: a name, a number, a date, a limit read from
    a pasted file. Not a rule (nothing must be done) and not a decision (nobody chose it)."""

    kind: Literal["fact"] = "fact"
    subject: Optional[str] = Field(default=None, description="What the fact is about, e.g. 'RSVP confirmed'")
    value: Optional[str] = Field(default=None, description="The value as written, e.g. '42'")
    source: Literal["stated", "pasted", "assistant"] = "stated"


class Attempt(Entity):
    """Something that was tried and what came of it, so the next model doesn't repeat a failure."""

    kind: Literal["attempt"] = "attempt"
    outcome: Literal["failed", "worked", "partial"] = "failed"
    result: Optional[str] = Field(default=None, description="What happened: the error, the measurement, the refusal")


AnyEntity = Union[Goal, Constraint, Decision, Question, ProgressItem, Dependency, Artifact, Capability, Preference, Fact, Attempt]

ENTITY_TYPES: dict[str, type[Entity]] = {
    "goal": Goal,
    "constraint": Constraint,
    "decision": Decision,
    "question": Question,
    "progress": ProgressItem,
    "dependency": Dependency,
    "artifact": Artifact,
    "capability": Capability,
    "preference": Preference,
    "fact": Fact,
    "attempt": Attempt,
}

# Field name on ContinuityState for each kind
STATE_FIELDS: dict[str, str] = {
    "goal": "goals",
    "constraint": "constraints",
    "decision": "decisions",
    "question": "questions",
    "progress": "progress",
    "dependency": "dependencies",
    "artifact": "artifacts",
    "capability": "capabilities",
    "preference": "preferences",
    "fact": "facts",
    "attempt": "attempts",
}


class ContinuityState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goals: list[Goal] = Field(default_factory=list)
    constraints: list[Constraint] = Field(default_factory=list)
    decisions: list[Decision] = Field(default_factory=list)
    questions: list[Question] = Field(default_factory=list)
    progress: list[ProgressItem] = Field(default_factory=list)
    dependencies: list[Dependency] = Field(default_factory=list)
    artifacts: list[Artifact] = Field(default_factory=list)
    capabilities: list[Capability] = Field(default_factory=list)
    preferences: list[Preference] = Field(default_factory=list)
    facts: list[Fact] = Field(default_factory=list)
    attempts: list[Attempt] = Field(default_factory=list)


class Redaction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_id: Optional[str] = None
    event_id: Optional[str] = None
    kind: str
    count: int = 1


class TransferRestriction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule: Literal["no_hosted_providers", "no_external_transfer", "local_only", "no_artifact_content", "custom"]
    reason: str
    source_entity: Optional[str] = None


class GovernanceState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    classification: Literal["public", "internal", "restricted", "confidential"] = "internal"
    policy_flags: list[str] = Field(default_factory=list)
    redactions: list[Redaction] = Field(default_factory=list)
    transfer_restrictions: list[TransferRestriction] = Field(default_factory=list)
    conflicts: list[dict[str, Any]] = Field(default_factory=list)


class Session(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str
    title: Optional[str] = None
    parent_session_id: Optional[str] = None
    source_type: Literal["conversation", "agent", "tool", "artifact", "hybrid"] = "conversation"
    source_provider: Optional[str] = None
    status: Literal["active", "paused", "completed", "archived"] = "active"
    version: int = 1
    created_at: str = Field(default_factory=utcnow)
    updated_at: str = Field(default_factory=utcnow)
    event_count: int = 0


class AuditEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    at: str = Field(default_factory=utcnow)
    actor: str = "pcst"
    action: str
    detail: dict[str, Any] = Field(default_factory=dict)


class PCSDocument(BaseModel):
    """The portable unit. Serialize with .to_json(); validate with JSON Schema from .json_schema()."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    session: Session
    state: ContinuityState = Field(default_factory=ContinuityState)
    governance: GovernanceState = Field(default_factory=GovernanceState)
    audit: list[AuditEntry] = Field(default_factory=list)

    # ---- access helpers -------------------------------------------------
    def entities(self) -> Iterator[Entity]:
        for field in STATE_FIELDS.values():
            yield from getattr(self.state, field)

    def get(self, entity_id: str) -> Optional[Entity]:
        for e in self.entities():
            if e.id == entity_id:
                return e
        return None

    def current(self) -> list[Entity]:
        return [e for e in self.entities() if e.is_current]

    def by_class(self, cls: ContinuityClass, current_only: bool = True) -> list[Entity]:
        return [e for e in self.entities() if e.continuity_class == cls and (e.is_current or not current_only)]

    def add(self, entity: Entity) -> None:
        field = STATE_FIELDS[entity.kind]  # type: ignore[attr-defined]
        getattr(self.state, field).append(entity)

    def log(self, action: str, actor: str = "pcst", **detail: Any) -> None:
        self.audit.append(AuditEntry(action=action, actor=actor, detail=detail))

    # ---- serialization ---------------------------------------------------
    def to_json(self, indent: Optional[int] = 2) -> str:
        return self.model_dump_json(indent=indent, exclude_none=True)

    @classmethod
    def from_json(cls, data: str | bytes | dict) -> "PCSDocument":
        if isinstance(data, dict):
            return cls.model_validate(data)
        return cls.model_validate_json(data)

    def content_hash(self) -> str:
        """Hash of the semantic payload only (ignores audit and timestamps)."""
        payload = {"state": self.state.model_dump(mode="json"), "governance": self.governance.model_dump(mode="json")}
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]

    @staticmethod
    def json_schema() -> dict[str, Any]:
        schema = PCSDocument.model_json_schema()
        schema["$id"] = f"https://pcst.dev/schema/pcs-{SCHEMA_VERSION}.json"
        schema["title"] = "Portable Conversational State"
        return schema


def new_document(session_id: str, title: Optional[str] = None, **session_fields: Any) -> PCSDocument:
    return PCSDocument(session=Session(session_id=session_id, title=title, **session_fields))
