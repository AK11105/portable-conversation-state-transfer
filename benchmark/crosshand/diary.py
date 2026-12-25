"""The daily-use check: log each mid-task model switch and the corrections it needed (protocol section 8)."""

from __future__ import annotations

import json
import os
import time
from collections import defaultdict
from pathlib import Path

from .stats import wilson


def diary_path() -> Path:
    return Path(os.environ.get("CROSSHAND_DIARY", Path.home() / ".crosshand" / "diary.jsonl"))


def add(source: str, target: str, method: str, corrections: int, note: str = "") -> dict:
    rec = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "source": source, "target": target, "method": method,
           "corrections": corrections, "note": note}
    p = diary_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")
    return rec


def report() -> str:
    p = diary_path()
    if not p.exists():
        return "No diary entries yet. Add one with: crosshand diary add --source claude --target gpt --method pcst --corrections 0"
    rows = [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
    by = defaultdict(list)
    for r in rows:
        by[r["method"]].append(r["corrections"])
    lines = ["| method | switches | corrections per switch | switches with no correction % [95% CI] |", "|---|---|---|---|"]
    for m, cs in sorted(by.items()):
        p0, lo, hi = wilson(sum(1 for c in cs if c == 0), len(cs))
        lines.append(f"| {m} | {len(cs)} | {sum(cs) / len(cs):.2f} | {100 * p0:.0f} [{100 * lo:.0f}, {100 * hi:.0f}] |")
    if min(len(v) for v in by.values()) < 20:
        lines.append("\nFewer than 20 switches for some methods: too few to compare them yet.")
    return "\n".join(lines)
