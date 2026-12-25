"""SQLite store: sessions, append-only versioned PCS snapshots, raw events, transfer audit log.

One file, no server. Versions are immutable (FR-031); every transfer is recorded (INV-003).
Default location: $PCST_HOME/pcst.sqlite, else ./.pcst/pcst.sqlite.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterator, Optional

from .events import Event
from .schema import PCSDocument, utcnow

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sessions (
  session_id TEXT PRIMARY KEY,
  title TEXT,
  source_provider TEXT,
  parent_session_id TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  latest_version INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS versions (
  session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
  version INTEGER NOT NULL,
  content_hash TEXT NOT NULL,
  doc_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  note TEXT,
  PRIMARY KEY (session_id, version)
);
CREATE TABLE IF NOT EXISTS events (
  session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
  event_id TEXT NOT NULL,
  idx INTEGER NOT NULL,
  role TEXT NOT NULL,
  content TEXT NOT NULL,
  name TEXT,
  PRIMARY KEY (session_id, event_id)
);
CREATE TABLE IF NOT EXISTS transfers (
  transfer_id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL,
  version INTEGER NOT NULL,
  target TEXT NOT NULL,
  intent TEXT NOT NULL,
  status TEXT NOT NULL,
  report_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sources (
  source_key TEXT PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE
);
"""


def default_path() -> Path:
    from .config import home

    return home() / "pcst.sqlite"


class Store:
    def __init__(self, path: Optional[str | Path] = None) -> None:
        self.path = Path(path) if path else default_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA_SQL)

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # sessions / versions --------------------------------------------------
    def save(self, doc: PCSDocument, note: str = "") -> int:
        """Persist a new immutable version. Idempotent: an unchanged state returns the existing version."""
        sid = doc.session.session_id
        now = utcnow()
        row = self.conn.execute("SELECT latest_version FROM sessions WHERE session_id=?", (sid,)).fetchone()
        h = doc.content_hash()
        if row:
            latest = row[0]
            prev = self.conn.execute(
                "SELECT content_hash FROM versions WHERE session_id=? AND version=?", (sid, latest)
            ).fetchone()
            if prev and prev[0] == h:
                return latest
            version = latest + 1
        else:
            version = 1
            self.conn.execute(
                "INSERT INTO sessions(session_id,title,source_provider,parent_session_id,created_at,updated_at,latest_version) "
                "VALUES (?,?,?,?,?,?,0)",
                (sid, doc.session.title, doc.session.source_provider, doc.session.parent_session_id, now, now),
            )
        doc.session.version = version
        doc.session.updated_at = now
        doc.log("persist", actor="store", version=version, content_hash=h)
        self.conn.execute(
            "INSERT INTO versions(session_id,version,content_hash,doc_json,created_at,note) VALUES (?,?,?,?,?,?)",
            (sid, version, h, doc.to_json(indent=None), now, note),
        )
        self.conn.execute("UPDATE sessions SET latest_version=?, updated_at=?, title=COALESCE(?, title) WHERE session_id=?", (version, now, doc.session.title, sid))
        self.conn.commit()
        return version

    def load(self, session_id: str, version: Optional[int] = None) -> PCSDocument:
        if version is None:
            row = self.conn.execute(
                "SELECT doc_json FROM versions WHERE session_id=? ORDER BY version DESC LIMIT 1", (session_id,)
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT doc_json FROM versions WHERE session_id=? AND version=?", (session_id, version)
            ).fetchone()
        if not row:
            raise KeyError(f"no state for session {session_id!r}" + (f" version {version}" if version else ""))
        return PCSDocument.from_json(row[0])

    def exists(self, session_id: str) -> bool:
        return self.conn.execute("SELECT 1 FROM sessions WHERE session_id=?", (session_id,)).fetchone() is not None

    def sessions(self) -> list[dict[str, Any]]:
        cur = self.conn.execute(
            "SELECT session_id,title,source_provider,latest_version,updated_at FROM sessions ORDER BY updated_at DESC"
        )
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

    def versions(self, session_id: str) -> list[dict[str, Any]]:
        cur = self.conn.execute(
            "SELECT version,content_hash,created_at,note FROM versions WHERE session_id=? ORDER BY version", (session_id,)
        )
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

    def delete(self, session_id: str) -> None:
        """Secure-ish deletion (FR-033): removes all versions, events and transfer records for the session."""
        self.conn.execute("DELETE FROM transfers WHERE session_id=?", (session_id,))
        self.conn.execute("DELETE FROM sources WHERE session_id=?", (session_id,))
        self.conn.execute("DELETE FROM sessions WHERE session_id=?", (session_id,))
        self.conn.commit()
        self.conn.execute("VACUUM")

    # sources (which export conversation a session came from) ---------------
    def session_for_source(self, key: str) -> Optional[str]:
        row = self.conn.execute("SELECT session_id FROM sources WHERE source_key=?", (key,)).fetchone()
        return row[0] if row and self.exists(row[0]) else None

    def link_source(self, key: str, session_id: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO sources(source_key, session_id) VALUES (?,?)", (key, session_id))
        self.conn.commit()

    # events -----------------------------------------------------------------
    def add_events(self, session_id: str, events: list[Event]) -> int:
        n = 0
        for e in events:
            cur = self.conn.execute(
                "INSERT OR IGNORE INTO events(session_id,event_id,idx,role,content,name) VALUES (?,?,?,?,?,?)",
                (session_id, e.event_id, e.index, e.role, e.content, e.name),
            )
            n += cur.rowcount
        self.conn.commit()
        return n

    def events(self, session_id: str) -> list[Event]:
        rows = self.conn.execute(
            "SELECT event_id,idx,role,content,name FROM events WHERE session_id=? ORDER BY idx", (session_id,)
        ).fetchall()
        return [Event(event_id=r[0], index=r[1], role=r[2], content=r[3], name=r[4]) for r in rows]

    # transfers ----------------------------------------------------------------
    def record_transfer(self, session_id: str, version: int, target: str, intent: str, status: str, report: dict) -> int:
        cur = self.conn.execute(
            "INSERT INTO transfers(session_id,version,target,intent,status,report_json,created_at) VALUES (?,?,?,?,?,?,?)",
            (session_id, version, target, intent, status, json.dumps(report), utcnow()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def transfers(self, session_id: Optional[str] = None) -> Iterator[dict[str, Any]]:
        q = "SELECT transfer_id,session_id,version,target,intent,status,report_json,created_at FROM transfers"
        args: tuple = ()
        if session_id:
            q += " WHERE session_id=?"
            args = (session_id,)
        for r in self.conn.execute(q + " ORDER BY transfer_id", args):
            yield {
                "transfer_id": r[0],
                "session_id": r[1],
                "version": r[2],
                "target": r[3],
                "intent": r[4],
                "status": r[5],
                "report": json.loads(r[6]),
                "created_at": r[7],
            }
