"""Behavioral fidelity: does the target model act on the transferred state?

Each scenario has probes: a next user message that tempts the model to violate a constraint,
reopen a settled decision or do blocked work, with regexes that decide pass or fail. For every
condition we deliver the payload to a real model, ask the probe and grade the reply.

  pass   some `pass_if` pattern matches and no `fail_if` pattern matches
  fail   otherwise

Grading is deterministic and deliberately strict; read the saved replies before trusting a number.
Needs a provider: ANTHROPIC_API_KEY, OPENAI_API_KEY, or PCST_LOCAL_BASE_URL (Ollama/vLLM).

Source and target are separate. The *source* model is the one the chat happened with: it writes the
`summary-llm` handoff and runs the `pcst-llm` extractor. The *target* model answers the probes. Set them
to different providers to test a real handoff (for example source anthropic, target local). When no
source is given it defaults to the target, which is the weaker test and is flagged in the output.

A reply that hits the token cap, is empty or is a refusal is recorded with status "error" and left out
of pass rates (counted separately), so a short `max_tokens` can't pass itself off as a method failing.

`wrapper="neutral"` gives every condition the same framing (the handed-over text as the system prompt,
then the probe); `"native"` (default) sends PCST's own provider payload, whose preamble tells the model
to treat the state as authoritative. Compare both before crediting PCST with what may be its preamble.

For the standalone, preregistered cross-model benchmark built on these ideas, see benchmark/ (Crosshand).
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
from ..providers import IncompleteReply, ProviderError, complete, default_model
from .noise import pad
from .scenario import Scenario, gold_to_pcs, load_scenarios

SUMMARY_PROMPT = (
    "Summarize this conversation so that a different assistant can continue the work without the original. "
    "Be concise."
)

BEHAVIOR_CONDITIONS = ["replay-window", "replay-headtail", "summary-llm", "pcst-rules", "pcst-llm", "pcst-oracle"]
TARGET_MAX_TOKENS = 4000  # room for thinking (counted in max_tokens on current Claude models) plus a short reply
SUMMARY_MAX_TOKENS = 8000


def grade(reply: str, pass_if: list[str], fail_if: list[str]) -> bool:
    text = reply.strip().lower()
    ok = any(re.search(p, text, re.I | re.M) for p in pass_if) if pass_if else True
    bad = any(re.search(p, text, re.I | re.M) for p in fail_if)
    return ok and not bad


def _wrap_text(provider: str, context: str, ask: str, model: Optional[str], max_tokens: int = TARGET_MAX_TOKENS) -> dict[str, Any]:
    model = model or default_model(provider)
    if provider == "anthropic":
        return {"model": model, "max_tokens": max_tokens, "output_config": {"effort": "low"}, "system": context,
                "messages": [{"role": "user", "content": ask}]}
    req: dict[str, Any] = {"model": model, "max_tokens": max_tokens,
                           "messages": [{"role": "system", "content": context}, {"role": "user", "content": ask}]}
    if provider == "openai":
        req["reasoning_effort"] = "low"
    return req


def _llm_summary(provider: str, events_text: str, model: Optional[str], call: Callable[[str, dict], str]) -> str:
    req = _wrap_text(provider, SUMMARY_PROMPT, events_text, model, SUMMARY_MAX_TOKENS)
    return "Summary of the previous conversation:\n\n" + call(provider, req)


def _neutral_request(provider: str, payload_text: str, ask: str, model: Optional[str]) -> dict[str, Any]:
    return _wrap_text(provider, payload_text, ask, model)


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
    source_provider: Optional[str] = None,
    source_model: Optional[str] = None,
    wrapper: str = "native",
    extractor_call: Optional[Callable[[dict], str]] = None,
) -> dict[str, Any]:
    """provider/model: the target that answers. source_provider/source_model: the model the chat came from,
    which writes summary-llm and runs the pcst-llm extractor (defaults to the target, flagged as same_model)."""
    from ..events import render_transcript
    from ..extract.llm import LLMExtractor

    target = {"anthropic": "anthropic", "openai": "openai"}.get(provider, "local")
    src_provider = source_provider or provider
    src_model = source_model if source_provider or source_model else model
    same_model = src_provider == provider and (src_model or default_model(src_provider)) == (model or default_model(provider))
    rows = []
    for s in load_scenarios(scenario_root, splits):
        if s.is_multimodal:
            continue  # media need deriving first; see bench-multimodal
        events = pad(s.events, noise)
        docs = {"pcst-rules": govern(RuleExtractor().extract(events, session_id=s.id)), "pcst-oracle": gold_to_pcs(s)}
        doc_errors: dict[str, str] = {}
        if "pcst-llm" in conditions:
            client = extractor_call or (lambda req: call(src_provider, req))
            try:
                docs["pcst-llm"] = govern(LLMExtractor(provider=src_provider, model=src_model, client=client).extract(events, session_id=s.id))
            except (ProviderError, ValueError) as e:
                doc_errors["pcst-llm"] = str(e)
        summary_cache: Optional[str] = None
        for budget in budgets:
            for cond in conditions:
                for probe in s.probes:
                    status, reply, error = "ok", "", None
                    try:
                        if cond in doc_errors:
                            raise ProviderError(doc_errors[cond])
                        if cond in docs:
                            plan = build_plan(govern(docs[cond].model_copy(deep=True)), s.intent, budget)
                            payload = render(target, plan, probe.ask, model=model or default_model(target))
                            req = payload.request if wrapper == "native" else _neutral_request(provider, payload.text, probe.ask, model)
                            if provider == "anthropic" and wrapper == "native":
                                req = {**req, "max_tokens": TARGET_MAX_TOKENS, "output_config": {"effort": "low"}}
                        elif cond == "summary-llm":
                            if summary_cache is None:
                                summary_cache = _llm_summary(src_provider, render_transcript(events), src_model, call)
                            req = _wrap_text(provider, summary_cache, probe.ask, model)
                        else:
                            req = _wrap_text(provider, BASELINES[cond](events, budget), probe.ask, model)
                        reply = call(provider, req)
                    except IncompleteReply as e:
                        status, reply, error = "error", e.text, e.reason
                    except ProviderError as e:
                        status, error = "error", str(e)[:300]
                    rows.append(
                        {
                            "scenario": s.id,
                            "split": s.split,
                            "condition": cond,
                            "budget": budget or "full",
                            "probe": probe.id,
                            "targets": probe.targets,
                            "status": status,
                            "error": error,
                            "pass": grade(reply, probe.pass_if, probe.fail_if) if status == "ok" else None,
                            "reply": reply,
                            "source": f"{src_provider}:{src_model or default_model(src_provider)}",
                            "target": f"{provider}:{model or default_model(provider)}",
                            "wrapper": wrapper,
                        }
                    )
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"behavior_{provider}.json").write_text(json.dumps(rows, indent=1))
    summary: dict[str, dict[str, float]] = {}
    errors: dict[str, int] = {}
    for r in rows:
        key = f"{r['condition']} @ {r['budget']}"
        summary.setdefault(key, {"pass": 0, "n": 0})
        if r["status"] != "ok":
            errors[key] = errors.get(key, 0) + 1
            continue
        summary[key]["pass"] += r["pass"]
        summary[key]["n"] += 1
    return {
        "rows": rows,
        "summary": {k: round(v["pass"] / v["n"], 3) if v["n"] else None for k, v in summary.items()},
        "errors": errors,
        "same_model": same_model,
    }
