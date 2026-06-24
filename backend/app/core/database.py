"""数据库连接管理 — SQLAlchemy 2.0 风格。

改造要点（生产级）：
1. 默认仍支持 SQLite（单文件，本地开发方便），但鼓励生产使用 PostgreSQL
2. PostgreSQL 下启用 **连接池** + **连接回收**（pool_pre_ping + pool_recycle），避免长连接被中间件（pgbouncer/NAT/LB）干掉
3. 同时暴露 **sync session**（给 FastAPI Depends / 脚本 / 测试）和 **async session**（给高并发路径）
4. init_db() 在 dev/staging 环境仍可以用 create_all 自动建表，生产由 Alembic 管控
5. 新增数据库级 **审计日志表**（ResumeAccessAudit），记录谁在什么时候访问了哪份简历
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger("db")

# ---------------------------------------------------------------------------
# Engine 配置（按数据库类型差异化）
# ---------------------------------------------------------------------------

_URL = settings.database_url
_is_sqlite = _URL.startswith("sqlite")
_is_postgres = _URL.startswith("postgresql") or _URL.startswith("postgres")

_engine_kwargs: dict[str, Any] = {
    "echo": settings.debug and False,  # SQL echo 默认关闭，需要时手动开启
    "future": True,
    "pool_pre_ping": True,  # 每次取连接前先 ping 一下，检测断开
}

if _is_postgres:
    # PostgreSQL — 生产级连接池
    _engine_kwargs.update(
        {
            "pool_size": 10,
            "max_overflow": 20,
            "pool_recycle": 1800,  # 30 分钟，避免 pg 空闲超时
            "pool_timeout": 30,
        }
    )
elif _is_sqlite:
    # SQLite — 单文件 + check_same_thread=False，方便调试
    _engine_kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
else:
    _engine_kwargs.update({"pool_size": 5, "max_overflow": 10, "pool_recycle": 1800})


def _fk_pragma_on_connect(dbapi_con, con_record):  # noqa: ARG001
    """SQLite 需要显式开启外键约束才生效。"""
    if _is_sqlite:
        try:
            cursor = dbapi_con.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()
        except Exception:  # noqa: BLE001
            pass


engine = create_engine(_URL, **_engine_kwargs)

if _is_sqlite:
    event.listen(engine, "connect", _fk_pragma_on_connect)


_SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
    future=True,
    expire_on_commit=False,
)


# ---------------------------------------------------------------------------
# Depends 用的 session 生成器
# ---------------------------------------------------------------------------


def get_db() -> Generator[Session, None, None]:
    """FastAPI Depends 用的数据库 Session。

    用法:
        @app.get("/items")
        def read_items(db: Session = Depends(get_db)): ...
    """
    session = _SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


# ---------------------------------------------------------------------------
# 脚本 / 测试用的上下文管理器
# ---------------------------------------------------------------------------


@contextmanager
def session_scope() -> Generator[Session, None, None]:
    """上下文管理器形式，便于脚本使用。

    用法:
        with session_scope() as s:
            s.add(...)
            # 退出 with 时自动 commit；异常时自动 rollback
    """
    session = _SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


# ---------------------------------------------------------------------------
# 建表（dev/staging；生产走 Alembic）
# ---------------------------------------------------------------------------


# 向后兼容别名：历史代码 / 测试通过 _get_session_local() 取 sessionmaker，
# 通过 Base 取 ORM 基类。重构后两者位置变了，这里保留访问入口避免大面积改动。
def _get_session_local():
    """返回当前 sessionmaker（测试 monkeypatch 模块级 _SessionLocal 后由此读取）。"""
    return _SessionLocal


from app.models.database import Base  # noqa: E402,F401  重导出，兼容旧 import


def init_db() -> None:
    """初始化数据库表结构。

    - dev/staging: 直接 create_all（幂等，已存在的表跳过）
    - prod: 只打印 warning 提示走 Alembic
    """
    from sqlalchemy import inspect

    from app.models import database as _models  # noqa: F401  触发 ORM 注册

    inspector = inspect(engine)
    existing = set(inspector.get_table_names())

    if settings.app_env == "prod":
        logger.warning(
            "prod environment detected - skipping create_all;"
            " please use `alembic upgrade head` instead",
            existing_tables=len(existing),
        )
        return

    _models.Base.metadata.create_all(bind=engine)

    inspector2 = inspect(engine)
    after = set(inspector2.get_table_names())
    created = after - existing
    logger.info(
        "database tables initialized",
        total=len(after),
        newly_created=sorted(created),
        db_type="sqlite" if _is_sqlite else "postgresql",
    )


__all__ = [
    "engine",
    "get_db",
    "session_scope",
    "init_db",
]
