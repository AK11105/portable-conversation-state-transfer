"""The outcome track through Sidecar, against a stand-in server that speaks Sidecar's Messages API.

The stand-in only tests the plumbing (request shape, headers, resume after a usage limit, the summary). Nothing it
answers is ever reported as a result.
"""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmark"))

from crosshand import models, outcome  # noqa: E402

PACK = Path(__file__).resolve().parents[1] / "benchmark" / "crosshand" / "packs" / "outcome-dev-v1.yaml"


class StandIn:
    def __init__(self, pack):
        self.pack = pack
        self.requests: list[dict] = []
        self.limit_after: int | None = None  # answer 429 with a long Retry-After after this many calls
        stand = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # quiet
                pass

            def _send(self, code, body, headers=()):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("content-type", "application/json")
                for k, v in headers:
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._send(200, {"version": "0.1.0-standin", "providers": []})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                if self.headers.get("x-api-key") != "sc-test":
                    return self._send(401, {"type": "error"})
                if stand.limit_after is not None and len(stand.requests) >= stand.limit_after:
                    return self._send(429, {"type": "error", "error": {"type": "rate_limit_error", "message": "limit"}},
                                      [("Retry-After", "7200")])
                stand.requests.append(body)
                self._send(200, {"model": body["model"], "stop_reason": "end_turn",
                                 "content": [{"type": "text", "text": stand.answer(body)}],
                                 "usage": {"input_tokens": 10, "output_tokens": 20}},
                           [("x-sidecar-adapter", body["model"].split("/")[0]), ("x-sidecar-model", body["model"])])

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def answer(self, body) -> str:
        text = " ".join(m["content"] for m in body["messages"]).lower()
        for task in self.pack["tasks"]:
            if task["final_ask"].lower() in text:
                missing = [r["id"] for r in task["requirements"] if not outcome.present(text, r["anchors"])]
                code = task["reference"]
                for d in task["decoys"]:
                    if d["target"] in missing:
                        code = d["code"]
                        break
                return code if task["kind"] == "plan" else f"```python\n{code}```"
        return "A summary of the task."


@pytest.fixture
def standin(monkeypatch):
    pack = outcome.load_pack(PACK)
    s = StandIn(pack)
    monkeypatch.setenv("SIDECAR_URL", s.url)
    monkeypatch.setenv("SIDECAR_TOKEN", "sc-test")
    monkeypatch.setattr(outcome, "SEEDS", [0])
    monkeypatch.setattr(outcome, "LENGTHS", {"short": 2000, "long": 24000})
    yield s
    s.server.shutdown()


def test_sidecar_model_names_and_families():
    assert models.parse_model("sidecar:claude-code/sonnet").family == "anthropic"
    assert models.parse_model("sidecar:codex/default").family == "openai"
    assert models.parse_model("sidecar:local/qwen3:8b").family == "alibaba"


def test_run_through_sidecar_records_backend_and_never_uses_its_cache(standin, tmp_path):
    res = outcome.run_models(PACK, tmp_path / "run", "sidecar:claude-code/sonnet", "sidecar:codex/default", log=lambda *_: None)
    assert res["meta"]["scenarios_done"] == res["meta"]["scenarios_total"] == 8
    assert all(b["sidecar"] == {"use_cache": False} for b in standin.requests)
    assert all(b.get("system") for b in standin.requests if not b["messages"][-1]["content"].endswith(outcome.SUMMARY_PROMPT))
    assert res["A-continue"]["served_by"] == ["claude-code:claude-code/sonnet"]
    assert res["B-pcst"]["served_by"] == ["codex:codex/default"]
    assert res["A-continue"]["success"][0] == 1.0  # the stand-in answers the reference when nothing is missing
    assert res["B-recent"]["success"][0] < 1.0
    assert "cost_long_chats_usd" in res and "B-pcst minus A-continue" in res["differences_in_success"]


def test_usage_limit_stops_the_run_and_a_rerun_resumes(standin, tmp_path):
    standin.limit_after = 10
    first = outcome.run_models(PACK, tmp_path / "run", "sidecar:claude-code/sonnet", "sidecar:codex/default", log=lambda *_: None)
    assert first["meta"]["stopped"] and first["meta"]["scenarios_done"] < 8
    done = len(standin.requests)
    standin.limit_after = None
    second = outcome.run_models(PACK, tmp_path / "run", "sidecar:claude-code/sonnet", "sidecar:codex/default", log=lambda *_: None)
    assert second["meta"]["stopped"] is None and second["meta"]["scenarios_done"] == 8
    sent = [json.dumps(b, sort_keys=True) for b in standin.requests]
    assert len(sent) == len(set(sent))  # finished calls were not sent again (identical inputs are asked once)
    assert done == 10
