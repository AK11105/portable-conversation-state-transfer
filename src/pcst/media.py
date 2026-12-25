"""Multimodal content: a content-addressed media store and derivers that turn media into text, once.

Media in a chat (screenshots, whiteboard photos, voice notes, PDFs, videos) are first-class artifacts:

  * bytes go into a content-addressed store (sha256), never into the state document
  * each artifact gets a *derived text form* exactly once, cached by (sha256, method):
        image     vision model: OCR of all visible text + a short description      (VisionDeriver)
        audio     speech-to-text                                                   (SpeechDeriver)
        video     keyframes via ffmpeg -> vision, audio track -> speech             (VideoDeriver)
        document  PDF text extraction (pypdf), or plain decode for text formats    (PdfDeriver, TextDeriver)
  * the derivation's method and confidence travel with every fact extracted from it, so a hard constraint
    that only appears in a screenshot is still a hard constraint, with provenance that says so

Adapters later decide, per target, whether to send the original (target can read that modality) or the
derived text (target can't), and record which one they did in the transfer report.

FixtureDeriver returns pre-written derivations. The benchmark uses it for images and audio because this
build environment has no vision or speech model; every result produced that way is labelled "fixture".
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Protocol

from .events import Event, MediaPart
from .providers import default_model

# ----------------------------------------------------------------------------- store


class MediaStore:
    """Blobs under <root>/<sha[:2]>/<sha>; a small SQLite index for metadata and cached derivations."""

    def __init__(self, root: Optional[str | Path] = None) -> None:
        if root is None:
            from .config import home

            root = home() / "media"
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.root / "index.sqlite")
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS blobs (sha256 TEXT PRIMARY KEY, mime TEXT, name TEXT, size INTEGER);
            CREATE TABLE IF NOT EXISTS derivations (
              sha256 TEXT NOT NULL, method TEXT NOT NULL, text TEXT NOT NULL, confidence REAL NOT NULL,
              meta TEXT, PRIMARY KEY (sha256, method));
            """
        )

    def put(self, data: bytes, mime: Optional[str] = None, name: Optional[str] = None) -> str:
        sha = hashlib.sha256(data).hexdigest()
        path = self.path(sha)
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        self.db.execute("INSERT OR IGNORE INTO blobs(sha256,mime,name,size) VALUES (?,?,?,?)", (sha, mime, name, len(data)))
        self.db.commit()
        return sha

    def path(self, sha: str) -> Path:
        return self.root / sha[:2] / sha

    def has(self, sha: str) -> bool:
        return self.path(sha).exists()

    def get(self, sha: str) -> bytes:
        return self.path(sha).read_bytes()

    def cached(self, sha: str, method_prefix: str = "") -> Optional["Derivation"]:
        row = self.db.execute(
            "SELECT method,text,confidence FROM derivations WHERE sha256=? AND method LIKE ? ORDER BY confidence DESC LIMIT 1",
            (sha, method_prefix + "%"),
        ).fetchone()
        return Derivation(text=row[1], method=row[0], confidence=row[2], cached=True) if row else None

    def save_derivation(self, sha: str, d: "Derivation") -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO derivations(sha256,method,text,confidence,meta) VALUES (?,?,?,?,?)",
            (sha, d.method, d.text, d.confidence, json.dumps(d.meta or {})),
        )
        self.db.commit()

    def close(self) -> None:
        self.db.close()


def absorb(events: Iterable[Event], store: MediaStore, base_dir: Optional[Path] = None) -> int:
    """Move media bytes (inline base64 or local paths) into the store; set sha256/size on each part."""
    n = 0
    for ev in events:
        for m in ev.media:
            data: Optional[bytes] = None
            if m.data_b64:
                data = base64.b64decode(m.data_b64)
            elif m.path:
                p = Path(m.path)
                if not p.is_absolute() and base_dir is not None:
                    p = base_dir / p
                if p.exists():
                    data = p.read_bytes()
            if data is not None:
                m.sha256 = store.put(data, m.mime, m.name)
                m.size_bytes = len(data)
                m.data_b64 = None
                n += 1
    return n


# ----------------------------------------------------------------------------- derivers


@dataclass
class Derivation:
    text: str
    method: str
    confidence: float
    cached: bool = False
    meta: Optional[dict[str, Any]] = None


class Deriver(Protocol):
    method: str

    def can(self, part: MediaPart) -> bool: ...

    def derive(self, part: MediaPart, data: Optional[bytes]) -> Derivation: ...


