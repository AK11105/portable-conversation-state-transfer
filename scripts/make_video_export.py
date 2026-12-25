"""Build demo/acme-chatgpt-export.zip: a sample ChatGPT export (the real export's shape) with a PDF attachment.

The conversation is written for the demo video. The PDF is a real file with a text layer, so PCST reads it with
pypdf like any uploaded spec; nothing about it is pre-extracted.

    python scripts/make_video_export.py
"""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from make_demo_exports import chatgpt  # noqa: E402
from make_media import pdf  # noqa: E402

SPEC = [
    "Acme Partner API v1.3 - Integration Requirements",
    "",
    "Rate limit: 100 requests per minute per API key.",
    "Clients must never open more than 5 concurrent connections per key.",
    "Webhooks must be acknowledged within 10 seconds or they are retried.",
    "Customer email addresses must not be written to logs.",
]

TURNS = [
    {"role": "user", "content": "We're integrating the Acme partner API into our order sync. The spec is attached. "
     "The goal is to sync orders to Acme every 5 minutes without ever tripping their limits."},
    {"role": "assistant", "content": "Read the spec. The limits that matter: 100 requests per minute per key, at most "
     "5 concurrent connections, webhook acks within 10 seconds, and no customer emails in logs. I suggest a token "
     "bucket at 90 requests per minute to keep headroom."},
    {"role": "user", "content": "Let's go with the token bucket at 90 per minute. We ruled out a fixed sleep between "
     "calls, it's too slow for the backfill. Use Python with httpx."},
    {"role": "assistant", "content": "Done: acme/client.py has the bucket and retries, and tests/test_client.py has 12 "
     "tests, all passing."},
    {"role": "user", "content": "Here's the sandbox key so you can try it: ACME_API_KEY=Zq51HxQ2pLmN8vT4qR7wYzA0bC3dE6fG9hJ"},
    {"role": "assistant", "content": "Thanks. One thing I can't tell from the spec: does the sandbox send webhooks at all?"},
    {"role": "user", "content": "Not sure, that's an open question. Priya at Acme has to confirm, and the webhook "
     "handler is blocked until she does. I'm moving this to Claude tomorrow, so keep it clear."},
]


def main() -> None:
    out = ROOT / "demo" / "acme-chatgpt-export.zip"
    out.parent.mkdir(exist_ok=True)
    tmp = out.parent / ".spec.pdf"
    pdf(tmp, SPEC)
    convs = chatgpt("Acme partner API integration", TURNS)
    first = next(n for n in convs[0]["mapping"].values() if n["message"] and n["message"]["author"]["role"] == "user")
    first["message"]["metadata"]["attachments"] = [{"id": "file-AcmeSpec13", "name": "acme_api_spec_v1.3.pdf",
                                                     "mime_type": "application/pdf"}]
    convs += chatgpt("Weekend trip ideas", [{"role": "user", "content": "Ideas for a weekend near Pune?"},
                                            {"role": "assistant", "content": "Lonavala, Mahabaleshwar or Kolad."}])
    convs += chatgpt("Regex for invoice numbers", [{"role": "user", "content": "Regex for INV-2026-00042 style ids?"},
                                                  {"role": "assistant", "content": r"Try ^INV-\d{4}-\d{5}$"}])
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("conversations.json", json.dumps(convs, indent=1))
        z.write(tmp, "file-AcmeSpec13-acme_api_spec_v1.3.pdf")
        z.writestr("user.json", json.dumps({"id": "user-demo"}))
    tmp.unlink()
    print(out)


if __name__ == "__main__":
    main()
