"""认证系统测试：密码哈希 / JWT / RBAC / auth API 端到端。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core import security
from app.core.security import (
    create_jwt_token,
    decode_jwt_token,
    generate_api_key,
    hash_password,
    mask_email,
    mask_phone,
    verify_password,
)
from app.main import app


@pytest.fixture
def client(monkeypatch):
    from app.utils.llm_client import llm_client

    monkeypatch.setattr(llm_client, "_unavailable", True)
    # 保证 JWT 有 secret 可签
    monkeypatch.setattr(security.settings, "secret_key", "test-secret-key-1234567890")
    return TestClient(app)


# ---------------- 密码哈希 ----------------

def test_password_hash_roundtrip():
    h = hash_password("S3cret!pass")
    assert h.startswith("pbkdf2_sha256$")
    assert verify_password("S3cret!pass", h)
    assert not verify_password("wrong", h)


def test_password_hash_salts_differ():
    # 同一密码两次哈希应不同（随机盐）
    assert hash_password("samepass") != hash_password("samepass")


def test_verify_password_rejects_garbage():
    assert not verify_password("x", "")
    assert not verify_password("x", "not-a-valid-hash")
    assert not verify_password("x", "pbkdf2_sha256$abc")  # 字段不足


# ---------------- JWT ----------------

def test_jwt_roundtrip(monkeypatch):
    monkeypatch.setattr(security.settings, "secret_key", "k" * 32)
    token = create_jwt_token("user-1", "recruiter")
    payload = decode_jwt_token(token)
    assert payload is not None
    assert payload["sub"] == "user-1"
    assert payload["role"] == "recruiter"


def test_jwt_tampered_signature_rejected(monkeypatch):
    monkeypatch.setattr(security.settings, "secret_key", "k" * 32)
    token = create_jwt_token("user-1", "admin")
    tampered = token[:-4] + ("aaaa" if not token.endswith("aaaa") else "bbbb")
    assert decode_jwt_token(tampered) is None


def test_jwt_wrong_secret_rejected(monkeypatch):
    monkeypatch.setattr(security.settings, "secret_key", "secret-A" * 4)
    token = create_jwt_token("user-1", "admin")
    monkeypatch.setattr(security.settings, "secret_key", "secret-B" * 4)
    assert decode_jwt_token(token) is None


def test_jwt_expired_rejected(monkeypatch):
    monkeypatch.setattr(security.settings, "secret_key", "k" * 32)
    # ttl 为负 -> 立即过期
    token = create_jwt_token("user-1", "recruiter", ttl=-10)
    assert decode_jwt_token(token) is None


# ---------------- API Key 生成 ----------------

def test_generate_api_key_format():
    plain, fp = generate_api_key()
    assert plain.startswith("ra_")
    assert len(fp) == 64  # sha256 hex
    # 指纹是明文的 sha256
    import hashlib

    assert hashlib.sha256(plain.encode()).hexdigest() == fp


# ---------------- 脱敏 ----------------

def test_mask_email_and_phone():
    assert mask_email("zhangsan@example.com") == "z******n@example.com"
    out = mask_phone("13800001111")
    assert out.startswith("138") and out.endswith("1111") and "****" in out


# ---------------- auth API 端到端 ----------------

def test_register_login_me_flow(client):
    # 注册
    r = client.post(
        "/api/v1/auth/register",
        json={"username": "alice", "password": "password123", "role": "recruiter"},
    )
    assert r.status_code == 201, r.text
    token = r.json()["access_token"]
    assert token

    # 用 token 访问 /me
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["is_authenticated"] is True

    # 重复用户名 -> 400
    dup = client.post(
        "/api/v1/auth/register",
        json={"username": "alice", "password": "password123"},
    )
    assert dup.status_code == 400


def test_login_wrong_password(client):
    client.post(
        "/api/v1/auth/register",
        json={"username": "bob", "password": "password123"},
    )
    bad = client.post(
        "/api/v1/auth/login", json={"username": "bob", "password": "WRONG"}
    )
    assert bad.status_code == 401


def test_api_key_create_and_revoke(client):
    reg = client.post(
        "/api/v1/auth/register",
        json={"username": "carol", "password": "password123"},
    )
    token = reg.json()["access_token"]
    h = {"Authorization": f"Bearer {token}"}

    # 创建 key
    created = client.post("/api/v1/auth/api-keys", json={"name": "ci"}, headers=h)
    assert created.status_code == 201, created.text
    key_id = created.json()["key_id"]
    plain = created.json()["key"]
    assert plain.startswith("ra_")

    # 列出
    listed = client.get("/api/v1/auth/api-keys", headers=h)
    assert any(k["id"] == key_id for k in listed.json())

    # 吊销
    rev = client.delete(f"/api/v1/auth/api-keys/{key_id}", headers=h)
    assert rev.status_code == 200


def test_rbac_forbids_wrong_role(client, monkeypatch):
    """require_role：candidate 访问 admin-only 资源应 403。"""
    from app.core.security import AuthUser, require_role

    checker = require_role("admin")
    candidate = AuthUser(id="u1", role="candidate")
    with pytest.raises(Exception) as ei:
        checker(candidate)
    assert "403" in str(ei.value) or "需要角色" in str(ei.value)


def test_rbac_admin_allowed_everywhere(client):
    from app.core.security import AuthUser, require_role

    checker = require_role("recruiter")
    admin = AuthUser(id="a1", role="admin")
    # admin 默认拥有一切权限，不抛
    assert checker(admin) is admin
