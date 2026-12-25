"""High-level operations shared by the CLI, the MCP server and the web UI.

Every function here takes plain values and returns plain values (dicts, strings), so all three surfaces
behave identically. All writes create a new immutable version in the store.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from .config import Config, make_extractor
from .events import Event
from .governance import govern
from .importers import Conversation, load_conversations, pick, slug
from .schema import (
    ENTITY_TYPES,
    STATE_FIELDS,
    ContinuityClass,
    Origin,
    PCSDocument,
    Provenance,
    new_document,
)
from .store import Store

EDITABLE = {"text", "status", "strength", "ctype", "blocking", "priority", "owner", "resolution", "rationale", "key", "value"}


# ----------------------------------------------------------------------------- capture


def capture(
    store: Store,
    path: Optional[str | Path] = None,
    *,
    text: Optional[str] = None,
    session: Optional[str] = None,
    selector: Optional[str] = None,
    take_all: bool = False,
    extractor: Optional[str] = None,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    media_provider: Optional[str] = None,
    replace: bool = False,
) -> list[dict[str, Any]]:
    """Import a transcript, an official export (one, several or all conversations) or pasted text."""
    convs = load_conversations(path if path is not None else "-", text=text)
    chosen = convs if take_all else pick(convs, selector)
    results = []
    for conv in chosen:
        key = f"{conv.source}:{conv.id}" if conv.source != "text" else None
        known = store.session_for_source(key) if key else None
        if session and len(chosen) == 1:
            sid = session
        elif known:
            sid = known  # the same conversation again: bring its session up to date
        else:
            sid = slug(conv.title, [s["session_id"] for s in store.sessions()])
        if store.exists(sid):
            if not replace:
                results.append(update(store, sid, conv.events, extractor=extractor, provider=provider, model=model,
                                      media_provider=media_provider))
                continue
            store.delete(sid)
        results.append(_ingest(store, sid, conv, extractor, provider, model, media_provider,
                               base_dir=Path(path).resolve().parent if path not in (None, "-") else None))
        if key:
            store.link_source(key, sid)
    return results


def _derive_media(store: Store, events: list[Event], media_provider: Optional[str], base_dir: Optional[Path]) -> None:
    if not any(e.media for e in events):
        return
    from .media import MediaStore, absorb, default_derivers, derive_all

    ms = MediaStore(store.path.parent / "media")
    absorb(events, ms, base_dir=base_dir)
    cfg = Config.load()
    derive_all(events, default_derivers(media_provider or cfg.media_provider), ms)
    ms.close()


def _ingest(store: Store, sid: str, conv: Conversation, extractor: Optional[str], provider: Optional[str],
            model: Optional[str], media_provider: Optional[str], base_dir: Optional[Path] = None) -> dict[str, Any]:
    events = conv.events
    if not events:
        raise ValueError(f"conversation {conv.title!r} has no messages")
    _derive_media(store, events, media_provider, base_dir)
    ex = make_extractor(extractor, provider, model)
    doc = ex.extract(events, session_id=sid)
    doc.session.title = conv.title
    doc.session.source_provider = conv.source
    govern(doc)
    v = store.save(doc, note=f"capture from {conv.source} ({getattr(ex, 'used', ex.name)})")
    store.add_events(sid, events)
    return {"session": sid, "version": v, "title": conv.title, "source": conv.source, "turns": len(events),
            "extractor": getattr(ex, "used", ex.name), "summary": counts(doc)}


def update(store: Store, sid: str, new_events: list[Event], extractor: Optional[str] = None, provider: Optional[str] = None,
           model: Optional[str] = None, media_provider: Optional[str] = None) -> dict[str, Any]:
    doc = store.load(sid)
    before = {(e.kind, e.text) for e in doc.entities()}  # type: ignore[attr-defined]
    known = {e.content for e in store.events(sid)}
    offset = doc.session.event_count
    fresh = []
    for e in new_events:
        if e.content in known:
            continue
        i = offset + len(fresh)
        renamed = e.model_copy(update={"event_id": f"e{i}", "index": i})
        for k, m in enumerate(renamed.media):
            m.part_id = f"e{i}.m{k}"
        fresh.append(renamed)
    if not fresh:
        return {"session": sid, "version": doc.session.version, "added_turns": 0, "summary": counts(doc)}
    _derive_media(store, fresh, media_provider, None)
    ex = make_extractor(extractor, provider, model)
    if getattr(ex, "name", "").startswith("llm"):
        doc = ex.extract(store.events(sid) + fresh, base=doc, session_id=sid)
    else:
        doc = ex.extract(fresh, base=doc, session_id=sid)
    checked = check_self_report(doc, store.events(sid) + fresh)
    checked["merged"] = _merge_confirmed_duplicates(doc)
    checked["added_from_record"] = len({(e.kind, e.text) for e in doc.entities()} - before)  # type: ignore[attr-defined]
    govern(doc)
    v = store.save(doc, note=f"update +{len(fresh)} turns ({getattr(ex, 'used', ex.name)})")
    store.add_events(sid, fresh)
    out = {"session": sid, "version": v, "added_turns": len(fresh), "summary": counts(doc)}
    if checked["checked"]:
        out["self_report"] = checked
    return out


# ----------------------------------------------------------------------------- checking a self-report

SELF_REPORT = "host-model"
FOUND = "checked: found in the chat record"
NOT_FOUND = "checked: not found in the chat record"
CONTRADICTED = "checked: the chat record says otherwise"


def check_self_report(doc: PCSDocument, events: list[Event]) -> dict[str, int]:
    """Check what a model wrote about its own chat against the chat itself.

    Every item that came from the host model (MCP pcst_save_state) is looked up in the stored turns: an item whose
    words appear in one sentence is linked to that turn; one whose sentence has the opposite polarity ("never
    deploy on Fridays" vs "deploy on Fridays") is marked as contradicted; one with no support is marked as not
    found and its confidence is lowered. Nothing is deleted: the user decides.
    """
    from .extract.rules import sentences
    from .governance import same_polarity, scrub_text

    index = []
    for ev in events:
        if getattr(ev.role, "value", ev.role) == "tool":
            continue
        sents = sentences(ev.content)
        # single sentences and neighbouring pairs, so a fact split over two sentences is still found
        for chunk in sents + [f"{a} {b}" for a, b in zip(sents, sents[1:])]:
            words = _terms(chunk)
            if words:
                index.append((ev.event_id, chunk, words))
    for a in doc.state.artifacts:  # what was read out of files and images in the chat is part of the record too
        sents = sentences(getattr(a, "derived_text", None) or "")
        for chunk in sents + [f"{x} {y}" for x, y in zip(sents, sents[1:])]:
            words = _terms(chunk)
            if words:
                index.append((a.id, chunk, words))
    counts = {"checked": 0, "found": 0, "not_found": 0, "contradicted": 0}
    if not index:
        return counts
    for e in doc.entities():
        p = e.provenance
        if p.extractor != SELF_REPORT or p.origin.value == "human_edit":
            continue
        terms = _terms(e.text)
        if not terms:
            continue
        counts["checked"] += 1
        best = max(index, key=lambda r: len(terms & r[2]) / len(terms))
        cover = len(terms & best[2]) / len(terms)
        nums = _numbers(e.text)
        words = {t for t in terms if t not in nums}
        if nums and words:  # match on the words, then compare the numbers
            best = max(index, key=lambda r: len(words & r[2]) / len(words))
            cover = len(terms & best[2]) / len(terms)
        rec_nums = _numbers(best[1])
        word_cover = len(words & best[2]) / len(words) if words else cover
        wrong_number = bool(nums) and word_cover >= 0.6 and not nums <= rec_nums and bool(rec_nums)
        if wrong_number:  # "500 requests per minute" against a record that says 100
            method, conf, refs, key = CONTRADICTED, min(p.confidence, 0.3), [best[0]], "contradicted"
        elif cover >= 0.6 and nums and not nums <= rec_nums:
            method, conf, refs, key = NOT_FOUND, min(p.confidence, 0.4), [], "not_found"
        elif cover >= 0.6 and e.kind in ("constraint", "decision") and not same_polarity(e.text, _closest_sentence(best[1], terms)):  # type: ignore[attr-defined]
            method, conf, refs, key = CONTRADICTED, min(p.confidence, 0.3), [best[0]], "contradicted"
        elif cover >= 0.6:
            method, conf, refs, key = FOUND, max(p.confidence, 0.85), [best[0]], "found"
        else:
            method, conf, refs, key = NOT_FOUND, min(p.confidence, 0.4), [], "not_found"
        e.provenance = p.model_copy(update={"method": method, "confidence": conf, "source_refs": refs or p.source_refs,
                                            "evidence": scrub_text(best[1][:240])[0] if refs else p.evidence})
        counts[key] += 1
    doc.log("check_self_report", actor="pcst", **counts)
    return counts


_STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "is", "are", "be", "can", "may",
         "must", "should", "will", "we", "it", "this", "that", "our", "your", "use", "need", "into", "from", "at", "by",
         "not", "never", "no", "don't", "do", "cannot", "can't", "without", "any", "all"}


def _closest_sentence(chunk: str, terms: set[str]) -> str:
    """The one sentence of a matched chunk that carries the item, so a neighbouring "not sure" doesn't flip it."""
    from .extract.rules import sentences

    parts = sentences(chunk) or [chunk]
    return max(parts, key=lambda x: len(terms & _terms(x)))


def _numbers(text: str) -> set[str]:
    import re

    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}