class TextDeriver:
    method = "decode"

    def can(self, part: MediaPart) -> bool:
        return bool(part.mime) and (part.mime.startswith("text/") or part.mime in ("application/json", "text/csv"))

    def derive(self, part: MediaPart, data: Optional[bytes]) -> Derivation:
        if data is None:
            raise ValueError("no bytes")
        return Derivation(data.decode("utf-8", errors="replace"), self.method, 1.0)


class PdfDeriver:
    method = "pdf-text:pypdf"

    def can(self, part: MediaPart) -> bool:
        return part.mime == "application/pdf"

    def derive(self, part: MediaPart, data: Optional[bytes]) -> Derivation:
        if data is None:
            raise ValueError("no bytes")
        try:
            import io

            from pypdf import PdfReader
        except ImportError as e:  # pragma: no cover
            raise RuntimeError("PDF text extraction needs `pip install pcst[media]` (pypdf)") from e
        reader = PdfReader(io.BytesIO(data))
        pages = [(p.extract_text() or "").strip() for p in reader.pages]
        text = "\n\n".join(f"[page {i + 1}] {t}" for i, t in enumerate(pages) if t)
        # scanned PDFs have no text layer: low confidence tells the planner to prefer the original
        conf = 0.95 if text else 0.1
        return Derivation(text or "[no text layer: scanned document, needs OCR]", self.method, conf, meta={"pages": len(pages)})


VISION_PROMPT = (
    "Transcribe every piece of readable text in this image exactly, then describe in two sentences what the image "
    "shows. If it shows a decision, rule, number, date, name or status, state it plainly. Output plain text: first "
    "'TEXT:' then 'DESCRIPTION:'."
)


class VisionDeriver:
    """Caption + OCR with a vision model. client(provider_request) -> str; defaults to pcst.providers."""

    def __init__(self, provider: str = "anthropic", model: Optional[str] = None, client: Optional[Callable[[dict], str]] = None):
        self.provider = provider
        self.model = model
        self.method = f"vision:{provider}"
        if client is None:
            from .providers import CLIENTS

            client = CLIENTS[provider]
        self.client = client

    def can(self, part: MediaPart) -> bool:
        return part.modality == "image"

    def derive(self, part: MediaPart, data: Optional[bytes]) -> Derivation:
        if data is None:
            raise ValueError("no bytes")
        b64 = base64.b64encode(data).decode()
        mime = part.mime or "image/png"
        if self.provider == "anthropic":
            req = {
                "model": self.model or default_model("anthropic"),
                "max_tokens": 4096,
                "messages": [{"role": "user", "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}},
                    {"type": "text", "text": VISION_PROMPT}]}],
            }
        else:
            req = {
                "model": self.model or default_model("openai"),
                "messages": [{"role": "user", "content": [
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                    {"type": "text", "text": VISION_PROMPT}]}],
            }
        return Derivation(self.client(req).strip(), self.method, 0.8)


