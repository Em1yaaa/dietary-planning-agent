from __future__ import annotations

import threading

from app.conversation.models import ConversationTraceRecord


class ConversationTraceStore:
    def __init__(self, max_per_conversation: int = 100) -> None:
        self.max_per_conversation = max_per_conversation
        self._records: dict[str, list[dict]] = {}
        self._lock = threading.RLock()

    def append(self, record: ConversationTraceRecord) -> None:
        with self._lock:
            rows = self._records.setdefault(record.conversation_id, [])
            rows.append(record.model_dump(mode="json"))
            del rows[:-self.max_per_conversation]

    def list(self, conversation_id: str) -> list[dict]:
        with self._lock:
            return list(self._records.get(conversation_id, []))
