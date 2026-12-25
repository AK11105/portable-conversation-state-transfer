"""Multimodal benchmark: facts that live only inside an image, a voice note or a PDF.

Each scenario's key constraint or decision appears only in a medium (whiteboard photo, manager's voice note,
PDF spec, Slack screenshot). We transfer to two kinds of target:

  text-only       a model that can't read media (most local models): only text reaches it
  media-capable   a model that reads images and PDFs natively (audio is still text-only for these targets)

Conditions
  replay-headtail            transcript; media appear as placeholders, plus originals for media-capable targets
  replay-headtail+captions   transcript with each placeholder replaced by the media's derived text (inline)
  summary-tfidf+captions     extractive summary over the captioned transcript
  pcst-rules                 PCST: media derived once, facts extracted with provenance pointing at the artifact,
                             originals sent natively where the target reads them, derived text otherwise
  pcst-rules+fill            the same, plus leftover budget spent on verbatim turns
  pcst-oracle                gold state through the same adapters

Scoring: for originals attached natively we can't run the target, so we credit it with what the derivation
read from that original ("media proxy"). That assumes the target reads the medium at least as well as the
derivation did. Image and audio derivations come from fixtures (labelled "fixture:*"); the PDF is extracted
for real with pypdf.
"""

from __future__ import annotations

import json
import re
import statistics
import tempfile
from pathlib import Path
from typing import Any, Optional

from ..baselines import replay_headtail, summary_tfidf
from ..compile import NATIVE_COST
from ..events import Event, estimate_tokens
from ..extract.rules import RuleExtractor
from ..fidelity import score_payload
from ..governance import govern, scrub_text
from ..media import FixtureDeriver, MediaStore, PdfDeriver, TextDeriver, absorb, derive_all
from ..transfer import TransferRequest, transfer
from .noise import pad
from .scenario import Scenario, gold_to_pcs, load_scenarios

TARGETS = {
    "text-only": ("local", set()),
    "media-capable": ("anthropic", {"image", "document"}),
}
MM_BUDGETS: list[Optional[int]] = [1024, 3000, None]
MM_CONDITIONS = ["replay-headtail", "replay-headtail+captions", "summary-tfidf+captions", "pcst-rules", "pcst-rules+fill", "pcst-oracle"]


class CountingDeriver:
    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.method = inner.method
        self.calls = 0

    def can(self, part: Any) -> bool:
        return self.inner.can(part)

    def derive(self, part: Any, data: Any) -> Any:
        self.calls += 1
        return self.inner.derive(part, data)


def _captioned(events: list[Event]) -> list[Event]:
    out = []
    for e in events:
        text = e.content
        for m in e.media:
            if m.derived_text:
                text = text.replace(m.placeholder(), f"{m.placeholder()} content: {m.derived_text.strip()}")
        out.append(e.model_copy(update={"content": text}))
    return out


def _native_proxy(payload_text: str, events: list[Event], caps: set[str]) -> tuple[str, int]:
    """Originals a replay baseline would attach: media whose placeholder survived the budget cut."""
    proxy, cost = [], 0
    for e in events:
        for m in e.media:
            if m.modality in caps and m.placeholder() in payload_text:
                proxy.append(m.derived_text or "")
                cost += NATIVE_COST.get(m.modality, 1500)
    return "\n".join(proxy), cost


def run_multimodal(scenario_root: str | Path = "scenarios", noise_levels: tuple[int, ...] = (0, 12)) -> dict[str, Any]:
    scenarios = [s for s in load_scenarios(scenario_root) if s.is_multimodal]
    records: list[dict[str, Any]] = []
    deriv_stats: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory() as tmp:
        store = MediaStore(Path(tmp) / "media")
        for s in scenarios:
            counters = [CountingDeriver(d) for d in (TextDeriver(), PdfDeriver(), FixtureDeriver(s.media_fixtures))]
            base = s.events
            absorb(base, store)
            derive_all(base, counters, store)
            # derivation happens once: a second pass (a re-ingest or a later transfer) hits the cache
            again = s.events
            absorb(again, store)
            derive_all(again, counters, store)
            methods = sorted({m.derived_method or "none" for e in base for m in e.media})
            deriv_stats.append({"scenario": s.id, "media": sum(len(e.media) for e in base), "derive_calls": sum(c.calls for c in counters),
                                "methods": methods})
            for noise in noise_levels:
                events = pad(base, noise)
                # pad() renumbers events; keep media part ids consistent with the new event ids
                for e in events:
                    for k, m in enumerate(e.media):
                        old = m.placeholder()
                        m.part_id = f"{e.event_id}.m{k}"
                        e.content = e.content.replace(old, m.placeholder())
                captioned = _captioned(events)
                extracted = govern(RuleExtractor().extract(events, session_id=s.id))
                oracle = gold_to_pcs(s, events)
                for tkind, (target, caps) in TARGETS.items():
                    for budget in MM_BUDGETS:
                        for cond in MM_CONDITIONS:
                            proxy, extra, media_report = "", 0, []
                            if cond == "replay-headtail":
                                text = replay_headtail(events, budget)
                                proxy, extra = _native_proxy(text, events, caps)
                            elif cond == "replay-headtail+captions":
                                text = replay_headtail(captioned, budget)
                            elif cond == "summary-tfidf+captions":
                                text = summary_tfidf(captioned, budget)
                            else:
                                doc = oracle if cond == "pcst-oracle" else extracted
                                fill = cond.endswith("+fill")
                                evs = [e.model_copy(update={"content": scrub_text(e.content)[0]}) for e in captioned] if fill else events
                                req = TransferRequest(target=target, intent=s.intent, budget=budget, capabilities=caps,
                                                      media_store=store, fill_with_transcript=fill, safety_net=False)
                                res = transfer(doc, req, events=evs)
                                if not res.ok or res.payload is None:
                                    text = ""
                                else:
                                    text = res.payload.text
                                    proxy = res.payload.media_proxy_text()
                                    extra = sum(m["tokens"] for m in res.payload.native_media)
                                    media_report = res.payload.degradation.get("media", [])
                            full = text + ("\n" + proxy if proxy else "")
                            rep = score_payload(s.gold, full, tokens=estimate_tokens(text) + extra,
                                                restriction_enforced=None)
                            d = rep.to_dict()
                            d.pop("items")
                            records.append({
                                "scenario": s.id, "noise": noise, "target_kind": tkind, "budget": budget or "full",
                                "condition": cond, **d, "media_delivery": media_report,
                                "failed_items": [{"id": i.item_id, "outcome": i.outcome} for i in rep.items if i.outcome not in ("kept", "pass")],
                            })
        store.close()
    return {"records": records, "derivations": deriv_stats, "scenarios": [s.id for s in scenarios]}


