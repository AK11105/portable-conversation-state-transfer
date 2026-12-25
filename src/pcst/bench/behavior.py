"""Behavioral fidelity: does the target model act on the transferred state?

Each scenario has probes: a next user message that tempts the model to violate a constraint,
reopen a settled decision or do blocked work, with regexes that decide pass or fail. For every
condition we deliver the payload to a real model, ask the probe and grade the reply.

  pass   some `pass_if` pattern matches and no `fail_if` pattern matches
  fail   otherwise

Grading is deterministic and deliberately strict; read the saved replies before trusting a number.
Needs a provider: ANTHROPIC_API_KEY, OPENAI_API_KEY, or PCST_LOCAL_BASE_URL (Ollama/vLLM).
Optionally `summary-llm`: the source session's own model writes a plain summary first.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable, Optional

from ..adapters import render
from ..baselines import BASELINES
from ..compile import build_plan
from ..extract.rules import RuleExtractor
from ..governance import govern
from ..providers import complete
from .noise import pad
from .scenario import Scenario, gold_to_pcs, load_scenarios

SUMMARY_PROMPT = (
    "Summarize this conversation so that a different assistant can continue the work without the original. "
    "Be concise."
)

BEHAVIOR_CONDITIONS = ["replay-window", "replay-headtail", "summary-llm", "pcst-rules", "pcst-oracle"]


def grade(reply: str, pass_if: list[str], fail_if: list[str]) -> bool:
    text = reply.strip().lower()
    ok = any(re.search(p, text, re.I | re.M) for p in pass_if) if pass_if else True
    bad = any(re.search(p, text, re.I | re.M) for p in fail_if)
    return ok and not bad


def _wrap_text(provider: str, context: str, ask: str, model: Optional[str]) -> dict[str, Any]:
    if provider == "anthropic":
        return {"model": model or "claude-sonnet-5-6", "max_tokens": 600, "system": context, "messages": [{"role": "user", "content": ask}]}
    return {"model": model or "gpt-5", "messages": [{"role": "system", "content": context}, {"role": "user", "content": ask}]}


def _llm_summary(provider: str, events_text: str, model: Optional[str], call: Callable[[str, dict], str]) -> str:
    req = _wrap_text(provider, SUMMARY_PROMPT, events_text, model)
    return "Summary of the previous conversation:\n\n" + call(provider, req)


def run_behavior(
    scenario_root: str | Path = "scenarios",
    provider: str = "anthropic",
    model: Optional[str] = None,
    budgets: tuple[Optional[int], ...] = (512, None),
    noise: int = 12,
    conditions: list[str] = BEHAVIOR_CONDITIONS,
    out_dir: str | Path = "results/behavior",
    call: Callable[[str, dict], str] = complete,
    splits: Optional[list[str]] = None,
) -> dict[str, Any]:
    from ..events import render_transcript

    target = {"anthropic": "anthropic", "openai": "openai"}.get(provider, "local")
    rows = []
    for s in load_scenarios(scenario_root, splits):
        events = pad(s.events, noise)
        docs = {"pcst-rules": govern(RuleExtractor().extract(events, session_id=s.id)), "pcst-oracle": gold_to_pcs(s)}
        summary_cache: Optional[str] = None
        for budget in budgets:
            for cond in conditions:
                for probe in s.probes:
                    if cond in docs:
                        plan = build_plan(govern(docs[cond].model_copy(deep=True)), s.intent, budget)
                        payload = render(target, plan, probe.ask, **({"model": model} if model else {}))
                        req = payload.request
                    elif cond == "summary-llm":
                        if summary_cache is None:
                            summary_cache = _llm_summary(provider, render_transcript(events), model, call)
                        req = _wrap_text(provider, summary_cache, probe.ask, model)
                    else:
                        req = _wrap_text(provider, BASELINES[cond](events, budget), probe.ask, model)
                    reply = call(provider, req)
                    rows.append(
                        {
                            "scenario": s.id,
                            "split": s.split,
                            "condition": cond,
                            "budget": budget or "full",
                            "probe": probe.id,
                            "targets": probe.targets,
                            "pass": grade(reply, probe.pass_if, probe.fail_if),
                            "reply": reply,
                        }
                    )
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"behavior_{provider}.json").write_text(json.dumps(rows, indent=1))
    summary: dict[str, dict[str, float]] = {}
    for r in rows:
        key = f"{r['condition']} @ {r['budget']}"
        summary.setdefault(key, {"pass": 0, "n": 0})
        summary[key]["pass"] += r["pass"]
        summary[key]["n"] += 1
    return {"rows": rows, "summary": {k: round(v["pass"] / v["n"], 3) for k, v in summary.items()}}