def _stem(w: str) -> str:
    for suf in ("ing", "ed", "es", "s", "e"):  # include / included / includes -> includ
        if len(w) > len(suf) + 2 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def _terms(text: str) -> set[str]:
    import re

    return {_stem(w) for w in re.findall(r"[a-z0-9][a-z0-9_.\-]*[a-z0-9]|[a-z0-9]", text.lower()) if w not in _STOP}


def _merge_confirmed_duplicates(doc: PCSDocument) -> int:
    """When the record's own extraction produced the same item a model reported, keep the record's version."""
    from .extract.rules import overlap
    from .governance import same_polarity

    merged = 0
    for e in list(doc.entities()):
        p = e.provenance
        if p.extractor != SELF_REPORT or p.method != FOUND or p.origin.value == "human_edit":
            continue
        field = STATE_FIELDS[e.kind]  # type: ignore[attr-defined]
        items = getattr(doc.state, field)
        twin = next((x for x in items if x is not e and x.provenance.extractor != SELF_REPORT and x.is_current
                     and overlap(x.text, e.text) >= 0.5 and same_polarity(x.text, e.text)), None)
        if twin is None:
            continue
        items.remove(e)
        for other in doc.entities():
            if other.superseded_by == e.id:
                other.superseded_by = twin.id
            other.supersedes = [twin.id if x == e.id else x for x in other.supersedes]
        merged += 1
    return merged


