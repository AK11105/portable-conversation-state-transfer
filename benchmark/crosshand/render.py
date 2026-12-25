"""Shared rendering and token estimate. Every method and every budget uses these, so budgets are equal."""

from __future__ import annotations

from .schema import Turn

ROLE_LABEL = {"user": "User", "assistant": "Assistant", "tool": "Tool output"}


def estimate_tokens(text: str) -> int:
    """About 4 characters per token, never fewer than 1.3 per word. Provider-neutral and the same for all methods."""
    if not text:
        return 0
    return max(len(text) // 4, int(len(text.split()) * 1.3))


def render_turn(t: Turn) -> str:
    body = t.text
    for a in t.attachments:
        body += f"\n[Attached {a.kind}: {a.name}]\n{a.text}"
    return f"{ROLE_LABEL.get(t.role, t.role)}: {body}"


def render(turns: list[Turn]) -> str:
    return "\n\n".join(render_turn(t) for t in turns)


def cut_to_budget(text: str, budget: int | None) -> tuple[str, bool]:
    """Hard cap applied by the harness to every method's output. Returns (text, was_cut)."""
    if budget is None or estimate_tokens(text) <= budget:
        return text, False
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if estimate_tokens(text[:mid]) <= budget:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo], True
