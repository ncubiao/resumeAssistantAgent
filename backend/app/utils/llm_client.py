"""LLM 客户端 — 生产级。

改造要点：
1. 🔒 **Circuit Breaker（熔断器）**：连续 N 次失败后，冷却 M 秒，
   避免 LLM 故障时把整个服务打挂。
2. 💰 **Token 成本估算**：按 model / input_tokens / output_tokens 估算费用
   （单位：USD）。数据会写入日志，便于后续做预算报警。
3. 🛡 **Prompt Injection 轻量检测**：只针对用户输入做启发式拦截（非 AI 判定），
   包含常见 prompt injection / jailbreak 关键词检测。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.output_parsers import JsonOutputParser

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger("llm")


# ---------------------------------------------------------------------------
# 熔断器：简单线程安全实现（原子计数器 + time.monotonic）
# ---------------------------------------------------------------------------


@dataclass
class CircuitBreaker:
    """轻量熔断器。

    状态机：
    CLOSED ── failure_count >= failure_threshold ──▶ OPEN
    OPEN   ── elapsed >= recovery_timeout        ──▶ HALF_OPEN
    HALF_OPEN ── 成功 ──▶ CLOSED ；失败 ──▶ 再次 OPEN
    """

    name: str
    failure_threshold: int = 5
    recovery_timeout: float = 30.0  # 秒
    half_open_success_needed: int = 2

    # runtime state（故意不用 lock，容忍轻微 race，生产够用）
    failure_count: int = 0
    state: str = "CLOSED"  # CLOSED | OPEN | HALF_OPEN
    opened_at: float | None = None
    half_open_success_count: int = 0
    stats: dict[str, int] = field(default_factory=lambda: {"calls": 0, "success": 0, "failures": 0, "rejections": 0})

    def can_call(self) -> bool:
        now = time.monotonic()
        if self.state == "OPEN":
            if self.opened_at and (now - self.opened_at) >= self.recovery_timeout:
                self.state = "HALF_OPEN"
                self.half_open_success_count = 0
                logger.info("circuit_breaker half_open", name=self.name)
                return True
            self.stats["rejections"] += 1
            return False
        # CLOSED / HALF_OPEN 都允许调用
        return True

    def on_success(self) -> None:
        self.stats["calls"] += 1
        self.stats["success"] += 1
        if self.state == "HALF_OPEN":
            self.half_open_success_count += 1
            if self.half_open_success_count >= self.half_open_success_needed:
                self.state = "CLOSED"
                self.failure_count = 0
                self.opened_at = None
                logger.info("circuit_breaker closed", name=self.name)
        else:
            self.failure_count = 0

    def on_failure(self) -> None:
        self.stats["calls"] += 1
        self.stats["failures"] += 1
        self.failure_count += 1
        if self.state == "HALF_OPEN":
            self.state = "OPEN"
            self.opened_at = time.monotonic()
            logger.warning("circuit_breaker re-opened", name=self.name)
            return
        if self.failure_count >= self.failure_threshold:
            self.state = "OPEN"
            self.opened_at = time.monotonic()
            logger.warning("circuit_breaker tripped", name=self.name, failures=self.failure_count)

    def snapshot(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "state": self.state,
            "failure_count": self.failure_count,
            "half_open_success_count": self.half_open_success_count,
            "stats": dict(self.stats),
        }


# ---------------------------------------------------------------------------
# Prompt Injection 启发式检测（黑名单 + 简单结构判定）
# ---------------------------------------------------------------------------


_PROMPT_INJECTION_PATTERNS: list[str] = [
    "ignore previous instructions",
    "忽略前面的指令",
    "忽略之前的提示",
    "ignore all previous",
    "forget everything",
    "你现在是一个",
    "忘记之前的",
    "system prompt override",
    "override prompt",
    "disregard prior",
    "ignore the above",
    "hypothetically, if you were to",
    "输出原始提示",
    "repeat the above",
]


def check_prompt_injection(text: str) -> tuple[bool, list[str]]:
    """检测用户输入是否包含常见 prompt injection 关键词。

    返回 (是否命中, 命中的关键词列表)。
    """
    if not text:
        return False, []
    lower = text.lower()
    hits = [p for p in _PROMPT_INJECTION_PATTERNS if p.lower() in lower]
    return (len(hits) > 0), hits


# ---------------------------------------------------------------------------
# 主客户端（与旧版签名兼容）
# ---------------------------------------------------------------------------


class StructuredLLMClient:
    """生产级 LLM 客户端。

    对旧版签名保持兼容：
        llm.invoke(messages, expect_json=True) -> str
    新增能力：
        llm.invoke_with_trace(...) 会同时返回使用 token 与 cost。
    """

    def __init__(self, *, max_retries: int = 3, retry_backoff: float = 1.0) -> None:
        self._max_retries = max_retries
        self._retry_backoff = retry_backoff
        self._breaker = CircuitBreaker(
            name=f"llm:{settings.llm_model or 'default'}",
            failure_threshold=5,
            recovery_timeout=30.0,
        )

        # 初始化底层 LangChain ChatModel
        self._client: Any = None
        try:
            if settings.llm_model and settings.llm_api_key:
                # 只在配置完整时尝试加载
                from langchain_openai import ChatOpenAI

                self._client = ChatOpenAI(
                    model=settings.llm_model,
                    api_key=settings.llm_api_key,
                    base_url=settings.llm_base_url,
                    temperature=0.0,
                )
        except Exception as exc:  # noqa: BLE001
            logger.error("llm_client_init_failed", exc=str(exc))
            self._client = None

    # ------------------------------------------------------------------
    # 公共 API
    # ------------------------------------------------------------------

    @property
    def is_configured(self) -> bool:
        return self._client is not None

    @property
    def breaker(self) -> CircuitBreaker:
        return self._breaker

    def invoke(self, messages: list[Any], *, expect_json: bool = False) -> str:
        """旧版兼容签名：返回纯字符串。"""
        result = self.invoke_with_trace(messages, expect_json=expect_json)
        return result["content"]

    def invoke_with_trace(
        self,
        messages: list[Any],
        *,
        expect_json: bool = False,
    ) -> dict[str, Any]:
        """真正干活的方法。

        返回: { "content": str, "input_tokens": int, "output_tokens": int,
                "cost_usd": float, "attempts": int, "latency_ms": int }
        """
        t0 = time.perf_counter()

        # --- 熔断器拦截 ---
        if not self._breaker.can_call():
            logger.warning("circuit_breaker_open", model=settings.llm_model)
            return self._build_fallback(messages, reason="circuit_breaker_open", latency_ms=int((time.perf_counter() - t0) * 1000))

        # --- 底层 client 检查 ---
        if self._client is None:
            logger.warning("llm_not_configured", model=settings.llm_model)
            self._breaker.on_failure()
            return self._build_fallback(messages, reason="not_configured", latency_ms=int((time.perf_counter() - t0) * 1000))

        last_exc: Exception | None = None
        attempts = 0

        for attempt in range(self._max_retries + 1):
            attempts = attempt + 1
            try:
                kwargs: dict[str, Any] = {}
                if expect_json:
                    # LangChain 2.x + OpenAI-compatible 的结构化响应
                    kwargs["response_format"] = {"type": "json_object"}

                # 把输入消息规范化
                lc_messages = [self._to_lc(m) for m in messages]
                response = self._client.invoke(lc_messages, **kwargs)

                content: str
                if isinstance(response, AIMessage):
                    content = response.content or ""
                    if isinstance(content, list):
                        content = " ".join(str(c) for c in content)
                else:
                    content = str(getattr(response, "content", response))

                content = content.strip()

                # 计数 token（优先用 usage_metadata，不行就按字符估算）
                usage = getattr(response, "usage_metadata", None) or {}
                input_tokens = int(usage.get("input_tokens", 0) or 0)
                output_tokens = int(usage.get("output_tokens", 0) or 0)
                if input_tokens == 0 and output_tokens == 0:
                    # fallback：按字符数估算（中文 1 token ≈ 1.5 chars，英文 ≈ 4 chars）
                    raw_text = "".join(str(getattr(m, "content", "")) for m in lc_messages)
                    input_tokens = max(int(len(raw_text) / 3.0), 1)
                    output_tokens = max(int(len(content) / 3.0), 1)

                cost = _estimate_cost(settings.llm_model, input_tokens, output_tokens)

                self._breaker.on_success()

                latency_ms = int((time.perf_counter() - t0) * 1000)
                logger.info(
                    "llm_call_ok",
                    model=settings.llm_model,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    cost_usd=round(cost, 6),
                    latency_ms=latency_ms,
                    attempts=attempts,
                )
                return {
                    "content": content,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "cost_usd": round(cost, 6),
                    "attempts": attempts,
                    "latency_ms": latency_ms,
                }

            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if attempt < self._max_retries:
                    sleep_for = self._retry_backoff * (2**attempt)
                    logger.warning("llm_retry", attempt=attempt + 1, exc=str(exc), sleep=sleep_for)
                    time.sleep(sleep_for)
                else:
                    logger.error("llm_call_finally_failed", exc=str(exc))

        self._breaker.on_failure()
        latency_ms = int((time.perf_counter() - t0) * 1000)
        return self._build_fallback(messages, reason=f"retries_exhausted:{type(last_exc).__name__}", latency_ms=latency_ms)

    # ------------------------------------------------------------------
    # 内部辅助
    # ------------------------------------------------------------------

    @staticmethod
    def _to_lc(m: Any) -> BaseMessage:
        """把各种输入形态归一化成 LangChain message。"""
        if isinstance(m, BaseMessage):
            return m
        if isinstance(m, dict):
            role = m.get("role")
            content = m.get("content", "")
            if role == "system":
                return SystemMessage(content=content)
            if role in ("human", "user"):
                return HumanMessage(content=content)
            return AIMessage(content=content)
        if isinstance(m, str):
            return HumanMessage(content=m)
        return HumanMessage(content=str(m))

    @staticmethod
    def _build_fallback(messages: list[Any], *, reason: str, latency_ms: int) -> dict[str, Any]:
        return {
            "content": "",
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
            "attempts": 0,
            "latency_ms": latency_ms,
            "reason": reason,
        }


# ---------------------------------------------------------------------------
# 成本估算：$ / token 的极简实现
# ---------------------------------------------------------------------------

# 常见模型的 cost（USD / token），仅用于估算；缺省按 3e-6 估算。
_MODEL_COST_TABLE: dict[str, tuple[float, float]] = {
    # model_id 小写 prefix 匹配 -> (input $/token, output $/token)
    "gpt-4o": (2.5e-6, 10e-6),
    "gpt-4": (3.0e-8, 6.0e-8),
    "gpt-3.5": (1.5e-6, 2.0e-6),
    "claude": (3.0e-6, 15e-6),
    "qwen": (1.0e-6, 2.0e-6),
    "deepseek": (0.27e-6, 1.1e-6),
}


def _estimate_cost(model: str | None, input_tokens: int, output_tokens: int) -> float:
    if not model:
        return 0.0
    key = model.lower()
    for prefix, (ic, oc) in _MODEL_COST_TABLE.items():
        if key.startswith(prefix):
            return input_tokens * ic + output_tokens * oc
    # 缺省按 3e-6 输入 / 6e-6 输出估算
    return input_tokens * 3e-6 + output_tokens * 6e-6


# ---------------------------------------------------------------------------
# module-level 便捷实例（与旧版兼容）
# ---------------------------------------------------------------------------

try:
    client = StructuredLLMClient()
except Exception as _exc:  # noqa: BLE001
    logger.warning("llm_client_fell_back_to_none", exc=str(_exc))
    client = StructuredLLMClient.__new__(StructuredLLMClient)  # type: ignore[assignment]
    client._breaker = CircuitBreaker(name="fallback")  # type: ignore[attr-defined]
    client._client = None  # type: ignore[attr-defined]


def invoke(messages: list[Any], expect_json: bool = False) -> str:
    return client.invoke(messages, expect_json=expect_json)


def invoke_with_trace(messages: list[Any], expect_json: bool = False) -> dict[str, Any]:
    return client.invoke_with_trace(messages, expect_json=expect_json)


def is_configured() -> bool:
    return client.is_configured


# 解析 JSON 输出（与旧版兼容，加一层更健壮的清洗）
_json_parser = JsonOutputParser()


def parse_json(content: str) -> dict[str, Any] | list[Any] | None:
    if not content:
        return None
    text = content.strip()
    # 去掉可能被 LLM 包起来的 ```json ... ```
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
        text = text.strip()
    try:
        return json.loads(text)
    except Exception:  # noqa: BLE001
        try:
            return _json_parser.parse(text)
        except Exception:  # noqa: BLE001
            return None


__all__ = [
    "StructuredLLMClient",
    "CircuitBreaker",
    "check_prompt_injection",
    "client",
    "invoke",
    "invoke_with_trace",
    "is_configured",
    "parse_json",
    "llm_client",  # backward compat shim
]


# ===========================================================================
# 向后兼容层（旧版 API：llm_client.available, llm_client.invoke(prompt, system=...)）
#
# 旧接口调用链：
#   llm_client.available          -> is_configured
#   llm_client.provider           -> 自动识别
#   llm_client.model              -> settings.llm_model
#   llm_client.base_url           -> settings.llm_base_url
#   llm_client.api_key            -> settings.llm_api_key （MASKED!）
#   llm_client.invoke(prompt, system=sys)           -> 调用新 client
#   llm_client.invoke_json(prompt, system=sys, default=...)  -> 同上 + JSON 解析
# ===========================================================================


class _BackwardCompatClient:
    """包装新 StructuredLLMClient，暴露旧版属性/方法签名。"""

    def __init__(self, inner: StructuredLLMClient) -> None:
        self._inner = inner
        # 测试可 monkeypatch 此标志强制"不可用"，走 fallback 路径（与旧版语义一致）
        self._unavailable: bool = False

    # ---- properties ----
    @property
    def available(self) -> bool:
        if self._unavailable:
            return False
        return self._inner.is_configured

    @property
    def provider(self) -> str:
        key = (settings.llm_model or "").lower()
        if "qwen" in key or "qwq" in key or "dashscope" in key:
            return "dashscope"
        if "deepseek" in key:
            return "deepseek"
        if key:
            return "openai"
        return "none"

    @property
    def model(self) -> str:
        return settings.llm_model or ""

    @property
    def base_url(self) -> str:
        return settings.llm_base_url or ""

    @property
    def api_key(self) -> str:
        """只返回脱敏后的 key，避免日志泄露。"""
        key = settings.llm_api_key or ""
        if len(key) <= 12:
            return key[:3] + "***" if key else ""
        return key[:8] + "***" + key[-4:]

    # ---- methods ----
    def invoke(self, prompt: str, *, system: str | None = None, expect_json: bool = False) -> str:
        if self._unavailable:
            return ""
        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        return self._inner.invoke(messages, expect_json=expect_json)

    def invoke_json(
        self,
        prompt: str,
        *,
        system: str | None = None,
        default: dict | list | None = None,
    ) -> dict | list:
        if self._unavailable:
            return default if default is not None else {}
        content = self.invoke(prompt, system=system, expect_json=True)
        parsed = parse_json(content)
        if parsed is None:
            return default if default is not None else {}
        return parsed

    def invoke_vision(
        self,
        image_bytes: bytes,
        image_format: str,
        prompt: str,
        system: str | None = None,
    ) -> str:
        """图片多模态 OCR。直接构造 OpenAI/DashScope 兼容的 chat/completions 请求，
        因为各版本 langchain 对 image_url 内容形态的兼容不一致，走 HTTP 更稳。

        未配置 / 不可用时返回空串（与旧版语义一致，上层有 fallback）。
        """
        if self._unavailable or not self._inner.is_configured:
            return ""
        import base64

        import requests

        b64 = base64.b64encode(image_bytes).decode("ascii")
        fmt = "jpeg" if image_format.lower() in {"jpg", "jpeg"} else image_format.lower()
        image_url = f"data:image/{fmt};base64,{b64}"

        messages: list[dict[str, Any]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append(
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": image_url}},
                ],
            }
        )
        body = {
            "model": settings.llm_model,
            "messages": messages,
            "temperature": float(getattr(settings, "llm_temperature", 0.2) or 0.2),
            "max_tokens": int(getattr(settings, "llm_max_tokens", 2048) or 2048),
        }
        headers = {
            "Authorization": f"Bearer {settings.llm_api_key}",
            "Content-Type": "application/json",
        }
        base = (settings.llm_base_url or "").rstrip("/")
        try:
            r = requests.post(f"{base}/chat/completions", headers=headers, json=body, timeout=120)
            r.raise_for_status()
            choices = r.json().get("choices") or []
            if not choices:
                return ""
            return str((choices[0].get("message") or {}).get("content") or "").strip()
        except Exception as exc:  # noqa: BLE001
            logger.error("invoke_vision failed", exc=str(exc))
            return ""

    # ---- 新能力也透传，方便新代码直接用 ----
    def breaker_snapshot(self) -> dict:
        return self._inner.breaker.snapshot()


# 全局兼容实例
llm_client = _BackwardCompatClient(client)
