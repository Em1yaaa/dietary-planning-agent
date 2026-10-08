from __future__ import annotations

import json
import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any


class EvaluationSessionError(ValueError):
    def __init__(self, message: str, code: str, status: int = 400) -> None:
        super().__init__(message)
        self.code, self.status = code, status


class EvaluationSessionStore:
    """Durable evaluator sessions. Single Uvicorn worker, per-session serialized turns."""

    def __init__(self, path: Path, ttl_seconds: int = 86400) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path, self.ttl_seconds = path, ttl_seconds
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, "
                       "updated REAL NOT NULL, body TEXT NOT NULL)")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            with db:
                yield db
        finally:
            db.close()

    def resolve(self, user_id: str, session_id: str | None) -> str:
        if session_id:
            self.load(session_id, user_id)
            return session_id
        session_id = "diet-" + uuid.uuid4().hex
        self.save(session_id, user_id, {"states": {}, "history": [], "versions": [], "plan": {}})
        return session_id

    def load(self, session_id: str, user_id: str) -> dict[str, Any]:
        with self.connect() as db:
            row = db.execute("SELECT user_id,updated,body FROM sessions WHERE id=?", (session_id,)).fetchone()
        if not row:
            raise EvaluationSessionError("会话不存在，请不传 session_id 开始新会话。", "session_not_found", 404)
        if row[0] != user_id:
            raise EvaluationSessionError("会话与 userid 不匹配。", "session_user_mismatch", 403)
        if time.time() - row[1] > self.ttl_seconds:
            raise EvaluationSessionError("会话已过期，请开始新会话。", "session_expired", 410)
        return json.loads(row[2])

    def save(self, session_id: str, user_id: str, value: dict[str, Any]) -> None:
        with self.connect() as db:
            db.execute("INSERT INTO sessions VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                       "updated=excluded.updated,body=excluded.body",
                       (session_id, user_id, time.time(), json.dumps(value, ensure_ascii=False)))
