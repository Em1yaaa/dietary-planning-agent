"""表达链：``ChatPromptTemplate | ChatOpenAI | StrOutputParser``。

关键约束写在提示词里，不是写在注释里：

* 只能依据已经由程序校验过的菜单作答，不能新增/删除/改名菜品；
* 不得编造营养数值与医学结论；
* 校验未通过时必须如实说明，不能粉饰。

护栏是**双保险**：链侧提示词约束 + 输出后由模板兜底。模型超时、报错、返回空串，
一律回落到 ``fallback_text``——对话不会因为模型挂了而中断。
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable

from app.chain.state import ReplyStageInput, ReplyStageOutput

REPLY_SYSTEM_PROMPT = """你是方太膳食规划助手。用自然、简洁的纯文本中文回答用户，不使用 Markdown、星号或编号长列表。
只能依据输入 JSON 中已经由程序校验完成的 current_menu、plan_diff、effective_constraints 和 validation 作答。
不得新增、删除或改名任何菜品，不得编造营养数值、功效或医学结论，不得声称违反安全校验的内容可食用。
不得仅凭菜名声称“高蛋白、补气血、增肌”等营养或健康功效；只有输入证据明确提供时才能提及。
初次生成只需概括菜单与关键约束，避免逐道复述原料。若 needs_clarification 为 true，只提出一个清晰追问。
发生替换时说明保留了什么、替换了什么以及原因。若 validation 中有未满足项，必须如实说明。"""


def build_reply_runnable(llm: Any) -> Any:
    """构造表达链。``llm`` 为 ``None`` 时由调用方走模板兜底。"""
    from langchain_core.output_parsers import StrOutputParser
    from langchain_core.prompts import ChatPromptTemplate

    prompt = ChatPromptTemplate.from_messages([
        ("system", REPLY_SYSTEM_PROMPT),
        ("human", "{payload}"),
    ])
    return prompt | llm | StrOutputParser()


class ReplyChain:
    """表达链门面：模型可用时走 LLM，否则/失败时走模板。"""

    def __init__(self, llm: Any | None = None,
                 template: Callable[[dict[str, Any]], str] | None = None) -> None:
        self.llm = llm
        self.template = template
        self.runnable = build_reply_runnable(llm) if llm is not None else None
        self.last_source = "TEMPLATE"

    def invoke(self, context: dict[str, Any], fallback_text: str = "") -> ReplyStageOutput:
        started = time.perf_counter()
        if self.runnable is not None:
            try:
                text = self.runnable.invoke(
                    {"payload": json.dumps(context, ensure_ascii=False)}
                ).strip()
                if text:
                    self.last_source = "LLM"
                    return ReplyStageOutput(
                        text=text, source="LLM",
                        latency_ms=(time.perf_counter() - started) * 1000,
                    )
            except Exception:  # noqa: BLE001 - 模型故障必须降级，不能中断对话
                pass

        text = fallback_text
        if not text and self.template is not None:
            try:
                text = self.template(context)
            except Exception:  # noqa: BLE001
                text = ""
        self.last_source = "TEMPLATE"
        return ReplyStageOutput(
            text=text or "这一轮没能生成可用菜单，请把需求再说一遍，我按你的条件重新配。",
            source="TEMPLATE",
            latency_ms=(time.perf_counter() - started) * 1000,
        )
