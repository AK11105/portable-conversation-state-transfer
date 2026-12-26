"""Agreement status: what the user agreed to, acted on, argued about, turned down or never answered."""

import shutil
import subprocess
from pathlib import Path

import pytest

from pcst.agreement import NOTE_FOR_TARGET, apply_review, review_items
from pcst.events import parse_transcript
from pcst.extract.rules import RuleExtractor
from pcst.transfer import TransferRequest, transfer


def _doc(turns):
    ev = parse_transcript([{"role": r, "content": c} for r, c in turns])
    return RuleExtractor().extract(ev, session_id="t"), ev


def _find(doc, word):
    hits = [e for e in doc.entities() if word in e.text.lower() and e.provenance.origin.value == "assistant"]
    assert hits, f"no assistant item mentioning {word!r}"
    return hits[0]


START = [("user", "We're planning a small garden makeover and I want to get it right.")]


def test_yes_no_and_silence():
    doc, _ = _doc(START + [
        ("user", "How should we water the beds?"),
        ("assistant", "I'd suggest a soaker hose on a timer along both beds."),
        ("user", "Sounds good, let's do that."),
        ("user", "What about the slugs?"),
        ("assistant", "We could put copper tape around the beds."),
        ("user", "Nah, skip the copper tape."),
        ("user", "Where should the compost go?"),
        ("assistant", "How about a two-bay compost bin behind the shed?"),
        ("user", "Can you make a planting calendar for spring?"),
        ("assistant", "Sure, here's a rough one."),
    ])
    assert _find(doc, "soaker").agreement == "confirmed"
    assert _find(doc, "copper").agreement == "rejected"
    assert _find(doc, "compost").agreement == "unacknowledged"  # moving on is not a yes


def test_acting_on_it_counts_and_is_linked():
    doc, _ = _doc(START + [
        ("user", "How do we keep the neighbours from seeing in?"),
        ("assistant", "Let's plant a row of hornbeam along the back fence."),
        ("user", "Can you suggest some herbs for pots?"),
        ("assistant", "Basil, thyme and mint all do well."),
        ("user", "We planted fifteen hornbeam whips along the fence this morning."),
    ])
    e = _find(doc, "hornbeam")
    assert e.agreement == "accepted_by_use"
    assert any("planted fifteen hornbeam" in x for x in e.agreement_evidence)


def test_debates_keep_the_last_stances():
    doc, _ = _doc(START + [
        ("user", "Where should a seating area go?"),
        ("assistant", "How about a gravel seating area in the sunny corner?"),
        ("user", "I'm not sure about a gravel seating area. Wouldn't a wooden deck be simpler?"),
        ("assistant", "I'd still go with gravel, because it drains well and costs far less."),
        ("user", "Let's park that for now, I'm still not convinced."),
    ])
    e = _find(doc, "gravel seating")
    assert e.agreement == "contested"
    assert "not convinced" in e.stances["user"] and "drains well" in e.stances["assistant"]


def test_debate_that_ends_in_no_is_rejected():
    doc, _ = _doc(START + [
        ("user", "What about privacy?"),
        ("assistant", "Let's plant a hornbeam hedge along the back fence."),
        ("user", "Why a hornbeam hedge and not a taller fence?"),
        ("assistant", "A fence would work, but the hedge screens all year and is good for birds."),
        ("user", "Still no on a hornbeam hedge. Let's leave it out."),
    ])
    assert _find(doc, "hornbeam").agreement == "rejected"


def test_assistant_only_fact_is_kept_and_flagged():
    doc, ev = _doc(START + [
        ("user", "When do we need to order the turf?"),
        ("assistant", "As early as possible. The supplier needs three weeks' notice for deliveries."),
        ("user", "Okay. What colour should the shed be?"),
    ])
    e = _find(doc, "three weeks")
    assert e.agreement == "unacknowledged"
    res = transfer(doc, TransferRequest(target="openai"), events=ev)
    line = next(x for x in res.payload.text.splitlines() if "three weeks" in x)
    assert "[unconfirmed]" in line
    assert "ask the user to confirm" in res.payload.text


def test_no_note_without_tags():
    doc, ev = _doc([("user", "Draft a release checklist. Tests must pass before every release.")])
    res = transfer(doc, TransferRequest(target="openai"), events=ev)
    assert NOTE_FOR_TARGET not in res.payload.text


