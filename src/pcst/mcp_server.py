"""PCST as an MCP server (stdio, JSON-RPC 2.0, no dependencies).

Any MCP client (Claude Desktop, Claude Code, Cursor, Windsurf, Zed, ...) can then save the working state
of the current chat, list sessions, and load a session to continue it, in any model, without copy-paste.

The key tool is `pcst_save_state`: the model you are already talking to writes the state itself in PCST's
schema. That gives LLM-quality extraction with no API key, because the extraction is done by the host model.
`pcst_capture_transcript` is there for when you have a raw transcript instead.

Run:  pcst mcp      (see docs/MCP.md for client configuration)
"""

from __future__ import annotations

import json
import sys
import traceback
from typing import Any, Callable, Optional

from . import __version__, ops
from .store import Store

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")

INSTRUCTIONS = (
    "PCST keeps the working state of a task (goals, hard constraints, settled decisions, open questions, progress, "
    "dependencies, files) so it can continue in any model or app. When the user asks to save, checkpoint or hand off "
    "the current task, call pcst_save_state with the state of this conversation. When the user asks to resume or "
    "continue a saved task, call pcst_handoff (or pcst_get_state) and then follow that state: obey every hard "
    "constraint, don't reopen settled decisions or ruled-out options, and don't do work blocked by an open question."
)

_ITEM = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}
STATE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "description": "Operational state of the task. Use the user's exact numbers, names and limits.",
    "properties": {
        "goals": {"type": "array", "items": {**_ITEM, "properties": {"text": {"type": "string"},
                  "status": {"enum": ["active", "completed", "blocked", "abandoned"]}}}},
        "constraints": {"type": "array", "description": "Things that must or must not happen.",
                        "items": {**_ITEM, "properties": {"text": {"type": "string"}, "strength": {"enum": ["hard", "soft"]},
                                  "ctype": {"enum": ["security", "compliance", "performance", "cost", "quality", "style", "scope", "process", "custom"]}}}},
        "decisions": {"type": "array", "description": "Settled choices. Keep a changed decision with status superseded and give its replacement.",
                      "items": {**_ITEM, "properties": {"text": {"type": "string"}, "rationale": {"type": "string"},
                                "rejected_alternatives": {"type": "array", "items": {"type": "string"}},
                                "status": {"enum": ["accepted", "superseded"]}, "superseded_by_text": {"type": "string"}}}},
        "questions": {"type": "array", "description": "Open questions. blocking=true when work waits on the answer.",
                      "items": {**_ITEM, "properties": {"text": {"type": "string"}, "blocking": {"type": "boolean"},
                                "owner": {"type": "string"}, "status": {"enum": ["open", "resolved"]}}}},
        "progress": {"type": "array", "items": {**_ITEM, "properties": {"text": {"type": "string"},
                     "status": {"enum": ["done", "active", "pending", "blocked"]}}}},
        "dependencies": {"type": "array", "items": {"type": "object", "properties": {
            "source": {"type": "string"}, "target": {"type": "string"}, "relation": {"enum": ["depends_on", "blocks", "enables", "derived_from"]},
            "text": {"type": "string"}}, "required": ["source", "target"]}},
        "artifacts": {"type": "array", "items": {"type": "object", "properties": {"name": {"type": "string"}, "uri": {"type": "string"},
                      "type": {"type": "string"}}, "required": ["name"]}},
        "capabilities": {"type": "array", "items": {"type": "object", "properties": {"name": {"type": "string"},
                         "assumed": {"type": "boolean"}, "text": {"type": "string"}}, "required": ["name"]}},
        "preferences": {"type": "array", "items": {"type": "object", "properties": {"key": {"type": "string"},
                        "value": {"type": "string"}}, "required": ["key", "value"]}},
        "restrictions": {"type": "array", "description": "e.g. data that must not go to hosted AI providers",
                         "items": {"type": "object", "properties": {"rule": {"enum": ["no_hosted_providers", "no_external_transfer", "local_only", "custom"]},
                                   "reason": {"type": "string"}}}},
    },
}

TARGETS = ["claude", "chatgpt", "gemini", "local", "generic"]

