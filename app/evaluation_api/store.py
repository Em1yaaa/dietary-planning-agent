from __future__ import annotations

import json
import sqlite3
import threading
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
        # journal_mode 是库级持久设置，只在建库时设一次。
        # 这里**不用 WAL**：Windows 下多个连接并发 mmap 同一个 -shm 文件时，
        # 连接关闭的竞争会让后来的连接拿不到写锁，直接报
        # "attempt to write a readonly database"，而这个错误不可重试。
        # 单 worker + 进程内写锁的部署形态下，DELETE 模式已经够用且更稳。
        db = sqlite3.connect(self.path, timeout=30)
        try:
            db.execute("PRAGMA journal_mode=DELETE")
            db.execute("PRAGMA synchronous=NORMAL")
            db.execute("CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, "
                       "updated REAL NOT NULL, body TEXT NOT NULL)")
            db.commit()
        finally:
            # ``with sqlite3.connect(...)`` 只管事务不管关闭，会泄漏句柄并长期持锁。
            db.close()
        # 单 worker 部署下，进程内串行化写入比依赖 SQLite 文件锁更可靠：
        # WAL 只允许一个 writer，排队时间一长客户端就先超时了。
        self._write_lock = threading.Lock()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=30)
        try:
            db.execute("PRAGMA busy_timeout=30000")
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
        body = json.dumps(value, ensure_ascii=False)
        with self._write_lock, self.connect() as db:
            db.execute("INSERT INTO sessions VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                       "updated=excluded.updated,body=excluded.body",
                       (session_id, user_id, time.time(), body))
