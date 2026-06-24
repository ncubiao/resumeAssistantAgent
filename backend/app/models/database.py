"""ORM 模型定义（SQLAlchemy 2.0 声明式风格）。

表清单：
┌────────────────────────┬─────────────────────────────────────────────┐
│ users                  │ 用户表（登录 / 角色 / 密码哈希存储）           │
│ api_keys               │ API Key（可吊销 / 可过期）                     │
│ resumes                │ 简历解析结果                                   │
│ match_results          │ 简历 <-> JD 匹配结果                            │
│ conversations          │ 对话会话                                       │
│ messages               │ 对话消息                                       │
│ memories               │ 用户画像 / 记忆点                               │
│ resume_access_audits   │ 简历访问审计日志                               │
└────────────────────────┴─────────────────────────────────────────────┘

说明：
- 主键一律用 UUID-str（36 字符 hex），避免自增 ID 泄露规模。
- JSON 字段用 sqlalchemy.JSON（SQLite/PostgreSQL 都兼容）。
- 软删除标志 is_active，便于审计。
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    String,
    Text,
)
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return str(uuid4())


# ---------------------------------------------------------------------------
# users
# ---------------------------------------------------------------------------


class UserORM(Base):
    __tablename__ = "users"

    id = Column(String, primary_key=True, default=_new_id)
    username = Column(String(128), unique=True, nullable=False, index=True)
    email = Column(String(256), unique=True, nullable=True, index=True)
    password_hash = Column(String(256), nullable=False)
    role = Column(String(32), nullable=False, default="recruiter")  # admin/recruiter/candidate
    is_active = Column(Boolean, nullable=False, default=True)
    profile = Column(JSON, default=dict)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    api_keys = relationship("ApiKeyORM", back_populates="user", cascade="all, delete-orphan")

    __table_args__ = (Index("ix_users_role_active", "role", "is_active"),)


# ---------------------------------------------------------------------------
# api_keys
# ---------------------------------------------------------------------------


class ApiKeyORM(Base):
    __tablename__ = "api_keys"

    id = Column(String, primary_key=True, default=_new_id)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(128), nullable=True)
    key_fingerprint = Column(String(128), unique=True, nullable=False, index=True)
    role = Column(String(32), nullable=False, default="recruiter")
    is_active = Column(Boolean, nullable=False, default=True)
    expires_at = Column(Float, nullable=True)  # Unix timestamp；None 表示永不过期
    last_used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow)

    user = relationship("UserORM", back_populates="api_keys")


# ---------------------------------------------------------------------------
# resumes
# ---------------------------------------------------------------------------


class ResumeORM(Base):
    __tablename__ = "resumes"

    id = Column(String, primary_key=True, default=_new_id)
    user_id = Column(String, nullable=True, index=True)  # 多租户隔离
    filename = Column(String(512), nullable=True)
    file_hash = Column(String(128), unique=True, nullable=True, index=True)
    raw_text = Column(Text, nullable=True)
    name = Column(String(128), nullable=True)
    email = Column(String(256), nullable=True)
    phone = Column(String(64), nullable=True)
    education_level = Column(String(64), nullable=True)
    years_of_experience = Column(Float, nullable=True)
    skills = Column(JSON, default=list)
    work_history = Column(JSON, default=list)
    projects = Column(JSON, default=list)
    parse_confidence = Column(Float, default=0.0)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)


# ---------------------------------------------------------------------------
# match_results
# ---------------------------------------------------------------------------


class MatchResultORM(Base):
    __tablename__ = "match_results"

    id = Column(String, primary_key=True, default=_new_id)
    resume_id = Column(String, ForeignKey("resumes.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String, nullable=True, index=True)
    jd_text = Column(Text, nullable=True)
    overall_score = Column(Float, default=0.0)
    skill_match = Column(Float, default=0.0)
    experience_match = Column(Float, default=0.0)
    education_match = Column(Float, default=0.0)
    strengths = Column(JSON, default=list)
    gaps = Column(JSON, default=list)
    created_at = Column(DateTime, default=_utcnow)


# ---------------------------------------------------------------------------
# conversations / messages / memories
# ---------------------------------------------------------------------------


class ConversationORM(Base):
    __tablename__ = "conversations"

    id = Column(String, primary_key=True, default=_new_id)
    user_id = Column(String(128), nullable=False, default="anonymous", index=True)
    title = Column(String(256), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)


class MessageORM(Base):
    __tablename__ = "messages"

    id = Column(String, primary_key=True, default=_new_id)
    conversation_id = Column(
        String, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role = Column(String(32), nullable=False)  # "user" | "assistant"
    content = Column(Text, nullable=True)
    tool_calls = Column(JSON, default=list)
    created_at = Column(DateTime, default=_utcnow)


class MemoryORM(Base):
    __tablename__ = "memories"

    id = Column(String, primary_key=True, default=_new_id)
    user_id = Column(String(128), nullable=False, default="anonymous", index=True)
    kind = Column(String(32), nullable=False, default="fact")  # profile | fact | preference
    content = Column(Text, nullable=False)
    source_session = Column(String(64), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=_utcnow)


# ---------------------------------------------------------------------------
# resume_access_audits — 审计日志，只写不删
# ---------------------------------------------------------------------------


class ResumeAccessAuditORM(Base):
    """谁在什么时候、用什么 IP 访问了哪个简历 — 只写不删。"""

    __tablename__ = "resume_access_audits"

    id = Column(String, primary_key=True, default=_new_id)
    resume_id = Column(String, nullable=True, index=True)
    user_id = Column(String(128), nullable=True, index=True)
    action = Column(String(64), nullable=False)  # read | parse | match | delete
    client_ip = Column(String(64), nullable=True)
    user_agent = Column(String(512), nullable=True)
    details = Column(JSON, default=dict)
    created_at = Column(DateTime, default=_utcnow, index=True)


__all__ = [
    "Base",
    "UserORM",
    "ApiKeyORM",
    "ResumeORM",
    "MatchResultORM",
    "ConversationORM",
    "MessageORM",
    "MemoryORM",
    "ResumeAccessAuditORM",
]