class SpeechDeriver:
    """Speech-to-text via an OpenAI-compatible /audio/transcriptions endpoint (OpenAI, or local whisper servers)."""

    def __init__(self, base_url: Optional[str] = None, api_key: Optional[str] = None, model: str = "whisper-1",
                 transcribe: Optional[Callable[[bytes, str, str], str]] = None):
        self.base_url = (base_url or os.environ.get("PCST_ASR_BASE_URL") or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        self.api_key = api_key or os.environ.get("PCST_ASR_API_KEY") or os.environ.get("OPENAI_API_KEY")
        self.model = model
        self.method = f"asr:{model}"
        self._transcribe = transcribe or self._http

    def can(self, part: MediaPart) -> bool:
        return part.modality == "audio"

    def _http(self, data: bytes, filename: str, mime: str) -> str:
        import urllib.request
        import uuid

        boundary = uuid.uuid4().hex
        body = b"".join([
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\n{self.model}\r\n".encode(),
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\nContent-Type: {mime}\r\n\r\n".encode(),
            data,
            f"\r\n--{boundary}--\r\n".encode(),
        ])
        headers = {"content-type": f"multipart/form-data; boundary={boundary}"}
        if self.api_key:
            headers["authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(f"{self.base_url}/audio/transcriptions", data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=300) as resp:
            return json.loads(resp.read().decode()).get("text", "")

    def derive(self, part: MediaPart, data: Optional[bytes]) -> Derivation:
        if data is None:
            raise ValueError("no bytes")
        text = self._transcribe(data, part.name or "audio.wav", part.mime or "audio/wav")
        return Derivation(text.strip(), self.method, 0.85)


class VideoDeriver:
    """Keyframes every `every_s` seconds through a VisionDeriver, plus the audio track through a SpeechDeriver.

    Needs ffmpeg on PATH. Either sub-deriver may be None, in which case that half is skipped and the
    confidence is lowered accordingly.
    """

    def __init__(self, vision: Optional[VisionDeriver], speech: Optional[SpeechDeriver], every_s: float = 10.0, max_frames: int = 8):
        self.vision, self.speech, self.every_s, self.max_frames = vision, speech, every_s, max_frames
        self.method = f"video:{vision.method if vision else 'no-vision'}+{speech.method if speech else 'no-asr'}"

    def can(self, part: MediaPart) -> bool:
        return part.modality == "video" and shutil.which("ffmpeg") is not None

    def derive(self, part: MediaPart, data: Optional[bytes]) -> Derivation:
        if data is None:
            raise ValueError("no bytes")
        out: list[str] = []
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "in"
            src.write_bytes(data)
            if self.vision:
                subprocess.run(
                    ["ffmpeg", "-loglevel", "error", "-i", str(src), "-vf", f"fps=1/{self.every_s}", "-frames:v",
                     str(self.max_frames), str(Path(tmp) / "f%03d.png")], check=True)
                for i, f in enumerate(sorted(Path(tmp).glob("f*.png"))):
                    d = self.vision.derive(MediaPart(part_id=f"{part.part_id}.f{i}", modality="image", mime="image/png"), f.read_bytes())
                    out.append(f"[frame at ~{i * self.every_s:.0f}s] {d.text}")
            if self.speech:
                wav = Path(tmp) / "a.wav"
                r = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", str(wav)])
                if r.returncode == 0 and wav.exists():
                    d = self.speech.derive(MediaPart(part_id=f"{part.part_id}.a", modality="audio", mime="audio/wav", name="a.wav"), wav.read_bytes())
                    out.append(f"[audio transcript] {d.text}")
        conf = 0.75 if (self.vision and self.speech) else 0.5
        return Derivation("\n".join(out), self.method, conf)


class FixtureDeriver:
    """Pre-written derivations keyed by media name or sha256. Used where no real model is available; the method
    is always reported as 'fixture:<label>' so results can't be mistaken for real model output."""

    def __init__(self, fixtures: dict[str, dict[str, Any]]):
        self.fixtures = fixtures
        self.method = "fixture"

    def can(self, part: MediaPart) -> bool:
        return (part.name in self.fixtures) or (part.sha256 in self.fixtures)

    def derive(self, part: MediaPart, data: Optional[bytes]) -> Derivation:
        fx = self.fixtures.get(part.name or "") or self.fixtures[part.sha256 or ""]
        return Derivation(fx["text"], f"fixture:{fx.get('method', 'manual')}", float(fx.get("confidence", 0.8)))


def default_derivers(provider: Optional[str] = None) -> list[Any]:
    """Offline derivers always; model-backed ones only when a provider is configured."""
    ds: list[Any] = [TextDeriver(), PdfDeriver()]
    if provider:
        vision = VisionDeriver(provider)
        ds.append(vision)
        speech = SpeechDeriver() if (os.environ.get("OPENAI_API_KEY") or os.environ.get("PCST_ASR_BASE_URL")) else None
        if speech:
            ds.append(speech)
        ds.append(VideoDeriver(vision, speech))
    return ds


def derive_all(events: Iterable[Event], derivers: list[Any], store: Optional[MediaStore] = None) -> dict[str, Derivation]:
    """Fill derived_text on every media part. Cached per (sha256, method): never redone per transfer."""
    out: dict[str, Derivation] = {}
    for ev in events:
        for m in ev.media:
            if m.derived_text is not None:
                continue
            data = store.get(m.sha256) if (store and m.sha256 and store.has(m.sha256)) else None
            for d in derivers:
                if not d.can(m):
                    continue
                cached = store.cached(m.sha256, d.method) if (store and m.sha256) else None
                try:
                    res = cached or d.derive(m, data)
                except Exception as e:  # noqa: BLE001 - a failed derivation degrades, it doesn't stop ingest
                    res = Derivation(f"[derivation failed: {type(e).__name__}]", f"{d.method}:failed", 0.0)
                    continue
                if store and m.sha256 and not res.cached:
                    store.save_derivation(m.sha256, res)
                m.derived_text, m.derived_method, m.derived_confidence = res.text, res.method, res.confidence
                out[m.part_id] = res
                break
    return out
