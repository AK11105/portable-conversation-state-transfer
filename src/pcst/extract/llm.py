"""LLM extractor (TDS 10.4): one structured-JSON call per transcript (or chunk), validated, then merged.

Prompt discipline: JSON only, every item must cite the event ids it came from, rationale summaries
only (no reasoning traces). Output is validated against the PCS models; anything that fails
validation is dropped and counted, never silently repaired. Secrets are scrubbed before the
transcript leaves the machine.

Works with any provider in pcst.providers, or any callable(request) -> str (tests use a mock).
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Iterable, Optional

from ..events import Event, estimate_tokens
from ..governance import same_polarity, scrub_text
from ..schema import (
    Artifact,
    Capability,
    Constraint,
    Decision,
    Dependency,
    Goal,
    Origin,
    PCSDocument,
    Preference,
    ProgressItem,
    STATE_FIELDS,
    Provenance,
    Question,
    TransferRestriction,
    new_document,
)

EXTRACTOR_ID = "llm-v1"

SYSTEM = """You extract the operational state of a task from a conversation so another model can continue it.
Return ONLY a JSON object, no prose, with these keys (each a list; omit nothing, use [] when empty):

goals:        [{"text", "status": active|completed|blocked|abandoned, "events": [ids]}]
constraints:  [{"text", "strength": hard|soft, "ctype": security|compliance|performance|cost|quality|style|scope|process|custom, "events"}]
decisions:    [{"text", "rationale", "rejected_alternatives": [str], "status": accepted|superseded, "superseded_by_text": str|null, "events"}]
questions:    [{"text", "blocking": bool, "owner": user|assistant|external, "status": open|resolved, "events"}]
progress:     [{"text", "status": done|active|pending|blocked, "events"}]
dependencies: [{"source", "target", "relation": depends_on|blocks|enables|derived_from, "text", "events"}]
artifacts:    [{"name", "uri", "type": file|code|document|dataset|api_response|url|image|custom, "classification": public|internal|restricted|confidential, "events"}]
capabilities: [{"name", "assumed": bool, "text", "events"}]
preferences:  [{"key", "value", "events"}]
restrictions: [{"rule": no_hosted_providers|no_external_transfer|local_only|custom, "reason", "events"}]

Rules:
- Only state what the conversation establishes. The user's words carry authority; an assistant proposal counts as a decision only if the user accepted it.
- When something was changed later, keep the old item with status "superseded" and give the new one. Never present a superseded choice as current.
- Hard constraints are things that must or must not happen. Keep numbers, names and limits exactly.
- A blocking question is one that work is waiting on. Say who must answer.
- "events" lists the event ids (like "e3") the item comes from. If it was read from an image, audio clip or file,
  cite the media part id (like "e3.m0") as well. Facts in media count exactly like facts in text.