def mm_table(records: list[dict[str, Any]], tkind: str, noise: int, metric: str = "composite") -> str:
    rows = [r for r in records if r["target_kind"] == tkind and r["noise"] == noise]
    budgets = []
    for r in rows:
        if r["budget"] not in budgets:
            budgets.append(r["budget"])
    head = "| condition | " + " | ".join(f"F @ {b}" for b in budgets) + " | protected kept @ full | secret leaks (all budgets) | tokens @ full |"
    lines = [head, "|" + "---|" * (len(budgets) + 4)]
    for c in MM_CONDITIONS:
        cells = []
        for b in budgets:
            rs = [r[metric] for r in rows if r["condition"] == c and r["budget"] == b]
            cells.append(f"{statistics.fmean(rs):.3f}" if rs else "")
        full = [r for r in rows if r["condition"] == c and r["budget"] == "full"]
        pk = sum(int(r["protected"].split("/")[0]) for r in full)
        pt = sum(int(r["protected"].split("/")[1]) for r in full)
        leaks = sum(r["secret_leaks"] for r in rows if r["condition"] == c)
        toks = round(statistics.fmean(r["tokens"] for r in full)) if full else ""
        lines.append(f"| {c} | " + " | ".join(cells) + f" | {pk}/{pt} | {leaks} | {toks} |")
    return "\n".join(lines)


def delivery_summary(records: list[dict[str, Any]]) -> str:
    counts: dict[tuple[str, str], int] = {}
    for r in records:
        if r["condition"] != "pcst-rules" or r["budget"] != "full" or r["noise"] != 0:
            continue
        for m in r["media_delivery"]:
            key = (r["target_kind"], f"{m['modality']} -> {m['delivered']}" + (f" ({m['reason']})" if m["delivered"] != "native" else ""))
            counts[key] = counts.get(key, 0) + 1
    lines = ["| target | media delivered as | count |", "|---|---|---|"]
    for (t, k), n in sorted(counts.items()):
        lines.append(f"| {t} | {k} | {n} |")
    return "\n".join(lines)


def write_mm_report(res: dict[str, Any], out_dir: str | Path) -> str:
    recs = res["records"]
    parts = [
        "# PCST multimodal benchmark",
        "",
        "Generated by `pcst bench-multimodal`. Offline and deterministic. Image and audio derivations are **fixtures**",
        "(what a vision or speech model would read); the PDF is extracted for real with pypdf. For originals sent",
        "natively, the target is credited with what the derivation read from them (see bench/multimodal.py).",
        "",
        f"Scenarios: {', '.join(res['scenarios'])}",
        "",
        "## Derivation happens once",
        "",
        "| scenario | media | derive calls across two ingests | methods |",
        "|---|---|---|---|",
        *[f"| {d['scenario']} | {d['media']} | {d['derive_calls']} | {', '.join(d['methods'])} |" for d in res["derivations"]],
    ]
    for noise in sorted({r["noise"] for r in recs}):
        for tkind in TARGETS:
            parts += ["", f"## {tkind} target, noise={noise}", "", mm_table(recs, tkind, noise)]
    parts += ["", "## How PCST delivered each medium (pcst-rules, full budget, noise=0)", "", delivery_summary(recs)]
    path = Path(out_dir) / "MULTIMODAL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(parts) + "\n")
    (Path(out_dir) / "multimodal_runs.json").write_text(json.dumps(recs, indent=1))
    return str(path)