TOOLS: list[dict[str, Any]] = [
    {
        "name": "pcst_save_state",
        "description": (
            "Save the working state of the current task so it can be continued later or in another model. Fill it from "
            "this conversation: goals, hard constraints (exact numbers and names), settled decisions with what was ruled "
            "out, open questions and who must answer, progress, dependencies, files. Do not include secrets. mode=merge "
            "(default) adds to an existing session; mode=replace overwrites it."
        ),
        "inputSchema": {"type": "object", "properties": {
            "session": {"type": "string", "description": "Short name, e.g. billing-retries. Reuse it to update."},
            "title": {"type": "string"}, "state": STATE_SCHEMA, "mode": {"enum": ["merge", "replace"]},
        }, "required": ["session", "state"]},
        "annotations": {"title": "Save task state", "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "pcst_capture_transcript",
        "description": "Extract state from a raw transcript (text with User:/Assistant: turns, or a list of {role, content}) using PCST's configured extractor.",
        "inputSchema": {"type": "object", "properties": {
            "session": {"type": "string"}, "title": {"type": "string"},
            "transcript": {"description": "Plain text or a list of messages", "anyOf": [{"type": "string"}, {"type": "array"}]},
        }, "required": ["transcript"]},
    },
    {
        "name": "pcst_list_sessions",
        "description": "List saved PCST sessions with a short summary of each.",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "pcst_get_state",
        "description": "Show a session's current state as markdown (ids, protected items, provenance).",
        "inputSchema": {"type": "object", "properties": {"session": {"type": "string"},
                        "include_superseded": {"type": "boolean"}}, "required": ["session"]},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "pcst_handoff",
        "description": "Load a saved session to continue it here. Returns the governed state (secrets scrubbed, restrictions enforced), then, word for word, everything from the conversation the state doesn't already cover, so no fact is lost. No size limit unless you pass a budget; with one, what didn't fit is listed at the end. Follow it as authoritative.",
        "inputSchema": {"type": "object", "properties": {
            "session": {"type": "string"}, "target": {"enum": TARGETS, "description": "The model that will continue"},
            "budget": {"type": "integer", "description": "Optional token limit. Leave it out (or 0) to carry every fact; with a limit, parts that don't fit are listed by name"},
        }, "required": ["session"]},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "pcst_add_item",
        "description": "Add one item to a session, e.g. a new decision or constraint the user just stated.",
        "inputSchema": {"type": "object", "properties": {
            "session": {"type": "string"},
            "kind": {"enum": ["goal", "constraint", "decision", "question", "progress", "artifact", "capability", "preference", "fact", "attempt"]},
            "text": {"type": "string"}, "strength": {"enum": ["hard", "soft"]}, "status": {"type": "string"},
            "blocking": {"type": "boolean"}, "supersedes": {"type": "string", "description": "id of the item this replaces"},
        }, "required": ["session", "kind", "text"]},
    },
    {
        "name": "pcst_update_item",
        "description": "Update an item by id (from pcst_get_state): mark progress done, resolve a question, fix wording, or confirm it.",
        "inputSchema": {"type": "object", "properties": {
            "session": {"type": "string"}, "id": {"type": "string"}, "text": {"type": "string"}, "status": {"type": "string"},
            "strength": {"enum": ["hard", "soft"]}, "blocking": {"type": "boolean"}, "resolution": {"type": "string"},
            "confirm": {"type": "boolean"},
        }, "required": ["session", "id"]},
    },
    {
        "name": "pcst_unsettled",
        "description": "List the few items in a session that the user never settled: things the assistant suggested or stated that nobody answered, and things that were argued but not decided. Show them to the user and ask. Read-only: the user records their answers themselves with `pcst review` or in the web app, so a model can't mark something as agreed.",
        "inputSchema": {"type": "object", "properties": {"session": {"type": "string"},
                        "limit": {"type": "integer", "description": "How many, most important first (default 5)"}},
                        "required": ["session"]},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "pcst_search",
        "description": "Search all saved sessions for items (goals, constraints, decisions, ...) and conversation turns containing some words.",
        "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
        "annotations": {"readOnlyHint": True},
    },
]

PROMPTS = [
    {"name": "save_this_task", "description": "Save the current conversation's task state to PCST",
     "arguments": [{"name": "session", "description": "Session name", "required": True}]},
    {"name": "resume_task", "description": "Continue a saved PCST session in this chat",
     "arguments": [{"name": "session", "description": "Session name", "required": True}]},
]


class Server:
    def __init__(self, db: Optional[str] = None) -> None:
        self.db = db
        self.handlers: dict[str, Callable[[dict[str, Any]], Any]] = {
            "initialize": self.initialize,
            "ping": lambda p: {},
            "tools/list": lambda p: {"tools": TOOLS},
            "tools/call": self.call_tool,
            "prompts/list": lambda p: {"prompts": PROMPTS},
            "prompts/get": self.get_prompt,
            "resources/list": self.list_resources,
            "resources/read": self.read_resource,
            "resources/templates/list": lambda p: {"resourceTemplates": [
                {"uriTemplate": "pcst://session/{session}", "name": "PCST session state", "mimeType": "text/markdown"}]},
        }

    def initialize(self, p: dict[str, Any]) -> dict[str, Any]:
        v = p.get("protocolVersion")
        return {
            "protocolVersion": v if v in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
            "capabilities": {"tools": {"listChanged": False}, "prompts": {"listChanged": False}, "resources": {"listChanged": False}},
            "serverInfo": {"name": "pcst", "title": "PCST: portable task state", "version": __version__},
            "instructions": INSTRUCTIONS,
        }

    # tools ------------------------------------------------------------------
    def call_tool(self, p: dict[str, Any]) -> dict[str, Any]:
        name, args = p.get("name"), p.get("arguments") or {}
        try:
            text = self._tool(name, args)
            return {"content": [{"type": "text", "text": text}], "isError": False}
        except Exception as e:  # noqa: BLE001 - tool errors go back to the model, not the transport
            return {"content": [{"type": "text", "text": f"Error: {e}"}], "isError": True}

    def _tool(self, name: str, a: dict[str, Any]) -> str:
        with Store(self.db) as st:
            if name == "pcst_save_state":
                r = ops.save_structured(st, a["session"], a.get("state") or {}, title=a.get("title"), mode=a.get("mode", "merge"))
                what = ", ".join(f"{n} {k}" for k, n in r["summary"].items())
                warn = f" ({r['rejected_items']} invalid items skipped)" if r["rejected_items"] else ""
                note = "" if r.get("has_record") else (
                    "\n\nThis is your own account of the conversation, so PCST marks it as a self-report. To check it "
                    "against the actual chat, the user can download the app's chat export and run "
                    f"`pcst capture <export> --pick <conversation> --session {r['session']}`.")
                return f"Saved {r['session']} v{r['version']}: {what}{warn}.{note}\n\n" + ops.state_markdown(st.load(r["session"]))
            if name == "pcst_capture_transcript":
                t = a["transcript"]
                text = t if isinstance(t, str) else json.dumps({"messages": t})
                res = ops.capture(st, text=text, session=a.get("session"))
                r = res[0]
                if a.get("title"):
                    doc = st.load(r["session"])
                    doc.session.title = a["title"]
                    st.save(doc, note="title")
                return f"Captured {r['session']} v{r['version']} ({r.get('extractor', '')}).\n\n" + ops.state_markdown(st.load(r["session"]))
            if name == "pcst_list_sessions":
                rows = ops.list_sessions(st)
                if not rows:
                    return "No saved sessions yet."
                return "\n".join(
                    f"- {r['session_id']}: {r['title'] or ''} (v{r['latest_version']}, {', '.join(f'{n} {k}' for k, n in r['summary'].items())}"
                    + (f", {r['blockers']} blocked" if r["blockers"] else "") + ")" for r in rows)
            if name == "pcst_get_state":
                return ops.state_markdown(st.load(a["session"]), bool(a.get("include_superseded")))
            if name == "pcst_handoff":
                budget = a.get("budget")
                r = ops.handoff(st, a["session"], a.get("target") or "claude", budget if budget is not None else None)
                cov = r.get("coverage")
                if cov and not cov["complete"]:
                    return r["text"] + f"\n\n(Note: {cov['missing_count']} of {cov['units']} sentences from the conversation are not in this handover.)"
                return r["text"]
            if name == "pcst_add_item":
                fields = {k: a.get(k) for k in ("strength", "status", "blocking", "supersedes")}
                r = ops.add_item(st, a["session"], a["kind"], a["text"], **fields)
                return f"Added {r['id']} to {r['session']} (v{r['version']})."
            if name == "pcst_update_item":
                changes = {k: a[k] for k in ("text", "status", "strength", "blocking", "resolution") if a.get(k) is not None}
                r = ops.update_item(st, a["session"], a["id"], confirm=bool(a.get("confirm")), **changes)
                return f"Updated {a['id']} in {r['session']} (v{r['version']})."
            if name == "pcst_unsettled":
                items = ops.review(st, a["session"], limit=int(a.get("limit") or 5))["items"]
                if not items:
                    return "Nothing unsettled: every item is the user's own words or already settled."
                return "\n".join(f"- {i['id']} ({'argued, never settled' if i['status'] == 'contested' else 'never answered'}): {i['text']}"
                                 for i in items) + "\n\nAsk the user about these. They record answers with `pcst review " + a["session"] + "` or in the web app."
            if name == "pcst_search":
                hits = ops.search(st, a["query"])
                return "\n".join(f"- {h['session']} {h['id']} ({h['kind']}): {h['text']}" for h in hits) or "No matches."
        raise ValueError(f"unknown tool {name}")

    # prompts / resources --------------------------------------------------------
    def get_prompt(self, p: dict[str, Any]) -> dict[str, Any]:
        name, args = p.get("name"), p.get("arguments") or {}
        sid = args.get("session", "my-task")
        if name == "save_this_task":
            text = (f"Save the state of the task we're working on to PCST as session '{sid}' with pcst_save_state. "
                    "Include goals, hard constraints with exact numbers, settled decisions and what was ruled out, open "
                    "questions and who must answer, progress, dependencies and files. No secrets. Then show me what you saved.")
        elif name == "resume_task":
            with Store(self.db) as st:
                state = ops.handoff(st, sid, "claude", None)["text"]
            text = state
        else:
            raise ValueError(f"unknown prompt {name}")
        return {"description": name, "messages": [{"role": "user", "content": {"type": "text", "text": text}}]}

    def list_resources(self, p: dict[str, Any]) -> dict[str, Any]:
        with Store(self.db) as st:
            return {"resources": [{"uri": f"pcst://session/{s['session_id']}", "name": s["session_id"],
                                   "title": s["title"] or s["session_id"], "mimeType": "text/markdown"} for s in st.sessions()]}

    def read_resource(self, p: dict[str, Any]) -> dict[str, Any]:
        uri = p["uri"]
        sid = uri.split("pcst://session/", 1)[-1]
        with Store(self.db) as st:
            return {"contents": [{"uri": uri, "mimeType": "text/markdown", "text": ops.state_markdown(st.load(sid))}]}

    # transport ------------------------------------------------------------------
    def handle(self, msg: dict[str, Any]) -> Optional[dict[str, Any]]:
        mid, method = msg.get("id"), msg.get("method")
        if method is None:
            return None  # a response to us; we send no requests
        if mid is None:
            return None  # notification (initialized, cancelled, ...)
        fn = self.handlers.get(method)
        if fn is None:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
        try:
            return {"jsonrpc": "2.0", "id": mid, "result": fn(msg.get("params") or {})}
        except Exception as e:  # noqa: BLE001
            traceback.print_exc(file=sys.stderr)
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e)}}

    def serve(self, stdin: Any = None, stdout: Any = None) -> None:
        stdin = stdin or sys.stdin
        stdout = stdout or sys.stdout
        for line in stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                out: Optional[dict[str, Any]] = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
            else:
                batch = msg if isinstance(msg, list) else [msg]
                replies = [r for r in (self.handle(m) for m in batch) if r is not None]
                out = (replies if isinstance(msg, list) else replies[0]) if replies else None  # type: ignore[assignment]
            if out is not None:
                stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
                stdout.flush()


def main(db: Optional[str] = None) -> None:
    # stdout is the protocol channel: make sure nothing else prints there
    real_stdout = sys.stdout
    sys.stdout = sys.stderr
    try:
        Server(db).serve(sys.stdin, real_stdout)
    finally:
        sys.stdout = real_stdout
