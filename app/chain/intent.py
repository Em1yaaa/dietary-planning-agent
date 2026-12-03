"""意图识别链：LangChain 在这里承担的职责是**路由**，不是识别本身。

为什么这样切分：

* 规则链（``ConversationIntentParser``）在开发集上准确率 98.04%，且零延迟、零成本、
  完全可复现——这是主路径。
* 模型只在规则**没有把握**时介入。把这件事写成 ``RunnableBranch``，
  而不是散落在业务代码里的 if/else，好处是：分支条件、兜底行为、升级比例
  都能被单独测试和统计（见 ``IntentChain.escalation_rate``）。

链形状：

    RunnableLambda(规则解析)
        | RunnableBranch(
              (置信度达标 → 直通),
              (否则     → LLM 结构化识别)
          )
        | RunnableLambda(收敛为 IntentStageOutput)
"""

from __future__ import annotations

import time
from typing import Any, Callable

from langchain_core.runnables import (
    RunnableBranch,
    RunnableLambda,
    RunnablePassthrough,
)

from app.chain.state import IntentStageInput, IntentStageOutput
from app.conversation.intent import ConversationIntent


class IntentChain:
    """规则优先、模型兜底的意图识别链。

    Args:
        rule_parser: 现有 ``ConversationIntentParser``，签名
            ``parse(message, current_menu, has_plan) -> ConversationIntent``。
        recipe_lookup: 把菜名还原成菜谱对象的函数。规则链要用菜谱的食材与品类，
            所以这里不能只传菜名。为 ``None`` 时按空菜单解析。
        llm_recognizer: 模型兜底，签名 ``(message, context) -> ConversationIntent``。
            为 ``None`` 时整条链退化为纯规则链（本地测试、离线评测用）。
        threshold: 规则置信度达到该值即直通，不再升级到模型。
    """

    def __init__(
        self,
        rule_parser: Any,
        *,
        recipe_lookup: Callable[[list[str]], list[Any]] | None = None,
        llm_recognizer: Callable[[str, dict[str, Any]], ConversationIntent] | None = None,
        threshold: float = 0.75,
        model_name: str | None = None,
    ) -> None:
        self.rule_parser = rule_parser
        self.recipe_lookup = recipe_lookup
        self.llm_recognizer = llm_recognizer
        self.threshold = threshold
        self.model_name = model_name
        self._escalations = 0
        self._calls = 0
        self.runnable = self._build()

    # ------------------------------------------------------------------
    # 阶段实现
    # ------------------------------------------------------------------

    def _rule_stage(self, payload: IntentStageInput) -> dict[str, Any]:
        started = time.perf_counter()
        menu = self.recipe_lookup(payload.current_menu_names) if self.recipe_lookup else []
        try:
            intent = self.rule_parser.parse(payload.message, menu, payload.has_plan)
            confidence = float(intent.confidence)
        except Exception:  # noqa: BLE001 - 规则链异常不能打断整轮
            intent = ConversationIntent.model_construct()
            confidence = 0.0
        return {
            "payload": payload,
            "intent": intent,
            "source": "RULE",
            "rule_confidence": confidence,
            "latency_ms": (time.perf_counter() - started) * 1000,
            "model": None,
        }

    def _should_stay_with_rules(self, stage: dict[str, Any]) -> bool:
        """分支条件：本轮是否可以不碰模型。"""
        if self.llm_recognizer is None:
            return True
        return float(stage.get("rule_confidence") or 0.0) >= self.threshold

    def _llm_stage(self, stage: dict[str, Any]) -> dict[str, Any]:
        """模型兜底阶段。模型失败时**保留规则结论**，不抛异常。"""
        payload: IntentStageInput = stage["payload"]
        started = time.perf_counter()
        try:
            context = {**payload.context, "has_plan": payload.has_plan, "current_menu_names": payload.current_menu_names}
            intent = self.llm_recognizer(payload.message, context)  # type: ignore[misc]
        except Exception:  # noqa: BLE001 - 兜底失败即降级，不打断对话
            return stage
        return {
            **stage,
            "intent": intent,
            "source": "LLM",
            "latency_ms": (time.perf_counter() - started) * 1000,
            "model": self.model_name,
        }

    @staticmethod
    def _to_output(stage: dict[str, Any]) -> IntentStageOutput:
        return IntentStageOutput(
            intent=stage["intent"],
            source=stage["source"],
            rule_confidence=float(stage.get("rule_confidence") or 0.0),
            latency_ms=float(stage.get("latency_ms") or 0.0),
            model=stage.get("model"),
        )

    def _build(self) -> Any:
        return (
            RunnableLambda(self._rule_stage)
            | RunnableBranch(
                (self._should_stay_with_rules, RunnablePassthrough()),
                RunnableLambda(self._llm_stage),
            )
            | RunnableLambda(self._to_output)
        )

    # ------------------------------------------------------------------
    # 对外接口
    # ------------------------------------------------------------------

    def invoke(
        self,
        message: str,
        current_menu_names: list[str] | None = None,
        *,
        has_plan: bool = False,
        context: dict[str, Any] | None = None,
    ) -> IntentStageOutput:
        payload = IntentStageInput(
            message=message,
            current_menu_names=current_menu_names or [],
            has_plan=has_plan,
            context=context or {},
        )
        result: IntentStageOutput = self.runnable.invoke(payload)
        self._calls += 1
        if result.was_escalated:
            self._escalations += 1
        return result

    def batch(self, messages: list[str], *, has_plan: bool = False,
              context: dict[str, Any] | None = None) -> list[IntentStageOutput]:
        """批量识别。LangChain 的 ``batch`` 会按 ``max_concurrency`` 并发调度，
        这是自研 for 循环拿不到的收益。"""
        payloads = [
            IntentStageInput(message=m, has_plan=has_plan, context=context or {})
            for m in messages
        ]
        results = self.runnable.batch(payloads)
        self._calls += len(results)
        self._escalations += sum(1 for r in results if r.was_escalated)
        return results

    @property
    def escalation_rate(self) -> float:
        """升级到模型的比例。消融实验里这直接对应"省了多少次调用"。"""
        return self._escalations / self._calls if self._calls else 0.0

    def reset_stats(self) -> None:
        self._escalations = 0
        self._calls = 0
