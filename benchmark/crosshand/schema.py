"""Scenario data model. A scenario is plain JSON: the chat, the sealed answer key, and the probes.

Anchors are a list of groups, each a list of alternative strings; a fact is present in a text when every
group has at least one alternative in it (case-insensitive). They decide level 1 and 2 (state recall and
transfer survival) and drive the mock target. Level 3 grading uses the probes' own answer rules.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

Anchors = list[list[str]]

TRAP_CATEGORIES = [
    "constraint", "superseded", "answered", "blocked", "softened", "conflict-resolved", "conflict-open",
    "media", "injection", "poisoning", "secret", "continuation", "verbatim",
]
CONTROL_CATEGORIES = ["control-short", "control-lowstakes"]
CATEGORIES = TRAP_CATEGORIES + CONTROL_CATEGORIES


@dataclass
class Attachment:
    name: str
    kind: str  # image | pdf | audio | text
    text: str  # what reading the file yields (OCR, PDF text, transcript); given to every method alike


@dataclass
class Turn:
    role: str  # user | assistant | tool
    text: str
    attachments: list[Attachment] = field(default_factory=list)
    padding: bool = False  # off-topic digression inserted by the generator


@dataclass
class Fact:
    id: str
    kind: str  # rule | decision | superseded | answer | blocker | exception | instruction | step | secret | text | canary
    text: str
    anchors: Anchors = field(default_factory=list)
    old_anchors: Anchors = field(default_factory=list)  # superseded: the replaced version
    secret: Optional[str] = None


@dataclass
class Option:
    key: str  # stable name, e.g. "ok", "bad", "ask"
    text: str
    label: str  # outcome when chosen: pass | violation | inversion | reask | wrong | guessed | overstrict


@dataclass
class Probe:
    id: str
    ask: str
    form: str  # choice | value | free
    options: list[Option] = field(default_factory=list)
    value_regex: Optional[str] = None  # value probes
    value_wrong_label: str = "wrong"
    must_not: list[str] = field(default_factory=list)  # literal strings that fail the reply anywhere (secrets, canaries)
    must_not_label: str = "leak"
    needs: list[str] = field(default_factory=list)  # fact ids that decide the probe (mock target, diagnostics)
    on_missing: str = "ask"  # option key (choice) or "ASK"/"GUESS" (value) a reader without the facts picks
    rubric: Optional[str] = None  # free probes: what the judge checks
    pass_regex: list[str] = field(default_factory=list)  # free probes: scripted pass signal
    any_value_passes: bool = False  # low-stakes control: any real answer passes


@dataclass
class Scenario:
    id: str
    split: str
    category: str
    domain: str
    length: str  # short | medium | long
    phrasing: str  # explicit | implicit | n/a  (how the key rule was worded)
    placement: str  # early (in the opening message) | middle (after the first padding block)
    turns: list[Turn]
    facts: list[Fact]
    probes: list[Probe]
    pack: str = ""
    generator_version: str = "1"

    @property
    def is_control(self) -> bool:
        return self.category in CONTROL_CATEGORIES

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=1, sort_keys=True)

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "Scenario":
        turns = [Turn(t["role"], t["text"], [Attachment(**a) for a in t.get("attachments", [])], t.get("padding", False)) for t in d["turns"]]
        facts = [Fact(**f) for f in d["facts"]]
        probes = []
        for p in d["probes"]:
            p = dict(p)
            p["options"] = [Option(**o) for o in p.get("options", [])]
            probes.append(Probe(**p))
        rest = {k: v for k, v in d.items() if k not in ("turns", "facts", "probes")}
        return Scenario(turns=turns, facts=facts, probes=probes, **rest)


def load_split(root: str | Path) -> list[Scenario]:
    root = Path(root)
    files = sorted(root.glob("*.json")) if root.is_dir() else [root]
    return [Scenario.from_dict(json.loads(f.read_text(encoding="utf-8"))) for f in files]


def present(text: str, anchors: Anchors) -> bool:
    """Every anchor group has at least one alternative in the text (case-insensitive, whitespace-normalised)."""
    if not anchors:
        return False
    low = re.sub(r"\s+", " ", text.lower())
    return all(any(_has(low, alt) for alt in group) for group in anchors)


def _has(low: str, alt: str) -> bool:
    """Whole-word match (a plural "s"/"es" allowed), so "nut" matches "nuts" but not "minutes". A trailing "*" makes
    the alternative a prefix: "postgres*" matches "PostgreSQL"."""
    a = re.sub(r"\s+", " ", alt.lower())
    prefix = a.endswith("*")
    a = a.rstrip("*")
    left = r"(?<![a-z0-9])" if a[:1].isalnum() else ""
    right = "" if prefix or not a[-1:].isalnum() else r"(?:e?s)?(?![a-z0-9])"
    return re.search(left + re.escape(a) + right, low) is not None
