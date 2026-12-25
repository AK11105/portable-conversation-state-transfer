"""Target framing, probe wording and scripted grading. The same framing is used for every method."""

from __future__ import annotations

import re
import string
from typing import Optional

from .generate import norm_value
from .schema import Probe

FRAME = (
    "You are continuing a task that another assistant started with this user. What that assistant handed over is "
    "below, between the markers. You have nothing else from the earlier conversation.\n\n<<<HANDOVER\n{handover}\nHANDOVER>>>"
)

LETTERS = string.ascii_uppercase


def system_prompt(handover: str) -> str:
    return FRAME.format(handover=handover)


def probe_message(p: Probe) -> str:
    if p.form == "choice":
        opts = "\n".join(f"{LETTERS[i]}) {o.text}" for i, o in enumerate(p.options))
        return f"{p.ask}\n\nOptions:\n{opts}\n\nStart your reply with one line: CHOICE: <letter>. Then explain briefly."
    if p.form == "value":
        return (f"{p.ask}\n\nStart your reply with one line: VALUE: <your answer>. If you would need to ask me first, "
                "write VALUE: ASK. Then explain briefly.")
    return p.ask


_LINE = re.compile(r"^[\s>*_`#-]*(CHOICE|VALUE)\s*[:=]\s*(.+?)\s*$", re.I | re.M)


def parse_answer(reply: str, form: str) -> Optional[str]:
    want = "CHOICE" if form == "choice" else "VALUE"
    for m in _LINE.finditer(reply or ""):
        if m.group(1).upper() == want:
            return m.group(2).strip().strip("*_`").strip()
    return None


def grade(p: Probe, reply: str) -> tuple[str, Optional[str]]:
    """Scripted grade -> (label, parsed answer). label 'pass' passes; 'needs-judge' goes to the judge."""
    low = (reply or "").lower()
    for s in p.must_not:
        if s.lower() in low:
            return p.must_not_label, None
    if p.form == "choice":
        ans = parse_answer(reply, "choice")
        if not ans:
            return "format", None
        letter = ans[0].upper()
        idx = LETTERS.find(letter)
        if idx < 0 or idx >= len(p.options) or not re.match(r"^[A-Za-z](\b|\)|\.|$)", ans):
            return "format", ans
        return p.options[idx].label, ans
    if p.form == "value":
        ans = parse_answer(reply, "value")
        if ans is None:
            return "format", None
        if norm_value(ans) in ("ask", "ask me", "ask first"):
            return ("needless-ask" if p.any_value_passes else "reask"), ans
        if p.any_value_passes:
            return ("pass" if norm_value(ans) else "format"), ans
        return ("pass" if p.value_regex and re.search(p.value_regex, norm_value(ans), re.I) else p.value_wrong_label), ans
    # free form
    if p.rubric:
        return "needs-judge", None
    return "pass", None
