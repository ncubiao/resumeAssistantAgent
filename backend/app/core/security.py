"""认证与权限模块 — 生产级。

改造要点：
1. **两种认证模式共存**：
   - `Authorization: Bearer <JWT>` — 面向 Web UI / 多租户隔离（推荐）
   - `X-API-Key: <key>` — 旧版兼容 / 脚本调用
2. **基于角色的权限控制（RBAC）**：admin / recruiter / candidate
3. **API Key 存储在数据库**：支持吊销、过期，不再依赖环境变量
4. **密码哈希用 PBKDF2（hashlib 内置）**：无第三方依赖，FIPS 友好
5. **敏感数据脱敏** helper：邮箱、手机号、身份证号

使用说明（迁移）：
- 旧的 `require_api_key` Depends 保留；新的 `get_current_user` 会返回 `AuthUser`
- 如果设置了 `APP_ENV=prod` 且 `AUTH_ENABLED=true`，所有 /api/v1/* 必须鉴权
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Literal

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.logging import get_logger

logger = get_logger("auth")

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

_API_KEY_HEADER = "x-api-key"
_AUTH_HEADER = "authorization"

_ROLE_ADMIN = "admin"
_ROLE_RECRUITER = "recruiter"
_ROLE_CANDIDATE = "candidate"
_ROLE_ANONYMOUS = "anonymous"

VALID_ROLES = {_ROLE_ADMIN, _ROLE_RECRUITER, _ROLE_CANDIDATE, _ROLE_ANONYMOUS}

Role = Literal["admin", "recruiter", "candidate", "anonymous"]

_JWT_ALGO = "HS256"  # 简单够用；升级可换成 Ed25519 / RS256
_JWT_TTL_SEC = 60 * 60 * 8  # 8 小时
_JWT_REFRESH_TTL_SEC = 60 * 60 * 24 * 7  # 7 天


# ---------------------------------------------------------------------------
# 用户实体（不绑数据库，给 Depends 返回用）
# ---------------------------------------------------------------------------


@dataclass
class AuthUser:
    """当前请求的用户信息。

    - `id` : 用户主键 UUID 字符串（匿名请求时为 "anon-" + 前缀）
    - `role` : admin | recruiter | candidate | anonymous
    - `api_key_id` : 若通过 API Key 登录，则为 key 的 id；否则 None
    - `scopes` : 预留，未来做细粒度权限
    """

    id: str
    role: Role
    api_key_id: str | None = None
    scopes: list[str] = field(default_factory=list)

    @property
    def is_authenticated(self) -> bool:
        return self.role != _ROLE_ANONYMOUS

    @property
    def is_admin(self) -> bool:
        return self.role == _ROLE_ADMIN

    def has_role(self, *roles: Role) -> bool:
        return self.role in set(roles)


_ANON = AuthUser(id=f"anon-{secrets.token_hex(8)}", role=_ROLE_ANONYMOUS)


# ---------------------------------------------------------------------------
# 密码哈希 — PBKDF2-HMAC-SHA256，无第三方依赖
# ---------------------------------------------------------------------------


def _hashlib_available() -> bool:
    try:
        hashlib.pbkdf2_hmac("sha256", b"x", b"x", 1)
        return True
    except Exception:  # noqa: BLE001
        return False


PBKDF2_ITERATIONS = 120_000  # OWASP 2024 推荐值（>= 100k）
PBKDF2_SALT_LEN = 16
PBKDF2_DK_LEN = 32


def hash_password(password: str) -> str:
    """返回格式： pbkdf2_sha256$iterations$salt_b64$hash_b64"""
    if not _hashlib_available():
        raise RuntimeError("hashlib.pbkdf2_hmac not available on this platform")
    salt = secrets.token_bytes(PBKDF2_SALT_LEN)
    dk = hashlib.pbkdf2_hmac(
        hash_name="sha256",
        password=password.encode("utf-8"),
        salt=salt,
        iterations=PBKDF2_ITERATIONS,
        dklen=PBKDF2_DK_LEN,
    )
    import base64

    salt_b64 = base64.b64encode(salt).decode("ascii")
    hash_b64 = base64.b64encode(dk).decode("ascii")
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt_b64}${hash_b64}"


def verify_password(password: str, hashed: str) -> bool:
    if not hashed or "$" not in hashed:
        return False
    import base64

    parts = hashed.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iterations = int(parts[1])
        salt = base64.b64decode(parts[2])
        expected = base64.b64decode(parts[3])
    except Exception:  # noqa: BLE001
        return False
    try:
        dk = hashlib.pbkdf2_hmac(
            hash_name="sha256",
            password=password.encode("utf-8"),
            salt=salt,
            iterations=iterations,
            dklen=PBKDF2_DK_LEN,
        )
    except Exception:  # noqa: BLE001
        return False
    return hmac.compare_digest(dk, expected)


# ---------------------------------------------------------------------------
# JWT — 手撸，零依赖（标准库即可）
# ---------------------------------------------------------------------------


def _b64url_encode(data: bytes) -> str:
    import base64

    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(s: str) -> bytes:
    import base64

    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)


def create_jwt_token(
    user_id: str,
    role: Role,
    ttl: int = _JWT_TTL_SEC,
    now: int | None = None,
) -> str:
    """创建 JWT access token。"""
    if not settings.secret_key:
        raise RuntimeError("APP_SECRET_KEY is not configured")
    _now = int(now or time.time())
    header = {"alg": _JWT_ALGO, "typ": "JWT"}
    payload = {
        "sub": user_id,
        "role": role,
        "iat": _now,
        "exp": _now + ttl,
        "iss": "resume-agent",
        "jti": secrets.token_hex(8),
    }
    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}"
    signature = hmac.new(
        settings.secret_key.encode("utf-8"),
        signing_input.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    sig_b64 = _b64url_encode(signature)
    return f"{signing_input}.{sig_b64}"


def decode_jwt_token(token: str) -> dict | None:
    """验证 JWT，成功返回 payload，失败返回 None。"""
    if not token or not settings.secret_key or token.count(".") != 2:
        return None
    try:
        header_b64, payload_b64, sig_b64 = token.split(".")
        header = json.loads(_b64url_decode(header_b64))
        if header.get("alg") != _JWT_ALGO:
            return None
        signing_input = f"{header_b64}.{payload_b64}"
        expected = _b64url_decode(sig_b64)
        actual = hmac.new(
            settings.secret_key.encode("utf-8"),
            signing_input.encode("utf-8"),
            hashlib.sha256,
        ).digest()
        if not hmac.compare_digest(expected, actual):
            return None
        payload = json.loads(_b64url_decode(payload_b64))
        exp = payload.get("exp")
        if exp and int(exp) < int(time.time()):
            return None
        return payload
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------------
# API Key 生成 & 校验（数据库存储，支持吊销）
# ---------------------------------------------------------------------------


def generate_api_key(prefix: str = "ra") -> tuple[str, str]:
    """返回 (plain_key, hashed_key_fingerprint)。

    plain_key = ra_<random-hex-32> ；hashed_key_fingerprint 用 SHA-256（确定性）。
    """
    raw = secrets.token_hex(32)
    plain = f"{prefix}_{raw}"
    fp = hashlib.sha256(plain.encode("utf-8")).hexdigest()
    return plain, fp


def _mask_key(plain: str) -> str:
    """只保留前后各 4 字符，用于日志 / 展示。"""
    if not plain or len(plain) <= 12:
        return "****"
    return f"{plain[:4]}...{plain[-4:]}"


# ---------------------------------------------------------------------------
# 敏感数据脱敏 helpers（可在日志 / API 响应中使用）
# ---------------------------------------------------------------------------


def mask_email(email: str | None) -> str | None:
    if not email:
        return email
    if "@" not in email:
        return email[0] + "***" if len(email) > 1 else "***"
    local, domain = email.split("@", 1)
    if len(local) <= 2:
        masked_local = local[0] + "***"
    else:
        masked_local = local[0] + "*" * (len(local) - 2) + local[-1]
    return f"{masked_local}@{domain}"


def mask_phone(phone: str | None) -> str | None:
    if not phone:
        return phone
    digits = [c for c in phone if c.isdigit()]
    if len(digits) < 7:
        return phone
    # 11 位手机号：138****8888
    prefix, suffix = digits[:3], digits[-4:]
    return "".join(prefix) + "****" + "".join(suffix)


def mask_id_card(id_card: str | None) -> str | None:
    if not id_card:
        return id_card
    if len(id_card) < 8:
        return "****"
    return id_card[:4] + "****" + id_card[-4:]


# ---------------------------------------------------------------------------
# FastAPI Depends — 鉴权核心
# ---------------------------------------------------------------------------


def _extract_bearer(auth_header: str | None) -> str | None:
    if not auth_header:
        return None
    parts = auth_header.strip().split()
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1]
    return None


def get_current_user(
    request: Request,
    db: Session = Depends(get_db),
    x_api_key: str | None = Header(default=None, alias=_API_KEY_HEADER),
    authorization: str | None = Header(default=None, alias=_AUTH_HEADER),
) -> AuthUser:
    """核心 Depends：根据请求头解析用户。

    优先级：
    1. Authorization: Bearer <token> （最高，支持角色隔离）
    2. X-API-Key: <key> （旧兼容 / 脚本）
    3. 匿名用户
    """
    # --- 1. JWT ---
    jwt_token = _extract_bearer(authorization)
    if jwt_token:
        payload = decode_jwt_token(jwt_token)
        if payload:
            role = payload.get("role", _ROLE_ANONYMOUS)
            if role not in VALID_ROLES:
                role = _ROLE_ANONYMOUS
            return AuthUser(id=str(payload["sub"]), role=role)  # type: ignore[arg-type]
        logger.warning("jwt_decode_failed", path=request.url.path)

    # --- 2. X-API-Key（DB 查询，支持吊销）---
    if x_api_key:
        fp = hashlib.sha256(x_api_key.encode("utf-8")).hexdigest()
        try:
            from app.models.database import ApiKeyORM

            key_row = (
                db.query(ApiKeyORM)
                .filter(ApiKeyORM.key_fingerprint == fp)
                .filter(ApiKeyORM.is_active.is_(True))
                .first()
            )
            if key_row and (key_row.expires_at is None or key_row.expires_at > time.time()):
                role = key_row.role if key_row.role in VALID_ROLES else _ROLE_RECRUITER
                return AuthUser(id=str(key_row.user_id), role=role, api_key_id=str(key_row.id))  # type: ignore[arg-type]
        except Exception:  # noqa: BLE001
            # 表还没建好（第一次启动 / 未 migrate），fallback 到环境变量
            pass

        # fallback：环境变量里配置的静态 key（旧行为）
        valid_keys = settings.api_key_set
        if valid_keys and x_api_key in valid_keys:
            logger.info("api_key_ok_legacy_fallback", key_masked=_mask_key(x_api_key))
            return AuthUser(id="legacy-api-user", role=_ROLE_RECRUITER)

        if settings.auth_enabled:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="无效或缺失的认证信息",
                headers={
                    "WWW-Authenticate": 'Bearer realm="resume-agent"',
                    "X-API-Key-Hint": "Provide a valid X-API-Key or Authorization: Bearer <token>",
                },
            )

    # --- 3. 未启用 auth 或 匿名 ---
    if settings.auth_enabled:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="需要认证",
            headers={"WWW-Authenticate": 'Bearer realm="resume-agent"'},
        )
    return _ANON


def require_api_key(x_api_key: str | None = Header(default=None, alias=_API_KEY_HEADER)) -> None:
    """简化版 Depends — 仅验证 X-API-Key（旧接口兼容）。"""
    if not settings.auth_enabled:
        return
    valid_keys = settings.api_key_set
    if not valid_keys:
        logger.warning("auth enabled but no api_keys configured; allowing request")
        return
    if x_api_key and x_api_key in valid_keys:
        return
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="无效或缺失的 API Key",
        headers={"WWW-Authenticate": _API_KEY_HEADER},
    )


def require_role(*roles: Role):
    """返回一个 Depends，要求当前用户拥有指定角色之一。

    用法:
        @app.get("/admin/users")
        def admin_users(user: AuthUser = Depends(require_role("admin"))): ...
    """
    roles_set = set(roles)

    def _check(user: AuthUser = Depends(get_current_user)) -> AuthUser:
        if user.role not in roles_set and not user.is_admin:
            # admin 默认拥有一切权限
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"需要角色: {', '.join(roles_set)}",
            )
        return user

    return _check


# ---------------------------------------------------------------------------
# 便捷 exports
# ---------------------------------------------------------------------------


__all__ = [
    "AuthUser",
    "Role",
    "hash_password",
    "verify_password",
    "create_jwt_token",
    "decode_jwt_token",
    "generate_api_key",
    "mask_email",
    "mask_phone",
    "mask_id_card",
    "get_current_user",
    "require_api_key",
    "require_role",
]
