"""FastAPI 应用入口 - resumeAssistantAgent 后端。

生产级改造点：
1. 统一错误响应信封（所有 HTTPException / 未捕获异常都输出相同 JSON 结构）
2. 注册 auth router（/api/v1/auth/*）—— 用户注册 / 登录 / JWT / API Key 管理
3. 保留原有业务路由（resume/match/optimize/chat/agent）的 X-API-Key 鉴权
4. 新增 /health/security 端点，输出熔断器状态
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse

from app.api import agent, auth, chat, match, optimize, resume
from app.core.config import settings
from app.core.database import init_db
from app.core.logging import get_logger, setup_logging
from app.core.middleware import RateLimitMiddleware, RequestContextMiddleware
from app.core.security import get_current_user
from app.utils.llm_client import llm_client

# 初始化日志
setup_logging(settings.log_level)
logger = get_logger("main")

# 如果本地开发未配置 secret_key，生成一个临时值（生产必须显式配置）
if not settings.secret_key:
    if settings.app_env == "prod":
        logger.warning("APP_SECRET_KEY not configured in prod — JWT signing may fail!")
    else:
        import hashlib
        import os

        # 基于进程/机器信息生成稳定的 dev key，避免每次重启都要重新登录
        _seed = f"{os.getenv('USER') or os.getenv('USERNAME') or 'dev'}::{os.getcwd()}"
        settings.__dict__["secret_key"] = hashlib.sha256(_seed.encode()).hexdigest()[:32]
        logger.info("auto-generated dev secret_key (first 8 chars masked): ***" + settings.secret_key[-4:])


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期：启动时建表（create_all 幂等，已存在则跳过）。"""
    init_db()
    logger.info(
        "application startup complete",
        env=settings.app_env,
        auth_enabled=settings.auth_enabled,
        rate_limit=settings.rate_limit_enabled,
        llm_model=settings.llm_model,
    )
    yield


app = FastAPI(
    title=settings.app_name,
    description="简历分析 AI Agent 后端 API（生产级：JWT / API Key / 熔断器 / CSP）",
    version="1.0.0",
    debug=settings.debug,
    lifespan=lifespan,
)

# ---------- 中间件（顺序：先注册的更靠外层）----------
app.add_middleware(RequestContextMiddleware)  # 最外层：request_id + 安全响应头 + 日志
app.add_middleware(RateLimitMiddleware)

# CORS
_cors_origins = settings.cors_origins_list or ["*"]
_allow_credentials = "*" not in _cors_origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=_allow_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------- 统一异常处理信封 ----------


def _error_payload(status_code: int, message: str, request: Request, **extra) -> dict:
    rid = getattr(request.state, "request_id", "")
    payload = {"error": {"code": status_code, "message": message, "request_id": rid}}
    if extra:
        payload["error"].update(extra)
    return payload


@app.exception_handler(HTTPException)
async def _http_exc_handler(request: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=_error_payload(exc.status_code, exc.detail or "", request),
        headers=getattr(exc, "headers", None),
    )


@app.exception_handler(Exception)
async def _unhandled_exc_handler(request: Request, exc: Exception) -> JSONResponse:
    rid = getattr(request.state, "request_id", "")
    logger.exception("unhandled_exception", path=request.url.path, request_id=rid, exc_type=type(exc).__name__)
    safe_msg = "服务器内部错误" if settings.app_env == "prod" else f"{type(exc).__name__}: {exc}"
    return JSONResponse(
        status_code=500,
        content=_error_payload(500, safe_msg, request),
    )


@app.exception_handler(422)
@app.exception_handler(ValueError)
async def _validation_handler(request: Request, exc: Exception) -> JSONResponse:
    """Pydantic / 业务校验错误的统一信封。"""
    if isinstance(exc, HTTPException):
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_payload(exc.status_code, exc.detail or "", request),
        )
    return JSONResponse(
        status_code=400,
        content=_error_payload(400, str(exc), request),
    )


# ---------- 路由 ----------

# 公开路由：health/metrics/root/auth，不加 API Key 依赖
app.include_router(auth.router)

# 业务路由统一挂鉴权依赖。
# get_current_user 同时支持 JWT（Authorization: Bearer）与 DB / 静态 API Key，
# 且 auth_enabled=true 时无有效凭证直接 401（auth_enabled=false 时返回匿名用户放行）。
_secured = [Depends(get_current_user)]
app.include_router(resume.router, prefix="/api/v1/resumes", tags=["resumes"], dependencies=_secured)
app.include_router(match.router, prefix="/api/v1/matches", tags=["matches"], dependencies=_secured)
app.include_router(optimize.router, prefix="/api/v1/optimize", tags=["optimize"], dependencies=_secured)
app.include_router(chat.router, prefix="/api/v1/chat", tags=["chat"], dependencies=_secured)
app.include_router(agent.router, prefix="/api/v1/agent", tags=["agent"], dependencies=_secured)


