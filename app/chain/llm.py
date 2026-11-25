"""LangChain ChatModel 工厂。

替代 ``app/llm`` 里手工拼 httpx + failover 的写法：
模型级降级交给 ``ChatOpenAI.with_fallbacks()``，配额冷却交给 ``max_retries`` 与外部探针，
链侧只关心 ``Runnable`` 接口。

设计约束：
1. 没有 API Key 或 ``LLM_PROVIDER=local`` 时返回 ``None``，调用方据此走纯规则链——
   保证本地测试与离线评测**零模型调用**。
2. 主/备模型都用 ``ChatOpenAI``，走 OpenAI 兼容协议，不绑定具体厂商。
"""

from __future__ import annotations

import os
from typing import Any

from app.llm import load_local_env

#: 默认主模型。报告与答辩口径统一为 qwen3.8-max-0902。
DEFAULT_MODEL = "qwen3.8-max-0902"
DEFAULT_FALLBACK_MODEL = "qwen3.8-flash"
DEFAULT_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"


def model_available() -> bool:
    """是否具备真实模型调用条件（有 Key 且未强制本地模式）。"""
    load_local_env()
    if os.getenv("LLM_PROVIDER", "qwen").strip().lower() in {"local", "off", "none", "rule"}:
        return False
    return bool(os.getenv("DASHSCOPE_API_KEY") or os.getenv("LLM_API_KEY"))


def _make_chat_model(model: str, temperature: float, max_tokens: int | None,
                     timeout: int = 20) -> Any:
    from langchain_openai import ChatOpenAI

    load_local_env()
    base_url = os.getenv("QWEN_BASE_URL") or os.getenv("LLM_BASE_URL") or DEFAULT_BASE_URL
    api_key = os.getenv("DASHSCOPE_API_KEY") or os.getenv("LLM_API_KEY") or ""
    kwargs: dict[str, Any] = {
        "model": model,
        "api_key": api_key,
        "base_url": base_url,
        "temperature": temperature,
        "timeout": timeout,
        "max_retries": 1,
        # DashScope 兼容模式不支持 LangChain 默认的 token 统计路径，关掉省一次往返。
        "stream_usage": False,
    }
    if max_tokens is not None:
        kwargs["max_tokens"] = max_tokens
    return ChatOpenAI(**kwargs)


def build_chat_model(temperature: float = 0.0, max_tokens: int | None = None,
                     with_fallback: bool = True) -> Any | None:
    """构建主模型；``with_fallback=True`` 时挂上备用模型。

    返回 ``None`` 表示当前环境没有可用模型，调用方必须降级到规则链。
    """
    if not model_available():
        return None
    load_local_env()
    primary_model = os.getenv("QWEN_INTENT_MODEL") or os.getenv("QWEN_MODEL") or DEFAULT_MODEL
    primary = _make_chat_model(primary_model, temperature, max_tokens)
    if not with_fallback:
        return primary

    fallback_model = (os.getenv("QWEN_FALLBACK_MODEL") or DEFAULT_FALLBACK_MODEL).strip()
    if not fallback_model or fallback_model == primary_model:
        return primary
    fallback = _make_chat_model(fallback_model, temperature, max_tokens)
    # 主模型配额耗尽 / 超时 / 5xx 时自动切备用，链侧无感知。
    return primary.with_fallbacks([fallback])


def build_reply_model(temperature: float = 0.2, max_tokens: int = 220) -> Any | None:
    """回复链专用模型，模型名可独立于意图模型配置。"""
    if not model_available():
        return None
    load_local_env()
    reply_model = os.getenv("QWEN_REPLY_MODEL") or os.getenv("QWEN_MODEL") or DEFAULT_MODEL
    primary = _make_chat_model(reply_model, temperature, max_tokens)
    fallback_model = (os.getenv("QWEN_FALLBACK_MODEL") or DEFAULT_FALLBACK_MODEL).strip()
    if not fallback_model or fallback_model == reply_model:
        return primary
    return primary.with_fallbacks([_make_chat_model(fallback_model, temperature, max_tokens)])


def active_model_names() -> dict[str, str]:
    """当前生效模型名，供 /health 与诊断接口展示。"""
    load_local_env()
    primary = os.getenv("QWEN_MODEL") or DEFAULT_MODEL
    return {
        "primary": primary,
        "intent": os.getenv("QWEN_INTENT_MODEL") or primary,
        "reply": os.getenv("QWEN_REPLY_MODEL") or primary,
        "fallback": (os.getenv("QWEN_FALLBACK_MODEL") or DEFAULT_FALLBACK_MODEL).strip(),
        "available": "yes" if model_available() else "no",
    }
