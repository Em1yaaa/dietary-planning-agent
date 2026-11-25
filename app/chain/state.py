"""LangChain 编排层的数据契约。

链与链之间只传这些结构，避免把 2000 行的内部状态对象带进 Runnable 图里——
Runnable 要能被序列化、批处理、单独测试，输入输出必须是明确的。

命名约定：``*Input`` / ``*Output`` 对应一条链的入口与出口。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.conversation.intent import ConversationIntent


class TurnInput(BaseModel):
    """一轮对话的入口参数，对应 ``ConversationAgentService.turn`` 的前四个位置参数。"""

    conversation_id: str
    message: str
    profile: dict[str, Any] = Field(default_factory=dict)
    dish_count: int | None = None
    client_message_id: str | None = None
    remove_constraint_id: str | None = None


class IntentStageInput(BaseModel):
    """意图链输入。``current_menu`` 只放菜名，不放菜谱对象。"""

    message: str
    current_menu_names: list[str] = Field(default_factory=list)
    has_plan: bool = False
    context: dict[str, Any] = Field(default_factory=dict)


class IntentStageOutput(BaseModel):
    """意图链输出，带来源标记，便于统计规则链覆盖率。"""

    intent: ConversationIntent
    source: Literal["RULE", "LLM", "FALLBACK"] = "RULE"
    rule_confidence: float = 1.0
    latency_ms: float = 0.0
    model: str | None = None

    @property
    def was_escalated(self) -> bool:
        """是否升级到了模型（用于消融实验统计）。"""
        return self.source == "LLM"


class RetrieveStageInput(BaseModel):
    query: str
    top_k: int = 8


class RetrieveStageOutput(BaseModel):
    recipe_ids: list[str] = Field(default_factory=list)
    names: list[str] = Field(default_factory=list)
    framework: str = "langchain_core.retrievers.BaseRetriever"
    latency_ms: float = 0.0


class ReplyStageInput(BaseModel):
    context: dict[str, Any] = Field(default_factory=dict)
    fallback_text: str = ""


class ReplyStageOutput(BaseModel):
    text: str
    source: Literal["LLM", "TEMPLATE"] = "TEMPLATE"
    latency_ms: float = 0.0


class ChainTrace(BaseModel):
    """一轮执行的可观测记录，供 /api/v1/chain/trace 与答辩演示使用。"""

    stages: list[dict[str, Any]] = Field(default_factory=list)
    total_ms: float = 0.0
    escalated: bool = False

    def record(self, name: str, **detail: Any) -> None:
        self.stages.append({"stage": name, **detail})
