"""检索链：用 LangChain ``EnsembleRetriever`` 融合字面召回与向量召回。

和 ``app/rag`` 的关系：

* 底层索引（BM25 倒排、FAISS 向量、Chroma HTTP）**完全复用**，不重复建。
* 这一层只把两路召回各自包成 ``BaseRetriever``，再交给官方 ``EnsembleRetriever``
  做加权 RRF。等价于原来自研的 ``ReciprocalRankFusion``，但换成了 LangChain 的
  标准融合器——好处是权重、融合参数、并发调度都由框架管理，且能被
  ``.batch()`` / 回调 / tracing 观测。
* 权重默认 0.85 : 0.15，与 ``RAG_BM25_WEIGHT`` / ``RAG_DENSE_WEIGHT`` 保持一致。
  中文菜谱名、食材名是短词精确匹配场景，字面召回本身就比向量召回更准。

为什么不用 ``langchain_community`` 的 ``BM25Retriever``：
那个实现要用 ``jieba``/空白切词另建一份语料索引，本项目已有按 2-gram 建好的倒排
（``tokenize``），再建一份既慢又会产生两套结果。直接包装现有索引，行为与主链路一致。
"""

from __future__ import annotations

import os
import time
from typing import Any

from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from pydantic import Field

from app.rag import BM25_WEIGHT, DENSE_WEIGHT, RAGDocument


def _to_documents(recipe_ids: list[str], repository: Any, scores: dict[str, float] | None = None) -> list[Document]:
    documents: list[Document] = []
    for recipe_id in recipe_ids:
        recipe = repository.get(recipe_id)
        if recipe is None:
            continue
        metadata: dict[str, Any] = {
            "recipe_id": recipe.recipe_id,
            "name": recipe.name,
            "taste_tags": list(recipe.taste_tags),
            "meal_tags": list(recipe.meal_tags),
        }
        if scores is not None:
            metadata["score"] = scores.get(recipe_id)
        documents.append(Document(page_content=RAGDocument.from_recipe(recipe), metadata=metadata))
    return documents


class LexicalRetriever(BaseRetriever):
    """BM25 字面召回 → LangChain Retriever。"""

    repository: Any = Field(default=None, exclude=True)
    bm25: Any = Field(default=None, exclude=True)
    top_k: int = 30

    def _get_relevant_documents(self, query: str, *,
                                run_manager: CallbackManagerForRetrieverRun | None = None) -> list[Document]:
        allowed = {recipe.recipe_id for recipe in self.repository.recipes}
        pairs = self.bm25.search(query, allowed, self.top_k)
        ids = [recipe_id for recipe_id, _ in pairs]
        return _to_documents(ids, self.repository, dict(pairs))


class SemanticRetriever(BaseRetriever):
    """FAISS 向量召回 → LangChain Retriever。"""

    repository: Any = Field(default=None, exclude=True)
    dense: Any = Field(default=None, exclude=True)
    top_k: int = 30

    def _get_relevant_documents(self, query: str, *,
                                run_manager: CallbackManagerForRetrieverRun | None = None) -> list[Document]:
        allowed = {recipe.recipe_id for recipe in self.repository.recipes}
        pairs = self.dense.search(query, allowed, self.top_k)
        ids = [recipe_id for recipe_id, _ in pairs]
        return _to_documents(ids, self.repository, dict(pairs))


def build_ensemble_retriever(hybrid: Any, *, top_k: int = 30,
                             weights: tuple[float, float] | None = None) -> Any:
    """把主链路已有的 ``HybridRetriever`` 包装成 LangChain ``EnsembleRetriever``。

    Args:
        hybrid: ``app.rag.HybridRetriever`` 实例。**必须复用**，不要新建——
            新建会重新加载 FAISS 索引，内存翻倍。
        top_k: 每路召回的候选数。
        weights: ``(字面权重, 向量权重)``，默认读 ``RAG_BM25_WEIGHT`` / ``RAG_DENSE_WEIGHT``。
    """
    from langchain_classic.retrievers import EnsembleRetriever

    lexical_weight, semantic_weight = weights or (
        BM25_WEIGHT, DENSE_WEIGHT,
    )
    lexical = LexicalRetriever(repository=hybrid.repository, bm25=hybrid.bm25, top_k=top_k)
    semantic = SemanticRetriever(repository=hybrid.repository, dense=hybrid.dense, top_k=top_k)
    return EnsembleRetriever(
        retrievers=[lexical, semantic],
        weights=[lexical_weight, semantic_weight],
    )


class RetrieveChain:
    """检索阶段的门面：统一的输入输出与计时，供 pipeline 与演示端点共用。"""

    def __init__(self, hybrid: Any, *, top_k: int = 8) -> None:
        self.hybrid = hybrid
        self.top_k = top_k
        self.retriever = build_ensemble_retriever(hybrid, top_k=max(top_k * 4, 30))
        # 语义过滤（症状/功效收窄）仍走原实现：它依赖本体表，LangChain 侧没有对应概念。
        self._hybrid = hybrid

    def invoke(self, query: str, refs: dict[str, Any] | None = None) -> dict[str, Any]:
        started = time.perf_counter()
        documents = self.retriever.invoke(query, config={"callbacks": (refs or {}).get("callbacks")})
        documents = documents[: self.top_k]
        return {
            "recipe_ids": [d.metadata.get("recipe_id") for d in documents],
            "names": [d.metadata.get("name") for d in documents],
            "framework": f"{type(self.retriever).__name__}(langchain_classic)",
            "latency_ms": (time.perf_counter() - started) * 1000,
        }

    def batch(self, queries: list[str], max_concurrency: int = 4) -> list[dict[str, Any]]:
        started = time.perf_counter()
        results = self.retriever.batch(
            queries,
            config={"max_concurrency": max_concurrency},
        )
        elapsed = (time.perf_counter() - started) * 1000
        return [
            {
                "recipe_ids": [d.metadata.get("recipe_id") for d in documents[: self.top_k]],
                "names": [d.metadata.get("name") for d in documents[: self.top_k]],
                "framework": f"{type(self.retriever).__name__}(langchain_classic)",
                "latency_ms": elapsed,
            }
            for documents in results
        ]


def ensemble_weights() -> tuple[float, float]:
    """当前生效权重，供诊断与报告引用。"""
    return (
        float(os.getenv("RAG_BM25_WEIGHT", BM25_WEIGHT)),
        float(os.getenv("RAG_DENSE_WEIGHT", DENSE_WEIGHT)),
    )
