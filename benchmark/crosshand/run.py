"""Run a split: every method x budget x probe, graded, with level 1-2 checks on each handover."""

from __future__ import annotations

import json
import platform
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from . import PROTOCOL_VERSION, __version__
from .judge import check_families, judge_reply
from .methods import DEFAULT_METHODS, METHODS, NO_BUDGET_METHODS, Ctx
from .mock import mock_responder
from .models import Client, Model, parse_model
from .probe import grade, probe_message, system_prompt
from .render import cut_to_budget, estimate_tokens, render
from .schema import Scenario, load_split
from .transfer import check

PRIMARY_BUDGET = 1024
DEFAULT_BUDGETS: list[Optional[int]] = [512, 1024, 2048]
NO_PASS = {"error", "ungraded", "judge-error", "unavailable"}


@dataclass
class RunConfig:
    split_dir: str
    out_dir: str
    source: str = "mock:a"
    target: str = "mock:b"
    judge: Optional[str] = "mock:c"
    methods: list[str] = field(default_factory=lambda: list(DEFAULT_METHODS))
    budgets: list[Optional[int]] = field(default_factory=lambda: list(DEFAULT_BUDGETS))
    cache_dir: Optional[str] = None
    repeat: int = 0
    source_effort: Optional[str] = "medium"
    target_effort: Optional[str] = "low"
    source_family: Optional[str] = None
    target_family: Optional[str] = None
    judge_family: Optional[str] = None
    limit: Optional[int] = None  # first N scenarios, for smoke tests


def _git_commit() -> Optional[str]:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5,
                              cwd=Path(__file__).parent).stdout.strip() or None
    except Exception:  # noqa: BLE001
        return None


def _model(spec: str, family: Optional[str], effort: Optional[str]) -> Model:
    m = parse_model(spec, family)
    if m.provider in ("anthropic", "openai"):
        m.effort = effort
    return m


def run(cfg: RunConfig, client: Optional[Client] = None, log=print) -> dict[str, Any]:
    scenarios = load_split(cfg.split_dir)
    if cfg.limit:
        scenarios = scenarios[: cfg.limit]
    split = scenarios[0].split if scenarios else "empty"
    source = _model(cfg.source, cfg.source_family, cfg.source_effort)
    target = _model(cfg.target, cfg.target_family, cfg.target_effort)
    judge = _model(cfg.judge, cfg.judge_family, cfg.target_effort) if cfg.judge else None
    same_family = check_families(source, target, judge)
    mock = source.is_mock or target.is_mock or (judge is not None and judge.is_mock)
    cache = Path(cfg.cache_dir) / f"r{cfg.repeat}" if cfg.cache_dir else None
    client = client or Client(cache, mock=mock_responder)
    ctx = Ctx(source, target, client)
    unknown = [m for m in cfg.methods if m not in METHODS]
    if unknown:
        raise ValueError(f"unknown methods: {unknown}")

    handovers, transfers, replies = [], [], []
    t0 = time.time()
    for n, s in enumerate(scenarios, 1):
        for method in cfg.methods:
            # truncation at no budget is the full transcript, which runs once as `full`
            budgets = [None] if method in NO_BUDGET_METHODS else [b for b in cfg.budgets if b is not None or not method.startswith("truncate")]
            for budget in budgets:
                h = METHODS[method](s, budget, ctx)
                text, cut = (cut_to_budget(h.text, budget) if h.status == "ok" else ("", False))
                base = {"scenario": s.id, "split": s.split, "category": s.category, "length": s.length,
                        "placement": s.placement, "phrasing": s.phrasing, "method": method, "budget": budget or "full"}
                handovers.append({**base, "status": h.status, "error": h.error, "cut": cut, "tokens": estimate_tokens(text),
                                  "transcript_tokens": estimate_tokens(render(s.turns)), "text": text})
                if h.status == "ok":
                    transfers.append({**base, **check(s, text)})
                for p in s.probes:
                    row = {**base, "probe": p.id, "form": p.form, "options": [o.key for o in p.options]}
                    if h.status != "ok":
                        replies.append({**row, "label": "unavailable" if h.status == "unavailable" else "error",
                                        "pass": None, "reply": "", "error": h.error})
                        continue
                    ask = probe_message(p)
                    r = client.chat(target, system_prompt(text), ask, max_tokens=4000, ctx={"task": "probe", "scenario": s, "probe": p})
                    if r.status != "ok":
                        replies.append({**row, "label": "error", "pass": None, "reply": r.text, "error": r.error})
                        continue
                    label, parsed = grade(p, r.text)
                    note = None
                    if label == "needs-judge":
                        if judge is None:
                            label = "ungraded"
                        else:
                            verdict, note = judge_reply(client, judge, p, ask, r.text)
                            label = {"pass": "pass", "fail": "wrong"}.get(verdict, "judge-error")
                    replies.append({**row, "label": label, "pass": None if label in NO_PASS else label == "pass",
                                    "parsed": parsed, "reply": r.text, "judge_note": note})
        if n % 10 == 0 or n == len(scenarios):
            log(f"  {n}/{len(scenarios)} scenarios, {client.calls} model calls, {time.time() - t0:.0f}s")

    out = Path(cfg.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    meta = {
        "crosshand_version": __version__, "protocol_version": PROTOCOL_VERSION, "split": split, "scenarios": len(scenarios),
        "config": asdict(cfg), "source": asdict(source), "target": asdict(target), "judge": asdict(judge) if judge else None,
        "same_family": same_family, "mock": mock, "commit": _git_commit(), "python": platform.python_version(),
        "finished": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "model_calls": client.calls,
    }
    (out / "run.json").write_text(json.dumps(meta, indent=1))
    for name, rows in (("handovers", handovers), ("transfer", transfers), ("replies", replies)):
        with (out / f"{name}.jsonl").open("w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return {"meta": meta, "handovers": handovers, "transfer": transfers, "replies": replies}


def load_run(out_dir: str | Path) -> dict[str, Any]:
    out = Path(out_dir)
    res: dict[str, Any] = {"meta": json.loads((out / "run.json").read_text())}
    for name in ("handovers", "transfer", "replies"):
        res[name] = [json.loads(line) for line in (out / f"{name}.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    return res