# ---------- 健康检查 ----------


@app.get("/health", tags=["health"])
async def health_check() -> dict:
    return {
        "status": "ok",
        "service": settings.app_name,
        "env": settings.app_env,
        "auth_enabled": settings.auth_enabled,
        "rate_limit_enabled": settings.rate_limit_enabled,
    }


@app.get("/health/deep", tags=["health"])
async def health_deep() -> JSONResponse:
    """深度健康检查：DB + LLM 熔断器状态。"""
    checks: dict = {}

    # DB
    try:
        from sqlalchemy import text

        from app.core.database import session_scope

        with session_scope() as s:
            s.execute(text("SELECT 1"))
        checks["database"] = {"status": "ok"}
    except Exception as exc:  # noqa: BLE001
        checks["database"] = {"status": "error", "detail": str(exc)[:200]}

    # LLM
    try:
        checks["llm"] = {
            "status": "ok" if llm_client.available else "degraded",
            "provider": llm_client.provider,
            "model": llm_client.model,
            "circuit_breaker": llm_client.breaker_snapshot(),
        }
    except Exception as exc:  # noqa: BLE001
        checks["llm"] = {"status": "error", "detail": str(exc)[:200]}

    # 向量库：报告可用性与规模（不可用不算致命，会降级到关键词检索）
    try:
        from app.services.embedding import embedding_client
        from app.services.vector_store import vector_store

        checks["vector_store"] = {
            "status": "ok",
            "embedding_available": embedding_client.available,
            "indexed": vector_store.size(),
        }
    except Exception as exc:  # noqa: BLE001
        checks["vector_store"] = {"status": "error", "detail": str(exc)[:200]}

    healthy = checks["database"]["status"] == "ok"
    return JSONResponse(
        status_code=200 if healthy else 503,
        content={"status": "ok" if healthy else "degraded", "checks": checks},
    )


@app.get("/metrics", tags=["metrics"], response_class=PlainTextResponse)
async def prometheus_metrics() -> PlainTextResponse:
    """Prometheus 文本格式指标：HTTP 计数/延迟（基数归一化）+ LLM 熔断器计数。"""
    from app.core.metrics import metrics

    body = metrics.render_prometheus()
    # 追加熔断器维度的 LLM 指标
    try:
        stats = llm_client.breaker_snapshot().get("stats", {})
        body += (
            "# HELP llm_breaker_calls_total LLM calls seen by circuit breaker\n"
            "# TYPE llm_breaker_calls_total counter\n"
            f"llm_breaker_calls_total {stats.get('calls', 0)}\n"
            "# HELP llm_breaker_failures_total LLM failures seen by circuit breaker\n"
            "# TYPE llm_breaker_failures_total counter\n"
            f"llm_breaker_failures_total {stats.get('failures', 0)}\n"
            "# HELP llm_breaker_rejections_total Calls rejected by open circuit breaker\n"
            "# TYPE llm_breaker_rejections_total counter\n"
            f"llm_breaker_rejections_total {stats.get('rejections', 0)}\n"
        )
    except Exception:  # noqa: BLE001
        pass
    return PlainTextResponse(body, media_type="text/plain; version=0.0.4")


@app.get("/api/v1/llm/health", tags=["llm"])
async def llm_health_check() -> dict:
    key = settings.llm_api_key or ""
    masked = key[:8] + "***" if len(key) > 8 else "(empty)"
    return {
        "provider": llm_client.provider,
        "model": llm_client.model,
        "base_url": llm_client.base_url,
        "api_key_configured": bool(key),
        "api_key_preview": masked,
        "api_key_passes_check": bool(key) and len(key.strip()) >= 8,
        "client_available": llm_client.available,
        "circuit_breaker": llm_client.breaker_snapshot(),
    }


@app.post("/api/v1/llm/test", tags=["llm"])
async def llm_test(payload: dict | None = None) -> dict:
    prompt = (payload or {}).get("prompt") or "你好，请用一句话介绍你自己。"
    reply = llm_client.invoke(prompt)
    return {
        "provider": llm_client.provider,
        "model": llm_client.model,
        "prompt": prompt,
        "reply": reply or "(empty - LLM 未配置 / 调用失败)",
        "ok": bool(reply),
        "circuit_breaker": llm_client.breaker_snapshot(),
    }


@app.get("/", tags=["root"])
async def root() -> dict:
    return {
        "message": "resumeAssistantAgent API (production-grade)",
        "docs": "/docs",
        "health": "/health",
        "health/deep": "/health/deep",
        "auth": "/api/v1/auth/login",
        "supported_providers": ["dashscope", "openai", "deepseek"],
    }
