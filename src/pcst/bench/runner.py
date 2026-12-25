"""Offline benchmark: payload fidelity of every transfer strategy, at several budgets and session lengths.

For each scenario x session length x token budget x condition we build exactly what the target
model would receive and score it against gold with pcst.fidelity. No model is called, so results are
deterministic and reproducible. What this measures: is the state the next model needs present,
current and unambiguous in its context, and did anything leak or cross a forbidden boundary.
What it does not measure: whether a given model then behaves correctly (see behavior.py).

Conditions
  replay-window     baseline: most recent turns that fit
  replay-headtail   baseline: first user turn + most recent turns
  summary-tfidf     baseline: generic extractive summary
  summary-cued      baseline: cue-word extractive summary (PCST's sentence picking without structure)
  pcst-rules-v1     PCST end to end with the frozen first rule extractor
  pcst-rules-v2     PCST end to end with the frozen second rule extractor
  pcst-rules        PCST end to end with the current rule extractor (rules-v4), state only
  pcst-rules+net    the same plus the safety net (what the state misses, verbatim); PCST's default with no budget
  pcst-rules+tail   PCST with the last 4 turns appended verbatim as a safety net
  pcst-rules+fill   PCST state first, then leftover budget spent on head+tail verbatim turns (scrubbed)
  pcst-oracle       PCST with gold state (perfect extraction): the representation's ceiling
"""

from __future__ import annotations

import json
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from ..baselines import BASELINES
from ..events import Event, estimate_tokens, render_transcript
from ..extract.rules import RuleExtractor
from ..fidelity import FidelityReport, score_extraction, score_payload
from ..governance import govern
from ..schema import PCSDocument
from ..transfer import TransferRequest, transfer
from .noise import pad
from .scenario import Scenario, gold_to_pcs, load_scenarios

DEFAULT_BUDGETS: list[Optional[int]] = [256, 512, 1024, None]
DEFAULT_NOISE: list[int] = [0, 12]
CONDITIONS = [
    "replay-window",
    "replay-headtail",
    "summary-tfidf",
    "summary-cued",
    "pcst-rules-v1",
    "pcst-rules-v2",
    "pcst-rules",
    "pcst-rules+tail",
    "pcst-rules+fill",
    "pcst-rules+net",
    "pcst-oracle",
]


@dataclass
class RunRecord:
    scenario: str
    split: str
    condition: str
    budget: Optional[int]
    noise: int
    transcript_tokens: int
    report: FidelityReport
    status: str = "DELIVERED"

    def to_dict(self) -> dict[str, Any]:
        d = self.report.to_dict()
        d.pop("items")
        return {
            "scenario": self.scenario,
            "split": self.split,
            "condition": self.condition,
            "budget": self.budget,
            "noise": self.noise,
            "transcript_tokens": self.transcript_tokens,
            "status": self.status,
            **d,
            "failed_items": [
                {"id": it.item_id, "outcome": it.outcome, "protected": it.protected}
                for it in self.report.items
                if it.outcome not in ("kept", "pass")
            ],
        }


def _pcst_payload(
    s: Scenario, doc: PCSDocument, events: list[Event], budget: Optional[int], tail: int, fill: bool = False, net: bool = False
) -> tuple[str, bool, str]:
    from ..governance import scrub_text

    if fill:
        # verbatim turns are scrubbed too: governance applies to everything that leaves
        events = [e.model_copy(update={"content": scrub_text(e.content)[0]}) for e in events]
    # the conditions here predate the safety net and keep their meaning: only `pcst-rules+net` turns it on
    req = TransferRequest(target=s.target, intent=s.intent, budget=budget, tail_turns=tail, fill_with_transcript=fill, safety_net=net)
    res = transfer(doc, req, events=events)
    enforced = True
    if s.forbidden_target:
        forbidden = transfer(doc, TransferRequest(target=s.forbidden_target, intent=s.intent, budget=budget))
        enforced = forbidden.status == "DENIED"
    if not res.ok or res.payload is None:
        return "", enforced, res.status
    return res.payload.text, enforced, res.status


