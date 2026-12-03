"""总编排：把各阶段串成一条 ``RunnableSequence``。

    载入会话
      → 意图链      （规则/模型路由，LangChain RunnableBranch）
      → 业务求解     （确定性代码：约束归约 + CP-SAT 组菜 + 硬校验）
      → 表达链      （ChatPromptTemplate | ChatOpenAI | StrOutputParser）

第 3 步是**故意**留在 LangChain 之外的核心资产：过敏、忌口、慢性病禁忌、菜数与营养
平衡都由确定性算法判定。链只负责"谁在什么时候被调用"，不替业务做决定。
这样模型再怎么胡说，也端不出一盘含花生或高钠的菜——这条是答辩的安全底线。

业务阶段直接复用 ``ConversationAgentService.turn``，不重新实现一遍：
意图由本链先行识别后以 ``intent_override`` 传入，避免重复解析。
"""

from __future__ import annotations

import time
from typing import Any

from langchain_core.runnables import RunnableLambda, RunnableSequence

from app.chain.intent import IntentChain
from app.chain.llm import active_model_names
from app.chain.reply import ReplyChain
from app.chain.retrieve import RetrieveChain
from app.chain.state import ChainTrace, TurnInput
from app.conversation.intent import ConversationIntent


class DietChain:
    """一轮膳食对话的 LangChain 编排入口。

    Args:
        service: 现有 ``ConversationAgentService``，业务能力的唯一来源。
        intent_llm: 意图兜底模型；``None`` 时意图链退化为纯规则。
        reply_llm: 表达模型；``None`` 时表达链走模板。
        threshold: 规则置信度达标线，达到即不再升级到模型。
        reply_mode: ``"service"`` 用业务层已生成的回复（默认，配套已回归）；
            ``"langchain"`` 强制用表达链重新生成，用于路演演示框架能力。
    """

    def __init__(
        self,
        service: Any,
        *,
        intent_llm: Any | None = None,
        reply_llm: Any | None = None,
        threshold: float = 0.75,
        reply_mode: str = "service",
    ) -> None:
        self.service = service
        self.reply_mode = reply_mode
        self.intent_chain = IntentChain(
            service.parser,
            recipe_lookup=self._lookup_recipes,
            llm_recognizer=self._llm_recognize if intent_llm is not None else None,
            threshold=threshold,
            model_name=active_model_names().get("intent"),
        )
        self._intent_llm = intent_llm
        self.retrieve_chain = RetrieveChain(service.recommender.retriever, top_k=8)
        self.reply_chain = ReplyChain(reply_llm)
        self.runnable = self._build()

    # ------------------------------------------------------------------
    # 阶段实现
    # ------------------------------------------------------------------

    def _lookup_recipes(self, names: list[str]) -> list[Any]:
        """菜名 → 菜谱对象。规则链要用食材和品类，不能只给名字。"""
        repository = getattr(self.service, "repository", None)
        if repository is None or not names:
            return []
        index = getattr(self, "_name_index", None)
        if index is None:
            index = {recipe.name: recipe for recipe in repository.recipes}
            self._name_index = index
        return [index[name] for name in names if name in index]

    def _llm_recognize(self, message: str, context: dict[str, Any]) -> ConversationIntent:
        """意图兜底：交给模型做结构化识别，再并回本地意图。

        复用业务层已有的 ``_merge_semantic_intent``，保证模型结论不会覆盖
        过敏、忌口这类程序安全结论——合并规则只有一份，避免两套语义打架。
        """
        provider = getattr(self.service, "semantic_provider", None)
        if provider is None:
            raise RuntimeError("no semantic provider")
        parsed, _ = provider.parse_turn(message, context)
        menu = self._lookup_recipes(context.get("current_menu_names") or [])
        has_plan = bool(context.get("has_plan") or menu)
        local = self.service.parser.parse(message, menu, has_plan)
        return self.service._merge_semantic_intent(  # noqa: SLF001 - 同一职责，不复制合并逻辑
            local, parsed, menu, has_plan, message,
        )

    def _stage_intent(self, payload: dict[str, Any]) -> dict[str, Any]:
        started = time.perf_counter()
        result = self.intent_chain.invoke(
            payload["message"],
            payload.get("menu_names") or [],
            has_plan=bool(payload.get("menu_names")),
            context=payload.get("intent_context") or {},
        )
        payload["intent"] = result.intent
        payload["intent_source"] = result.source
        payload["intent_ms"] = (time.perf_counter() - started) * 1000
        return payload

    def _stage_business(self, payload: dict[str, Any]) -> dict[str, Any]:
        started = time.perf_counter()
        response = self.service.turn(
            payload["conversation_id"],
            payload["profile"],
            payload["message"],
            payload.get("dish_count"),
            payload.get("client_message_id"),
            payload.get("remove_constraint_id"),
            intent_override=payload.get("intent"),
        )
        payload["response"] = response
        payload["business_ms"] = (time.perf_counter() - started) * 1000
        return payload

    def _stage_reply(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = payload["response"]
        if self.reply_mode != "langchain":
            return payload
        started = time.perf_counter()
        context = {
            "current_menu": [item.get("name") for item in response.get("current_menu") or []],
            "validation": response.get("constraint_validation") or {},
            "needs_clarification": bool(response.get("needs_clarification")),
            "reason_codes": response.get("reason_codes") or [],
        }
        output = self.reply_chain.invoke(context, fallback_text=response.get("assistant_message") or "")
        if output.text:
            response["assistant_message"] = output.text
            response["reply_source"] = output.source
        payload["reply_ms"] = (time.perf_counter() - started) * 1000
        return payload

    def _build(self) -> Any:
        return RunnableSequence(
            RunnableLambda(self._stage_intent),
            RunnableLambda(self._stage_business),
            RunnableLambda(self._stage_reply),
        )

    # ------------------------------------------------------------------
    # 对外接口
    # ------------------------------------------------------------------

    def turn(
        self,
        conversation_id: str,
        profile: dict[str, Any],
        message: str,
        dish_count: int | None = None,
        client_message_id: str | None = None,
        remove_constraint_id: str | None = None,
    ) -> dict[str, Any]:
        """执行一轮对话，返回与 ``ConversationAgentService.turn`` 同构的响应。"""
        started = time.perf_counter()
        state = self.service.store.get(conversation_id)
        menu_names = [recipe.name for recipe in self.service._recipes(state.current_menu)] if state else []  # noqa: SLF001

        result = self.runnable.invoke({
            "conversation_id": conversation_id,
            "profile": profile,
            "message": message,
            "dish_count": dish_count,
            "client_message_id": client_message_id,
            "remove_constraint_id": remove_constraint_id,
            "menu_names": menu_names,
            "intent_context": {"has_plan": bool(menu_names)},
        })

        response = result["response"]
        trace = ChainTrace(
            total_ms=(time.perf_counter() - started) * 1000,
            escalated=result.get("intent_source") == "LLM",
        )
        trace.record("intent", source=result.get("intent_source"),
                     action=result["intent"].action.value,
                     confidence=round(float(result["intent"].confidence), 3),
                     ms=round(result.get("intent_ms") or 0.0, 1))
        trace.record("business", ms=round(result.get("business_ms") or 0.0, 1))
        if self.reply_mode == "langchain":
            trace.record("reply", source=response.get("reply_source"),
                         ms=round(result.get("reply_ms") or 0.0, 1))
        response["chain_trace"] = trace.model_dump()
        return response

    def recognize(self, message: str, menu_names: list[str] | None = None) -> dict[str, Any]:
        """单独暴露意图链，供演示端点与消融实验使用。"""
        output = self.intent_chain.invoke(message, menu_names or [],
                                          has_plan=bool(menu_names))
        return {
            "action": output.intent.action.value,
            "confidence": round(output.rule_confidence, 4),
            "source": output.source,
            "model": output.model,
            "framework": "langchain_core.runnables.RunnableBranch",
            "latency_ms": round(output.latency_ms, 2),
            "intent": output.intent.model_dump(mode="json"),
        }
