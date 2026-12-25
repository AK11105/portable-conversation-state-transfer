"""Regenerate the media files used by scenarios/multimodal.

Images and audio here are stand-ins: small valid PNG/WAV files. What a vision or speech model would read from
the real photo or voice note is written in each scenario's `media_fixtures` and is reported as "fixture:*".
The PDF is real: it has a text layer, and the benchmark extracts it with pypdf, no fixture involved.

    python scripts/make_media.py scenarios/multimodal/media
"""

from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path


def png(path: Path, w: int, h: int, rgb: tuple[int, int, int]) -> None:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    path.write_bytes(data)


def wav(path: Path, seconds: float = 1.0, rate: int = 16000) -> None:
    n = int(seconds * rate)
    pcm = b"\x00\x00" * n
    hdr = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
    path.write_bytes(hdr + b"data" + struct.pack("<I", len(pcm)) + pcm)


def pdf(path: Path, lines: list[str]) -> None:
    """Minimal one-page PDF with a real text layer (Helvetica)."""
    def esc(t: str) -> str:
        return t.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    stream = "BT /F1 11 Tf 50 780 Td 14 TL " + " ".join(f"({esc(l)}) Tj T*" for l in lines) + " ET"
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{off:010d} 00000 n \n".encode() for off in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(out)


SPEC_LINES = [
    "Partner Upload API v2 - Integration Requirements",
    "Version 1.3, approved by Platform Architecture",
    "",
    "1. Authentication",
    "All endpoints must require OAuth 2.0 client credentials. API keys are not accepted.",
    "",
    "2. Limits",
    "Maximum request payload: 256 KB per request. Larger uploads must use the chunked endpoint /v2/upload/chunks.",
    "Clients must retry 429 responses with exponential backoff and honour the Retry-After header.",
    "",
    "3. Data handling",
    "Uploaded files are retained for 30 days and then deleted.",
]


def main(out: str) -> None:
    d = Path(out)
    d.mkdir(parents=True, exist_ok=True)
    png(d / "whiteboard_architecture.png", 64, 48, (240, 240, 235))
    wav(d / "voice_note_manager.wav", 1.0)
    pdf(d / "partner_api_spec_v1.3.pdf", SPEC_LINES)
    png(d / "error_413.png", 64, 32, (30, 30, 30))
    png(d / "slack_arch_review.png", 64, 48, (255, 255, 255))
    png(d / "terminal_env.png", 64, 32, (10, 10, 10))
    print(f"wrote media to {d}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "scenarios/multimodal/media")
