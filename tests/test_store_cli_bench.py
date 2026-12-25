import json

from pcst.cli import main
from pcst.extract.llm import LLMExtractor
from pcst.providers import MockProvider
from pcst.store import Store


def test_store_versions_idempotent(tmp_path, scenario):
    from pcst.extract.rules import RuleExtractor

    st = Store(tmp_path / "db.sqlite")
    doc = RuleExtractor().extract(scenario.events, session_id="s")
    assert st.save(doc) == 1
    assert st.save(st.load("s")) == 1  # unchanged state, same version
    doc2 = st.load("s")
    doc2.state.decisions[0].text += " (edited)"
    assert st.save(doc2) == 2
    assert [v["version"] for v in st.versions("s")] == [1, 2]


def test_cli_end_to_end(tmp_path, scenarios_root, capsys):
    db = str(tmp_path / "db.sqlite")
    f = scenarios_root / "dev" / "dev09_db_schema.yaml"
    assert main(["--db", db, "ingest", str(f), "-s", "notes"]) == 0
    assert main(["--db", db, "render", "notes", "-t", "openai", "-b", "600", "--format", "request"]) == 0
    out = capsys.readouterr().out
    assert '"provider": "openai"' in out
    exp = tmp_path / "notes.pcs.json"
    assert main(["--db", db, "export", "notes", "-o", str(exp)]) == 0
    assert main(["--db", db, "import", str(exp), "--session", "notes-copy"]) == 0
    assert main(["--db", db, "schema", "-o", str(tmp_path / "schema.json")]) == 0
    assert main(["--db", db, "history", "notes"]) == 0


def test_llm_extractor_with_mock(scenario):
    canned = {
        "goals": [{"text": "Move retries into a retry module", "events": ["e0"]}],
        "constraints": [{"text": "Never retry hard declines", "strength": "hard", "ctype": "compliance", "events": ["e0"]}],
        "decisions": [
            {"text": "Exponential backoff", "status": "superseded", "superseded_by_text": "fixed schedule day 1, 3, 7", "events": ["e5"]},
            {"text": "Fixed schedule day 1, 3, 7 at 10:00 local", "rejected_alternatives": ["exponential backoff"], "events": ["e9"]},
        ],
        "questions": [{"text": "Is timezone stored?", "blocking": True, "owner": "external", "events": ["e11"]}],
        "progress": [{"text": "classify() done", "status": "done", "events": ["e13"]}],
        "bogus": [],
        "artifacts": [{"name": "billing/cron/retry_failed.py"}],
        "capabilities": [],
        "preferences": [],
        "restrictions": [],
        "dependencies": [{"source": "worker", "target": "next_attempt_at"}],
    }
    mock = MockProvider(lambda req: "```json\n" + json.dumps(canned) + "\n```")
    doc = LLMExtractor(provider="anthropic", client=mock).extract(scenario.events, session_id="t")
    assert len(mock.calls) == 1
    sent = mock.calls[0]["messages"][0]["content"]
    assert "Zq51HxQ2pLmN8vT4qR7wYzA0bC3dE6fG9hJ" not in sent  # scrubbed before leaving the machine
    old = [d for d in doc.state.decisions if d.text == "Exponential backoff"][0]
    assert not old.is_current and old.superseded_by.startswith("d")


def test_benchmark_runs_offline(tmp_path, scenarios_root):
    from pcst.bench.runner import run_benchmark

    res = run_benchmark(scenarios_root, tmp_path, budgets=[512], noise_levels=[0], splits=["dev"])
    agg = {a["condition"]: a for a in res["aggregate"]}
    assert agg["pcst-oracle"]["fidelity"] == 1.0
    assert agg["replay-window"]["fidelity"] < agg["pcst-oracle"]["fidelity"]