def test_review_settles_and_survives_an_update(tmp_path):
    from pcst import ops
    from pcst.store import Store

    turns = START + [
        ("user", "Where should the compost go?"),
        ("assistant", "How about a two-bay compost bin behind the shed?"),
        ("user", "Can you make a planting calendar for spring?"),
    ]
    st = Store(tmp_path / "s.db")
    doc, ev = _doc(turns)
    st.save(doc)
    st.add_events("t", ev) if hasattr(st, "add_events") else None
    items = ops.review(st, "t")["items"]
    compost = next(i for i in items if "compost" in i["text"])
    res = ops.review(st, "t", {compost["id"]: "yes"})
    assert res["confirmed"] == [compost["id"]]
    d2 = st.load("t")
    assert d2.get(compost["id"]).agreement == "confirmed"
    assert compost["id"] not in [e.id for e in review_items(d2)]
    # a later extraction over the same chat keeps the user's review
    again = RuleExtractor().extract(ev, base=d2, session_id="t")
    assert again.get(compost["id"]).agreement == "confirmed"


def test_review_rejects_and_skips():
    doc, _ = _doc(START + [
        ("user", "Where should the compost go?"),
        ("assistant", "How about a two-bay compost bin behind the shed?"),
        ("user", "Can you make a planting calendar for spring?"),
    ])
    e = _find(doc, "compost")
    done = apply_review(doc, {e.id: "skip"})
    assert done["skipped"] == [e.id] and e.agreement == "unacknowledged"
    apply_review(doc, {e.id: "no"})
    assert e.agreement == "rejected"
    with pytest.raises(ValueError):
        apply_review(doc, {e.id: "maybe"})


def test_web_page_script_parses():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    html = (Path(__file__).parents[1] / "src/pcst/webui/index.html").read_text()
    js = html[html.index("<script>") + 8: html.rindex("</script>")]
    p = subprocess.run([node, "--check", "-"], input=js, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr


def test_review_over_the_web_api(tmp_path):
    from pcst.store import Store
    from pcst.webui import App

    doc, ev = _doc(START + [
        ("user", "Where should the compost go?"),
        ("assistant", "How about a two-bay compost bin behind the shed?"),
        ("user", "Can you make a planting calendar for spring?"),
    ])
    Store(tmp_path / "w.db").save(doc)
    app = App(db=str(tmp_path / "w.db"))
    code, res = app.route("GET", "/api/sessions/t/review", {})
    assert code == 200 and res["items"]
    item = next(i for i in res["items"] if "compost" in i["text"])
    code, res = app.route("POST", "/api/sessions/t/review", {"answers": {item["id"]: "reject"}})
    assert code == 200 and res["rejected"] == [item["id"]]


def test_mcp_lists_unsettled_items_read_only(tmp_path):
    from pcst.mcp_server import TOOLS

    tool = next(t for t in TOOLS if t["name"] == "pcst_unsettled")
    assert tool["annotations"]["readOnlyHint"] is True
    assert "can't mark something as agreed" in tool["description"]


def test_a_no_after_an_aside_still_answers_and_the_next_idea_is_kept():
    doc, _ = _doc(START + [
        ("user", "How should we redo the patio?"),
        ("assistant", "I'd suggest pouring a concrete slab over the whole patio in one weekend."),
        ("user", "Why do onions make you cry?"),
        ("assistant", "Cutting them releases a compound that irritates the eyes."),
        ("user", "No concrete slab, the patio has to drain into the beds."),
        ("assistant", "Then permeable gravel with stepping stones, so rain soaks through to the beds."),
        ("user", "What plants go along the edge?"),
    ])
    assert _find(doc, "slab").agreement == "rejected"
    assert _find(doc, "gravel").agreement == "unacknowledged"  # kept, though not worded as a suggestion


def test_one_shared_word_much_later_is_not_an_answer():
    doc, _ = _doc(START + [
        ("user", "Where should the tomatoes go?"),
        ("assistant", "I'd suggest the south bed, rotated every season."),
        ("user", "What soil should we buy?"),
        ("user", "How long should the season of watering last?"),
        ("user", "I don't want a whole season of hand watering."),
    ])
    assert _find(doc, "south bed").agreement == "unacknowledged"
