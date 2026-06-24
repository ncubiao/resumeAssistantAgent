"""pytest 根目录配置：PYTHONPATH + 测试数据库隔离。"""
import sys
from pathlib import Path

import pytest

# 把 backend 目录加入 PYTHONPATH，便于 pytest 直接运行
BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path, monkeypatch):
    """每个测试用独立的临时文件 SQLite，避免污染默认 resume_agent.db。

    重构后 database.engine / _SessionLocal 是 import 时创建的模块级单例，
    因此这里重建二者指向临时库，并 monkeypatch 回模块（get_db / session_scope /
    _get_session_local 都按模块名查找，故替换后即生效）。

    用临时**文件**而非 :memory:——TestClient 多线程下 in-memory 库每连接独立会丢表。
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.core import database

    db_url = f"sqlite:///{tmp_path / 'test.db'}"
    test_engine = create_engine(
        db_url, future=True, connect_args={"check_same_thread": False}
    )
    test_session_local = sessionmaker(
        autocommit=False, autoflush=False, bind=test_engine, future=True, expire_on_commit=False
    )

    monkeypatch.setattr(database.settings, "database_url", db_url)
    monkeypatch.setattr(database, "engine", test_engine)
    monkeypatch.setattr(database, "_SessionLocal", test_session_local)

    # 隔离 LangGraph checkpoint：指向临时库并重置已编译图，
    # 避免 SqliteSaver 跨测试累积 thread 状态（trace 会越积越多）。
    monkeypatch.setattr(database.settings, "checkpoint_db_path", str(tmp_path / "ckpt.sqlite"))
    try:
        from app.agents import graph as graph_mod

        monkeypatch.setattr(graph_mod, "_compiled_graph", None)
    except Exception:  # noqa: BLE001
        pass

    database.init_db()
    yield
    test_engine.dispose()
