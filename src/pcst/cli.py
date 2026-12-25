"""pcst command line.

  pcst ingest  chat.json --session S          transcript -> extracted, governed, versioned state
  pcst update  more.json --session S          add new turns; state is updated, not rebuilt
  pcst show    S [--json]                     inspect the state
  pcst diff    S 1 2                          what changed between versions
  pcst render  S --target anthropic           build the payload for a target model (governed)
  pcst send    S --target openai -m "..."     render, call the model, optionally fold the reply back in
  pcst export  S -o task.pcs.json             portable state file (any machine, any model)
  pcst import  task.pcs.json                  load a state file into the local store
  pcst schema                                 JSON Schema of the canonical IR
  pcst bench                                  offline fidelity benchmark vs baselines
  pcst bench-behavior --provider anthropic    behavioral probes against a real model
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

from . import __version__
from .events import Event, load_transcript
from .governance import govern
from .schema import PCSDocument, SCHEMA_VERSION, STATE_FIELDS
from .store import Store
from .transfer import TransferRequest, transfer


def _extractor(name: str, provider: Optional[str], model: Optional[str]):  # noqa: ANN202
    if name == "rules":
        from .extract.rules import RuleExtractor

        return RuleExtractor()
    if name == "llm":
        from .extract.llm import LLMExtractor

        return LLMExtractor(provider=provider or "anthropic", model=model)
    raise SystemExit(f"unknown extractor {name}")


def _print_state(doc: PCSDocument, show_superseded: bool = False) -> None:
    s = doc.session
    print(f"session {s.session_id}  v{s.version}  {s.title or ''}  (schema {doc.schema_version}, hash {doc.content_hash()})")
    if doc.governance.transfer_restrictions:
        for r in doc.governance.transfer_restrictions:
            print(f"  RESTRICTION {r.rule}: {r.reason[:100]}")
    if doc.governance.redactions:
        print(f"  redactions: {sum(r.count for r in doc.governance.redactions)}")
    for kind, field in STATE_FIELDS.items():
        items = [e for e in getattr(doc.state, field) if e.is_current or show_superseded]
        if not items:
            continue
        print(f"\n{field.upper()}")
        for e in items:
            status = getattr(e, "status", "")
            flag = "" if e.is_current else "  [superseded]"
            cls = e.continuity_class.value[:4]
            print(f"  {e.id:4s} {cls:4s} {status:10s} {e.provenance.confidence:.2f}  {e.text[:150]}{flag}")
    if doc.governance.conflicts:
        print("\nCONFLICTS")
        for c in doc.governance.conflicts:
            print(f"  {c}")


def _prepare_media(events: list[Event], a: argparse.Namespace, base_dir: Path):  # noqa: ANN202
    """Absorb media into the store and derive text once (cached). Returns the MediaStore or None."""
    if not any(e.media for e in events):
        return None
    from .media import FixtureDeriver, MediaStore, absorb, default_derivers, derive_all

    store = MediaStore(Path(a.db).parent / "media" if a.db else None)
    absorb(events, store, base_dir=base_dir)
    derivers = default_derivers(getattr(a, "media_provider", None))
    if getattr(a, "media_fixtures", None):
        import yaml

        derivers.append(FixtureDeriver(yaml.safe_load(Path(a.media_fixtures).read_text())))
    derive_all(events, derivers, store)
    for e in events:
        for m in e.media:
            how = m.derived_method or "no derivation (configure --media-provider)"
            print(f"  media {m.part_id} {m.modality} {m.name or ''} -> {how}", file=sys.stderr)
    return store


def _media_store(a: argparse.Namespace):  # noqa: ANN202
    from .media import MediaStore

    root = Path(a.db).parent / "media" if a.db else None
    try:
        return MediaStore(root)
    except Exception:  # noqa: BLE001
        return None


def cmd_ingest(a: argparse.Namespace) -> int:
    events = load_transcript(a.file)
    _prepare_media(events, a, Path(a.file).resolve().parent)
    with Store(a.db) as st:
        if st.exists(a.session) and not a.force:
            print(f"session {a.session} exists; use `pcst update` to add turns or --force to rebuild", file=sys.stderr)
            return 2
        ex = _extractor(a.extractor, a.provider, a.model)
        doc = ex.extract(events, session_id=a.session)
        doc.session.title = a.title or doc.session.title
        doc.session.source_provider = a.source
        govern(doc)
        if a.force and st.exists(a.session):
            st.delete(a.session)
        v = st.save(doc, note=f"ingest {Path(a.file).name} ({ex.name})")
        st.add_events(a.session, events)
        n = sum(1 for _ in doc.entities())
        print(f"ingested {len(events)} events -> {n} entities, saved {a.session} v{v}")
        if a.show:
            _print_state(doc)
    return 0


def cmd_update(a: argparse.Namespace) -> int:
    new_events = load_transcript(a.file)
    _prepare_media(new_events, a, Path(a.file).resolve().parent)
    with Store(a.db) as st:
        doc = st.load(a.session)
        known = {e.content for e in st.events(a.session)}
        offset = doc.session.event_count
        fresh = []
        for e in new_events:
            if e.content in known:
                continue
            i = offset + len(fresh)
            fresh.append(e.model_copy(update={"event_id": f"e{i}", "index": i}))
        if not fresh:
            print("no new turns")
            return 0
        ex = _extractor(a.extractor, a.provider, a.model)
        if a.extractor == "llm":
            doc = ex.extract(st.events(a.session) + fresh, base=doc, session_id=a.session)
        else:
            doc = ex.extract(fresh, base=doc, session_id=a.session)
        govern(doc)
        v = st.save(doc, note=f"update +{len(fresh)} events")
        st.add_events(a.session, fresh)
        print(f"added {len(fresh)} events, saved {a.session} v{v}")
    return 0


def cmd_show(a: argparse.Namespace) -> int:
    with Store(a.db) as st:
        doc = st.load(a.session, a.version)
    if a.json:
        print(doc.to_json())
    else:
        _print_state(doc, a.all)
    return 0


def cmd_diff(a: argparse.Namespace) -> int:
    with Store(a.db) as st:
        old, new = st.load(a.session, a.v1), st.load(a.session, a.v2)
    o = {e.id: e for e in old.entities()}
    n = {e.id: e for e in new.entities()}
    for k in sorted(set(n) - set(o)):
        print(f"+ {k} {n[k].text[:140]}")
    for k in sorted(set(o) - set(n)):
        print(f"- {k} {o[k].text[:140]}")
    for k in sorted(set(o) & set(n)):
        if o[k].is_current and not n[k].is_current:
            print(f"~ {k} superseded by {n[k].superseded_by}: {n[k].text[:120]}")
        elif getattr(o[k], "status", None) != getattr(n[k], "status", None):
            print(f"~ {k} {getattr(o[k], 'status', '')} -> {getattr(n[k], 'status', '')}: {n[k].text[:120]}")
    return 0


def _do_transfer(a: argparse.Namespace, st: Store, message: Optional[str]):  # noqa: ANN202
    doc = st.load(a.session, getattr(a, "version", None))
    events = None
    if a.tail or a.fill:
        from .governance import scrub_text

        events = [e.model_copy(update={"content": scrub_text(e.content)[0]}) for e in st.events(a.session)]
    caps = set(a.caps.split(",")) if getattr(a, "caps", None) is not None else None
    req = TransferRequest(
        target=a.target, intent=a.intent, budget=a.budget, user_message=message, tail_turns=a.tail, model=a.model,
        allow_overflow=not a.strict, fill_with_transcript=a.fill, capabilities=caps, media_store=_media_store(a),
    )
    res = transfer(doc, req, events=events)
    st.record_transfer(a.session, doc.session.version, a.target, a.intent, res.status, res.report())
    return res


def cmd_render(a: argparse.Namespace) -> int:
    with Store(a.db) as st:
        res = _do_transfer(a, st, a.message)
    if not res.ok or res.payload is None:
        print(f"{res.status}: {'; '.join(res.reasons)}", file=sys.stderr)
        return 3
    out = res.payload.to_json() if a.format == "request" else res.payload.text
    if a.out:
        Path(a.out).write_text(out)
        print(f"{res.status}: {res.payload.tokens} tokens -> {a.out}", file=sys.stderr)
    else:
        print(out)
        print(f"\n# {res.status}, ~{res.payload.tokens} tokens, dropped={res.degradation.get('dropped')}", file=sys.stderr)
    return 0


def cmd_send(a: argparse.Namespace) -> int:
    from .providers import complete

    with Store(a.db) as st:
        res = _do_transfer(a, st, a.message)
        if not res.ok or res.payload is None:
            print(f"{res.status}: {'; '.join(res.reasons)}", file=sys.stderr)
            return 3
        provider = {"anthropic": "anthropic", "openai": "openai"}.get(a.target, "local")
        reply = complete(provider, res.payload.request)
        print(reply)
        if a.fold_back:
            from .extract.rules import RuleExtractor

            doc = st.load(a.session)
            i = doc.session.event_count
            new = [
                Event(event_id=f"e{i}", index=i, role="user", content=a.message),
                Event(event_id=f"e{i + 1}", index=i + 1, role="assistant", content=reply, name=a.target),
            ]
            doc = govern(RuleExtractor().extract(new, base=doc, session_id=a.session))
            v = st.save(doc, note=f"reply from {a.target}")
            st.add_events(a.session, new)
            print(f"\n# folded reply back into {a.session} v{v}", file=sys.stderr)
    return 0


def cmd_export(a: argparse.Namespace) -> int:
    with Store(a.db) as st:
        doc = st.load(a.session, a.version)
    govern(doc)
    Path(a.out).write_text(doc.to_json())
    print(f"wrote {a.out} ({doc.session.session_id} v{doc.session.version}, hash {doc.content_hash()})")
    return 0


def cmd_import(a: argparse.Namespace) -> int:
    doc = PCSDocument.from_json(Path(a.file).read_text())
    if a.session:
        doc.session.parent_session_id = doc.session.session_id
        doc.session.session_id = a.session
    with Store(a.db) as st:
        v = st.save(doc, note=f"import {Path(a.file).name}")
    print(f"imported {doc.session.session_id} v{v}")
    return 0


def cmd_sessions(a: argparse.Namespace) -> int:
    with Store(a.db) as st:
        for s in st.sessions():
            print(f"{s['session_id']:30s} v{s['latest_version']:<3d} {s['updated_at']}  {s['title'] or ''}")
    return 0


def cmd_history(a: argparse.Namespace) -> int:
    with Store(a.db) as st:
        for v in st.versions(a.session):
            print(f"v{v['version']:<3d} {v['created_at']}  {v['content_hash']}  {v['note'] or ''}")
        for t in st.transfers(a.session):
            print(f"  transfer #{t['transfer_id']} v{t['version']} -> {t['target']} {t['intent']} {t['status']} ({t['report'].get('tokens')} tok)")
    return 0


def cmd_delete(a: argparse.Namespace) -> int:
    with Store(a.db) as st:
        st.delete(a.session)
    print(f"deleted {a.session}")
    return 0


def cmd_schema(a: argparse.Namespace) -> int:
    text = json.dumps(PCSDocument.json_schema(), indent=2)
    if a.out:
        Path(a.out).write_text(text)
        print(f"wrote {a.out}")
    else:
        print(text)
    return 0


def cmd_bench(a: argparse.Namespace) -> int:
    from .bench.report import write_report
    from .bench.runner import run_benchmark

    splits = a.split.split(",") if a.split else None
    extra = None
    if a.extractor == "llm":
        from .extract.llm import LLMExtractor

        extra = {"llm": lambda: LLMExtractor(provider=a.provider or "anthropic", model=a.model)}
    res = run_benchmark(a.scenarios, a.out, splits=splits, extra_extractors=extra)
    path = write_report(res, a.out)
    print(Path(path).read_text())
    return 0


def cmd_bench_multimodal(a: argparse.Namespace) -> int:
    from .bench.multimodal import run_multimodal, write_mm_report

    res = run_multimodal(a.scenarios)
    print(Path(write_mm_report(res, a.out)).read_text())
    return 0


def cmd_bench_behavior(a: argparse.Namespace) -> int:
    from .bench.behavior import run_behavior

    splits = a.split.split(",") if a.split else None
    res = run_behavior(a.scenarios, provider=a.provider, model=a.model, out_dir=a.out, splits=splits)
    for k, v in sorted(res["summary"].items()):
        print(f"{k:35s} pass rate {v:.3f}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pcst", description="Portable Conversational State Transfer")
    p.add_argument("--version", action="version", version=f"pcst {__version__} (schema {SCHEMA_VERSION})")
    p.add_argument("--db", default=None, help="SQLite store path (default $PCST_HOME/pcst.sqlite or ./.pcst/)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def ex_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--media-provider", default=None,
                        help="provider for image captions/OCR and video frames: anthropic | openai (PDF/text need none)")
        sp.add_argument("--media-fixtures", default=None, help="YAML of pre-written derivations keyed by file name")
        sp.add_argument("--extractor", choices=["rules", "llm"], default="rules")
        sp.add_argument("--provider", default=None, help="LLM extractor provider: anthropic | openai | local")
        sp.add_argument("--model", default=None)

    sp = sub.add_parser("ingest", help="ingest a transcript into a new session")
    sp.add_argument("file")
    sp.add_argument("--session", "-s", required=True)
    sp.add_argument("--title")
    sp.add_argument("--source", help="provider the conversation came from")
    sp.add_argument("--force", action="store_true")
    sp.add_argument("--show", action="store_true")
    ex_args(sp)
    sp.set_defaults(fn=cmd_ingest)

    sp = sub.add_parser("update", help="add new turns to a session")
    sp.add_argument("file")
    sp.add_argument("--session", "-s", required=True)
    ex_args(sp)
    sp.set_defaults(fn=cmd_update)

    sp = sub.add_parser("show")
    sp.add_argument("session")
    sp.add_argument("--version", type=int)
    sp.add_argument("--json", action="store_true")
    sp.add_argument("--all", action="store_true", help="include superseded items")
    sp.set_defaults(fn=cmd_show)

    sp = sub.add_parser("diff")
    sp.add_argument("session")
    sp.add_argument("v1", type=int)
    sp.add_argument("v2", type=int)
    sp.set_defaults(fn=cmd_diff)

    def tr_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("session")
        sp.add_argument("--target", "-t", default="anthropic", help="anthropic | openai | local | json")
        sp.add_argument("--intent", "-i", default="SESSION_RESUME",
                        choices=["SESSION_RESUME", "PROVIDER_MIGRATION", "AGENT_HANDOFF", "COMPLIANCE_ESCALATION"])
        sp.add_argument("--budget", "-b", type=int, default=None, help="token budget for the state")
        sp.add_argument("--tail", type=int, default=0, help="also include the last N turns verbatim")
        sp.add_argument("--fill", action="store_true",
                        help="spend leftover budget on verbatim turns (first user turn + most recent), secrets scrubbed")
        sp.add_argument("--model", default=None)
        sp.add_argument("--strict", action="store_true", help="fail instead of overflowing the budget for protected items")
        sp.add_argument("--caps", default=None,
                        help="modalities the target reads natively, e.g. image,document ('' for text-only); default per target")

    sp = sub.add_parser("render", help="build the payload for a target")
    tr_args(sp)
    sp.add_argument("--message", "-m", default=None, help="next user message to include")
    sp.add_argument("--format", choices=["text", "request"], default="text")
    sp.add_argument("--out", "-o")
    sp.set_defaults(fn=cmd_render)

    sp = sub.add_parser("send", help="render and call the target model")
    tr_args(sp)
    sp.add_argument("--message", "-m", required=True)
    sp.add_argument("--fold-back", action="store_true", help="fold the exchange back into the state (FR-063)")
    sp.set_defaults(fn=cmd_send)

    sp = sub.add_parser("export")
    sp.add_argument("session")
    sp.add_argument("--version", type=int)
    sp.add_argument("--out", "-o", required=True)
    sp.set_defaults(fn=cmd_export)

    sp = sub.add_parser("import")
    sp.add_argument("file")
    sp.add_argument("--session", help="import under a new session id (keeps lineage)")
    sp.set_defaults(fn=cmd_import)

    sub.add_parser("sessions").set_defaults(fn=cmd_sessions)
    sp = sub.add_parser("history")
    sp.add_argument("session")
    sp.set_defaults(fn=cmd_history)
    sp = sub.add_parser("delete")
    sp.add_argument("session")
    sp.set_defaults(fn=cmd_delete)

    sp = sub.add_parser("schema")
    sp.add_argument("--out", "-o")
    sp.set_defaults(fn=cmd_schema)

    sp = sub.add_parser("bench", help="offline fidelity benchmark")
    sp.add_argument("--scenarios", default="scenarios")
    sp.add_argument("--out", default="results")
    sp.add_argument("--split", default=None, help="comma-separated splits, e.g. dev,heldout_v2")
    sp.add_argument("--extractor", choices=["rules", "llm"], default="rules",
                    help="llm adds pcst-llm conditions (needs a provider key)")
    sp.add_argument("--provider", default=None, help="for --extractor llm: anthropic | openai | local")
    sp.add_argument("--model", default=None)
    sp.set_defaults(fn=cmd_bench)

    sp = sub.add_parser("bench-multimodal", help="offline benchmark for facts that live in images, audio and PDFs")
    sp.add_argument("--scenarios", default="scenarios")
    sp.add_argument("--out", default="results")
    sp.set_defaults(fn=cmd_bench_multimodal)

    sp = sub.add_parser("bench-behavior", help="behavioral probes against a real model")
    sp.add_argument("--provider", required=True, choices=["anthropic", "openai", "local"])
    sp.add_argument("--model", default=None)
    sp.add_argument("--scenarios", default="scenarios")
    sp.add_argument("--out", default="results/behavior")
    sp.add_argument("--split", default=None)
    sp.set_defaults(fn=cmd_bench_behavior)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.fn(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
