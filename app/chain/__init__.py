"""LangChain 编排层。

职责边界（很重要，答辩会问）：

* **属于这里**：链的路由、并发、重试、回调、检索融合、结构化输出、
  以及"什么时候该问模型"这类编排决策。这些交给框架，代码更少也更容易观测。
* **不属于这里**：过敏拦截、忌口判定、菜数/营养的约束求解。这些是**确定性规则**，
  必须逐条可解释、可回归，不能交给模型的概率输出。它们以 ``RunnableLambda``
  的形式接入链，但内部仍是纯函数式业务代码。

这个划分不是妥协，是膳食安全场景的硬要求：评委问"模型输出了不该吃的菜怎么办"，
答案是"它根本没有决定权"。
"""

from app.chain.intent import IntentChain
from app.chain.llm import active_model_names, build_chat_model, build_reply_model, model_available
from app.chain.retrieve import RetrieveChain, build_ensemble_retriever
from app.chain.state import (
    ChainTrace,
    IntentStageInput,
    IntentStageOutput,
    ReplyStageInput,
    ReplyStageOutput,
    RetrieveStageInput,
    RetrieveStageOutput,
    TurnInput,
)

__all__ = [
    "ChainTrace",
    "IntentChain",
    "IntentStageInput",
    "IntentStageOutput",
    "ReplyStageInput",
    "ReplyStageOutput",
    "RetrieveChain",
    "RetrieveStageInput",
    "RetrieveStageOutput",
    "TurnInput",
    "active_model_names",
    "build_chat_model",
    "build_ensemble_retriever",
    "build_reply_model",
    "model_available",
]
