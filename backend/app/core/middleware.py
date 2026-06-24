"""中间件：请求 ID 透传 + 安全响应头 + 结构化日志 + 限流。

改造要点（生产级）：
1. 每个请求注入唯一 X-Request-ID，用于全链路追溯
2. 统一添加安全响应头（HSTS / nosniff / deny-framing / CSP / Permissions-Policy）
3. 结构化日志：method / path / status / duration_ms / request_id / client_ip
4. 限流：内存滑动窗口，按 client IP，默认关闭，生产建议开启
"""

from __future__ import annotations

import time
from collections import deque
from secrets import token_hex
from threading import Lock

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.types import ASGIApp

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger("http")

# 限流豁免路径：健康检查 / 指标 / 文档（LB 与监控会高频访问，不应被限流）
_RATE_LIMIT_EXEMPT = {"/health", "/health/deep", "/metrics", "/", "/docs", "/openapi.json", "/redoc"}

# ---------------------------------------------------------------------------
# 默认安全响应头字典（在响应中统一注入）
# ---------------------------------------------------------------------------

_SECURITY_HEADERS: dict[str, str] = {
    "Strict-Transport-Security": "max-age=63072000; includeSubDomains; preload",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' 'unsafe-eval' https://cdn.jsdelivr.net; "
        "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
        "img-src 'self' data: blob:; "
        "font-src 'self' data:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "form-action 'self';"
    ),
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=(), payment=()",
    "X-XSS-Protection": "1; mode=block",
}


# ---------------------------------------------------------------------------
# 限流：内存滑动窗口
# ---------------------------------------------------------------------------

class _RateLimiter:
    """按 client IP 的内存滑动窗口计数器。

    - 对每个 IP 保存最近 N 次请求的 timestamp
    - 当超过每分钟 M 次时，返回 429
    - 纯内存，重启清零；多实例部署时请换成 Redis 版
    """

    def __init__(self, per_minute: int = 120) -> None:
        self.per_minute = per_minute
        self._windows: dict[str, deque[float]] = {}
        self._lock = Lock()

    def is_allowed(self, client_ip: str, now: float | None = None) -> tuple[bool, int]:
        if not settings.rate_limit_enabled:
            return True, 0
        # 动态读 settings，便于运行时调整 / 测试 monkeypatch
        limit = max(1, int(settings.rate_limit_per_minute))
        _now = now or time.monotonic()
        window = 60.0  # 滑动窗口 = 1 分钟
        with self._lock:
            dq = self._windows.setdefault(client_ip, deque())
            # 淘汰窗口外的记录
            while dq and dq[0] <= _now - window:
                dq.popleft()
            if len(dq) >= limit:
                return False, 0
            dq.append(_now)
            return True, limit - len(dq)


_rate_limiter = _RateLimiter(per_minute=settings.rate_limit_per_minute)


class RateLimitMiddleware(BaseHTTPMiddleware):
    """滑动窗口限流中间件，仅当 settings.rate_limit_enabled=True 时生效。"""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if not settings.rate_limit_enabled or request.url.path in _RATE_LIMIT_EXEMPT:
            return await call_next(request)

        client_ip = _get_client_ip(request)
        allowed, remaining = _rate_limiter.is_allowed(client_ip)
        if not allowed:
            return Response(
                content='{"error":{"code":429,"message":"Too Many Requests"}}',
                status_code=429,
                media_type="application/json",
                headers={
                    "Retry-After": "60",
                    "X-RateLimit-Limit": str(settings.rate_limit_per_minute),
                    "X-RateLimit-Remaining": "0",
                },
            )
        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(settings.rate_limit_per_minute)
        response.headers["X-RateLimit-Remaining"] = str(max(remaining, 0))
        return response


class RequestContextMiddleware(BaseHTTPMiddleware):
    """核心中间件：request_id + 日志 + 安全响应头。"""

    def __init__(self, app: ASGIApp, *, enable_security_headers: bool = True) -> None:
        super().__init__(app)
        self._enable_sec_headers = enable_security_headers

    async def dispatch(
        self,
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        request_id = request.headers.get("X-Request-ID") or token_hex(12)
        request.state.request_id = request_id

        t0 = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            elapsed_s = time.perf_counter() - t0
            elapsed_ms = int(elapsed_s * 1000)

        # --- 进程内指标采集（Prometheus 文本格式由 /metrics 暴露）---
        try:
            from app.core.metrics import metrics

            metrics.observe_request(
                request.method, request.url.path, response.status_code, elapsed_s
            )
        except Exception:  # noqa: BLE001
            pass

        # --- 注入响应头 ---
        response.headers["X-Request-ID"] = request_id
        if self._enable_sec_headers:
            for k, v in _SECURITY_HEADERS.items():
                if k not in response.headers:
                    response.headers[k] = v

        # --- 结构化日志（跳过健康检查，避免刷屏）---
        path = request.url.path
        if not path.startswith("/health") and not path.startswith("/docs") and not path.startswith("/openapi"):
            logger.info(
                "request_finished",
                method=request.method,
                path=path,
                status=response.status_code,
                duration_ms=elapsed_ms,
                request_id=request_id,
                client_ip=_get_client_ip(request),
            )
        else:
            logger.debug(
                "request_finished_quiet",
                method=request.method,
                path=path,
                status=response.status_code,
                duration_ms=elapsed_ms,
                request_id=request_id,
            )

        return response


# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------


def _get_client_ip(request: Request) -> str:
    """尝试从常见代理头获取真实 IP；取不到则返回 client host。"""
    for h in ("X-Forwarded-For", "X-Real-IP", "CF-Connecting-IP"):
        v = request.headers.get(h)
        if v:
            return v.split(",", 1)[0].strip()
    client = request.client
    return client.host if client else "-"


__all__ = ["RequestContextMiddleware", "_SECURITY_HEADERS"]
