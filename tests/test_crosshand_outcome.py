"""Crosshand outcome track: the checkers must be trustworthy before any model runs."""

from pathlib import Path

import pytest

pytest.importorskip("crosshand")
from crosshand import outcome as O  # noqa: E402

PACKS = Path(__file__).parents[1] / "benchmark/crosshand/packs"


@pytest.mark.parametrize("name", ["outcome-dev-v1.yaml", "outcome-holdout-v1.yaml"])
def test_checkers_pass_references_and_catch_decoys(name):
    assert O.validate(O.load_pack(PACKS / name)) == []


def test_code_checks_reject_ruled_out_tools_and_wrong_answers():
    task = next(t for t in O.load_pack(PACKS / "outcome-dev-v1.yaml")["tasks"] if t["id"] == "bill")
    r = O.check(task, "```python\ndef split_bill(t, p, tip):\n    return [t / p] * p\n```")
    assert not r["success"] and not r["requirements"]["no_float"]
    assert not O.check(task, "no code here")["success"]


def test_plan_checks_need_a_json_object():
    task = next(t for t in O.load_pack(PACKS / "outcome-dev-v1.yaml")["tasks"] if t["id"] == "offsite")
    assert not O.check(task, "Sure! The plan is to go in June.")["success"]
    assert O.check(task, "Here you go:\n```json\n" + task["reference"] + "\n```")["success"]


def test_cost_arithmetic():
    c = O.cost_table(chat_tokens=20000, handover_tokens=3000, ask_tokens=30, out_tokens=300, model="claude-sonnet-5-6")
    assert c["A_cold"] == pytest.approx((20030 * 2 + 300 * 10) / 1e6)
    assert c["A_warm"] < c["B"] < c["A_cold"]
