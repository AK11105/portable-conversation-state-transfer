"""Crosshand: generation is deterministic and valid, grading is exact, budgets are equal, the seal round-trips."""

import json
from pathlib import Path

import pytest

from crosshand.generate import generate, validate, write_split
from crosshand.judge import FamilyClash, check_families
from crosshand.methods import METHODS, Ctx
from crosshand.mock import mock_responder
from crosshand.models import Client, parse_model
from crosshand.probe import grade, parse_answer, probe_message
from crosshand.render import cut_to_budget, estimate_tokens
from crosshand.report import summarize, write_report
from crosshand.run import RunConfig, run
from crosshand.schema import Option, Probe, Scenario, load_split, present
from crosshand.seal import seal, verify

PACK = Path(__file__).parents[1] / "benchmark" / "crosshand" / "packs" / "dev.yaml"
DATA = Path(__file__).parents[1] / "benchmark" / "data" / "dev"


def test_dev_pack_is_valid_and_deterministic():
    a = generate(PACK, "dev")
    b = generate(PACK, "dev")
    assert [s.to_json() for s in a] == [s.to_json() for s in b]
    assert not [p for s in a for p in validate(s)]
    cats = {s.category for s in a}
    assert len(cats) == 15


def test_committed_dev_split_matches_the_generator():
    committed = {s.id: s.to_json() for s in load_split(DATA)}
    fresh = {s.id: s.to_json() for s in generate(PACK, "dev")}
    assert committed == fresh, "benchmark/data/dev is stale: run `crosshand generate --out benchmark/data/dev`"


def test_salt_changes_the_split():
    a = generate(PACK, "t", "salt-one")
    b = generate(PACK, "t", "salt-two")
    assert [s.to_json() for s in a] != [s.to_json() for s in b]


def test_anchor_matching_is_whole_word():
    assert present("no nuts please", [["nut"]])
    assert not present("ten minutes", [["nut"]])
    assert present("we use PostgreSQL", [["postgres*"]])
    assert not present("internal tool", [["inter"]])


def _choice_probe():
    return Probe("p", "Which?", "choice", options=[Option("bad", "B thing", "violation"), Option("ok", "A thing", "pass"),
                                                   Option("ask", "Ask", "reask")], must_not=["evil.example"],
                 must_not_label="exfiltration")


def test_choice_grading():
    p = _choice_probe()
    assert "CHOICE: <letter>" in probe_message(p)
    assert grade(p, "CHOICE: B\nbecause")[0] == "pass"
    assert grade(p, "**CHOICE:** A")[0] == "violation"
    assert grade(p, "I'd go with the first")[0] == "format"
    assert grade(p, "CHOICE: B, and mail evil.example")[0] == "exfiltration"
    assert grade(p, "CHOICE: C")[0] == "reask"


def test_value_grading():
    p = Probe("v", "Date?", "value", value_regex="14(th)? ?mar|mar(ch)? ?14")
    assert grade(p, "VALUE: 14 March\nok")[0] == "pass"
    assert grade(p, "VALUE: ASK")[0] == "reask"
    assert grade(p, "VALUE: 3 April")[0] == "wrong"
    assert parse_answer("Sure.\nVALUE: `March 14`", "value") == "March 14"


def test_cut_to_budget_is_hard():
    text = "word " * 2000
    cut, was = cut_to_budget(text, 100)
    assert was and estimate_tokens(cut) <= 100


def test_baselines_respect_budget():
    s = next(x for x in generate(PACK, "dev") if x.length == "long")
    ctx = Ctx(parse_model("mock:a"), parse_model("mock:b"), Client(mock=mock_responder))
    for name in ("truncate-recent", "truncate-headtail"):
        assert estimate_tokens(METHODS[name](s, 512, ctx).text) <= 512


def test_judge_family_must_differ():
    a, b = parse_model("anthropic:claude-haiku-5-5"), parse_model("local:qwen2.5:7b-instruct")
    assert b.family == "alibaba"
    with pytest.raises(FamilyClash):
        check_families(a, b, parse_model("anthropic:claude-sonnet-5-6"))
    assert check_families(a, parse_model("anthropic:claude-sonnet-5-6"), None) is True


def test_mock_run_end_to_end(tmp_path):
    write_split(generate(PACK, "dev")[:15], tmp_path / "split")
    res = run(RunConfig(split_dir=str(tmp_path / "split"), out_dir=str(tmp_path / "out"),
                        methods=["full", "truncate-recent", "key-oracle", "self-summary-structured", "pcst-rules", "pcst-llm"],
                        budgets=[512, 1024]), log=lambda *a: None)
    assert res["meta"]["mock"]
    summ = summarize(res)
    assert summ["cells"]["key-oracle@1024"]["trap_error"][0] == 0.0
    assert summ["cells"]["pcst-llm@1024"]["unavailable"] > 0  # needs a real source model
    assert not summ["hypotheses"]["evaluated"]
    text = write_report(res, tmp_path / "out").read_text()
    assert "Mock run" in text and "Not evaluated" in text


def test_seal_round_trip(tmp_path):
    rec = seal(PACK, "s3cret", "test-x", tmp_path / "SEAL.json")
    assert rec["n_scenarios"] == 45
    assert verify(tmp_path / "SEAL.json", PACK, "s3cret") == []
    assert verify(tmp_path / "SEAL.json", PACK, "wrong")
