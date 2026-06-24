"""Auth API：注册 / 登录 / token / API Key 管理。

说明：
- 账号 / 密码存储在 users 表，密码用 PBKDF2-HMAC-SHA256 加盐哈希
- 登录后返回 JWT access token（短期），可用于后续受保护接口
- API Key 存储在 api_keys 表，可吊销 / 设置过期时间
- 所有受保护接口走 `Depends(get_current_user)`，解析 Bearer token 或 X-API-Key
"""

from __future__ import annotations

import time
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.logging import get_logger
from app.core.security import (
    AuthUser,
    Role,
    create_jwt_token,
    generate_api_key,
    get_current_user,
    hash_password,
    mask_email,
    require_role,
    verify_password,
)
from app.models.database import ApiKeyORM, UserORM

logger = get_logger("auth")
router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

# ---------------------------------------------------------------------------
# Pydantic schemas
# ---------------------------------------------------------------------------


class UserRegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    email: str | None = Field(default=None, max_length=255)
    password: str = Field(min_length=8, max_length=256)
    role: Role = Field(default="recruiter")  # 注册默认 recruiter；admin 需手动设


class UserLoginRequest(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int = 28800  # 8h
    user: dict


class ApiKeyCreateRequest(BaseModel):
    name: str = Field(default="default", max_length=128)
    role: Role = Field(default="recruiter")
    expires_at_days: int = Field(default=0, ge=0)  # 0 表示永不过期


class ApiKeyResponse(BaseModel):
    key: str  # 只有创建时才会返回一次完整 key，其他时候只给 id / name / fingerprint
    key_id: str
    name: str
    role: Role
    expires_at: float | None
    created_at: float


class PublicUserResponse(BaseModel):
    user_id: str
    username: str
    role: Role


# ---------------------------------------------------------------------------
# Register
# ---------------------------------------------------------------------------


@router.post("/register", status_code=201)
def register_user(req: UserRegisterRequest, db: Session = Depends(get_db)) -> TokenResponse:
    """注册新用户；成功后返回 JWT。"""
    # 用户名唯一
    existing = db.query(UserORM).filter(UserORM.username == req.username).first()
    if existing:
        raise HTTPException(status_code=400, detail="用户名已存在")

    # 邮箱（如提供）唯一
    if req.email:
        dup = db.query(UserORM).filter(UserORM.email == req.email).first()
        if dup:
            raise HTTPException(status_code=400, detail="邮箱已注册")

    user = UserORM(
        id=str(uuid4()),
        username=req.username,
        email=req.email,
        password_hash=hash_password(req.password),
        # 默认普通 recruiter；生产环境需要管理员手工把 role 改成 'admin'
        role=req.role if settings.debug else "recruiter",
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    logger.info("user_registered", user_id=user.id, username=user.username, role=user.role)

    return TokenResponse(
        access_token=create_jwt_token(user.id, user.role),
        user={"id": user.id, "username": user.username, "role": user.role, "email": mask_email(user.email)},
    )


# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------


@router.post("/login")
def login_user(req: UserLoginRequest, db: Session = Depends(get_db)) -> TokenResponse:
    """用户名/密码登录，返回 JWT。"""
    user = db.query(UserORM).filter(UserORM.username == req.username).first()
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    if not verify_password(req.password, user.password_hash):
        # 暴力破解：简单的 sleep-throttle（生产请用 fail2ban 或外部节流）
        time.sleep(0.1)
        raise HTTPException(status_code=401, detail="用户名或密码错误")

    logger.info("user_login_ok", user_id=user.id, username=user.username)
    return TokenResponse(
        access_token=create_jwt_token(user.id, user.role),
        user={"id": user.id, "username": user.username, "role": user.role, "email": mask_email(user.email)},
    )


# ---------------------------------------------------------------------------
# Me
# ---------------------------------------------------------------------------


@router.get("/me")
def me(user: AuthUser = Depends(get_current_user)) -> dict:
    """返回当前已登录用户信息。匿名用户（AUTH_ENABLED=false）也会返回。"""
    return {
        "id": user.id,
        "role": user.role,
        "is_authenticated": user.is_authenticated,
    }


# ---------------------------------------------------------------------------
# API Key 管理
# ---------------------------------------------------------------------------


@router.post("/api-keys", status_code=201)
def create_api_key(
    req: ApiKeyCreateRequest,
    user: AuthUser = Depends(require_role("admin", "recruiter", "candidate")),
    db: Session = Depends(get_db),
) -> ApiKeyResponse:
    """创建新 API Key。只能看到一次明文（返回值），后续数据库只存指纹。"""
    if not user.is_authenticated:
        raise HTTPException(status_code=401, detail="未登录")

    plain_key, fingerprint = generate_api_key()
    expires_at = None
    if req.expires_at_days > 0:
        expires_at = time.time() + req.expires_at_days * 86400

    key_orm = ApiKeyORM(
        id=str(uuid4()),
        user_id=user.id,
        name=req.name,
        key_fingerprint=fingerprint,
        role=req.role,
        expires_at=expires_at,
    )
    db.add(key_orm)
    db.commit()
    db.refresh(key_orm)

    logger.info(
        "api_key_created",
        key_id=key_orm.id,
        name=req.name,
        role=req.role,
        user_id=user.id,
        has_expiry=expires_at is not None,
    )

    return ApiKeyResponse(
        key=plain_key,
        key_id=key_orm.id,
        name=req.name,
        role=req.role,
        expires_at=expires_at,
        created_at=time.time(),
    )


@router.get("/api-keys")
def list_api_keys(
    user: AuthUser = Depends(require_role("admin", "recruiter", "candidate")),
    db: Session = Depends(get_db),
) -> list[dict]:
    """列出当前用户的 API Key（不包含明文 key，只有 fingerprint 和状态）。"""
    if not user.is_authenticated:
        raise HTTPException(status_code=401, detail="未登录")
    keys = db.query(ApiKeyORM).filter(ApiKeyORM.user_id == user.id).all()
    return [
        {
            "id": k.id,
            "name": k.name,
            "fingerprint": k.key_fingerprint[:16] + "...",
            "role": k.role,
            "is_active": k.is_active,
            "expires_at": k.expires_at,
            "created_at": k.created_at,
        }
        for k in keys
    ]


@router.delete("/api-keys/{key_id}")
def revoke_api_key(
    key_id: str,
    user: AuthUser = Depends(require_role("admin", "recruiter", "candidate")),
    db: Session = Depends(get_db),
) -> dict:
    """吊销 API Key（软删除：is_active=False）。"""
    if not user.is_authenticated:
        raise HTTPException(status_code=401, detail="未登录")
    k = db.query(ApiKeyORM).filter(ApiKeyORM.id == key_id).first()
    if not k:
        raise HTTPException(status_code=404, detail="Key 不存在")
    # admin 可吊销任何人的 key；普通用户只能吊销自己的
    if str(k.user_id) != user.id and not user.is_admin:
        raise HTTPException(status_code=403, detail="无权限吊销此 Key")
    k.is_active = False
    db.commit()
    logger.info("api_key_revoked", key_id=key_id, by_user=user.id, role=user.role)
    return {"ok": True, "key_id": key_id, "revoked_at": time.time()}


# ---------------------------------------------------------------------------
# Token 检查 / Debug
# ---------------------------------------------------------------------------


@router.post("/token/verify")
def verify_token(user: AuthUser = Depends(get_current_user)) -> dict:
    """校验当前 Bearer / API Key 是否有效，并返回解析后的用户信息。"""
    return {"ok": user.is_authenticated, "user_id": user.id, "role": user.role}


__all__ = ["router"]
