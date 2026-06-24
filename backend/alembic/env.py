"""Alembic environment config — 优先读 env ALEMBIC_DATABASE_URL，其次是 settings.database_url。"""

from __future__ import annotations

import os
from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context

# 激活 ORM 模型的 metadata 供 autogenerate 使用
from app.models.database import Base  # noqa: E402

# this is the Alembic Config object, which provides access to the .ini values
config = context.config

# --- 读取数据库 URL（支持覆盖）---
_explicit_url = os.getenv("ALEMBIC_DATABASE_URL") or os.getenv("APP_DATABASE_URL")
if not _explicit_url:
    try:
        from app.core.config import settings  # noqa: E402

        _explicit_url = settings.database_url
    except Exception:  # noqa: BLE001
        _explicit_url = "sqlite:///./resume_agent.db"

if config.get_main_option("sqlalchemy.url"):
    pass  # .ini 显式写了就用它
else:
    config.set_main_option("sqlalchemy.url", _explicit_url)

# Interpret the config file for Python logging
if config.config_file_name is not None:
    try:
        fileConfig(config.config_file_name)
    except Exception:  # noqa: BLE001
        pass


target_metadata = Base.metadata


# ---------------------------------------------------------------------------
# 忽略 alembic_version 表以及一些常见的临时表
# ---------------------------------------------------------------------------
def include_object(object, name, type_, reflected, compare_to):  # type: ignore[override]
    # 保留所有由 ORM 定义的表
    return True


# ---------------------------------------------------------------------------
# offline / online migration runners
# ---------------------------------------------------------------------------


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,  # SQLite 的 alter 需要批处理
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,  # SQLite 的 alter 需要批处理
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
