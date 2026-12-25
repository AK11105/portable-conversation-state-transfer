"""Build the demo files in src/pcst/data from golden scenarios, in the real export shapes:
ChatGPT conversations.json (mapping tree) and Claude.ai conversations.json (chat_messages)."""

from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def chatgpt(title: str, turns: list[dict]) -> list[dict]:
    mapping, parent = {}, None
    root = str(uuid.uuid5(uuid.NAMESPACE_URL, title + "root"))
    mapping[root] = {"id": root, "message": None, "parent": None, "children": []}
    parent = root
    t0 = 1735000000.0
    for i, m in enumerate(turns):
        nid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{title}{i}"))
        role = m["role"] if m["role"] != "tool" else "tool"
        mapping[nid] = {
            "id": nid,
            "message": {
                "id": nid,
                "author": {"role": role, "name": m.get("name")},
                "create_time": t0 + i * 60,
                "content": {"content_type": "text", "parts": [m["content"] if isinstance(m["content"], str) else ""]},
                "metadata": {},
            },
            "parent": parent,
            "children": [],
        }
        mapping[parent]["children"].append(nid)
        parent = nid
    return [{"title": title, "create_time": t0, "update_time": t0 + 3600, "mapping": mapping, "current_node": parent,
             "conversation_id": str(uuid.uuid5(uuid.NAMESPACE_URL, title))}]


def claude(title: str, turns: list[dict]) -> list[dict]:
    msgs = []
    for i, m in enumerate(turns):
        if m["role"] == "tool":
            continue
        text = m["content"] if isinstance(m["content"], str) else " ".join(p.get("text", "") for p in m["content"] if isinstance(p, dict))
        msgs.append({"uuid": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{title}{i}")), "sender": "human" if m["role"] == "user" else "assistant",
                     "text": text, "content": [{"type": "text", "text": text}], "created_at": f"2026-12-20T10:{i:02d}:00Z",
                     "attachments": [], "files": []})
    return [{"uuid": str(uuid.uuid5(uuid.NAMESPACE_URL, title)), "name": title, "created_at": "2026-12-20T10:00:00Z",
             "updated_at": "2026-12-20T11:00:00Z", "chat_messages": msgs}]


def main(out: str) -> None:
    o = Path(out)
    o.mkdir(parents=True, exist_ok=True)
    a = yaml.safe_load((ROOT / "scenarios/dev/dev01_payment_retries.yaml").read_text())
    (o / "demo_billing.chatgpt.json").write_text(json.dumps(chatgpt(a["title"], a["transcript"]), indent=1))
    b = yaml.safe_load((ROOT / "scenarios/heldout_v2/hv02_api_rate_limiter.yaml").read_text())
    (o / "demo_launch.claude.json").write_text(json.dumps(claude(b["title"], b["transcript"]), indent=1))
    print(f"wrote demo exports to {o}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "src/pcst/data"))
