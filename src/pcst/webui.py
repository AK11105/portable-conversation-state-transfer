"""Local web UI: `pcst ui` opens http://127.0.0.1:8765 in your browser.

Browse sessions, read and correct the state (your edits are marked as confirmed and outrank extraction),
see where every item came from, capture a new chat by pasting or dropping an export, and preview and copy
the handoff for Claude, ChatGPT, Gemini or a local model.

Stdlib only. Binds to localhost, checks the Host header, and requires a per-launch token on every API call,
so other web pages can't read or change your state.
"""

from __future__ import annotations

import base64
import json
import secrets
import tempfile
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qsl, unquote, urlparse

from . import __version__, ops
from .config import Config
from .store import Store


def _index_html(token: str) -> bytes:
    html = (resources.files("pcst") / "webui" / "index.html").read_text(encoding="utf-8")
    return html.replace("__PCST_TOKEN__", token).replace("__PCST_VERSION__", __version__).encode("utf-8")


class App:
    def __init__(self, db: Optional[str] = None, token: Optional[str] = None) -> None:
        self.db = db
        self.token = token or secrets.token_urlsafe(24)
        self.lock = threading.Lock()

    def store(self) -> Store:
        return Store(self.db)

    # routes -----------------------------------------------------------------
    def route(self, method: str, path: str, body: dict[str, Any]) -> tuple[int, Any]:
        parts = [unquote(p) for p in path.strip("/").split("/")]
        if parts[:1] != ["api"]:
            return 404, {"error": "not found"}
        parts = parts[1:]
        with self.lock, self.store() as st:
            if parts == ["sessions"] and method == "GET":
                return 200, ops.list_sessions(st)
            if parts == ["search"] and method == "GET":
                return 200, ops.search(st, body.get("q", ""))
            if parts == ["config"]:
                if method == "GET":
                    from dataclasses import asdict

                    return 200, asdict(Config.load())
                cfg = Config.load()
                for k in ("default_target", "default_budget", "fill", "extractor", "provider", "model"):
                    if k in body:
                        setattr(cfg, k, body[k])
                cfg.save()
                return 200, {"ok": True}
            if parts == ["capture", "list"] and method == "POST":
                path_ = self._upload(body)
                from .importers import load_conversations

                convs = load_conversations(path_)
                return 200, [{"n": i + 1, "id": c.id, "title": c.title, "turns": c.turns, "created": c.created} for i, c in enumerate(convs)]
            if parts == ["capture"] and method == "POST":
                if body.get("text"):
                    res = ops.capture(st, text=body["text"], session=body.get("session") or None)
                else:
                    res = ops.capture(st, self._upload(body), session=body.get("session") or None, selector=body.get("pick"),
                                      take_all=bool(body.get("all")))
                return 200, res
            if len(parts) >= 2 and parts[0] == "sessions":
                sid = parts[1]
                if len(parts) == 2:
                    if method == "GET":
                        doc = st.load(sid)
                        return 200, {
                            "doc": json.loads(doc.to_json()),
                            "versions": st.versions(sid),
                            "transfers": list(st.transfers(sid))[-10:],
                            "turns": len(st.events(sid)),
                        }
                    if method == "DELETE":
                        st.delete(sid)
                        return 200, {"deleted": sid}
                if parts[2:] == ["handoff"] and method == "POST":
                    budget = body.get("budget")
                    return 200, ops.handoff(st, sid, body.get("target") or "claude", int(budget) if budget not in (None, "") else None,
                                            body.get("fill"))
                if parts[2:] == ["items"] and method == "POST":
                    fields = {k: body.get(k) for k in ("strength", "status", "blocking", "supersedes")}
                    return 200, ops.add_item(st, sid, body["kind"], body["text"], **fields)
                if len(parts) == 4 and parts[2] == "items":
                    if method == "PATCH":
                        changes = {k: v for k, v in (body.get("changes") or {}).items() if v not in (None, "")}
                        return 200, ops.update_item(st, sid, parts[3], confirm=bool(body.get("confirm")), **changes)
                    if method == "DELETE":
                        return 200, ops.remove_item(st, sid, parts[3])
                if parts[2:] == ["review"]:
                    if method == "GET":
                        return 200, ops.review(st, sid)
                    if method == "POST":
                        return 200, ops.review(st, sid, {str(k): str(v) for k, v in (body.get("answers") or {}).items()})
                if parts[2:] == ["resolve"] and method == "POST":
                    return 200, ops.resolve_conflict(st, sid, body["keep"], body["drop"])
                if parts[2:] == ["version"] and method == "GET":
                    return 200, json.loads(st.load(sid, int(body.get("v", 1))).to_json())
        return 404, {"error": "not found"}

    def _upload(self, body: dict[str, Any]) -> Path:
        name = Path(body.get("filename") or "upload.json").name
        data = base64.b64decode(body["content_b64"])
        d = Path(tempfile.mkdtemp(prefix="pcst-upload-"))
        p = d / name
        p.write_bytes(data)
        return p


def make_handler(app: App, allowed_hosts: set[str]) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = f"pcst/{__version__}"

        def log_message(self, fmt: str, *args: Any) -> None:  # quiet
            pass

        def _send(self, code: int, payload: Any, ctype: str = "application/json") -> None:
            data = payload if isinstance(payload, bytes) else json.dumps(payload, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'unsafe-inline'")
            self.end_headers()
            self.wfile.write(data)

        def _guard(self) -> bool:
            host = (self.headers.get("Host") or "").split(":")[0]
            if host not in allowed_hosts:
                self._send(403, {"error": "forbidden host"})
                return False
            return True

        def _api(self, method: str) -> None:
            if not self._guard():
                return
            if self.headers.get("X-PCST-Token") != app.token:
                self._send(403, {"error": "missing or wrong token"})
                return
            n = int(self.headers.get("Content-Length") or 0)
            body: dict[str, Any] = {}
            if n:
                try:
                    body = json.loads(self.rfile.read(n).decode())
                except json.JSONDecodeError:
                    self._send(400, {"error": "invalid JSON"})
                    return
            url = urlparse(self.path)
            if url.query and method == "GET":
                body.update(dict(parse_qsl(url.query)))
            try:
                code, payload = app.route(method, url.path, body)
            except KeyError as e:
                code, payload = 404, {"error": str(e.args[0]) if e.args else "not found"}
            except (ValueError, SystemExit) as e:
                code, payload = 400, {"error": str(e)}
            except Exception as e:  # noqa: BLE001
                code, payload = 500, {"error": f"{type(e).__name__}: {e}"}
            self._send(code, payload)

        def do_GET(self) -> None:  # noqa: N802
            if self.path.startswith("/api/"):
                return self._api("GET")
            if not self._guard():
                return
            if urlparse(self.path).path in ("/", "/index.html"):
                return self._send(200, _index_html(app.token), "text/html; charset=utf-8")
            self._send(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            self._api("POST")

        def do_PATCH(self) -> None:  # noqa: N802
            self._api("PATCH")

        def do_DELETE(self) -> None:  # noqa: N802
            self._api("DELETE")

    return Handler


def make_server(db: Optional[str] = None, host: str = "127.0.0.1", port: int = 8765) -> tuple[ThreadingHTTPServer, App]:
    app = App(db)
    allowed = {"127.0.0.1", "localhost", host}
    srv = ThreadingHTTPServer((host, port), make_handler(app, allowed))
    return srv, app


def serve(db: Optional[str] = None, host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    srv, _ = make_server(db, host, port)
    url = f"http://{'localhost' if host == '127.0.0.1' else host}:{srv.server_address[1]}/"
    print(f"PCST UI on {url}  (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