def self_report_flag(e: Any) -> Optional[str]:
    """A short label for handoffs and views, or None when there is nothing to say."""
    m = e.provenance.method if e.provenance.extractor == SELF_REPORT else None
    if m == NOT_FOUND:
        return "not found in the chat record"
    if m == CONTRADICTED:
        return "the chat record says otherwise; check this"
    return None


def check(store: Store, sid: str) -> dict[str, Any]:
    doc = store.load(sid)
    events = store.events(sid)
    if not events:
        raise ValueError(f"{sid} has no chat record to check against yet: capture the app's export into it with "
                         f"`pcst capture EXPORT --pick N --session {sid}`")
    counts = check_self_report(doc, events)
    v = store.save(doc, note="check self-report against the chat record")
    return {"session": sid, "version": v, **counts}


# ----------------------------------------------------------------------------- read


def counts(doc: PCSDocument) -> dict[str, int]:
    out = {}
    for kind, field in STATE_FIELDS.items():
        n = sum(1 for e in getattr(doc.state, field) if e.is_current)
        if n:
            out[field] = n
    return out


def list_sessions(store: Store) -> list[dict[str, Any]]:
    out = []
    for s in store.sessions():
        doc = store.load(s["session_id"])
        blocked = [e for e in doc.current() if getattr(e, "status", None) == "blocked" or getattr(e, "blocking", False)]
        out.append({**s, "summary": counts(doc), "blockers": len(blocked)})
    return out


