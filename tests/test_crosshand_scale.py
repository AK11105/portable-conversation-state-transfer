"""Scaling suite: the pack is clean, chats hit their target length, facts stay fixed across lengths."""

from crosshand import scale
from crosshand.render import estimate_tokens, render
from crosshand.schema import present


def test_scale_pack_is_valid():
    assert scale.validate(scale.load_pack()) == []


def test_chats_reach_their_length_and_keep_the_same_facts():
    pack = scale.load_pack()
    keys = None
    for L in (500, 8000, 32000):
        s, info = scale.build(pack, "kitchen", 4, L, 0)
        tokens = estimate_tokens(render(s.turns))
        assert tokens >= min(L, info["transcript_tokens"]) and tokens < L * 1.1 + 600
        assert len(s.facts) == 16 and info["reversals"] == 3
        k = [f.text for f in s.facts]
        assert keys is None or k == keys
        keys = k
        core = render([t for t in s.turns if not t.padding])
        for f in s.facts:
            assert present(core, f.anchors), f.id
        # every reversed decision is changed after it was first made
        texts = [t.text for t in s.turns]
        for f in s.facts:
            if f.old_anchors and f.kind == "decision" and any(present(t, f.anchors) for t in texts):
                first = next(i for i, t in enumerate(texts) if present(t, f.old_anchors))
                then = next(i for i, t in enumerate(texts) if present(t, f.anchors))
                assert first <= then


def test_depths_cover_the_chat():
    _, info = scale.build(scale.load_pack(), "trip", 4, 32000, 1)
    d = sorted(info["depth"].values())
    assert d[0] < 0.2 and d[-1] > 0.8


def test_scale_run_small(tmp_path):
    rows = scale.run(tmp_path, lengths=[500], seeds=[0], log=lambda *_: None)
    oracle = [r for r in rows if r["method"] == "key-oracle"]
    assert oracle and all(r["survival"] == 1.0 for r in oracle)
    full = [r for r in rows if r["method"] == "full"]
    assert all(r["survival"] == 1.0 for r in full)
    assert (tmp_path / "rows.jsonl").exists()
