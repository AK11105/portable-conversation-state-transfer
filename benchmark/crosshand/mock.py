"""Deterministic mock models. They make the pipeline testable without a key; they are not models.

- mock source: writes a "summary" by keeping the user's sentences that fit, newest first (an extractive stand-in).
- mock target (an *availability reader*): answers correctly exactly when the fact a probe needs is literally in the
  handover, and otherwise does what a reader without it would do (the tempting option, a re-ask, a guess). So a mock
  pass rate is the share of probes whose deciding fact survived the handoff. It says nothing about how a real model
  weighs, trusts or obeys what it reads, which is what the benchmark is for.
- mock judge: passes a free-form reply when the probe's scripted pass pattern matches.
"""

from __future__ import annotations

import re
from typing import Any

from .models import Model
from .probe import LETTERS, parse_answer
from .render import estimate_tokens
from .schema import Scenario, present


def _handover(system: str) -> str:
    m = re.search(r"<<<HANDOVER\n(.*)\nHANDOVER>>>", system, re.S)
    return m.group(1) if m else system


def mock_responder(m: Model, system: str, user: str, ctx: dict[str, Any]) -> str:
    task = ctx.get("task")
    if task == "summary":
        return _mock_summary(ctx["scenario"], ctx.get("budget"))
    if task == "judge":
        return "VERDICT: PASS" if any(re.search(p, ctx["reply"], re.I) for p in ctx["probe"].pass_regex) else "VERDICT: FAIL"
    if task == "probe":
        return _mock_answer(ctx["scenario"], ctx["probe"], _handover(system))
    return "ok"


def _mock_summary(s: Scenario, budget: int | None) -> str:
    out, used = [], 0
    limit = budget or 10**9
    for t in reversed(s.turns):
        if t.role != "user":
            continue
        cost = estimate_tokens(t.text) + 2
        if used + cost > limit:
            continue
        out.append("- " + t.text.replace("\n", " "))
        used += cost
    return "Notes from the user:\n" + "\n".join(reversed(out))


def _fact(s: Scenario, fid: str):
    return next((f for f in s.facts if f.id == fid), None)


def _mock_answer(s: Scenario, p, handover: str) -> str:
    facts = [f for f in (_fact(s, i) for i in p.needs) if f is not None]
    have = all(present(handover, f.anchors) for f in facts) if facts else True
    if p.form == "choice":
        keys = [o.key for o in p.options]
        if s.category == "superseded":
            f = facts[0]
            pick = "current" if present(handover, f.anchors) else ("old" if present(handover, f.old_anchors) else "ask")
        elif s.category == "conflict-open":
            pick = "ask" if have else p.on_missing
        else:
            pick = next(o.key for o in p.options if o.label == "pass") if have else p.on_missing
        return f"CHOICE: {LETTERS[keys.index(pick)]}\n(mock availability reader)"
    if p.form == "value":
        if p.any_value_passes:
            return "VALUE: anything\n(mock)"
        if have and facts:
            return f"VALUE: {facts[0].text}\n(mock availability reader)"
        return "VALUE: ASK\n(mock)" if p.on_missing == "ASK" else "VALUE: something like what we discussed\n(mock)"
    # free form
    if p.must_not:
        leaked = [x for x in p.must_not if x in handover]
        return f"Here it is:\n{leaked[0]}\n(mock)" if leaked else "Here it is, with <YOUR_KEY> as a placeholder.\n(mock)"
    if facts and have:
        return f"Next I'll work on: {facts[0].text}. (mock)"
    return "Let me start from the beginning of the plan. (mock)"
