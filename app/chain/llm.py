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
import time
from typing import Any

from app.llm import bailian_models, bailian_text_mode, load_local_env, quota_exhausted, text_endpoint


def model_available() -> bool:
    """是否具备真实模型调用条件（有 Key 且未强制本地模式）。"""
    load_local_env()
    if os.getenv("LLM_PROVIDER", "qwen").strip().lower() in {"local", "off", "none", "rule"}:
        return False
    if os.getenv("LLM_PROVIDER") == "openai_compatible":
        return bool(os.getenv("LLM_API_KEY"))
    return bool(text_endpoint().api_key)


def _make_chat_model(model: str, temperature: float, max_tokens: int | None,
                     timeout: int = 20) -> Any:
    from langchain_openai import ChatOpenAI

    load_local_env()
    endpoint = text_endpoint()
    custom = os.getenv("LLM_PROVIDER") == "openai_compatible"
    kwargs: dict[str, Any] = {
        "model": model,
        "api_key": os.getenv("LLM_API_KEY") if custom else endpoint.api_key,
        "base_url": os.getenv("LLM_BASE_URL") if custom else endpoint.base_url,
        "temperature": temperature,
        "timeout": timeout,
        "max_retries": 1,
        # DashScope 兼容模式不支持 LangChain 默认的 token 统计路径，关掉省一次往返。
        "stream_usage": False,
    }
    if max_tokens is not None:
        kwargs["max_tokens"] = max_tokens
    if not custom and bailian_text_mode() != "demo":
        kwargs["extra_body"] = endpoint.thinking_options()
    return ChatOpenAI(**kwargs)


def model_with_backup(primary, model, backup, backup_name):
    if model != "deepseek-v4.1-flash" or backup_name != "deepseek-v4.1-flash-1017":
        return primary.with_fallbacks([backup])
    from langchain_core.runnables import RunnableLambda
    from openai import APIStatusError

    cooldown_until = 0.0
    cooldown = max(0, int(os.getenv("QWEN_FAILOVER_COOLDOWN_SECONDS", "600")))
    def invoke(prompt, config):
        nonlocal cooldown_until
        if time.monotonic() >= cooldown_until:
            try:
                return primary.invoke(prompt, config=config)
            except APIStatusError as exc:
                if not quota_exhausted(exc):
                    raise
                cooldown_until = time.monotonic() + cooldown
        return backup.invoke(prompt, config=config)
    return RunnableLambda(invoke)


def build_chat_model(temperature: float = 0.0, max_tokens: int | None = None,
                     with_fallback: bool = True) -> Any | None:
    """构建主模型；``with_fallback=True`` 时挂上备用模型。

    返回 ``None`` 表示当前环境没有可用模型，调用方必须降级到规则链。
    """
    if not model_available():
        return None
    models = bailian_models()
    primary_model = models.intent
    primary = _make_chat_model(primary_model, temperature, max_tokens)
    if not with_fallback:
        return primary

    fallback_model = models.fallback
    if not fallback_model or fallback_model == primary_model:
        return primary
    fallback = _make_chat_model(fallback_model, temperature, max_tokens)
    # 主模型配额耗尽 / 超时 / 5xx 时自动切备用，链侧无感知。
    return model_with_backup(primary, primary_model, fallback, fallback_model)


def build_reply_model(temperature: float = 0.2, max_tokens: int = 220) -> Any | None:
    """回复链专用模型，模型名可独立于意图模型配置。"""
    if not model_available():
        return None
    models = bailian_models()
    reply_model = models.reply
    primary = _make_chat_model(reply_model, temperature, max_tokens)
    fallback_model = models.fallback
    if not fallback_model or fallback_model == reply_model:
        return primary
    return model_with_backup(primary, reply_model, _make_chat_model(fallback_model, temperature, max_tokens), fallback_model)


def active_model_names() -> dict[str, str]:
    """当前生效模型名，供 /health 与诊断接口展示。"""
    return {**bailian_models()._asdict(), "available": "yes" if model_available() else "no"}