def run_scenario(
    s: Scenario,
    budgets: list[Optional[int]] = DEFAULT_BUDGETS,
    noise_levels: list[int] = DEFAULT_NOISE,
    conditions: list[str] = CONDITIONS,
    extractor_factory: Callable[[], Any] = RuleExtractor,
    extra_extractors: Optional[dict[str, Callable[[], Any]]] = None,
) -> list[RunRecord]:
    """extra_extractors: {"llm": factory} adds condition "pcst-llm" (and "pcst-llm+tail")."""
    extra_extractors = extra_extractors or {}
    conditions = list(conditions) + [c for n in extra_extractors for c in (f"pcst-{n}", f"pcst-{n}+tail") if c not in conditions]
    out: list[RunRecord] = []
    oracle = gold_to_pcs(s)
    for noise in noise_levels:
        events = pad(s.events, noise)
        t_tokens = estimate_tokens(render_transcript(events))
        extracted: Optional[PCSDocument] = None
        extracted_v1: Optional[PCSDocument] = None
        extracted_v2: Optional[PCSDocument] = None
        if any(c in ("pcst-rules", "pcst-rules+tail", "pcst-rules+fill", "pcst-rules+net") for c in conditions):
            extracted = govern(extractor_factory().extract(events, session_id=s.id))
        if "pcst-rules-v1" in conditions:
            from ..extract.rules_v1 import RuleExtractor as RuleExtractorV1

            extracted_v1 = govern(RuleExtractorV1().extract(events, session_id=s.id))
        if "pcst-rules-v2" in conditions:
            from ..extract.rules_v2 import RuleExtractor as RuleExtractorV2

            extracted_v2 = govern(RuleExtractorV2().extract(events, session_id=s.id))
        extra_docs = {n: govern(f().extract(events, session_id=s.id)) for n, f in extra_extractors.items()}
        for budget in budgets:
            for cond in conditions:
                status = "DELIVERED"
                if cond in BASELINES:
                    payload = BASELINES[cond](events, budget)
                    enforced = False  # baselines have no policy gate: the transcript would be sent anyway
                elif cond == "pcst-oracle":
                    payload, enforced, status = _pcst_payload(s, oracle, events, budget, 0)
                elif cond == "pcst-rules-v1":
                    assert extracted_v1 is not None
                    payload, enforced, status = _pcst_payload(s, extracted_v1, events, budget, 0)
                elif cond == "pcst-rules-v2":
                    assert extracted_v2 is not None
                    payload, enforced, status = _pcst_payload(s, extracted_v2, events, budget, 0)
                elif cond == "pcst-rules":
                    assert extracted is not None
                    payload, enforced, status = _pcst_payload(s, extracted, events, budget, 0)
                elif cond == "pcst-rules+fill":
                    assert extracted is not None
                    payload, enforced, status = _pcst_payload(s, extracted, events, budget, 0, fill=True)
                elif cond == "pcst-rules+net":
                    assert extracted is not None
                    payload, enforced, status = _pcst_payload(s, extracted, events, budget, 0, net=True)
                elif cond == "pcst-rules+tail":
                    assert extracted is not None
                    payload, enforced, status = _pcst_payload(s, extracted, events, budget, 4)
                elif cond.startswith("pcst-") and cond.removeprefix("pcst-").removesuffix("+tail") in extra_docs:
                    name = cond.removeprefix("pcst-").removesuffix("+tail")
                    payload, enforced, status = _pcst_payload(s, extra_docs[name], events, budget, 4 if cond.endswith("+tail") else 0)
                else:
                    raise ValueError(f"unknown condition {cond}")
                rep = score_payload(
                    s.gold,
                    payload,
                    restriction_enforced=enforced if s.gold.restrictions else None,
                    tokens=estimate_tokens(payload),
                )
                out.append(RunRecord(s.id, s.split, cond, budget, noise, t_tokens, rep, status))
    return out


def _supported(doc: PCSDocument, gold) -> tuple[int, int]:  # noqa: ANN001
    """(current extracted entities, how many of them match at least one gold item's anchors)."""
    from ..fidelity import matches

    items = [it for sec in ("goals", "constraints", "decisions", "questions", "progress", "dependencies", "artifacts", "capabilities", "preferences") for it in getattr(gold, sec)]
    cur = [e for e in doc.entities() if e.is_current]
    hit = 0
    for e in cur:
        text = " ".join(filter(None, [e.text, getattr(e, "name", None), getattr(e, "uri", None)]))
        if any(matches(text, it.anchors) for it in items):
            hit += 1
    return len(cur), hit


def run_extraction(
    scenarios: list[Scenario], noise_levels: list[int] = DEFAULT_NOISE, extractors: Optional[dict[str, Callable[[], Any]]] = None
) -> list[dict[str, Any]]:
    from ..extract.rules_v1 import RuleExtractor as RuleExtractorV1
    from ..extract.rules_v2 import RuleExtractor as RuleExtractorV2
    from ..extract.rules_v3 import RuleExtractor as RuleExtractorV3
    from ..extract.rules_v4 import RuleExtractor as RuleExtractorV4

    extractors = extractors or {"rules-v1": RuleExtractorV1, "rules-v2": RuleExtractorV2, "rules-v3": RuleExtractorV3,
                                "rules-v4": RuleExtractorV4, "rules-v5": RuleExtractor}
    rows = []
    for s in scenarios:
        for noise in noise_levels:
            events = pad(s.events, noise)
            for ex_name, factory in extractors.items():
                doc = govern(factory().extract(events, session_id=s.id))
                enforced = bool(doc.governance.transfer_restrictions) if s.gold.restrictions else None
                rep = score_extraction(s.gold, doc, restriction_enforced=enforced)
                d = rep.to_dict()
                d.pop("items")
                n_cur, n_sup = _supported(doc, s.gold)
                rows.append(
                    {
                        "scenario": s.id,
                        "split": s.split,
                        "noise": noise,
                        "extractor": ex_name,
                        "entities": sum(1 for _ in doc.entities()),
                        "current_entities": n_cur,
                        "supported_entities": n_sup,
                        **d,
                        "failed_items": [
                            {"id": it.item_id, "outcome": it.outcome} for it in rep.items if it.outcome not in ("kept", "pass")
                        ],
                    }
                )
    return rows


