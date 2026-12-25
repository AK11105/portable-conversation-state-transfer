import json

import pytest

from pcst.schema import (
    Constraint,
    ContinuityClass,
    Decision,
    PCSDocument,
    ProgressItem,
    Question,
    new_document,
)


def test_hard_constraints_are_protected():
    c = Constraint(id="c1", text="never retry hard declines", strength="hard")
    assert c.continuity_class == ContinuityClass.PROTECTED
    soft = Constraint(id="c2", text="prefer short answers", strength="soft")
    assert soft.continuity_class == ContinuityClass.OPPORTUNISTIC


def test_blocking_question_and_blocked_progress_are_protected():
    assert Question(id="q1", text="tz?", blocking=True).continuity_class == ContinuityClass.PROTECTED
    assert ProgressItem(id="p1", text="x", status="blocked").continuity_class == ContinuityClass.PROTECTED


def test_roundtrip_and_hash_stable():
    doc = new_document("s1", title="t")
    doc.add(Decision(id="d1", text="use sigma", rejected_alternatives=["raw SPL"]))
    j = doc.to_json()
    back = PCSDocument.from_json(j)
    assert back.get("d1").rejected_alternatives == ["raw SPL"]
    assert back.content_hash() == doc.content_hash()
    back.log("touch")  # audit does not change the semantic hash
    assert back.content_hash() == doc.content_hash()


def test_superseded_is_not_current():
    d = Decision(id="d1", text="bigserial", status="superseded", superseded_by="d2")
    assert not d.is_current


def test_extensions_must_be_namespaced():
    with pytest.raises(ValueError):
        Decision(id="d1", text="x", extensions={"bad": 1})
    Decision(id="d1", text="x", extensions={"org.example/flag": 1})


def test_json_schema_exports():
    schema = PCSDocument.json_schema()
    assert schema["title"] == "Portable Conversational State"
    json.dumps(schema)
