"""pcst command line.

  pcst ingest  chat.json --session S          transcript -> extracted, governed, versioned state
  pcst update  more.json --session S          add new turns; state is updated, not rebuilt
  pcst show    S [--json]                     inspect the state
  pcst diff    S 1 2                          what changed between versions
  pcst render  S --target anthropic           build the payload for a target model (governed)
  pcst send    S --target openai -m "..."     render, call the model, optionally fold the reply back in
  pcst export  S -o task.pcs.json             portable state file (any machine, any model)
  pcst import  task.pcs.json                  load a state file into the local store
  pcst review  S [--answer d4=yes ...]        check the few unsettled items before a handoff
  pcst schema                                 JSON Schema of the canonical IR
  pcst bench                                  offline fidelity benchmark vs baselines
  pcst bench-behavior --provider anthropic    behavioral probes against a real model
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import zipfile
from pathlib import Path
from typing import Optional

from . import __version__
from .events import Event, load_transcript
from .governance import govern
from .schema import PCSDocument, SCHEMA_VERSION, STATE_FIELDS
from .store import Store
from .transfer import TransferRequest, transfer


def _extractor(name: Optional[str], provider: Optional[str], model: Optional[str]):  # noqa: ANN202
    from .config import make_extractor

    return make_extractor(name, provider, model)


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
        if ex.name.startswith("llm"):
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
    elif not getattr(a, "no_safety_net", False):
        events = st.events(a.session)  # the safety net cleans what it carries itself
    caps = set(a.caps.split(",")) if getattr(a, "caps", None) is not None else None
    req = TransferRequest(
        target=a.target, intent=a.intent, budget=a.budget, user_message=message, tail_turns=a.tail, model=a.model,
        allow_overflow=not a.strict, fill_with_transcript=a.fill, capabilities=caps, media_store=_media_store(a),
        safety_net=not getattr(a, "no_safety_net", False),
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
    res = run_behavior(a.scenarios, provider=a.provider, model=a.model, out_dir=a.out, splits=splits,
                       source_provider=a.source_provider, source_model=a.source_model, wrapper=a.wrapper)
    if res["same_model"]:
        print("note: source and target are the same model, so summary-llm and pcst-llm are not a real handoff. "
              "Pass --source-provider/--source-model for a cross-model test.")
    for k, v in sorted(res["summary"].items()):
        rate = "n/a" if v is None else f"{v:.3f}"
        print(f"{k:35s} pass rate {rate}  errors {res['errors'].get(k, 0)}")
    return 0


# ============================================================================ product commands


def _store(a: argparse.Namespace) -> Store:
    return Store(a.db)


def cmd_init(a: argparse.Namespace) -> int:
    from .config import detect, home, recommend

    found = detect()
    print(f"PCST home: {home()}")
    print("Found:")
    print(f"  ANTHROPIC_API_KEY  {'yes' if found['anthropic'] else 'no'}")
    print(f"  OPENAI_API_KEY     {'yes' if found['openai'] else 'no'}")
    print(f"  Ollama (local)     {', '.join(found['ollama']) if found['ollama'] else 'not running' if found['ollama'] is None else 'running, no models'}")
    print(f"  PDF text (pypdf)   {'yes' if found['pdf'] else 'no (pip install pypdf)'}")
    cfg = recommend(found)
    if a.provider:
        cfg.provider, cfg.extractor = a.provider, "llm"
    if a.model:
        cfg.model = a.model
    if a.rules:
        cfg.extractor, cfg.provider = "rules", None
    if a.target:
        cfg.default_target = a.target
    path = cfg.save()
    how = f"LLM extraction with {cfg.provider}{' / ' + cfg.model if cfg.model else ''}" if cfg.provider else "offline rule extraction"
    print(f"\nUsing {how}; falls back to rules if a call fails.")
    budget = "no limit" if not cfg.default_budget else f"{cfg.default_budget} tokens"
    print(f"Default handoff target: {cfg.default_target}, budget {budget}, safety net {'on' if cfg.fill else 'off'}")
    print(f"Saved {path}")
    if not cfg.provider:
        print("\nTip: rule extraction works offline but misses things on unfamiliar chats.\n"
              "For better extraction, set ANTHROPIC_API_KEY or OPENAI_API_KEY, or run Ollama\n"
              "(ollama pull qwen2.5:7b-instruct), then run `pcst init` again.")
    print("\nNext:\n"
          "  pcst demo                       try it on two sample chats\n"
          "  pcst capture <export | ->       save a chat from an export or pasted text\n"
          "  pcst handoff <session> --copy   continue it in another chat\n"
          "  pcst ui                         browse and edit in your browser\n"
          "  pcst connect claude-desktop     save and resume from Claude Desktop (MCP)")
    return 0


def cmd_capture(a: argparse.Namespace) -> int:
    from . import ops
    from .importers import load_conversations

    if a.list:
        convs = load_conversations(a.file)
        for i, c in enumerate(convs, 1):
            print(f"{i:4d}  {c.created or '':25s} {c.turns:4d} turns  {c.title}")
        print(f"\n{len(convs)} conversations. Capture with --pick <number|title words> or --all.", file=sys.stderr)
        return 0
    with _store(a) as st:
        res = ops.capture(st, a.file, session=a.session, selector=a.pick, take_all=a.all, extractor=a.extractor,
                          provider=a.provider, model=a.model, media_provider=a.media_provider, replace=a.replace)
        for r in res:
            what = ", ".join(f"{n} {k}" for k, n in r["summary"].items())
            verb = "updated" if "added_turns" in r else "captured"
            print(f"{verb} {r['session']} v{r['version']}: {what}" + (f"  [{r.get('extractor')}]" if r.get("extractor") else ""))
            if r.get("self_report"):
                print(_self_report_line(r["self_report"]))
        if len(res) == 1 and not a.quiet:
            print()
            print(ops.state_markdown(st.load(res[0]["session"])))
            print(f"\nNext: pcst handoff {res[0]['session']} --to chatgpt --copy", file=sys.stderr)
    return 0


def cmd_list(a: argparse.Namespace) -> int:
    from . import ops

    with _store(a) as st:
        rows = ops.list_sessions(st)
    if a.json:
        print(json.dumps(rows, indent=2))
        return 0
    if not rows:
        print("No sessions yet. Try: pcst demo, or pcst capture <file>")
    for r in rows:
        what = ", ".join(f"{n} {k}" for k, n in r["summary"].items())
        block = f"  {r['blockers']} blocked" if r["blockers"] else ""
        print(f"{r['session_id']:32s} v{r['latest_version']:<3d} {r['updated_at'][:16]}  {r['title'] or ''}\n{'':36s}{what}{block}")
    return 0


def cmd_state(a: argparse.Namespace) -> int:
    from . import ops

    with _store(a) as st:
        print(ops.state_markdown(st.load(a.session, a.version), a.all))
    return 0


def _ask_review(st: Store, sid: str, limit: int) -> None:
    """Show the unsettled items that matter most and record a yes, a no or a skip for each."""
    from . import ops

    items = ops.review(st, sid, limit=limit)["items"]
    if not items:
        print("Nothing to review: every item is the user's own words or already settled.", file=sys.stderr)
        return
    print(f"{len(items)} item(s) were never settled. y = confirm, n = reject, Enter = skip (it travels as unconfirmed).",
          file=sys.stderr)
    answers: dict[str, str] = {}
    for it in items:
        label = "argued, never settled" if it["status"] == "contested" else "never answered"
        print(f"\n[{it['id']}] ({label}) {it['text']}", file=sys.stderr)
        for who, said in (it.get("stances") or {}).items():
            print(f"    last from {who}: {said}", file=sys.stderr)
        try:
            ans = input("  confirm? [y/n/Enter] ").strip().lower()
        except EOFError:
            ans = ""
        answers[it["id"]] = ans or "skip"
    res = ops.review(st, sid, answers)
    print(f"\nconfirmed {len(res['confirmed'])}, rejected {len(res['rejected'])}, skipped {len(res['skipped'])}", file=sys.stderr)


def cmd_review(a: argparse.Namespace) -> int:
    from . import ops

    with _store(a) as st:
        if a.answer:
            answers = dict(x.split("=", 1) for x in a.answer)
            res = ops.review(st, a.session, answers)
            print(json.dumps(res, indent=2) if a.json else
                  f"confirmed {len(res['confirmed'])}, rejected {len(res['rejected'])}, skipped {len(res['skipped'])}")
            return 0
        if a.json:
            print(json.dumps(ops.review(st, a.session, limit=a.limit), indent=2))
            return 0
        _ask_review(st, a.session, a.limit)
    return 0


def cmd_handoff(a: argparse.Namespace) -> int:
    from . import ops
    from .config import Config
    from .handoff import HandoffDenied, copy_to_clipboard, export_media

    cfg = Config.load()
    target = a.to or cfg.default_target
    with _store(a) as st:
        if a.review:
            _ask_review(st, a.session, 5)
        try:
            res = ops.handoff(st, a.session, target, a.budget, None if a.fill is None else a.fill == "on", a.intent)
        except HandoffDenied as e:
            print(f"Handoff refused: {e}", file=sys.stderr)
            print("This session is restricted to local models. Use --to local.", file=sys.stderr)
            return 3
        if a.media_dir and res["attach"]:
            from .media import MediaStore

            ms = MediaStore(st.path.parent / "media")
            paths = export_media([type("A", (), {"name": x["name"], "checksum": x["sha256"]}) for x in res["attach"]],
                                 Path(a.media_dir), ms)
            print(f"copied {len(paths)} media files to {a.media_dir} (attach them to the new chat if you like)", file=sys.stderr)
    text = res["text"]
    if a.out:
        Path(a.out).write_text(text)
    if a.copy:
        tool = copy_to_clipboard(text)
        if tool:
            print(f"Copied to clipboard ({tool}): {res['tokens']} tokens for {target}. Paste it as the first message of a new chat.", file=sys.stderr)
        else:
            print("No clipboard tool found (pbcopy, wl-copy, xclip, xsel, clip); printing instead.", file=sys.stderr)
            print(text)
    elif not a.out:
        print(text)
    if a.report:
        print(_transfer_report(res), file=sys.stderr)
    elif res["dropped"] or res.get("left_out"):
        lost = res["report"].get("dropped_text", []) + list(res.get("left_out") or [])
        print(f"Left out to fit the budget ({len(lost)}). Leave out -b (or use -b 0) to carry everything:", file=sys.stderr)
        for x in lost:
            print(f"  - {x}", file=sys.stderr)
    cov = res.get("coverage")
    if cov and not cov["complete"] and not (res["dropped"] or res.get("left_out")):
        print(f"warning: {cov['missing_count']} of {cov['units']} things you said are not in the handover", file=sys.stderr)
    return 0


def _transfer_report(res: dict) -> str:
    r = res["report"]
    budget = "no limit" if not r.get("budget") else f"budget {r['budget']}"
    lines = [f"Transfer report ({res['target']}, {budget}): {r['included']} items, ~{r['tokens']} tokens"
             + (", over budget to keep protected items" if r.get("over_budget") else "")]
    kept = r["protected_total"] - len(r["protected_dropped"])
    lines.append(f"  protected items kept: {kept} of {r['protected_total']}")
    for d in r.get("dropped_text") or r["dropped"]:
        lines.append(f"  left out to fit: {d}")
    net = r.get("safety_net")
    if net:
        lines.append(f"  carried word for word because the state didn't cover them: {net['carried']} parts, ~{net['tokens']} tokens")
        for x in net["dropped_for_budget"]:
            lines.append(f"  left out to fit ({x['role']}, {x['event']}): {x['text']}")
    cov = r.get("coverage")
    if cov:
        lines.append(f"  coverage: {cov['carried']} of {cov['units']} sentences you wrote or attached are in the handover")
    if r["withheld_by_policy"]:
        lines.append(f"  withheld by policy: {', '.join(r['withheld_by_policy'])}")
    for m in r["media"]:
        how = {"derived_text": "as extracted text", "native": "as the original file", "reference": "as a reference only"}.get(m["delivered"], m["delivered"])
        via = f" ({m['method']})" if m.get("method") else ""
        lines.append(f"  {m['artifact']} {m.get('modality') or 'file'}: {how}{via}")
    return "\n".join(lines)


def cmd_edit(a: argparse.Namespace) -> int:
    from . import ops

    with _store(a) as st:
        if a.action == "add":
            fields = {"strength": a.strength, "status": a.status, "blocking": a.blocking, "supersedes": a.supersedes}
            r = ops.add_item(st, a.session, a.kind, a.text, **fields)
            print(f"added {r['id']} -> {a.session} v{r['version']}")
        elif a.action == "set":
            changes = {"text": a.text, "status": a.status, "strength": a.strength, "blocking": a.blocking}
            r = ops.update_item(st, a.session, a.item, confirm=a.confirm, **{k: v for k, v in changes.items() if v is not None})
            print(f"updated {a.item} -> {a.session} v{r['version']}")
        elif a.action == "confirm":
            r = ops.update_item(st, a.session, a.item, confirm=True)
            print(f"confirmed {a.item} -> {a.session} v{r['version']}")
        elif a.action == "rm":
            r = ops.remove_item(st, a.session, a.item)
            print(f"removed {a.item} -> {a.session} v{r['version']}")
    return 0


def cmd_search(a: argparse.Namespace) -> int:
    from . import ops

    with _store(a) as st:
        for h in ops.search(st, a.query):
            print(f"{h['session']:28s} {h['id']:5s} {h['kind']:10s} {h['text'][:110]}")
    return 0


def cmd_ui(a: argparse.Namespace) -> int:
    from .webui import serve

    serve(a.db, host=a.host, port=a.port, open_browser=not a.no_browser)
    return 0


def _self_report_line(c: dict) -> str:
    parts = [f"{c['found']} found"]
    if c.get("not_found"):
        parts.append(f"{c['not_found']} not found")
    if c.get("contradicted"):
        parts.append(f"{c['contradicted']} contradicted")
    line = f"checked {c['checked']} items the model saved against the chat record: {', '.join(parts)}"
    if c.get("added_from_record"):
        line += f"; {c['added_from_record']} items added from the record"
    return line + (" (see pcst state)" if c.get("not_found") or c.get("contradicted") else "")


def cmd_check(a: argparse.Namespace) -> int:
    from . import ops

    with _store(a) as st:
        r = ops.check(st, a.session)
        print(_self_report_line(r) if r["checked"] else f"{a.session} has nothing saved by a model to check.")
        if r["checked"]:
            print()
            print(ops.state_markdown(st.load(a.session)))
    return 0


def cmd_connect(a: argparse.Namespace) -> int:
    from . import connect

    if a.write:
        path = connect.write(a.app, a.db)
        print(f"Added pcst to {path} (old file kept as {path.name}.bak if there was one).")
    else:
        where = connect.config_path(a.app)
        if a.app == "claude-code":
            print("Run this once:\n")
        else:
            print(f"Add this to {where}" + (" (or run with --write to do it for you):\n" if where else ":\n"))
        print(connect.snippet(a.app, a.db))
        print()
    print(connect.AFTER[a.app])
    return 0


def cmd_mcp(a: argparse.Namespace) -> int:
    from .mcp_server import main as mcp_main

    mcp_main(a.db)
    return 0


def cmd_demo(a: argparse.Namespace) -> int:
    from importlib import resources

    from . import ops

    with _store(a) as st:
        files = resources.files("pcst") / "data"
        for name, sid in (("demo_billing.chatgpt.json", "demo-billing"), ("demo_launch.claude.json", "demo-launch")):
            with resources.as_file(files / name) as p:
                res = ops.capture(st, p, session=sid, take_all=True, extractor="rules", replace=True)
                for r in res:
                    print(f"captured {r['session']} from a {r['source']} export: " + ", ".join(f"{n} {k}" for k, n in r["summary"].items()))
        print("\n" + ops.state_markdown(st.load("demo-billing")))
        print("\n----- handoff for ChatGPT -----\n")
        print(ops.handoff(st, "demo-billing", "chatgpt", 1200)["text"])
    print("Try: pcst ui    (browse and edit)\n     pcst handoff demo-launch --to claude --copy", file=sys.stderr)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pcst", description="Portable Conversational State Transfer")
    p.add_argument("--version", action="version", version=f"pcst {__version__} (schema {SCHEMA_VERSION})")
    p.add_argument("--db", default=None, help="SQLite store path (default ~/.pcst/pcst.sqlite, or $PCST_HOME/pcst.sqlite)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def ex_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--media-provider", default=None,
                        help="provider for image captions/OCR and video frames: anthropic | openai (PDF/text need none)")
        sp.add_argument("--media-fixtures", default=None, help="YAML of pre-written derivations keyed by file name")
        sp.add_argument("--extractor", choices=["auto", "rules", "llm"], default=None,
                        help="default from `pcst init` (LLM when a provider is configured, else rules)")
        sp.add_argument("--provider", default=None, help="LLM extractor provider: anthropic | openai | local")
        sp.add_argument("--model", default=None)

    sp = sub.add_parser("init", help="first-run setup: detect API keys / Ollama and choose the extractor")
    sp.add_argument("--provider", choices=["anthropic", "openai", "local"])
    sp.add_argument("--model")
    sp.add_argument("--rules", action="store_true", help="always use the offline rule extractor")
    sp.add_argument("--target", choices=["claude", "chatgpt", "gemini", "local", "generic"], help="default handoff target")
    sp.set_defaults(fn=cmd_init)

    sp = sub.add_parser("capture", help="capture a chat: ChatGPT/Claude/Gemini export, transcript file, or '-' for pasted text")
    sp.add_argument("file", nargs="?", default="-")
    sp.add_argument("--session", "-s", help="session name (default: from the conversation title)")
    sp.add_argument("--list", action="store_true", help="list conversations in an export")
    sp.add_argument("--pick", help="conversation number (from --list), id, or words from its title")
    sp.add_argument("--all", action="store_true", help="capture every conversation in the export")
    sp.add_argument("--replace", action="store_true", help="rebuild an existing session instead of updating it")
    sp.add_argument("--quiet", "-q", action="store_true")
    ex_args(sp)
    sp.set_defaults(fn=cmd_capture)

    sp = sub.add_parser("handoff", help="paste-ready block to continue a session in another chat app")
    sp.add_argument("session")
    sp.add_argument("--to", choices=["claude", "chatgpt", "gemini", "local", "generic"], help="default from config")
    sp.add_argument("--budget", "-b", type=int, default=None,
                    help="optional token limit; default none, so every fact is carried (0 = no limit). With a limit, "
                         "what doesn't fit is listed at the end")
    sp.add_argument("--fill", choices=["on", "off"], default=None,
                    help="safety net: carry, word for word, everything the extracted state doesn't cover (default on)")
    sp.add_argument("--intent", default="SESSION_RESUME",
                    choices=["SESSION_RESUME", "PROVIDER_MIGRATION", "AGENT_HANDOFF", "COMPLIANCE_ESCALATION"])
    sp.add_argument("--copy", "-c", action="store_true", help="copy to the clipboard")
    sp.add_argument("--out", "-o", help="also write to a file")
    sp.add_argument("--report", action="store_true", help="print the transfer report: what was kept, cut or withheld")
    sp.add_argument("--media-dir", help="copy the session's images/files here so you can attach them")
    sp.add_argument("--review", action="store_true",
                    help="first confirm or reject the few items that were never settled (skipped ones travel as unconfirmed)")
    sp.set_defaults(fn=cmd_handoff)

    sp = sub.add_parser("review", help="confirm or reject the few unsettled items before a handoff")
    sp.add_argument("session")
    sp.add_argument("--answer", "-a", action="append", metavar="ID=yes|no|skip",
                    help="answer without prompting; repeat for each item")
    sp.add_argument("--limit", type=int, default=5)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_review)

    sp = sub.add_parser("list", help="sessions with a one-line summary")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_list)

    sp = sub.add_parser("state", help="a session's state as readable markdown")
    sp.add_argument("session")
    sp.add_argument("--version", type=int)
    sp.add_argument("--all", action="store_true", help="include superseded items")
    sp.set_defaults(fn=cmd_state)

    sp = sub.add_parser("edit", help="correct the state by hand (your edits outrank extraction)")
    sp.add_argument("session")
    esub = sp.add_subparsers(dest="action", required=True)
    e = esub.add_parser("add", help="add an item")
    e.add_argument("kind", choices=["goal", "constraint", "decision", "question", "progress", "artifact", "capability", "preference"])
    e.add_argument("text")
    e.add_argument("--strength", choices=["hard", "soft"])
    e.add_argument("--status")
    e.add_argument("--blocking", action="store_true", default=None)
    e.add_argument("--supersedes", help="id of the item this replaces")
    e = esub.add_parser("set", help="change an item")
    e.add_argument("item")
    e.add_argument("--text")
    e.add_argument("--status")
    e.add_argument("--strength", choices=["hard", "soft"])
    e.add_argument("--blocking", type=lambda v: v.lower() in ("1", "true", "yes"), default=None)
    e.add_argument("--confirm", action="store_true")
    e = esub.add_parser("confirm", help="mark an item as confirmed by you")
    e.add_argument("item")
    e = esub.add_parser("rm", help="remove a wrong item")
    e.add_argument("item")
    sp.set_defaults(fn=cmd_edit)

    sp = sub.add_parser("search", help="find items across all sessions")
    sp.add_argument("query")
    sp.set_defaults(fn=cmd_search)

    sp = sub.add_parser("ui", help="open the local web UI")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8765)
    sp.add_argument("--no-browser", action="store_true")
    sp.set_defaults(fn=cmd_ui)

    sp = sub.add_parser("mcp", help="run the MCP server on stdio (for Claude Desktop, Claude Code, Cursor, ...)")
    sp.set_defaults(fn=cmd_mcp)

    sp = sub.add_parser("check", help="check what a model saved about its own chat against the chat record")
    sp.add_argument("session")
    sp.set_defaults(fn=cmd_check)

    sp = sub.add_parser("connect", help="show (or --write) the MCP config for Claude Desktop, Claude Code, Cursor, VS Code, Windsurf")
    sp.add_argument("app", choices=["claude-desktop", "claude-code", "cursor", "vscode", "windsurf"])
    sp.add_argument("--write", action="store_true", help="merge it into the app's config file (keeps a .bak)")
    sp.set_defaults(fn=cmd_connect)

    sp = sub.add_parser("demo", help="load two sample sessions and show a handoff")
    sp.set_defaults(fn=cmd_demo)

    sp = sub.add_parser("ingest", help="(low-level) ingest a transcript into a new session")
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
        sp.add_argument("--budget", "-b", type=int, default=None,
                        help="optional token limit; default none, so the state and the safety net carry everything")
        sp.add_argument("--no-safety-net", action="store_true",
                        help="send the extracted state only, without the verbatim parts it doesn't cover")
        sp.add_argument("--tail", type=int, default=0, help="also include the last N turns verbatim")
        sp.add_argument("--fill", action="store_true",
                        help="legacy: spend leftover budget on recent turns instead of the safety net")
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
    sp.add_argument("--provider", required=True, choices=["anthropic", "openai", "local"], help="target model's provider")
    sp.add_argument("--model", default=None, help="target model")
    sp.add_argument("--source-provider", default=None, choices=["anthropic", "openai", "local"],
                    help="the model the chat came from: writes summary-llm and runs the pcst-llm extractor")
    sp.add_argument("--source-model", default=None)
    sp.add_argument("--wrapper", choices=["native", "neutral"], default="native",
                    help="neutral gives every condition the same framing, so PCST's preamble isn't credited to the state")
    sp.add_argument("--scenarios", default="scenarios")
    sp.add_argument("--out", default="results/behavior")
    sp.add_argument("--split", default=None)
    sp.set_defaults(fn=cmd_bench_behavior)
    return p


def _friendly(e: BaseException) -> str:
    msg = str(e.args[0]) if isinstance(e, KeyError) and e.args else str(e)
    if isinstance(e, KeyError) and "session" in msg:
        return f"{msg}. Run `pcst list` to see your sessions."
    if isinstance(e, FileNotFoundError):
        return f"file not found: {e.filename or msg}"
    return msg


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.fn(args) or 0)
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # noqa: BLE001 - turn known failures into one readable line
        from .handoff import HandoffDenied

        known = (KeyError, ValueError, FileNotFoundError, HandoffDenied, PermissionError, zipfile.BadZipFile, json.JSONDecodeError)
        if isinstance(e, known) and not os.environ.get("PCST_DEBUG"):
            print(f"pcst: {_friendly(e)}", file=sys.stderr)
            return 2
        raise


if __name__ == "__main__":
    raise SystemExit(main())
