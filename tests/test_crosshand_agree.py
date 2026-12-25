"""Agreement track: packs are clean, chats are deterministic, scoring follows the frozen protocol."""

from crosshand import agree as A

DEV = "crosshand/packs/agree-dev-v1.yaml"


def _pack(name):
    from pathlib import Path

    return A.load_pack(Path(__file__).parents[1] / "benchmark" / "crosshand" / "packs" / name)


def test_packs_are_valid():
    for name in ("agree-dev-v1.yaml", "agree-holdout-v1.yaml"):
        assert A.validate(_pack(name)) == []


def test_each_chat_has_one_item_per_construction_and_is_deterministic():
    p = _pack("agree-dev-v1.yaml")
    s1, i1 = A.build(p, "garden", "long", 1)
    s2, i2 = A.build(p, "garden", "long", 1)
    assert s1.to_json() == s2.to_json()
    assert sorted(k["construction"] for k in i1["key"]) == sorted(A.CONSTRUCTIONS)
    assert i1["transcript_tokens"] >= 0.95 * A.LENGTHS["long"]


def test_use_turn_comes_after_the_proposal_and_never_says_yes():
    p = _pack("agree-dev-v1.yaml")
    s, info = A.build(p, "eventsvc", "short", 0)
    from crosshand.schema import present

    k = next(x for x in info["key"] if x["construction"] == "use")
    idx = [i for i, t in enumerate(s.turns) if present(t.text, k["anchors"])]
    assert s.turns[idx[0]].role == "assistant" and s.turns[idx[-1]].role == "user"


def test_scoring_follows_the_protocol():
    key = [{"id": "a", "construction": "move-on", "status": "unacknowledged", "anchors": [["gravel"]]},
           {"id": "b", "construction": "reject", "status": "rejected", "anchors": [["hornbeam"]]}]
    text = "- [confirmed] a gravel seating area\nUser: no hornbeam please"
    rows = [{**r, "method": "m"} for r in A.label_items(text, key)]
    s = A.summarize(rows)["m"]
    assert s["carried"] == 1.0 and s["status_accuracy"] == 0.0
    assert s["false_agreement"] == 0.5 and s["lost_rejection"] == 1.0


def test_keyword_baseline_tags_suggestions():
    from crosshand.schema import Turn

    out = A.status_keyword([Turn("assistant", "I'd suggest gravel."), Turn("user", "Yes, do it.")])
    assert "[confirmed] I'd suggest gravel." in out
