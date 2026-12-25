"""A minimal MCP client, used in the demo video to show real traffic with `pcst mcp`.

It plays the part of an app such as Claude Desktop: starts the server over stdio, then saves the task the way a
model would (pcst_save_state, from the model's own account of the chat), and loads a handoff. Every line it prints
is a real request it sent or a real answer the server returned.

    python scripts/video/mcp_client.py
"""

from __future__ import annotations

import json
import subprocess
import sys

# What a model might report about its own chat. One number is wrong: the spec says 100 requests per minute.
STATE = {
    "goals": [{"text": "Sync orders to Acme every 5 minutes without tripping their limits"}],
    "constraints": [
        {"text": "Stay under 500 requests per minute per key", "strength": "hard"},
        {"text": "Never open more than 5 concurrent connections per key", "strength": "hard"},
    ],
    "decisions": [{"text": "Token bucket at 90 requests per minute", "rejected_alternatives": ["fixed sleep between calls"]}],
    "questions": [{"text": "Does the Acme sandbox send webhooks?", "blocking": True, "owner": "Priya at Acme"}],
}


def main() -> None:
    proc = subprocess.Popen([sys.executable, "-m", "pcst.cli", "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True)
    n = 0

    def call(method: str, params: dict) -> dict:
        nonlocal n
        n += 1
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": method, "params": params}) + "\n")
        proc.stdin.flush()
        return json.loads(proc.stdout.readline())

    def note(method: str) -> None:
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}) + "\n")
        proc.stdin.flush()

    print("-> initialize")
    r = call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "demo-client"}})["result"]
    note("notifications/initialized")
    tools = call("tools/list", {})["result"]["tools"]
    print(f"<- {r['serverInfo']['name']} {r['serverInfo']['version']}, protocol {r['protocolVersion']}, {len(tools)} tools")
    print("-> tools/call pcst_save_state  (the model writes the state from its own account of the chat)")
    out = call("tools/call", {"name": "pcst_save_state", "arguments": {"session": "acme-from-claude", "state": STATE}})
    text = out["result"]["content"][0]["text"]
    for line in [l for l in text.splitlines()[:4] if l.strip()]:
        print("<- " + line)
    print("-> tools/call pcst_handoff  (another app resumes the task)")
    out = call("tools/call", {"name": "pcst_handoff", "arguments": {"session": "acme-from-claude", "target": "chatgpt", "budget": 0}})
    body = out["result"]["content"][0]["text"].splitlines()
    shown = [l for l in body if l.startswith("- ")][:5]
    for line in shown:
        print("<- " + line)
    proc.stdin.close()
    proc.wait(timeout=10)


if __name__ == "__main__":
    main()