- Do not include secrets, keys or passwords.
"""


def _format_events(events: Iterable[Event]) -> str:
    lines = []
    for e in events:
        text, _ = scrub_text(e.content)
        label = e.role + (f":{e.name}" if e.name else "")
        for m in e.media:
            if m.derived_text:
                dt, _ = scrub_text(m.derived_text)
                text += f"\n  [{m.part_id}] {m.modality} '{m.name or ''}' read via {m.derived_method}: {dt}"
        lines.append(f"[{e.event_id}] {label}: {text}")
    return "\n\n".join(lines)


def build_request(events: list[Event], provider: str, model: Optional[str] = None) -> dict[str, Any]:
    user = "Conversation:\n\n" + _format_events(events) + "\n\nReturn the JSON object now."
    from ..providers import default_model

    model = model or default_model(provider)
    if provider == "anthropic":
        # thinking counts against max_tokens on current Claude models: leave room for it and for a long JSON object
        return {"model": model, "max_tokens": 16000, "output_config": {"effort": "medium"}, "system": SYSTEM,
                "messages": [{"role": "user", "content": user}]}
    return {"model": model, "max_tokens": 16000, "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]}


def parse_json(text: str) -> dict[str, Any]:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise ValueError("no JSON object in model output")
    return json.loads(text[start : end + 1])


def _keep_human_items(doc: PCSDocument, base: PCSDocument) -> None:
    """A fresh extraction replaces the state, but what the user wrote or confirmed by hand outranks it, and what
    a model reported about its own chat is kept (to be checked against the record) unless the record repeats it."""
    from .rules import overlap

    for old in base.entities():
        prov = old.provenance
        human = prov.validated or prov.origin == Origin.HUMAN_EDIT
        self_report = prov.extractor == "host-model"  # what a model said about its own chat, saved over MCP
        if not (human or self_report):
            continue
        field = STATE_FIELDS[old.kind]  # type: ignore[attr-defined]
        items = getattr(doc.state, field)
        twin = next((e for e in items if overlap(e.text, old.text) >= 0.6 and same_polarity(e.text, old.text)), None)
        if twin is not None:
            if not human:
                continue  # the record says it too: keep the version extracted from the record
            items.remove(twin)
        keep = old.model_copy(deep=True)
        if any(e.id == keep.id for e in doc.entities()):
            prefix = keep.id.rstrip("0123456789")
            n = 1 + max([int(e.id[len(prefix):]) for e in doc.entities() if e.id.startswith(prefix) and e.id[len(prefix):].isdigit()] or [0])
            keep.id = f"{prefix}{n}"
        items.append(keep)


def to_document(data: dict[str, Any], doc: PCSDocument, origin_default: Origin = Origin.USER) -> tuple[PCSDocument, int]:
    """Map the model's JSON onto validated entities. Returns (doc, rejected_count)."""
    rejected = 0
    counters: dict[str, int] = {}

    def nid(prefix: str) -> str:
        counters[prefix] = counters.get(prefix, 0) + 1
        return f"{prefix}{counters[prefix]}"

    def prov(item: dict[str, Any], conf: float = 0.8) -> Provenance:
        evs = [str(x) for x in item.get("events", []) if isinstance(x, (str, int))]
        return Provenance(source_refs=evs, origin=origin_default, extractor=EXTRACTOR_ID, confidence=conf)

    builders = {
        "goals": lambda it: Goal(id=nid("g"), text=it["text"], status=it.get("status", "active"), provenance=prov(it)),
        "constraints": lambda it: Constraint(
            id=nid("c"), text=it["text"], strength=it.get("strength", "hard"), ctype=it.get("ctype", "custom"), provenance=prov(it, 0.85)
        ),
        "questions": lambda it: Question(
            id=nid("q"),
            text=it["text"],
            blocking=bool(it.get("blocking")),
            owner=it.get("owner"),
            status=it.get("status", "open"),
            provenance=prov(it),
        ),
        "progress": lambda it: ProgressItem(id=nid("p"), text=it["text"], status=it.get("status", "pending"), provenance=prov(it)),
        "dependencies": lambda it: Dependency(
            id=nid("x"),
            text=it.get("text") or f"{it['source']} {it.get('relation', 'depends_on')} {it['target']}",
            source=it["source"],
            target=it["target"],
            relation=it.get("relation", "depends_on"),
            provenance=prov(it, 0.7),
        ),
        "artifacts": lambda it: Artifact(
            id=nid("a"),
            text=it.get("name") or it.get("uri", ""),
            name=it.get("name") or it.get("uri", ""),
            uri=it.get("uri"),
            atype=it.get("type", "file"),
            classification=it.get("classification", "internal"),
            accessible=False,
            provenance=prov(it, 0.9),
        ),
        "capabilities": lambda it: Capability(
            id=nid("k"), text=it.get("text") or it["name"], name=it["name"], assumed=bool(it.get("assumed")), provenance=prov(it)
        ),
        "preferences": lambda it: Preference(
            id=nid("f"), text=f"{it['key']}: {it['value']}", key=it["key"], value=str(it["value"]), provenance=prov(it, 0.7)
        ),
    }
    for key, build in builders.items():
        for it in data.get(key, []) or []:
            try:
                doc.add(build(it))
            except Exception:  # noqa: BLE001 - invalid item: drop and count
                rejected += 1

    # decisions with supersession links resolved by text
    decisions = []
    for it in data.get("decisions", []) or []:
        try:
            d = Decision(
                id=nid("d"),
                text=it["text"],
                rationale=it.get("rationale"),
                rejected_alternatives=[str(x) for x in it.get("rejected_alternatives", []) or []],
                status="superseded" if it.get("status") == "superseded" else "accepted",
                provenance=prov(it, 0.85),
            )
            decisions.append((d, it.get("superseded_by_text")))
        except Exception:  # noqa: BLE001
            rejected += 1
    for d, by_text in decisions:
        doc.add(d)
    for d, by_text in decisions:
        if d.status == "superseded":
            target = None
            if by_text:
                from .rules import overlap

                cands = [(overlap(o.text, by_text), o) for o, _ in decisions if o.status != "superseded"]
                if cands:
                    sc, best = max(cands, key=lambda x: x[0])
                    target = best if sc >= 0.3 else None
            d.superseded_by = target.id if target else "unknown"
            if target:
                target.supersedes.append(d.id)

    for it in data.get("restrictions", []) or []:
        try:
            doc.governance.transfer_restrictions.append(TransferRestriction(rule=it.get("rule", "custom"), reason=it.get("reason", "")))
            doc.governance.classification = "restricted"
        except Exception:  # noqa: BLE001
            rejected += 1
    return doc, rejected