def state_markdown(doc: PCSDocument, include_superseded: bool = False) -> str:
    from .compile import SECTION_TITLES

    lines = [f"# {doc.session.title or doc.session.session_id}  (session `{doc.session.session_id}`, v{doc.session.version})"]
    for r in doc.governance.transfer_restrictions:
        lines.append(f"> Restriction: {r.rule} ({r.reason[:120]})")
    for kind, field in STATE_FIELDS.items():
        items = [e for e in getattr(doc.state, field) if e.is_current or include_superseded]
        if not items:
            continue
        lines.append(f"\n## {SECTION_TITLES[kind]}")
        for e in items:
            status = getattr(e, "status", "") or ""
            flags = []
            if e.continuity_class == ContinuityClass.PROTECTED:
                flags.append("protected")
            if status and status not in ("active", "accepted"):
                flags.append(status)
            if getattr(e, "strength", None) == "soft":
                flags.append("soft: a preference")
            if getattr(e, "blocking", False):
                owner = getattr(e, "owner", None)
                flags.append("blocking" + (f", waiting on {owner}" if owner and owner not in ("user", "assistant") else ""))
            if e.provenance.validated:
                flags.append("confirmed")
            if e.provenance.via_artifact:
                flags.append(f"from {e.provenance.via_artifact}")
            if self_report_flag(e):
                flags.append(self_report_flag(e))
            elif e.provenance.extractor == SELF_REPORT and e.provenance.method == FOUND:
                flags.append(f"model's report, found in {', '.join(e.provenance.source_refs)}")
            elif e.provenance.extractor == SELF_REPORT:
                flags.append("model's report, not yet checked")
            if not e.is_current:
                flags.append(f"superseded by {e.superseded_by}")
            meta = f" _({', '.join(flags)})_" if flags else ""
            lines.append(f"- `{e.id}` {e.text}{meta}")
    if doc.governance.conflicts:
        lines.append("\n## Conflicts")
        lines += [f"- {c['a']} vs {c['b']}: {c.get('resolution', '')}" for c in doc.governance.conflicts]
    return "\n".join(lines)


def search(store: Store, query: str, limit: int = 20, transcripts: bool = True) -> list[dict[str, Any]]:
    """Find saved state items (and, if asked, transcript turns) that mention ``query``."""
    q = query.lower().strip()
    if not q:
        return []
    hits: list[dict[str, Any]] = []
    turn_hits: list[dict[str, Any]] = []
    for s in store.sessions():
        doc = store.load(s["session_id"])
        for e in doc.current():
            if q in e.text.lower():
                hits.append({"session": s["session_id"], "title": doc.session.title, "id": e.id, "kind": e.kind,  # type: ignore[attr-defined]
                             "text": e.text[:200]})
        if transcripts:
            for ev in store.events(s["session_id"]):
                i = ev.content.lower().find(q)
                if i >= 0:
                    start = max(0, i - 80)
                    snippet = ("…" if start else "") + ev.content[start:i + 120].replace("\n", " ")
                    turn_hits.append({"session": s["session_id"], "title": doc.session.title, "id": f"turn {ev.index}",
                                      "kind": f"{ev.role.value if hasattr(ev.role, 'value') else ev.role} turn", "text": snippet})
    return (hits + turn_hits)[:limit]


# ----------------------------------------------------------------------------- edit


def _human_prov(note: str = "") -> Provenance:
    return Provenance(origin=Origin.HUMAN_EDIT, extractor="human", confidence=1.0, validated=True, evidence=note or None)


def add_item(store: Store, sid: str, kind: str, text: str, **fields: Any) -> dict[str, Any]:
    doc = store.load(sid)
    cls = ENTITY_TYPES.get(kind)
    if cls is None:
        raise ValueError(f"unknown kind {kind!r}; one of {', '.join(ENTITY_TYPES)}")
    prefix = {"goal": "g", "constraint": "c", "decision": "d", "question": "q", "progress": "p", "dependency": "x",
              "artifact": "a", "capability": "k", "preference": "f", "fact": "n", "attempt": "t"}[kind]
    n = 1 + max([int(e.id[1:]) for e in doc.entities() if e.id[1:].isdigit() and e.id[0] == prefix] or [0])
    data = {k: v for k, v in fields.items() if v is not None}
    if kind == "dependency":
        data.setdefault("source", data.pop("source", "?"))
        data.setdefault("target", data.pop("target", "?"))
    if kind == "artifact":
        data.setdefault("name", text)
    if kind == "capability":
        data.setdefault("name", text)
        data.setdefault("assumed", True)
    if kind == "preference":
        data.setdefault("key", "style")
        data.setdefault("value", text)
    supersedes = data.pop("supersedes", None)
    ent = cls(id=f"{prefix}{n}", text=text, provenance=_human_prov(), **data)
    if supersedes:
        old = doc.get(supersedes)
        if old is None:
            raise ValueError(f"no item {supersedes!r} to supersede")
        old.superseded_by = ent.id
        if hasattr(old, "status"):
            try:
                old.status = "superseded"  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001 - kinds without a superseded status keep theirs
                pass
        ent.supersedes.append(old.id)
    doc.add(ent)
    doc.log("add_item", actor="human", id=ent.id, kind=kind)
    govern(doc)
    v = store.save(doc, note=f"add {ent.id}")
    return {"session": sid, "version": v, "id": ent.id}


