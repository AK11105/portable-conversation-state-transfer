"""Tests for the product surfaces: importers, ops, handoff, config, MCP server, web UI and CLI commands."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import threading
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest

from pcst import config, handoff as ho, importers, ops
from pcst.store import Store

ROOT = Path(__file__).resolve().parents[1]
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


@pytest.fixture(autouse=True)
def pcst_home(tmp_path, monkeypatch):
    monkeypatch.setenv("PCST_HOME", str(tmp_path / "home"))
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(config, "detect_ollama", lambda base="": None)
    return tmp_path / "home"


@pytest.fixture
def store(tmp_path):
    with Store(str(tmp_path / "t.sqlite")) as st:
        yield st


# ----------------------------------------------------------------------------- export fixtures


def chatgpt_export(tmp_path: Path, with_image: bool = True) -> Path:
    def node(i, role, parts, parent, child, ctype="text", meta=None):
        return {"id": i, "parent": parent, "children": [child] if child else [],
                "message": {"id": i, "author": {"role": role}, "create_time": 1735000000 + int(i[1:]),
                            "content": {"content_type": ctype, "parts": parts}, "metadata": meta or {}}}

    parts1 = ["We need a CSV export for invoices. It must never include card numbers."]
    if with_image:
        parts1.append({"content_type": "image_asset_pointer", "asset_pointer": "file-service://file-ABC123"})
    mapping = {
        "root": {"id": "root", "message": None, "parent": None, "children": ["m1"]},
        "m0": node("m0", "user", ["custom instructions"], None, None, ctype="user_editable_context"),
        "m1": node("m1", "user", parts1, "root", "m2", ctype="multimodal_text" if with_image else "text"),
        "m2": node("m2", "assistant", ["We decided to stream rows with a generator instead of loading everything."], "m1", "m3"),
        "m3": node("m3", "user", ["hidden"], "m2", "m4", meta={"is_visually_hidden_from_conversation": True}),
        "m4": node("m4", "user", ["Is the 10k row limit firm? Waiting on finance."], "m3", None),
    }
    convs = [
        {"title": "Invoice CSV export", "create_time": 1735000000, "conversation_id": "c-1", "current_node": "m4", "mapping": mapping},
        {"title": "Holiday plans", "create_time": 1735100000, "conversation_id": "c-2", "current_node": "x1",
         "mapping": {"x1": {"id": "x1", "parent": None, "children": [], "message": {"id": "x1", "author": {"role": "user"},
                     "content": {"content_type": "text", "parts": ["Plan a trip to Goa"]}, "metadata": {}}}}},
    ]
    p = tmp_path / "chatgpt.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("conversations.json", json.dumps(convs))
        z.writestr("file-ABC123-screenshot.png", PNG)
    return p


def claude_export(tmp_path: Path) -> Path:
    convs = [{"uuid": "u-1", "name": "Rate limiter", "created_at": "2026-12-20T10:00:00Z", "chat_messages": [
        {"sender": "human", "content": [{"type": "text", "text": "Add rate limiting. We must keep p99 under 50ms."}],
         "attachments": [{"file_name": "limits.txt", "extracted_content": "Free tier: 100 requests per minute."}],
         "files": [{"file_name": "diagram.png"}], "created_at": "2026-12-20T10:00:00Z"},
        {"sender": "assistant", "text": "We'll use a token bucket in Redis.", "content": [], "created_at": "2026-12-20T10:01:00Z"},
    ]}]
    d = tmp_path / "claude"
    d.mkdir()
    (d / "conversations.json").write_text(json.dumps(convs))
    (d / "users.json").write_text("[]")
    return d


def gemini_export(tmp_path: Path) -> Path:
    items = [
        {"header": "Gemini Apps", "title": "Prompted Plan a migration to Postgres 16", "time": "2026-12-20T10:00:00Z",
         "safeHtmlItem": [{"html": "<p>Step one: <b>dump</b> the data.</p>"}]},
        {"header": "Gemini Apps", "title": "Prompted We can't have more than 5 minutes of downtime", "time": "2026-12-20T10:05:00Z"},
        {"header": "Gemini Apps", "title": "Prompted Unrelated: recipe for dal", "time": "2026-12-21T09:00:00Z"},
        {"header": "Gemini Apps", "title": "Used Gemini", "time": "2026-12-21T09:01:00Z"},
    ]
    p = tmp_path / "takeout.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("Takeout/My Activity/Gemini Apps/MyActivity.json", json.dumps(items))
    return p


# ----------------------------------------------------------------------------- importers


def test_chatgpt_zip_with_image(tmp_path):
    p = chatgpt_export(tmp_path)
    assert importers.detect(p) == "chatgpt"
    convs = importers.load_conversations(p)
    assert [c.title for c in convs] == ["Invoice CSV export", "Holiday plans"]
    evs = convs[0].events
    assert [e.role.value if hasattr(e.role, "value") else e.role for e in evs] == ["user", "assistant", "user"]
    assert "custom instructions" not in " ".join(e.content for e in evs)
    assert "hidden" not in " ".join(e.content for e in evs)
    img = evs[0].media[0]
    assert img.modality.value == "image" if hasattr(img.modality, "value") else img.modality == "image"
    assert img.name.endswith(".png")


def test_pick_selectors(tmp_path):
    convs = importers.load_conversations(chatgpt_export(tmp_path))
    assert importers.pick(convs, "2")[0].title == "Holiday plans"
    assert importers.pick(convs, "c-1")[0].title == "Invoice CSV export"
    assert importers.pick(convs, "invoice")[0].id == "c-1"
    with pytest.raises(ValueError):
        importers.pick(convs, None)
    with pytest.raises(ValueError):
        importers.pick(convs, "nothing like this")


def test_claude_export_dir(tmp_path):
    d = claude_export(tmp_path)
    assert importers.detect(d) == "claude"
    (conv,) = importers.load_conversations(d)
    first = conv.events[0]
    names = [m.name for m in first.media]
    assert "limits.txt" in names and "diagram.png" in names
    assert conv.events[1].content.startswith("We'll use a token bucket")


def test_gemini_takeout_groups_by_time(tmp_path):
    p = gemini_export(tmp_path)
    assert importers.detect(p) == "gemini"
    convs = importers.load_conversations(p)
    assert len(convs) == 2
    assert convs[0].turns == 3
    assert "dump the data" in convs[0].events[1].content and "<b>" not in convs[0].events[1].content


def test_pasted_chat_page_text():
    text = "You said:\nWe need a Rust CLI. Must not use unsafe.\nChatGPT said:\nAgreed, we'll use clap."
    (conv,) = importers.load_conversations("-", text=text)
    assert [str(getattr(e.role, "value", e.role)) for e in conv.events] == ["user", "assistant"]
    (plain,) = importers.load_conversations("-", text="just some notes with no speakers")
    assert len(plain.events) == 1


def test_slug_unique():
    assert importers.slug("Invoice CSV export!") == "invoice-csv-export"
    assert importers.slug("Invoice CSV export", ["invoice-csv-export"]) == "invoice-csv-export-2"


# ----------------------------------------------------------------------------- ops


def test_capture_pick_update_and_search(tmp_path, store):
    p = chatgpt_export(tmp_path)
    (res,) = ops.capture(store, p, selector="1", extractor="rules")
    sid = res["session"]
    doc = store.load(sid)
    assert any("card numbers" in c.text for c in doc.state.constraints)
    assert doc.state.artifacts, "the screenshot should be carried as an artifact"
    again = ops.capture(store, p, selector="1", extractor="rules")  # same conversation -> update, not a duplicate
    assert again[0]["session"] == sid and len(store.sessions()) == 1
    assert any(h["session"] == sid for h in ops.search(store, "generator"))
    assert ops.search(store, "") == []
    allres = ops.capture(store, p, take_all=True, extractor="rules", replace=True)
    assert len(allres) == 2


def test_edit_items(store):
    ops.capture(store, text="User: Build a todo app. We must use SQLite.\nAssistant: OK.", session="todo", extractor="rules")
    added = ops.add_item(store, "todo", "decision", "Use FastAPI for the API")
    assert added["id"].startswith("d")
    upd = ops.update_item(store, "todo", added["id"], confirm=True, text="Use FastAPI 0.115 for the API")
    assert upd["version"] > added["version"]
    d = store.load("todo").get(added["id"])
    assert d.text.endswith("for the API") and d.provenance.validated
    sup = ops.add_item(store, "todo", "decision", "Use Litestar instead", supersedes=added["id"])
    doc = store.load("todo")
    assert not doc.get(added["id"]).is_current and doc.get(sup["id"]).is_current
    with pytest.raises((KeyError, ValueError)):
        ops.update_item(store, "todo", "zz99", text="nope")
    ops.remove_item(store, "todo", sup["id"])
    assert store.load("todo").get(sup["id"]) is None


def test_save_structured_merge_and_replace(store):
    state = {"goals": [{"text": "Ship the invoice exporter"}],
             "constraints": [{"text": "Never export card numbers", "strength": "hard"}],
             "decisions": [{"text": "Use CSV", "status": "accepted"}],
             "questions": [{"text": "Is 10k rows the limit?", "blocking": True, "owner": "finance"}]}
    r1 = ops.save_structured(store, "inv", state, title="Invoices", transcript="User: hi\nAssistant: hello")
    assert r1["summary"]["constraints"] == 1 and store.events("inv")
    r2 = ops.save_structured(store, "inv", {"decisions": [{"text": "Use CSV", "status": "superseded", "superseded_by_text": "Use Parquet"},
                                                          {"text": "Use Parquet"}], "constraints": [{"text": "Never export card numbers"}]})
    doc = store.load("inv")
    assert len(doc.state.constraints) == 1, "duplicate constraint should merge"
    current = [d.text for d in doc.state.decisions if d.is_current]
    assert current == ["Use Parquet"]
    assert r2["version"] > r1["version"]
    ops.save_structured(store, "inv", {"goals": [{"text": "Only this"}]}, mode="replace")
    doc = store.load("inv")
    assert [g.text for g in doc.state.goals] == ["Only this"] and not doc.state.constraints


def test_handoff_targets_and_denial(store):
    ops.save_structured(store, "h", {"goals": [{"text": "Migrate to Postgres 16"}],
                                     "constraints": [{"text": "Downtime must stay under 5 minutes", "strength": "hard"},
                                                     {"text": "Prefer short PRs", "strength": "soft"}],
                                     "questions": [{"text": "Which weekend?", "blocking": True, "owner": "ops"}],
                                     "progress": [{"text": "Dump tested", "status": "done"}]},
                        transcript="User: plan it\nAssistant: sure\nUser: STRIPE_API_KEY=Zq51HxQ2pLmN8vT4qR7wYzA0bC3dE6fG9hJ")
    out = {t: ops.handoff(store, "h", t, budget=0) for t in ("claude", "chatgpt", "gemini", "local", "generic")}
    assert "<" in out["claude"]["text"] and "Downtime must stay under 5 minutes" in out["claude"]["text"]
    for t, r in out.items():
        assert "Zq51HxQ2pLmN8vT4qR7wYzA0bC3dE6fG9hJ" not in r["text"], t
        assert "Migrate to Postgres 16" in r["text"], t
    md = out["chatgpt"]["text"]
    assert "[done]" in md and "blocking" in md.lower()
    assert md.index("Prefer short PRs") > md.index("Preferences (follow unless I say otherwise)")
    assert any(t["target"] == "paste:chatgpt" for t in store.transfers("h"))
    small = ops.handoff(store, "h", "chatgpt", budget=60)
    assert "Downtime must stay under 5 minutes" in small["text"], "protected items survive a tiny budget"
    ops.save_structured(store, "h", {"restrictions": [{"rule": "no_hosted_providers", "reason": "client data"}]})
    with pytest.raises(ho.HandoffDenied):
        ops.handoff(store, "h", "chatgpt")
    assert "Migrate to Postgres 16" in ops.handoff(store, "h", "local")["text"]


def test_clipboard_fallback(monkeypatch):
    monkeypatch.setattr(ho.shutil, "which", lambda name: None)
    assert ho.copy_to_clipboard("x") is None


# ----------------------------------------------------------------------------- config


def test_init_recommendation(monkeypatch):
    assert config.recommend(config.detect()).extractor == "rules"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    cfg = config.recommend(config.detect())
    assert cfg.provider == "anthropic" and cfg.extractor in ("auto", "llm")
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.setattr(config, "detect_ollama", lambda base="": ["llama3.1:8b", "qwen2.5:7b"])
    assert config.recommend(config.detect()).provider == "local"


def test_fallback_extractor_uses_rules_when_llm_fails():
    class Boom:
        name = "llm-test"

        def extract(self, *a, **k):
            raise RuntimeError("no network")

    from pcst.events import parse_transcript
    from pcst.extract.rules import RuleExtractor

    fb = config.FallbackExtractor(Boom(), RuleExtractor(), warn=False)
    doc = fb.extract(parse_transcript("User: We must use Python 3.12.\nAssistant: ok"), session_id="s")
    assert doc.state.constraints


# ----------------------------------------------------------------------------- MCP


def _rpc(server, method, params=None, i=1):
    return server.handle({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}})


def test_mcp_in_process(tmp_path):
    from pcst.mcp_server import Server

    s = Server(str(tmp_path / "m.sqlite"))
    init = _rpc(s, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}})
    assert init["result"]["protocolVersion"] == "2025-06-18" and "tools" in init["result"]["capabilities"]
    assert s.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    names = {t["name"] for t in _rpc(s, "tools/list")["result"]["tools"]}
    assert {"pcst_save_state", "pcst_handoff", "pcst_list_sessions"} <= names
    saved = _rpc(s, "tools/call", {"name": "pcst_save_state", "arguments": {
        "session": "demo", "state": {"goals": [{"text": "Write the exporter"}], "constraints": [{"text": "No card numbers"}]}}})
    assert not saved["result"].get("isError")
    h = _rpc(s, "tools/call", {"name": "pcst_handoff", "arguments": {"session": "demo", "target": "claude"}})
    assert "No card numbers" in h["result"]["content"][0]["text"]
    bad = _rpc(s, "tools/call", {"name": "pcst_nope", "arguments": {}})
    assert bad["result"]["isError"]
    missing = _rpc(s, "tools/call", {"name": "pcst_get_state", "arguments": {"session": "ghost"}})
    assert missing["result"]["isError"]
    res = _rpc(s, "resources/list")["result"]["resources"]
    assert res[0]["uri"] == "pcst://session/demo"
    assert "No card numbers" in _rpc(s, "resources/read", {"uri": "pcst://session/demo"})["result"]["contents"][0]["text"]
    pr = _rpc(s, "prompts/get", {"name": "resume_task", "arguments": {"session": "demo"}})
    assert pr["result"]["messages"]
    assert _rpc(s, "no/such/method")["error"]["code"] == -32601


def test_mcp_stdio_subprocess(tmp_path):
    env = {**os.environ, "PCST_HOME": str(tmp_path / "h")}
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "t"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "pcst_list_sessions", "arguments": {}}},
    ]
    p = subprocess.run([sys.executable, "-m", "pcst.cli", "mcp"], input="\n".join(json.dumps(m) for m in msgs) + "\n",
                       capture_output=True, text=True, env=env, timeout=60)
    lines = [json.loads(x) for x in p.stdout.splitlines() if x.strip()]
    assert [m["id"] for m in lines] == [1, 2], p.stderr
    assert lines[0]["result"]["serverInfo"]["name"] == "pcst"


# ----------------------------------------------------------------------------- web UI


def test_webui_api(tmp_path):
    from pcst.webui import make_server

    srv, app = make_server(str(tmp_path / "w.sqlite"), port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def call(method, path, body=None, token=app.token, host=None):
        headers = {"X-PCST-Token": token, "Content-Type": "application/json"}
        if host:
            headers["Host"] = host
        req = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode() if body else None, headers=headers)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    try:
        code, html = call("GET", "/")
        assert code == 200 and app.token.encode() in html and b"__PCST_TOKEN__" not in html
        assert call("GET", "/api/sessions", token="wrong")[0] == 403
        assert call("GET", "/api/sessions", host="evil.example")[0] == 403
        code, body = call("POST", "/api/capture", {"text": "User: Build a Rust CLI. We must not use unsafe code.\nAssistant: ok", "session": "rs"})
        assert code == 200 and json.loads(body)[0]["session"] == "rs"
        up = {"filename": "chatgpt.zip", "content_b64": base64.b64encode(chatgpt_export(tmp_path).read_bytes()).decode()}
        assert len(json.loads(call("POST", "/api/capture/list", up)[1])) == 2
        assert call("POST", "/api/capture", {**up, "pick": "1"})[0] == 200
        sessions = json.loads(call("GET", "/api/sessions")[1])
        assert {s["session_id"] for s in sessions} >= {"rs"}
        detail = json.loads(call("GET", "/api/sessions/rs")[1])
        assert detail["turns"] == 2 and detail["versions"]
        item = json.loads(call("POST", "/api/sessions/rs/items", {"kind": "goal", "text": "Publish to crates.io"})[1])
        assert call("PATCH", f"/api/sessions/rs/items/{item['id']}", {"changes": {"status": "completed"}})[0] == 200
        h = json.loads(call("POST", "/api/sessions/rs/handoff", {"target": "chatgpt", "budget": 0, "fill": True})[1])
        assert "unsafe" in h["text"]
        hits = json.loads(call("GET", "/api/search?q=crates.io")[1])
        assert hits and hits[0]["session"] == "rs"
        assert call("GET", "/api/sessions/ghost")[0] == 404
        assert call("DELETE", f"/api/sessions/rs/items/{item['id']}")[0] == 200
        assert call("DELETE", "/api/sessions/rs")[0] == 200
    finally:
        srv.shutdown()
        srv.server_close()


def test_webui_page_is_packaged():
    from importlib import resources

    assert (resources.files("pcst") / "webui" / "index.html").is_file()
    assert (resources.files("pcst") / "data" / "demo_billing.chatgpt.json").is_file()


# ----------------------------------------------------------------------------- CLI


def run_cli(*args, stdin=None, home=None):
    env = {**os.environ}
    if home:
        env["PCST_HOME"] = str(home)
    return subprocess.run([sys.executable, "-m", "pcst.cli", *args], input=stdin, capture_output=True, text=True, env=env, timeout=120)


def test_cli_product_flow(tmp_path):
    home = tmp_path / "cli"
    r = run_cli("init", "--rules", home=home)
    assert r.returncode == 0, r.stderr
    assert (home / "config.json").exists()
    exp = chatgpt_export(tmp_path)
    r = run_cli("capture", str(exp), "--list", home=home)
    assert "Invoice CSV export" in r.stdout and "Holiday plans" in r.stdout
    r = run_cli("capture", str(exp), "--pick", "invoice", "--session", "inv", home=home)
    assert r.returncode == 0, r.stderr
    r = run_cli("capture", "-", "--session", "pasted", stdin="You said: We must ship by Friday.\nChatGPT said: Noted.", home=home)
    assert r.returncode == 0, r.stderr
    r = run_cli("list", "--json", home=home)
    assert {s["session_id"] for s in json.loads(r.stdout)} == {"inv", "pasted"}
    r = run_cli("state", "inv", home=home)
    assert "card numbers" in r.stdout
    r = run_cli("edit", "inv", "add", "decision", "Use UTF-8 with BOM for Excel", home=home)
    assert r.returncode == 0, r.stderr
    r = run_cli("handoff", "inv", "--to", "chatgpt", "--out", str(tmp_path / "h.md"), home=home)
    assert r.returncode == 0, r.stderr
    text = (tmp_path / "h.md").read_text()
    assert "Use UTF-8 with BOM for Excel" in text and "card numbers" in text
    r = run_cli("search", "BOM", home=home)
    assert "inv" in r.stdout
    r = run_cli("handoff", "ghost", home=home)
    assert r.returncode != 0 and "Traceback" not in r.stderr


def test_cli_demo(tmp_path):
    r = run_cli("demo", home=tmp_path / "demo")
    assert r.returncode == 0, r.stderr
    assert "demo-billing" in r.stdout and "hard decline" in r.stdout.lower()


def test_connect_snippets_and_write(tmp_path, monkeypatch):
    from pcst import connect

    monkeypatch.setattr(connect.Path, "home", classmethod(lambda cls: tmp_path))
    cfg = tmp_path / ".cursor" / "mcp.json"
    cfg.parent.mkdir()
    cfg.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}))
    connect.write("cursor", db=str(tmp_path / "s.sqlite"))
    data = json.loads(cfg.read_text())
    assert set(data["mcpServers"]) == {"other", "pcst"}
    assert data["mcpServers"]["pcst"]["args"][-1] == "mcp" and "--db" in data["mcpServers"]["pcst"]["args"]
    assert (tmp_path / ".cursor" / "mcp.json.bak").exists()
    assert connect.snippet("claude-code").startswith("claude mcp add")
    assert '"servers"' in connect.snippet("vscode")
    cfg.write_text("{broken")
    with pytest.raises(ValueError):
        connect.write("cursor")


def test_llm_update_keeps_human_edits(store):
    from pcst.events import parse_transcript
    from pcst.extract.llm import LLMExtractor

    reply = json.dumps({"goals": [{"text": "Ship the exporter"}], "constraints": [{"text": "Never export card numbers"}]})
    ex = LLMExtractor("anthropic", client=lambda req: reply)
    doc = ex.extract(parse_transcript("User: ship the exporter, never export card numbers\nAssistant: ok"), session_id="s")
    store.save(doc)
    ops.update_item(store, "s", doc.state.constraints[0].id, confirm=True, text="Never export full card numbers or CVVs")
    ops.add_item(store, "s", "decision", "Use CSV with a UTF-8 BOM")
    base = store.load("s")
    again = ex.extract(parse_transcript("User: more\nAssistant: ok"), base=base, session_id="s")
    texts = [e.text for e in again.entities()]
    assert "Never export full card numbers or CVVs" in texts and "Never export card numbers" not in texts
    assert "Use CSV with a UTF-8 BOM" in texts
    assert len({e.id for e in again.entities()}) == len(texts)


def test_resolve_conflict(store):
    ops.save_structured(store, "cf", {"constraints": [{"text": "Deploy the billing service on Fridays"},
                                                      {"text": "Never deploy the billing service on Fridays"}]})
    doc = store.load("cf")
    assert doc.governance.conflicts, "opposite rules should be flagged"
    a, b = doc.governance.conflicts[0]["a"], doc.governance.conflicts[0]["b"]
    ops.resolve_conflict(store, "cf", b, a)
    doc = store.load("cf")
    assert not doc.get(a).is_current and doc.get(b).is_current and doc.get(b).provenance.validated
    assert not doc.governance.conflicts


def test_self_report_checked_against_export(tmp_path, store):
    """What a model says about its own chat is a claim; the export is the record."""
    ops.save_structured(store, "inv", {
        "constraints": [{"text": "Never include card numbers in the CSV export"},
                        {"text": "Card numbers can be included in the CSV export"}],
        "decisions": [{"text": "Write Parquet files to S3"}],
    })
    assert all(e.provenance.extractor == "host-model" for e in store.load("inv").entities())
    with pytest.raises(ValueError):
        ops.check(store, "inv")  # no record yet
    (res,) = ops.capture(store, chatgpt_export(tmp_path), selector="1", session="inv", extractor="rules")
    sr = res["self_report"]
    assert sr["checked"] == 3 and sr["found"] == 1 and sr["contradicted"] == 1 and sr["not_found"] == 1
    assert sr["added_from_record"] >= 1, "what the model left out is added from the record"
    doc = store.load("inv")
    by_text = {e.text: e for e in doc.entities()}
    assert by_text["Write Parquet files to S3"].provenance.confidence <= 0.4
    assert sr["merged"] == 1 and "Never include card numbers in the CSV export" not in by_text, \
        "a reported item the record also yields is kept once, in the record's version"
    assert any("never include card numbers" in t.lower() for t in by_text)
    assert any("Waiting on finance" in t for t in by_text), "the blocker the model left out came from the export"
    text = ops.handoff(store, "inv", "chatgpt", budget=0)["text"]
    assert "Write Parquet files to S3 (not found in the chat record)" in text
    assert "the chat record says otherwise" in text
    assert "not found in the chat record" in ops.state_markdown(doc)
    again = ops.check(store, "inv")
    assert again["contradicted"] == 1 and again["not_found"] == 1
    r = run_cli("check", "ghost", home=tmp_path / "chk")
    assert r.returncode == 2 and "pcst list" in r.stderr


def test_self_report_wrong_number_is_contradicted(store):
    ops.save_structured(store, "n", {"constraints": [{"text": "Rate limit is 500 requests per minute per key"},
                                                     {"text": "Rate limit is 100 requests per minute per key"}]},
                        transcript="User: The rate limit is 100 requests per minute per key.\nAssistant: noted")
    doc = store.load("n")
    flags = {e.text: e.provenance.method for e in doc.entities()}
    assert flags["Rate limit is 500 requests per minute per key"] == ops.CONTRADICTED
    assert flags["Rate limit is 100 requests per minute per key"] == ops.FOUND