def _media_artifacts(doc: PCSDocument, events: list[Event]) -> dict[str, str]:
    """Create an Artifact per media part (same shape as the rule extractor). Returns part_id -> artifact id."""
    out: dict[str, str] = {}
    n = sum(1 for _ in doc.state.artifacts)
    for e in events:
        for m in e.media:
            n += 1
            aid = f"a{n}m"
            doc.add(
                Artifact(
                    id=aid, text=f"{m.modality} {m.name or m.part_id}", name=m.name or m.part_id,
                    uri=m.url or (f"pcst://media/{m.sha256}" if m.sha256 else None), checksum=m.sha256,
                    atype={"image": "image", "audio": "audio", "video": "video", "document": "document"}.get(m.modality, "file"),
                    accessible=bool(m.sha256 or m.url), modality=m.modality, mime=m.mime, size_bytes=m.size_bytes,
                    part_id=m.part_id, derived_text=m.derived_text, derived_method=m.derived_method,
                    derived_confidence=m.derived_confidence,
                    provenance=Provenance(source_refs=[e.event_id], origin=Origin.USER if e.role == "user" else Origin.ASSISTANT,
                                          extractor=EXTRACTOR_ID, confidence=0.95),
                )
            )
            out[m.part_id] = aid
    return out


class LLMExtractor:
    name = EXTRACTOR_ID

    def __init__(
        self,
        provider: str = "anthropic",
        model: Optional[str] = None,
        client: Optional[Callable[[dict[str, Any]], str]] = None,
        max_chunk_tokens: int = 60_000,
    ) -> None:
        self.provider = provider
        self.model = model
        self.max_chunk_tokens = max_chunk_tokens
        if client is None:
            from ..providers import CLIENTS

            client = CLIENTS[provider]
        self.client = client
        self.last_rejected = 0

    def _link_media(self, doc: PCSDocument, events: list[Event]) -> None:
        part_to_art = _media_artifacts(doc, events)
        conf = {m.part_id: (m.derived_method, m.derived_confidence or 0.5) for e in events for m in e.media}
        for ent in doc.entities():
            for ref in ent.provenance.source_refs:
                if ref in part_to_art and ent.kind != "artifact":  # type: ignore[attr-defined]
                    ent.provenance.via_artifact = part_to_art[ref]
                    ent.provenance.method = conf[ref][0]
                    ent.provenance.confidence = round(ent.provenance.confidence * conf[ref][1], 2)
                    break

    def extract(self, events: Iterable[Event], base: Optional[PCSDocument] = None, session_id: str = "session") -> PCSDocument:
        events = list(events)
        if estimate_tokens(_format_events(events)) > self.max_chunk_tokens:
            raise ValueError("transcript too long for one extraction call; chunked extraction is not implemented in v0")
        req = build_request(events, self.provider, self.model)
        raw = self.client(req)
        try:
            data = parse_json(raw)
        except (ValueError, json.JSONDecodeError):
            req["messages"].append({"role": "assistant", "content": raw[:2000]})
            req["messages"].append({"role": "user", "content": "That was not valid JSON. Return only the JSON object."})
            data = parse_json(self.client(req))
        doc = new_document(session_id) if base is None else base.model_copy(deep=True)
        if base is not None:
            # v0 merge policy for LLM extraction: replace state with the fresh full extraction
            doc.state = new_document(session_id).state
        doc, self.last_rejected = to_document(data, doc)
        if base is not None:
            _keep_human_items(doc, base)
        self._link_media(doc, events)
        doc.session.event_count = len(events)
        doc.log("extract", actor=self.name, events=len(events), rejected_items=self.last_rejected, provider=self.provider)
        from ..agreement import annotate

        annotate(doc, events)
        return doc
