import base64
import json
from pathlib import Path

from pcst.events import parse_transcript
from pcst.extract.llm import LLMExtractor
from pcst.extract.rules import RuleExtractor
from pcst.governance import govern
from pcst.media import FixtureDeriver, MediaStore, PdfDeriver, TextDeriver, VisionDeriver, absorb, derive_all
from pcst.transfer import TransferRequest, transfer

ROOT = Path(__file__).resolve().parents[1]
PNG = base64.b64encode((ROOT / "scenarios/multimodal/media/error_413.png").read_bytes()).decode()


def test_parse_openai_and_anthropic_media_parts():
    oa = {"messages": [{"role": "user", "content": [
        {"type": "text", "text": "see this"},
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{PNG}"}},
        {"type": "input_audio", "input_audio": {"data": "UklGRg==", "format": "wav"}},
        {"type": "file", "file": {"filename": "spec.pdf", "file_data": "data:application/pdf;base64,JVBERi0="}},
    ]}]}
    ev = parse_transcript(oa)[0]
    assert [m.modality for m in ev.media] == ["image", "audio", "document"]
    assert ev.media[0].mime == "image/png" and "[image:" in ev.content
    an = {"messages": [{"role": "user", "content": [
        {"type": "image", "source": {"type": "url", "url": "https://example.com/board.jpg"}},
        {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": "JVBERi0="}, "title": "spec"},
        {"type": "text", "text": "thoughts?"},
    ]}]}
    ev = parse_transcript(an)[0]
    assert ev.media[0].url == "https://example.com/board.jpg" and ev.media[0].mime == "image/jpeg"
    assert ev.media[1].modality == "document" and ev.media[1].name == "spec"


def test_store_is_content_addressed_and_derivation_cached(tmp_path):
    store = MediaStore(tmp_path)
    events = parse_transcript({"messages": [{"role": "user", "content": [
        {"type": "document", "path": str(ROOT / "scenarios/multimodal/media/partner_api_spec_v1.3.pdf")}]}]})
    absorb(events, store)
    m = events[0].media[0]
    assert m.sha256 and store.has(m.sha256) and m.size_bytes > 0
    derive_all(events, [PdfDeriver()], store)
    assert "256 KB" in m.derived_text and m.derived_method == "pdf-text:pypdf"
    again = parse_transcript({"messages": [{"role": "user", "content": [
        {"type": "document", "path": str(ROOT / "scenarios/multimodal/media/partner_api_spec_v1.3.pdf")}]}]})
    absorb(again, store)

    class Boom:
        method = "pdf-text:pypdf"

        def can(self, p):
            return True

        def derive(self, p, d):
            raise AssertionError("should hit the cache")

    derive_all(again, [Boom()], store)
    assert again[0].media[0].derived_text == m.derived_text


def _board_events():
    events = parse_transcript({"messages": [
        {"role": "user", "content": [{"type": "text", "text": "Here's what we agreed on the board."},
                                     {"type": "image", "path": str(ROOT / "scenarios/multimodal/media/whiteboard_architecture.png")}]},
    ]})
    return events


def test_fact_in_image_becomes_protected_state_with_provenance(tmp_path):
    store = MediaStore(tmp_path)
    events = _board_events()
    absorb(events, store)
    derive_all(events, [FixtureDeriver({"whiteboard_architecture.png": {"text": "RULE: never put PII in event payloads.", "method": "vision-ocr", "confidence": 0.8}})], store)
    doc = govern(RuleExtractor().extract(events, session_id="s"))
    c = [x for x in doc.state.constraints if "PII" in x.text][0]
    art = doc.get(c.provenance.via_artifact)
    assert c.continuity_class.value == "protected" and art.modality == "image"
    assert c.provenance.method == "fixture:vision-ocr" and c.provenance.confidence < 0.9

    # text-only target: derived text, degradation recorded
    res = transfer(doc, TransferRequest(target="local", media_store=store))
    assert "PII" in res.payload.text
    assert res.degradation["media"][0]["delivered"] == "derived_text"
    # image-capable target: original attached natively
    res = transfer(doc, TransferRequest(target="anthropic", media_store=store, user_message="go"))
    content = res.payload.request["messages"][0]["content"]
    assert any(b.get("type") == "image" and b["source"]["type"] == "base64" for b in content)
    assert res.degradation["media"][0]["delivered"] == "native"
    res = transfer(doc, TransferRequest(target="openai", media_store=store, user_message="go"))
    parts = res.payload.request["messages"][1]["content"]
    assert any(p.get("type") == "image_url" for p in parts)


def test_image_showing_a_secret_is_never_sent_natively(tmp_path):
    store = MediaStore(tmp_path)
    events = _board_events()
    absorb(events, store)
    derive_all(events, [FixtureDeriver({"whiteboard_architecture.png": {"text": "DB_PASSWORD=Pg7sQ2vX9kLm4Rt8", "method": "vision-ocr"}})], store)
    doc = govern(RuleExtractor().extract(events, session_id="s"))
    res = transfer(doc, TransferRequest(target="anthropic", media_store=store, user_message="go"))
    assert "Pg7sQ2vX9kLm4Rt8" not in json.dumps(res.payload.request)
    assert res.degradation["media"][0]["delivered"] == "derived_text"
    assert "secret" in res.degradation["media"][0]["reason"]


def test_vision_deriver_request_shape_with_mock():
    seen = {}

    def client(req):
        seen.update(req)
        return "TEXT: hello"

    from pcst.events import MediaPart

    d = VisionDeriver("anthropic", client=client).derive(MediaPart(part_id="e0.m0", modality="image", mime="image/png"), b"\x89PNG")
    assert d.method == "vision:anthropic" and d.text == "TEXT: hello"
    assert seen["messages"][0]["content"][0]["type"] == "image"


def test_llm_extractor_links_media_provenance(tmp_path):
    store = MediaStore(tmp_path)
    events = _board_events()
    absorb(events, store)
    derive_all(events, [FixtureDeriver({"whiteboard_architecture.png": {"text": "Kafka, not RabbitMQ", "method": "vision-ocr"}})], store)
    canned = {"decisions": [{"text": "Event bus is Kafka", "rejected_alternatives": ["RabbitMQ"], "events": ["e0", "e0.m0"]}]}
    seen = {}

    def client(req):
        seen["prompt"] = req["messages"][-1]["content"]
        return json.dumps(canned)

    doc = LLMExtractor(provider="openai", client=client).extract(events, session_id="s")
    assert "e0.m0" in seen["prompt"] and "Kafka, not RabbitMQ" in seen["prompt"]
    d = doc.state.decisions[0]
    assert d.provenance.via_artifact and doc.get(d.provenance.via_artifact).modality == "image"


def test_multimodal_benchmark_runs(tmp_path):
    from pcst.bench.multimodal import run_multimodal

    res = run_multimodal(ROOT / "scenarios" / "multimodal", noise_levels=(0,))
    oracle = [r for r in res["records"] if r["condition"] == "pcst-oracle"]
    assert oracle and all(r["composite"] == 1.0 for r in oracle)
    assert all(d["derive_calls"] == d["media"] for d in res["derivations"])  # derived once, then cached
