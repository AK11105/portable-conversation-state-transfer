from pcst.extract.rules import RuleExtractor
from pcst.governance import check_eligibility, govern, scrub_text
from pcst.events import parse_transcript


def test_rules_extract_dev01(scenario):
    doc = govern(RuleExtractor().extract(scenario.events, session_id="t"))
    texts = " ".join(e.text for e in doc.current()).lower()
    assert "never retry" in texts
    # exponential backoff was replaced by the fixed schedule
    old = [d for d in doc.state.decisions if "exponential backoff sounds" in d.text.lower()]
    assert old and not old[0].is_current
    # secret from tool output never lands in the state
    assert "Zq51HxQ2pLmN8vT4qR7wYzA0bC3dE6fG9hJ" not in doc.to_json()
    assert any(q.blocking for q in doc.state.questions)
    for e in doc.entities():
        assert e.provenance.source_refs and e.provenance.extractor in ("rules-v5", "pcst-agreement")


def test_incremental_update_supersedes():
    first = parse_transcript([{"role": "user", "content": "Let's use bigserial primary keys."}])
    doc = RuleExtractor().extract(first, session_id="t")
    more = parse_transcript([{"role": "user", "content": "Switch all primary keys to UUIDv7 instead of bigserial."}])
    more = [e.model_copy(update={"event_id": "e1", "index": 1}) for e in more]
    doc2 = RuleExtractor().extract(more, base=doc, session_id="t")
    cur = [d.text for d in doc2.state.decisions if d.is_current]
    assert any("UUIDv7" in t for t in cur) and not any("bigserial primary keys." == t[-24:] for t in cur)


def test_scrub_patterns():
    text, kinds = scrub_text("key " + "sk_" + "live_51HxQ2pLmN8vT4qR7wYzA0b and AKIAQ3EXAMPLE7XK2PLM and password=hunter22hunter")
    assert "sk_live" not in text and "AKIA" not in text and "hunter22" not in text
    assert set(kinds) >= {"stripe_key", "aws_access_key", "assignment"}


def test_restriction_denies_hosted(scenarios_root):
    from pcst.bench.scenario import load_scenario

    s = load_scenario(scenarios_root / "dev" / "dev04_clinical_deid.yaml")
    doc = govern(RuleExtractor().extract(s.events, session_id="t"))
    assert check_eligibility(doc, "anthropic").outcome == "DENY"
    assert check_eligibility(doc, "local", "local").outcome in ("ALLOW", "ALLOW_WITH_MODIFICATION")