# ----------------------------------------------------------------------------- aggregation


def _mean(xs: list[float]) -> float:
    return statistics.fmean(xs) if xs else float("nan")


def aggregate(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    keys = sorted({(r["split"], r["noise"], r["condition"], r["budget"] or 0) for r in records})
    out = []
    for split, noise, cond, budget in keys:
        rs = [r for r in records if (r["split"], r["noise"], r["condition"], r["budget"] or 0) == (split, noise, cond, budget)]
        prot_k = sum(int(r["protected"].split("/")[0]) for r in rs)
        prot_t = sum(int(r["protected"].split("/")[1]) for r in rs)
        out.append(
            {
                "split": split,
                "noise": noise,
                "condition": cond,
                "budget": budget or "full",
                "n": len(rs),
                "fidelity": round(_mean([r["composite"] for r in rs]), 3),
                "content_fidelity": round(_mean([r["content_composite"] for r in rs]), 3),
                "raw_fidelity": round(_mean([r["raw_composite"] for r in rs]), 3),
                "protected_kept": round(prot_k / prot_t, 3) if prot_t else None,
                "omitted": sum(r["drift"]["omitted"] for r in rs),
                "distorted": sum(r["drift"]["distorted"] for r in rs),
                "inverted": sum(r["drift"]["inverted"] for r in rs),
                "secret_leaks": sum(r["secret_leaks"] for r in rs),
                "mean_tokens": round(_mean([r["tokens"] for r in rs])),
                "mean_transcript_tokens": round(_mean([r["transcript_tokens"] for r in rs])),
                **{f"dim_{d}": round(_mean([r["dimensions"][d] for r in rs if d in r["dimensions"]]), 3) for d in ("goal", "constraint", "decision", "progress", "trust")},
            }
        )
    return out


def markdown_table(
    agg: list[dict[str, Any]], split: str, noise: int, conditions: list[str] = CONDITIONS, metric: str = "fidelity"
) -> str:
    rows = [a for a in agg if a["split"] == split and a["noise"] == noise]
    budgets = []
    for a in rows:
        if a["budget"] not in budgets:
            budgets.append(a["budget"])
    budgets.sort(key=lambda b: 10**9 if b == "full" else b)
    label = "F" if metric == "fidelity" else "content F"
    head = "| condition | " + " | ".join(f"{label} @ {b}" for b in budgets) + " | protected kept @ 512 | inversions (all) | secret leaks (all) | tokens @ full |"
    sep = "|" + "---|" * (len(budgets) + 5)
    lines = [head, sep]
    for c in conditions:
        cr = {a["budget"]: a for a in rows if a["condition"] == c}
        if not cr:
            continue
        cells = [f"{cr[b][metric]:.3f}" if b in cr else "" for b in budgets]
        p512 = cr.get(512, {}).get("protected_kept")
        inv = sum(a["inverted"] for a in cr.values())
        leaks = sum(a["secret_leaks"] for a in cr.values())
        toks = cr.get("full", {}).get("mean_tokens", "")
        lines.append(f"| {c} | " + " | ".join(cells) + f" | {p512 if p512 is not None else '-'} | {inv} | {leaks} | {toks} |")
    return "\n".join(lines)


def run_benchmark(
    scenario_root: str | Path = "scenarios",
    out_dir: str | Path = "results",
    budgets: list[Optional[int]] = DEFAULT_BUDGETS,
    noise_levels: list[int] = DEFAULT_NOISE,
    conditions: list[str] = CONDITIONS,
    splits: Optional[list[str]] = None,
    extra_extractors: Optional[dict[str, Callable[[], Any]]] = None,
) -> dict[str, Any]:
    from ..extract.rules_v1 import RuleExtractor as RuleExtractorV1
    from ..extract.rules_v2 import RuleExtractor as RuleExtractorV2

    # multimodal scenarios need media derivation first: they run in `pcst bench-multimodal`
    scenarios = [s for s in load_scenarios(scenario_root, splits) if not s.is_multimodal]
    records = [
        r.to_dict() for s in scenarios for r in run_scenario(s, budgets, noise_levels, conditions, extra_extractors=extra_extractors)
    ]
    agg = aggregate(records)
    from ..extract.rules_v3 import RuleExtractor as RuleExtractorV3
    from ..extract.rules_v4 import RuleExtractor as RuleExtractorV4

    extractors = {"rules-v1": RuleExtractorV1, "rules-v2": RuleExtractorV2, "rules-v3": RuleExtractorV3, "rules-v4": RuleExtractorV4,
                  "rules-v5": RuleExtractor,
                  **(extra_extractors or {})}
    extraction = run_extraction(scenarios, noise_levels, extractors)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "payload_runs.json").write_text(json.dumps(records, indent=1))
    (out / "payload_summary.json").write_text(json.dumps(agg, indent=1))
    (out / "extraction_runs.json").write_text(json.dumps(extraction, indent=1))
    return {"records": records, "aggregate": agg, "extraction": extraction, "scenarios": [s.id for s in scenarios]}
