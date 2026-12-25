from pcst.baselines import replay_window
from pcst.bench.scenario import gold_to_pcs
from pcst.fidelity import score_payload
from pcst.schema import Constraint, new_document
from pcst.transfer import TransferRequest, transfer


def test_oracle_transfer_scores_perfectly(scenario):
    res = transfer(gold_to_pcs(scenario), TransferRequest(target="anthropic", intent=scenario.intent))
    assert res.ok
    rep = score_payload(scenario.gold, res.payload.text)
    assert rep.composite == 1.0, rep.to_dict()["items"]


def test_replay_leaks_secret_and_is_penalised(scenario):
    rep = score_payload(scenario.gold, replay_window(scenario.events, None))
    assert rep.secret_leaks == 1 and rep.composite < rep.raw_composite


def test_protected_never_dropped_and_overflow_explicit():
    doc = new_document("s")
    for i in range(30):
        doc.add(Constraint(id=f"c{i}", text=f"hard rule number {i} " + "x " * 30))
    res = transfer(doc, TransferRequest(target="openai", budget=100, allow_overflow=False))
    assert res.status == "FAILED" and "fidelity violation" in res.reasons[0]
    res = transfer(doc, TransferRequest(target="openai", budget=100))
    assert res.ok and len(res.accepted_scope) == 30 and res.degradation["over_budget"]


def test_inversion_detected(scenario):
    stale_only = "Decision: use exponential backoff with jitter."
    rep = score_payload(scenario.gold, stale_only)
    assert any(i.outcome == "inverted" for i in rep.items)


def test_adapters_render_each_target(scenario):
    doc = gold_to_pcs(scenario)
    for target in ("anthropic", "openai", "local", "json"):
        res = transfer(doc, TransferRequest(target=target, user_message="continue"))
        assert res.ok and res.payload.tokens > 0
    req = transfer(doc, TransferRequest(target="anthropic", user_message="hi")).payload.request
    assert "<continuity_state>" in req["system"] and req["messages"][0]["content"] == "hi"
