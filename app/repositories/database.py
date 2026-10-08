from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import JSON, String, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


class Base(DeclarativeBase):
    """SQLAlchemy declarative base for persistent caches."""


class CacheRecord(Base):
    __tablename__ = "cache_records"
    namespace: Mapped[str] = mapped_column(String(40), primary_key=True)
    cache_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON)


class SQLiteCache:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(f"sqlite:///{path}")
        Base.metadata.create_all(self.engine)

    def get(self, namespace: str, key: str) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            item = session.get(CacheRecord, {"namespace": namespace, "cache_key": key})
            return item.value if item else None

    def set(self, namespace: str, key: str, value: dict[str, Any]) -> None:
        with Session(self.engine) as session:
            session.merge(CacheRecord(namespace=namespace, cache_key=key, value=value)); session.commit()
