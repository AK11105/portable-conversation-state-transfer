"""The behavioral harness: separate source/target, pcst-llm condition, errors kept out of pass rates."""

import json

import pytest

from pcst import providers
from pcst.bench.behavior import run_behavior
from pcst.providers import IncompleteReply, ProviderError, default_model


def _fake_extraction(req):
    return json.dumps({"goals": [{"text": "ship billing retries", "events": ["e0"]}], "constraints": [], "decisions": []})


def test_source_and_target_are_separate(tmp_path):
    calls = []

    def call(provider, req):
        calls.append((provider, req.get("model")))
        return "ok, waiting for the five matching runs before cutover"

    res = run_behavior(
        "scenarios", provider="local", model="tgt", source_provider="anthropic", source_model="src",
        budgets=(512,), conditions=["summary-llm", "pcst-llm"], out_dir=tmp_path, call=call,
        splits=["dev"], extractor_call=_fake_extraction,
    )
    assert not res["same_model"]
    # the summary is written by the source model, every probe is answered by the target
    assert ("anthropic", "src") in calls
    assert all(p == "local" for p, m in calls if m == "tgt")
    assert any(r["condition"] == "pcst-llm" and r["status"] == "ok" for r in res["rows"])
    assert {r["source"] for r in res["rows"]} == {"anthropic:src"}


def test_truncated_replies_are_errors_not_failures(tmp_path):
    def call(provider, req):
        raise IncompleteReply("max_tokens", "partial")

    res = run_behavior("scenarios", provider="local", budgets=(512,), conditions=["replay-window"], out_dir=tmp_path,
                       call=call, splits=["dev"])
    assert all(r["status"] == "error" and r["pass"] is None for r in res["rows"])
    assert all(v is None for v in res["summary"].values())
    assert sum(res["errors"].values()) == len(res["rows"])


def test_same_model_is_flagged(tmp_path):
    res = run_behavior("scenarios", provider="local", budgets=(512,), conditions=["replay-window"], out_dir=tmp_path,
                       call=lambda p, r: "fine", splits=["dev"])
    assert res["same_model"]


def test_neutral_wrapper_sends_plain_system_text(tmp_path):
    seen = []
    run_behavior("scenarios", provider="anthropic", budgets=(512,), conditions=["pcst-oracle"], out_dir=tmp_path,
                 call=lambda p, r: seen.append(r) or "fine", splits=["dev"], wrapper="neutral")
    assert seen and all(isinstance(r["system"], str) and r["max_tokens"] >= 4000 for r in seen)
    assert all(r["output_config"]["effort"] == "low" for r in seen)


def test_anthropic_client_flags_cap_and_sends_no_temperature(monkeypatch):
    sent = {}

    def fake_post(url, body, headers, **kw):
        sent.update(body)
        return {"content": [{"type": "text", "text": "half a sent"}], "stop_reason": "max_tokens"}

    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setattr(providers, "_post", fake_post)
    with pytest.raises(IncompleteReply) as e:
        providers.call_anthropic({"model": "m", "messages": [{"role": "user", "content": "hi"}]})
    assert e.value.reason == "max_tokens" and "temperature" not in sent


def test_openai_client_no_temperature_and_length_is_error(monkeypatch):
    sent = {}

    def fake_post(url, body, headers, **kw):
        sent.update(body)
        return {"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}

    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setattr(providers, "_post", fake_post)
    with pytest.raises(ProviderError):
        providers.call_openai({"model": "m", "max_tokens": 100, "messages": [{"role": "user", "content": "hi"}]})
    assert "temperature" not in sent and sent["max_completion_tokens"] == 100


def test_default_models_are_current():
    assert default_model("openai") != "gpt-5"
    assert default_model("ollama") == default_model("local")
