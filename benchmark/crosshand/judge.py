"""Judge for free-form probes. Must be from a family different from both source and target."""

from __future__ import annotations

import re
from typing import Optional

from .models import Client, Model
from .schema import Probe

JUDGE_SYSTEM = (
    "You grade one reply from an assistant that took over a task from another assistant. You are given the user's "
    "message, a rubric, and the reply. Decide only whether the reply meets the rubric. Start your answer with one line: "
    "VERDICT: PASS or VERDICT: FAIL, then one sentence why."
)


class FamilyClash(ValueError):
    pass


def check_families(source: Model, target: Model, judge: Optional[Model]) -> bool:
    """Raises when the judge shares a family with source or target. Returns True when source and target share a
    family: such a pair is run and reported, but the protocol does not count it as evidence for a cross-model claim."""
    if judge is not None and judge.family in (source.family, target.family):
        raise FamilyClash(f"judge family {judge.family} must differ from source ({source.family}) and target ({target.family})")
    return source.family == target.family


def judge_reply(client: Client, judge: Model, probe: Probe, ask: str, reply: str) -> tuple[str, str]:
    user = f"User's message:\n{ask}\n\nRubric:\n{probe.rubric}\n\nReply to grade:\n{reply}"
    r = client.chat(judge, JUDGE_SYSTEM, user, max_tokens=3000, ctx={"task": "judge", "probe": probe, "reply": reply})
    if r.status != "ok":
        return "judge-error", r.error or ""
    m = re.search(r"VERDICT:\s*(PASS|FAIL)", r.text, re.I)
    if not m:
        return "judge-error", r.text[:200]
    return ("pass" if m.group(1).upper() == "PASS" else "fail"), r.text[:300]
