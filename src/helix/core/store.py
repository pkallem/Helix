"""SQLite persistence: typed documents, an append-only event log and an analysis cache.

One file, normally ``<repo>/.helix-state/genome.db``. Safe across threads and processes (WAL).
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, TypeVar

from pydantic import BaseModel

from .models import Event

M = TypeVar("M", bound=BaseModel)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS docs (
  kind TEXT NOT NULL, id TEXT NOT NULL, json TEXT NOT NULL,
  updated REAL NOT NULL DEFAULT (julianday('now')),
  PRIMARY KEY (kind, id));
CREATE TABLE IF NOT EXISTS events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, type TEXT NOT NULL,
  ref TEXT NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cache (
  ns TEXT NOT NULL, key TEXT NOT NULL, value BLOB NOT NULL, PRIMARY KEY (ns, key));
"""


class Store:
    def __init__(self, path: str | Path = ":memory:"):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._depth = 0
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None, timeout=30)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.executescript(_SCHEMA)

    @contextmanager
    def atomic(self) -> Iterator[None]:
        """Group reads and writes in one write transaction. Re-entrant.

        Use it around every read-modify-write: it takes the database write lock up front,
        so other processes cannot interleave.
        """
        with self._lock:
            if self._depth == 0:
                self._db.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield
            except BaseException:
                self._depth -= 1
                if self._depth == 0:
                    self._db.execute("ROLLBACK")
                raise
            else:
                self._depth -= 1
                if self._depth == 0:
                    self._db.execute("COMMIT")

    # documents: kind is the lowercase model class name
    def put(self, doc: BaseModel, id: str | None = None) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO docs(kind,id,json) VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET "
                "json=excluded.json, updated=julianday('now')",
                (type(doc).__name__.lower(), id or doc.id, doc.model_dump_json()),  # type: ignore[attr-defined]
            )

    def get(self, model: type[M], id: str) -> M | None:
        with self._lock:
            row = self._db.execute(
                "SELECT json FROM docs WHERE kind=? AND id=?", (model.__name__.lower(), id)
            ).fetchone()
        return model.model_validate_json(row[0]) if row else None

    def all(self, model: type[M]) -> list[M]:
        with self._lock:
            rows = self._db.execute(
                "SELECT json FROM docs WHERE kind=? ORDER BY rowid", (model.__name__.lower(),)
            ).fetchall()
        return [model.model_validate_json(r[0]) for r in rows]

    def delete(self, model: type[BaseModel], id: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM docs WHERE kind=? AND id=?", (model.__name__.lower(), id))

    # events
    def emit(self, type: str, ref: str = "", **data) -> Event:
        ev = Event(type=type, ref=ref, data=data)
        import json

        with self._lock:
            cur = self._db.execute(
                "INSERT INTO events(ts,type,ref,data) VALUES(?,?,?,?)",
                (ev.ts, type, ref, json.dumps(data, default=str)),
            )
        ev.seq = cur.lastrowid or 0
        return ev

    def events(self, after: int = 0, limit: int = 500) -> list[Event]:
        import json

        with self._lock:
            rows = self._db.execute(
                "SELECT seq,ts,type,ref,data FROM events WHERE seq>? ORDER BY seq LIMIT ?", (after, limit)
            ).fetchall()
        return [Event(seq=r[0], ts=r[1], type=r[2], ref=r[3], data=json.loads(r[4])) for r in rows]

    def last_seq(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COALESCE(MAX(seq), 0) FROM events").fetchone()[0]

    # content-addressed cache
    def cache_get(self, ns: str, key: str) -> bytes | None:
        with self._lock:
            row = self._db.execute("SELECT value FROM cache WHERE ns=? AND key=?", (ns, key)).fetchone()
        return row[0] if row else None

    def cache_put(self, ns: str, key: str, value: bytes) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO cache(ns,key,value) VALUES(?,?,?)", (ns, key, value))

    def close(self) -> None:
        with self._lock:
            self._db.close()