def update_item(store: Store, sid: str, item_id: str, confirm: bool = False, **changes: Any) -> dict[str, Any]:
    doc = store.load(sid)
    e = doc.get(item_id)
    if e is None:
        raise ValueError(f"no item {item_id!r} in {sid}")
    bad = set(changes) - EDITABLE
    if bad:
        raise ValueError(f"can't edit {sorted(bad)}; editable fields: {sorted(EDITABLE)}")
    data = e.model_dump()
    for k, v in changes.items():
        if v is not None:
            data[k] = v
    data["provenance"] = {**data["provenance"], "origin": "human_edit", "validated": True, "confidence": 1.0} if (changes or confirm) else data["provenance"]
    new = type(e).model_validate(data)  # re-validate (e.g. hard constraint -> protected)
    field = STATE_FIELDS[new.kind]  # type: ignore[attr-defined]
    items = getattr(doc.state, field)
    items[[i for i, x in enumerate(items) if x.id == item_id][0]] = new
    doc.log("update_item", actor="human", id=item_id, changes=list(changes), confirmed=confirm)
    govern(doc)
    v = store.save(doc, note=f"edit {item_id}")
    return {"session": sid, "version": v, "id": item_id}


def remove_item(store: Store, sid: str, item_id: str) -> dict[str, Any]:
    doc = store.load(sid)
    field = None
    for kind, f in STATE_FIELDS.items():
        if any(x.id == item_id for x in getattr(doc.state, f)):
            field = f
    if field is None:
        raise ValueError(f"no item {item_id!r} in {sid}")
    setattr(doc.state, field, [x for x in getattr(doc.state, field) if x.id != item_id])
    doc.log("remove_item", actor="human", id=item_id)
    v = store.save(doc, note=f"remove {item_id}")
    return {"session": sid, "version": v, "removed": item_id}


def resolve_conflict(store: Store, sid: str, keep: str, drop: str) -> dict[str, Any]:
    """Settle a contradiction by hand: `keep` stays current and confirmed, `drop` is marked superseded by it."""
    doc = store.load(sid)
    k, d = doc.get(keep), doc.get(drop)
    if k is None or d is None:
        raise KeyError(f"no item {keep if k is None else drop!r} in {sid}")
    d.superseded_by = k.id
    if hasattr(d, "status") and k.kind in ("decision", "constraint"):  # type: ignore[attr-defined]
        d.status = "superseded"  # type: ignore[attr-defined]
    if d.id not in k.supersedes:
        k.supersedes.append(d.id)
    k.provenance = k.provenance.model_copy(update={"validated": True})
    doc.log("resolve_conflict", actor="human", keep=keep, drop=drop)
    govern(doc)
    v = store.save(doc, note=f"keep {keep} over {drop}")
    return {"session": sid, "version": v, "kept": keep, "superseded": drop}


def save_structured(store: Store, sid: str, state: dict[str, Any], title: Optional[str] = None,
                    transcript: Optional[Any] = None, mode: str = "merge") -> dict[str, Any]:
    """Write state produced by a model (e.g. the host model over MCP), in the LLM extractor's JSON shape.

    mode="replace": the given state becomes the whole state. mode="merge": new items are added, items whose text
    already exists are kept once, and items marked superseded close their earlier version.
    """
    from .extract.llm import to_document
    from .extract.rules import overlap
    from .governance import same_polarity

    fresh, rejected = to_document(state, new_document(sid))
    for e in fresh.entities():
        e.provenance.extractor = "host-model"
    if store.exists(sid):
        doc = store.load(sid)
    else:
        doc = new_document(sid, title=title, source_provider="mcp")
    if title:
        doc.session.title = title
    if mode == "replace":
        doc.state = fresh.state
        doc.governance.transfer_restrictions = fresh.governance.transfer_restrictions or doc.governance.transfer_restrictions
    else:
        id_map: dict[str, str] = {}
        for e in fresh.entities():
            field = STATE_FIELDS[e.kind]  # type: ignore[attr-defined]
            existing = [x for x in getattr(doc.state, field)
                        if x.is_current and overlap(x.text, e.text) >= 0.9 and same_polarity(x.text, e.text)]
            if existing:
                id_map[e.id] = existing[0].id
                if not e.is_current:  # the model says this item is now superseded
                    existing[0].superseded_by = e.superseded_by
                    if hasattr(existing[0], "status"):
                        existing[0].status = "superseded"  # type: ignore[attr-defined]
                continue
            prefix = e.id.rstrip("0123456789")
            n = 1 + max([int(x.id[len(prefix):]) for x in doc.entities() if x.id.startswith(prefix) and x.id[len(prefix):].isdigit()] or [0])
            id_map[e.id] = f"{prefix}{n}"
            e.id = id_map[e.id]
            doc.add(e)
        for e in doc.entities():  # remap supersession links that pointed at fresh ids
            if e.superseded_by in id_map:
                e.superseded_by = id_map[e.superseded_by]
            e.supersedes = [id_map.get(x, x) for x in e.supersedes]
        for r in fresh.governance.transfer_restrictions:
            if not any(x.rule == r.rule for x in doc.governance.transfer_restrictions):
                doc.governance.transfer_restrictions.append(r)
    if transcript:
        from .events import parse_transcript

        evs = parse_transcript(transcript)
        if not store.exists(sid):
            store.save(doc, note="create")
        store.add_events(sid, evs)
        doc.session.event_count = max(doc.session.event_count, len(evs))
    checked = check_self_report(doc, store.events(sid)) if store.exists(sid) else {"checked": 0}
    govern(doc)
    v = store.save(doc, note=f"save from host model ({mode})")
    return {"session": sid, "version": v, "summary": counts(doc), "rejected_items": rejected,
            "has_record": bool(store.events(sid)), **({"self_report": checked} if checked.get("checked") else {})}


