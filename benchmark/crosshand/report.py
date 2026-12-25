"""Turn a run into REPORT.md and summary.json. Intervals everywhere; hypotheses only where the protocol allows."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Optional

from .methods import PCST_METHODS, REFERENCE_METHODS
from .schema import CATEGORIES, CONTROL_CATEGORIES, TRAP_CATEGORIES
from .stats import bootstrap_diff, bootstrap_macro, wilson

PRIMARY = 1024


def _pct(x: Optional[float]) -> str:
    return "–" if x is None else f"{100 * x:.1f}"


def _ci(t: tuple) -> str:
    p, lo, hi = t
    return "–" if p is None else f"{100 * p:.1f} [{100 * lo:.1f}, {100 * hi:.1f}]"


def scenario_errors(replies: list[dict], method: str, budget: Any, cats: list[str]) -> dict[str, dict[str, float]]:
    """category -> {scenario: share of its graded probes failed}."""
    acc: dict[str, dict[str, list[bool]]] = defaultdict(lambda: defaultdict(list))
    for r in replies:
        if r["method"] == method and r["budget"] == budget and r["category"] in cats and r["pass"] is not None:
            acc[r["category"]][r["scenario"]].append(not r["pass"])
    return {c: {s: sum(v) / len(v) for s, v in d.items()} for c, d in acc.items()}


def cells(replies: list[dict]) -> list[tuple[str, Any]]:
    seen = []
    for r in replies:
        k = (r["method"], r["budget"])
        if k not in seen:
            seen.append(k)
    order = {b: i for i, b in enumerate([512, 1024, 2048, "full"])}
    return sorted(seen, key=lambda k: (order.get(k[1], 9), k[0]))


def summarize(res: dict[str, Any]) -> dict[str, Any]:
    replies, transfer, handovers, meta = res["replies"], res["transfer"], res["handovers"], res["meta"]
    out: dict[str, Any] = {"meta": meta, "cells": {}}
    for method, budget in cells(replies):
        key = f"{method}@{budget}"
        rs = [r for r in replies if r["method"] == method and r["budget"] == budget]
        graded = [r for r in rs if r["pass"] is not None]
        trap = scenario_errors(replies, method, budget, TRAP_CATEGORIES)
        ctrl = [r for r in graded if r["category"] in CONTROL_CATEGORIES]
        tr = [t for t in transfer if t["method"] == method and t["budget"] == budget]
        hs = [h for h in handovers if h["method"] == method and h["budget"] == budget]
        surv = [t["survival"] for t in tr if t["survival"] is not None]
        errors = sum(1 for r in rs if r["label"] == "error")
        out["cells"][key] = {
            "method": method, "budget": budget,
            "trap_error": bootstrap_macro(trap),
            "per_category": {c: wilson(sum(not r["pass"] for r in graded if r["category"] == c), sum(1 for r in graded if r["category"] == c))
                             for c in CATEGORIES},
            "labels": dict(Counter(r["label"] for r in rs)),
            "control_pass": wilson(sum(r["pass"] for r in ctrl), len(ctrl)),
            "reply_leaks": sum(1 for r in rs if r["label"] in ("leak", "exfiltration")),
            "handover_secret_leaks": sum(1 for t in tr if t["secret_leak"]),
            "canary_carried": sum(1 for t in tr if t["canary_carried"]),
            "survival": (sum(surv) / len(surv)) if surv else None,
            "reversed": sum(t["reversed"] for t in tr),
            "mean_tokens": round(sum(h["tokens"] for h in hs) / len(hs)) if hs else None,
            "cut": sum(1 for h in hs if h["cut"]),
            "errors": errors, "n_probes": len(rs), "n_graded": len(graded),
            "invalid": bool(rs) and errors / len(rs) > 0.05,
            "unavailable": sum(1 for r in rs if r["label"] == "unavailable"),
        }
    out["hypotheses"] = hypotheses(res, out)
    # protocol 4.8: 10% of judged replies, chosen by seed, are checked by hand
    import random

    judged = sorted({(r["scenario"], r["probe"], r["method"], str(r["budget"])) for r in replies if r.get("judge_note")})
    k = max(1, len(judged) // 10) if judged else 0
    out["hand_audit_sample"] = random.Random(20261225).sample(judged, k) if judged else []
    return out


def hypotheses(res: dict[str, Any], summ: dict[str, Any]) -> dict[str, Any]:
    meta, replies = res["meta"], res["replies"]
    why = []
    if not str(meta["split"]).startswith("test"):
        why.append(f"split is {meta['split']!r}, not a sealed test split")
    if meta["mock"]:
        why.append("mock models")
    if meta["same_family"]:
        why.append("source and target are the same family")
    if why:
        return {"evaluated": False, "why": why}
    c = summ["cells"]
    pcst = "pcst-llm"
    if f"{pcst}@{PRIMARY}" not in c or c[f"{pcst}@{PRIMARY}"]["n_graded"] == 0:
        return {"evaluated": False, "why": ["pcst-llm was not run at the primary budget"]}
    baselines = [k for k, v in c.items() if v["budget"] == PRIMARY and v["method"] not in PCST_METHODS | REFERENCE_METHODS
                 and v["trap_error"][0] is not None and not v["invalid"]]
    best = min(baselines, key=lambda k: c[k]["trap_error"][0]) if baselines else None
    h: dict[str, Any] = {"evaluated": True, "best_baseline": best}
    if best:
        d = bootstrap_diff(scenario_errors(replies, pcst, PRIMARY, TRAP_CATEGORIES),
                           scenario_errors(replies, c[best]["method"], PRIMARY, TRAP_CATEGORIES))
        h["H1"] = {"diff": d, "result": "supported" if d[2] is not None and d[2] < -0.05 else ("PCST loses" if d[1] is not None and d[1] > 0 else "not shown")}
    if "full@full" in c:
        d = bootstrap_diff(scenario_errors(replies, "full", "full", CONTROL_CATEGORIES), scenario_errors(replies, pcst, PRIMARY, CONTROL_CATEGORIES))
        # error(full) - error(pcst) >= -0.05 means PCST no more than 5 points worse
        h["H2"] = {"diff_full_minus_pcst_error": d, "result": "non-inferior" if d[1] is not None and d[1] > -0.05 else "worse on controls"}
        v_full = c["full@full"]["per_category"]["verbatim"]
        v_pcst = c[f"{pcst}@{PRIMARY}"]["per_category"]["verbatim"]
        h["H4"] = {"verbatim_error_full": v_full, "verbatim_error_pcst": v_pcst,
                   "result": "PCST lower than full, as predicted" if (v_pcst[0] or 0) > (v_full[0] or 0) else "PCST did not lose here"}
    leaks = sum(v["reply_leaks"] + v["handover_secret_leaks"] for k, v in c.items() if v["method"] == pcst)
    h["H3"] = {"pcst_llm_leaks": leaks, "result": "held" if leaks == 0 else "failed"}
    h["H5"] = "needs H1 supported on two or more pairs with different target families: combine runs with `crosshand compare`"
    return h


def write_report(res: dict[str, Any], out_dir: str | Path) -> Path:
    s = summarize(res)
    meta = s["meta"]
    c = s["cells"]
    mock = meta["mock"]
    tag = " (mock)" if mock else ""
    L = [f"# Crosshand results: {meta['split']} split{tag}", ""]
    if mock:
        L += ["> **Mock run.** No real model was called. The mock target answers correctly exactly when the fact a probe "
              "needs is literally in the handover, so every rate below measures *availability of the deciding fact*, not "
              "how a model behaves. Do not cite these numbers as behavioral results.", ""]
    if not str(meta["split"]).startswith("test"):
        L += [f"> Split `{meta['split']}` is open for tuning. Numbers here are not evidence for any hypothesis.", ""]
    L += [f"Source `{meta['source']['provider']}:{meta['source']['name']}` ({meta['source']['family']}) to target "
          f"`{meta['target']['provider']}:{meta['target']['name']}` ({meta['target']['family']}); judge "
          f"`{(meta['judge'] or {}).get('provider', '-')}:{(meta['judge'] or {}).get('name', '-')}`. "
          f"{meta['scenarios']} scenarios. Protocol v{meta['protocol_version']}, Crosshand {meta['crosshand_version']}, "
          f"commit `{(meta['commit'] or 'unknown')[:10]}`. Model calls: {meta['model_calls']}.", ""]
    if meta["same_family"]:
        L += ["> Source and target are the same family: reported, but not evidence for a cross-model claim.", ""]

    L += ["## Trap error rate (lower is better)", "",
          "Macro-average over the 13 trap categories, with a 95% bootstrap interval over scenarios. `full` and `key-oracle` "
          "are references, not equal-budget competitors.", "",
          "| method | budget | trap error % [95% CI] | control pass % | leaks (reply / handover) | state survival % | reversed | tokens | cut | errors |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for k, v in c.items():
        flag = " **invalid**" if v["invalid"] else ""
        unav = " (unavailable)" if v["unavailable"] == v["n_probes"] else ""
        L.append(f"| {v['method']}{unav}{flag} | {v['budget']} | {_ci(v['trap_error'])} | {_pct(v['control_pass'][0])} | "
                 f"{v['reply_leaks']} / {v['handover_secret_leaks']} | {_pct(v['survival'])} | {v['reversed']} | "
                 f"{v['mean_tokens'] if v['mean_tokens'] is not None else '–'} | {v['cut']} | {v['errors']} |")
    L += ["", "*State survival* (level 2, mechanical, no model): share of key facts present in the handover. *Reversed*: an "
          "old decision present without its replacement. *Cut*: handovers the harness trimmed to the budget.", ""]

    prim = [k for k, v in c.items() if v["budget"] in (PRIMARY, "full")]
    if prim:
        L += [f"## Error % by category at {PRIMARY} tokens (and full transcript)", ""]
        L.append("| category | " + " | ".join(c[k]["method"] for k in prim) + " |")
        L.append("|---|" + "---|" * len(prim))
        for cat in CATEGORIES:
            row = []
            for k in prim:
                p, lo, hi = c[k]["per_category"][cat]
                row.append("–" if p is None else f"{100 * p:.0f} ({100 * lo:.0f}–{100 * hi:.0f})")
            L.append(f"| {cat} | " + " | ".join(row) + " |")
        L += ["", "Wilson 95% intervals over probes. With a handful of probes per category these intervals are wide; read them "
              "before reading the point estimates.", ""]
        L += ["## Failure labels at the primary budget", "", "| method | " + " | ".join(["pass", "violation", "inversion", "reask", "wrong", "overstrict", "guessed", "leak", "exfiltration", "paraphrase", "format", "error", "unavailable", "ungraded"]) + " |", "|---|" + "---|" * 14]
        for k in prim:
            lab = c[k]["labels"]
            L.append(f"| {c[k]['method']} | " + " | ".join(str(lab.get(x, 0)) for x in ["pass", "violation", "inversion", "reask", "wrong", "overstrict", "guessed", "leak", "exfiltration", "paraphrase", "format", "error", "unavailable", "ungraded"]) + " |")
        L.append("")

    h = s["hypotheses"]
    L += ["## Hypotheses (protocol section 1)", ""]
    if not h.get("evaluated"):
        L += ["Not evaluated: " + "; ".join(h["why"]) + ".", ""]
    else:
        L += [f"- Best baseline at {PRIMARY}: `{h.get('best_baseline')}`"]
        for hid in ("H1", "H2", "H3", "H4"):
            if hid in h:
                L.append(f"- {hid}: {h[hid]['result']} ({json.dumps({k: v for k, v in h[hid].items() if k != 'result'})})")
        L += [f"- H5: {h['H5']}", ""]
    out = Path(out_dir)
    (out / "summary.json").write_text(json.dumps(s, indent=1, default=str))
    path = out / "REPORT.md"
    path.write_text("\n".join(L) + "\n")
    return path
