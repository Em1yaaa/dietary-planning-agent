"""数据库连接：MySQL 为主、SQLite 为离线回退。

为什么要单独一层：
1. 报告第 8 页把数据层写成 MySQL，但单机演示/离线评测不能强制依赖 MySQL 服务；
2. SQLite 与 MySQL 在 JSON 类型、字符集、时区上有差异，集中在这里处理，
   业务代码不需要感知方言；
3. 通过 ``DATABASE_URL`` 一个变量切换，部署与本地开发共用一套模型定义。

环境变量：
- ``DATABASE_URL``：完整 SQLAlchemy URL，优先级最高。
  例：``mysql+pymysql://root:root@127.0.0.1:3306/fotile_diet?charset=utf8mb4``
- ``APP_DATABASE_PATH``：仅 SQLite 回退时使用，指向 .db 文件。

MySQL URL 可以直接写 ``mysql://``，本模块会自动补上 ``+pymysql`` 驱动。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.engine import URL, make_url

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SQLITE = ROOT / "data" / "fotile_product.db"

logger = logging.getLogger(__name__)


def database_url(database_path: Path | None = None) -> str:
    """解析当前应使用的数据库 URL。"""
    configured = os.getenv("DATABASE_URL", "").strip()
    if configured:
        if configured.startswith("mysql://"):
            configured = "mysql+pymysql://" + configured[len("mysql://"):]
        return configured
    path = database_path or Path(os.getenv("APP_DATABASE_PATH", "").strip() or DEFAULT_SQLITE)
    if not path.is_absolute():
        path = ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{path}"


def is_mysql(url: str) -> bool:
    return url.startswith("mysql")


def _mysql_target(url: str) -> tuple[URL, str]:
    parsed = make_url(url)
    return parsed, parsed.database or ""


def ensure_mysql_database(url: str) -> None:
    """目标库不存在时自动创建（utf8mb4，避免中文标签乱码）。"""
    parsed, database = _mysql_target(url)
    if not database:
        raise ValueError("DATABASE_URL 缺少数据库名")
    server_url = parsed.set(database="mysql")
    engine = create_engine(server_url, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            conn.execute(text(
                f"CREATE DATABASE IF NOT EXISTS `{database}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            ))
            conn.commit()
    finally:
        engine.dispose()


def _sqlite_engine(database_path: Path | None = None) -> tuple[Engine, str]:
    path = database_path or Path(os.getenv("APP_DATABASE_PATH", "").strip() or DEFAULT_SQLITE)
    if not path.is_absolute():
        path = ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)
    url = f"sqlite:///{path}"
    engine = create_engine(
        url,
        connect_args={"check_same_thread": False, "timeout": 20},
        pool_pre_ping=True,
        future=True,
    )

    # 校园网多人同时演示时，登录日志、推荐日志都会写库。SQLite 默认是回滚日志模式，
    # 一个写事务会把整库锁住，第二个写入直接抛 "database is locked"。
    # WAL 让读不阻塞写，busy_timeout 把冲突从"立刻报错"改成"排队等 20 秒"。
    @event.listens_for(engine, "connect")
    def _sqlite_concurrency_pragmas(dbapi_connection, _connection_record):  # noqa: ANN001
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA busy_timeout=20000")
        finally:
            cursor.close()

    return engine, url


def create_database_engine(database_path: Path | None = None) -> tuple[Engine, str]:
    """返回 (engine, url)。MySQL 会先确保库存在。

    容器编排默认只起 neo4j / backend / frontend 三个容器（对齐报告第 19 页），此时
    MySQL 并未启动。若 ``DATABASE_URL`` 指向 MySQL 却连不上，这里回退到 SQLite 并
    打警告，而不是让整个应用起不来；生产环境可设 ``DATABASE_STRICT_MYSQL=1`` 强制失败。
    """
    url = database_url(database_path)
    if not is_mysql(url):
        return _sqlite_engine(database_path)
    try:
        ensure_mysql_database(url)
        engine = create_engine(
            url,
            pool_pre_ping=True,
            pool_recycle=1800,
            pool_size=8,
            max_overflow=8,
            future=True,
        )
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return engine, url
    except Exception as exc:  # noqa: BLE001 - 连接失败才回退，SQL 语法错误不应该被吞
        strict = os.getenv("DATABASE_STRICT_MYSQL", "0").strip().lower() in {"1", "true", "yes"}
        if strict:
            raise
        logger.warning("MySQL 不可用（%s），回退到 SQLite：%s", type(exc).__name__, exc)
        return _sqlite_engine(database_path)


def describe(url: str) -> dict[str, str]:
    """给管理端展示用的连接信息（不含口令）。"""
    parsed = make_url(url)
    return {
        "dialect": parsed.get_backend_name(),
        "host": parsed.host or "local-file",
        "port": str(parsed.port or ""),
        "database": parsed.database or "",
    }