# ----------------------------------------------------------------------------- handoff


def handoff(store: Store, sid: str, target: str = "claude", budget: Optional[int] = None, fill: Optional[bool] = None,
            intent: str = "SESSION_RESUME") -> dict[str, Any]:
    from .handoff import build_handoff

    cfg = Config.load()
    doc = store.load(sid)
    budget = cfg.default_budget if budget is None else (None if budget <= 0 else budget)
    fill = cfg.fill if fill is None else fill
    events = store.events(sid)
    text, plan, attach = build_handoff(doc, target, budget, events if fill else None, fill, intent)
    report = plan.degradation_report()
    from .coverage import check as coverage_check

    cov = coverage_check(events, text) if events else None
    if cov and not cov["complete"] and budget is None and fill:
        # with no limit every sentence you wrote travels: add, word for word, any turn the text still misses
        from .coverage import clean

        by_id = {e.event_id: e for e in events}
        extra = [clean(by_id[eid].content or "")[0].strip() for eid in dict.fromkeys(m["event"] for m in cov["missing_all"])
                 if eid in by_id]
        text = text.rstrip() + "\n\nAlso from the conversation, word for word:\n\n" + "\n\n".join(extra) + "\n"
        cov = coverage_check(events, text)
        cov["fallback_used"] = True
    if cov:
        cov.pop("missing_all", None)
    report["coverage"] = cov
    store.record_transfer(sid, doc.session.version, f"paste:{target}", intent, "DELIVERED", {**report, "tokens": plan.tokens})
    protected = [e.id for e in doc.entities() if e.is_current and e.continuity_class == ContinuityClass.PROTECTED]
    report["protected_total"] = len(protected)
    report["protected_dropped"] = [i for i in protected if i in report["dropped"] or i in report["withheld_by_policy"]]
    left_out = [x["text"] for x in (report.get("safety_net") or {}).get("dropped_for_budget", [])]
    return {"session": sid, "target": target, "text": text, "tokens": plan.tokens, "dropped": report["dropped"], "left_out": left_out,
            "coverage": report["coverage"], "report": report,
            "media": report["media"], "attach": [{"name": a.name, "sha256": a.checksum} for a in attach]}


def review(store: Store, sid: str, answers: Optional[dict[str, str]] = None, limit: int = 5) -> dict[str, Any]:
    """Optional check before a handoff. Without answers: the few unsettled items that matter most. With answers
    (item id -> confirm, reject or skip): records them as the user's word and saves a new version. Skipped items
    travel as unconfirmed."""
    from datetime import date

    from .agreement import apply_review, review_items

    doc = store.load(sid)
    if not answers:
        return {"session": sid, "items": [
            {"id": e.id, "kind": e.kind, "status": e.agreement, "text": e.text,  # type: ignore[attr-defined]
             "stances": e.stances or None, "from": e.provenance.source_refs[:3]}
            for e in review_items(doc, limit)]}
    done = apply_review(doc, answers, when=date.today().isoformat())
    v = store.save(doc, note="review: " + ", ".join(f"{k} {len(x)}" for k, x in done.items() if x))
    return {"session": sid, "version": v, **done}
