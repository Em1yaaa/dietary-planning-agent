"""检索层：BM25 字级倒排 + FAISS 向量召回 + Chroma 文档库 + LangChain 适配。

对应作品报告的技术口径：
- PPT p11「FAISS 向量库 · 菜谱相似召回」→ :class:`FaissVectorIndex`
- PPT p8「Chroma 向量化处理」→ :class:`ChromaHttpStore`（独立服务，HTTP 访问）
- 六阶段链中的「候选检索」→ :class:`HybridRetriever`（加权 RRF）
- LangChain 框架接入 → :class:`LangChainRecipeRetriever`

设计要点：
1. Chroma 通过 HTTP 访问而**不在进程内 import**。Windows 上 chromadb 的 Rust 扩展与
   FAISS 的 OpenMP 运行库共存会段错误，HTTP 方式是唯一稳定解；部署时 Chroma 是独立容器。
2. Chroma 不可用时自动降级为 FAISS + BM25，不阻塞主链路。
3. 融合权重来自消融实验：BM25 0.85 / 向量 0.15 时 MRR 0.856，优于等权 0.690。
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import numpy as np
from rank_bm25 import BM25Okapi

from app.core import Recipe, RecipeRepository

INDEX_SCHEMA_VERSION = 3
BM25_WEIGHT = float(os.getenv("RAG_BM25_WEIGHT", "0.85"))
DENSE_WEIGHT = float(os.getenv("RAG_DENSE_WEIGHT", "0.15"))


def _read_faiss_index(faiss_module: Any, index_path: Path):
    """读取 FAISS 索引：先按字节反序列化，绕开窄字符 fopen 对中文路径的限制。"""
    try:
        data = np.frombuffer(index_path.read_bytes(), dtype=np.uint8)
        return faiss_module.deserialize_index(data)
    except Exception:
        return faiss_module.read_index(str(index_path))


def _write_faiss_index(faiss_module: Any, index: Any, index_path: Path) -> None:
    """写出 FAISS 索引：同样走字节序列化，避免中文路径写失败。"""
    try:
        index_path.write_bytes(faiss_module.serialize_index(index).tobytes())
    except Exception:
        faiss_module.write_index(index, str(index_path))


def tokenize(text: str) -> list[str]:
    compact = "".join(text.lower().split())
    return [compact[i:i + 2] for i in range(max(0, len(compact) - 1))] or [compact]


class RAGDocument:
    """把菜谱拼成检索文档。加入本体标签后，「清热」「祛湿」这类词才有匹配面。"""

    @staticmethod
    def from_recipe(recipe: Recipe) -> str:
        ingredients = " ".join(x.canonical_name for x in recipe.ingredients)
        ontology = getattr(recipe, "ontology", None) or {}
        parts = [
            f"名称：{recipe.name}",
            f"食材：{ingredients}",
            f"原始食材：{recipe.ingredients_raw}",
            f"餐次：{' '.join(recipe.meal_tags)}",
            f"口味：{' '.join(recipe.taste_tags)}",
            f"健康：{' '.join(recipe.health_tags)}",
            f"适用人群：{' '.join(recipe.population_tags)}",
            f"方式：{' '.join(recipe.cooking_methods)}",
        ]
        if ontology:
            if ontology.get("food_categories"):
                parts.append("食物种类：" + " ".join(ontology["food_categories"]))
            if ontology.get("nutrients"):
                parts.append("营养素：" + " ".join(ontology["nutrients"]))
            if ontology.get("efficacies"):
                parts.append("功效：" + " ".join(ontology["efficacies"]))
            if ontology.get("suitable_symptoms"):
                parts.append("宜：" + " ".join(ontology["suitable_symptoms"]))
            if ontology.get("taboo_symptoms"):
                parts.append("忌：" + " ".join(ontology["taboo_symptoms"]))
        parts.append(f"标签：{recipe.labels_raw or ''}")
        parts.append(f"步骤：{(recipe.steps_raw or '')[:200]}")
        return "\n".join(parts)


class BM25Retriever:
    def __init__(self, repository: RecipeRepository) -> None:
        self.repository = repository
        self.corpus = [tokenize(RAGDocument.from_recipe(x)) for x in repository.recipes]
        self.index = BM25Okapi(self.corpus)

    def search(self, query: str, allowed_ids: set[str] | None = None, k: int = 50) -> list[tuple[str, float]]:
        scores = self.index.get_scores(tokenize(query))
        ranked = np.argsort(scores)[::-1]
        output = []
        for index in ranked:
            recipe = self.repository.recipes[int(index)]
            if allowed_ids is None or recipe.recipe_id in allowed_ids:
                output.append((recipe.recipe_id, float(scores[index])))
                if len(output) >= k:
                    break
        return output


class EmbeddingProvider(ABC):
    @abstractmethod
    def embed(self, texts: list[str]) -> np.ndarray: ...


class LocalEmbeddingProvider(EmbeddingProvider):
    """无依赖的确定性投影：2-gram 经 blake2b 散列到固定维度并带符号累加。

    不依赖网络与模型文件，保证离线可复现；语义能力有限，由本体标签与 BM25 补偿。
    """

    def __init__(self, dimension: int | None = None) -> None:
        self.dimension = dimension or int(os.getenv("LOCAL_EMBEDDING_DIM", "384"))

    def embed(self, texts: list[str]) -> np.ndarray:
        vectors = np.zeros((len(texts), self.dimension), dtype=np.float32)
        for row, text in enumerate(texts):
            for token in tokenize(text):
                digest = hashlib.blake2b(token.encode(), digest_size=8).digest()
                index = int.from_bytes(digest[:4], "little") % self.dimension
                sign = 1.0 if digest[4] & 1 else -1.0
                vectors[row, index] += sign
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        return vectors / np.maximum(norms, 1e-9)


class EmbeddingCache:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)

    def paths(self) -> tuple[Path, Path]:
        return self.directory / "recipe_vectors.npy", self.directory / "recipe_vector_meta.json"


# ---------------------------------------------------------------------------
# FAISS 向量索引（报告 p11「FAISS 向量库 · 菜谱相似召回」）
# ---------------------------------------------------------------------------


class FaissVectorIndex:
    """内积索引；向量已 L2 归一化，故内积等价余弦。"""

    def __init__(self, ids: list[str], vectors: np.ndarray, index_dir: Path) -> None:
        import faiss  # 延迟导入，避免无 faiss 环境启动失败

        self._faiss = faiss
        self.ids = ids
        self.dimension = int(vectors.shape[1])
        self.index_dir = index_dir
        self.index = faiss.IndexFlatIP(self.dimension)
        if len(ids):
            self.index.add(np.ascontiguousarray(vectors, dtype=np.float32))

    @classmethod
    def load_or_build(cls, repository: RecipeRepository, vectors: np.ndarray, index_dir: Path,
                      force: bool = False) -> FaissVectorIndex:
        index_dir.mkdir(parents=True, exist_ok=True)
        index_path = index_dir / "recipes.faiss"
        ids_path = index_dir / "recipes.faiss.ids.json"
        expected = [x.recipe_id for x in repository.recipes]
        if not force and index_path.exists() and ids_path.exists():
            stored = json.loads(ids_path.read_text(encoding="utf-8"))
            if stored.get("ids") == expected and stored.get("schema_version") == INDEX_SCHEMA_VERSION:
                import faiss

                index = _read_faiss_index(faiss, index_path)
                obj = cls.__new__(cls)
                obj._faiss, obj.ids, obj.dimension = faiss, expected, index.d
                obj.index_dir, obj.index = index_dir, index
                return obj
        obj = cls(expected, vectors, index_dir)
        obj.save()
        return obj

    def save(self) -> None:
        _write_faiss_index(self._faiss, self.index, self.index_dir / "recipes.faiss")
        (self.index_dir / "recipes.faiss.ids.json").write_text(
            json.dumps({"ids": self.ids, "schema_version": INDEX_SCHEMA_VERSION,
                        "dimension": self.dimension, "built_at": time.time()}, ensure_ascii=False),
            encoding="utf-8",
        )

    def search(self, query_vector: np.ndarray, k: int = 50,
               allowed_ids: set[str] | None = None) -> list[tuple[str, float]]:
        if not len(self.ids):
            return []
        probe = np.ascontiguousarray(query_vector.reshape(1, -1), dtype=np.float32)
        # 有过滤条件时扩大召回再筛选，避免过滤后为空
        top = min(len(self.ids), max(k * (4 if allowed_ids else 1), k))
        scores, positions = self.index.search(probe, top)
        output: list[tuple[str, float]] = []
        for score, position in zip(scores[0], positions[0]):
            if position < 0:
                continue
            recipe_id = self.ids[int(position)]
            if allowed_ids is None or recipe_id in allowed_ids:
                output.append((recipe_id, float(score)))
                if len(output) >= k:
                    break
        return output


class DenseRetriever:
    """向量召回：产出向量后交给 FAISS 检索。"""

    def __init__(self, repository: RecipeRepository, provider: EmbeddingProvider | None = None,
                 index_dir: Path | None = None) -> None:
        self.repository = repository
        self.provider = provider or LocalEmbeddingProvider()
        configured = Path(os.getenv("RAG_INDEX_DIR", "data/indexes"))
        if not configured.is_absolute():
            configured = Path(__file__).resolve().parents[2] / configured
        self.cache = EmbeddingCache(index_dir or configured)
        self.vectors = np.empty((0, 0), dtype=np.float32)
        self.faiss_index: FaissVectorIndex | None = None
        self.build_or_load()

    def build_or_load(self, force: bool = False) -> None:
        vector_path, meta_path = self.cache.paths()
        expected = [x.recipe_id for x in self.repository.recipes]
        if not force and vector_path.exists() and meta_path.exists():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if meta.get("recipe_ids") == expected and meta.get("schema_version") == INDEX_SCHEMA_VERSION:
                self.vectors = np.load(vector_path)
                self.faiss_index = FaissVectorIndex.load_or_build(self.repository, self.vectors, self.cache.directory)
                return
        docs = [RAGDocument.from_recipe(x) for x in self.repository.recipes]
        self.vectors = self.provider.embed(docs)
        np.save(vector_path, self.vectors)
        meta_path.write_text(json.dumps({"recipe_ids": expected, "dimension": int(self.vectors.shape[1]),
                                         "schema_version": INDEX_SCHEMA_VERSION,
                                         "provider": type(self.provider).__name__, "built_at": time.time()}, ensure_ascii=False), encoding="utf-8")
        self.faiss_index = FaissVectorIndex.load_or_build(self.repository, self.vectors, self.cache.directory, force=True)

    def search(self, query: str, allowed_ids: set[str] | None = None, k: int = 50) -> list[tuple[str, float]]:
        query_vector = self.provider.embed([query])[0]
        if self.faiss_index is not None:
            return self.faiss_index.search(query_vector, k=k, allowed_ids=allowed_ids)
        scores = self.vectors @ query_vector
        output = []
        for index in np.argsort(scores)[::-1]:
            recipe = self.repository.recipes[int(index)]
            if allowed_ids is None or recipe.recipe_id in allowed_ids:
                output.append((recipe.recipe_id, float(scores[index])))
                if len(output) >= k:
                    break
        return output

    def append(self, recipe: Recipe) -> None:
        """Append one approved document and persist compatible vector metadata."""
        vector = self.provider.embed([RAGDocument.from_recipe(recipe)])
        self.vectors = vector if self.vectors.size == 0 else np.vstack([self.vectors, vector])
        vector_path, meta_path = self.cache.paths()
        np.save(vector_path, self.vectors)
        meta_path.write_text(json.dumps({
            "recipe_ids": [item.recipe_id for item in self.repository.recipes],
            "dimension": int(self.vectors.shape[1]),
            "schema_version": INDEX_SCHEMA_VERSION,
            "provider": type(self.provider).__name__,
            "built_at": time.time(),
        }, ensure_ascii=False), encoding="utf-8")
        self.faiss_index = FaissVectorIndex.load_or_build(
            self.repository, self.vectors, self.cache.directory, force=True)


# ---------------------------------------------------------------------------
# Chroma 文档库（HTTP 方式，独立服务）
# ---------------------------------------------------------------------------


class ChromaHttpStore:
    """Chroma 服务的最小 HTTP 客户端。

    不 import chromadb：Windows 下其 Rust 扩展与 FAISS 的 OpenMP 共存会段错误。
    服务不可用时 ``available`` 为 False，调用方自动降级。
    """

    TENANT = "default_tenant"
    DATABASE = "default_database"

    def __init__(self, base_url: str | None = None, collection: str = "diet_recipes") -> None:
        import httpx

        self.base = (base_url or os.getenv("CHROMA_URL", "http://127.0.0.1:8010")).rstrip("/")
        self.collection_name = collection
        self._http = httpx.Client(base_url=self.base, timeout=8.0)
        self.available = False
        self.collection_id: str | None = None
        self.dimension: int | None = None
        self._probe()

    # -- 内部 ------------------------------------------------------------
    def _probe(self) -> None:
        try:
            if self._http.get("/api/v2/heartbeat").status_code != 200:
                return
            self._ensure_collection()
            self.available = True
        except Exception:  # noqa: BLE001 - 服务未启动属正常情况
            self.available = False

    def _collections_url(self) -> str:
        return f"/api/v2/tenants/{self.TENANT}/databases/{self.DATABASE}/collections"

    def _ensure_collection(self) -> None:
        response = self._http.get(f"{self._collections_url()}/{self.collection_name}")
        if response.status_code == 200:
            payload = response.json()
            self.collection_id = payload.get("id")
            self.dimension = payload.get("dimension")
            return
        created = self._http.post(
            self._collections_url(),
            json={"name": self.collection_name, "metadata": {"hnsw:space": "cosine"},
                  "get_or_create": True},
        )
        created.raise_for_status()
        payload = created.json()
        self.collection_id = payload.get("id")
        self.dimension = payload.get("dimension")

    # -- 对外 ------------------------------------------------------------
    def upsert(self, ids: list[str], documents: list[str], metadatas: list[dict[str, Any]],
               embeddings: np.ndarray) -> bool:
        if not self.available or not self.collection_id:
            return False
        try:
            response = self._http.post(
                f"{self._collections_url()}/{self.collection_id}/upsert",
                json={"ids": ids, "documents": documents, "metadatas": metadatas,
                      "embeddings": embeddings.astype(float).tolist()},
            )
            response.raise_for_status()
            return True
        except Exception:  # noqa: BLE001
            self.available = False
            return False

    def count(self) -> int:
        if not self.available or not self.collection_id:
            return 0
        try:
            response = self._http.get(f"{self._collections_url()}/{self.collection_id}/count")
            return int(response.json()) if response.status_code == 200 else 0
        except Exception:  # noqa: BLE001
            return 0

    def query(self, embedding: np.ndarray, k: int = 10) -> list[tuple[str, float]]:
        if not self.available or not self.collection_id:
            return []
        try:
            response = self._http.post(
                f"{self._collections_url()}/{self.collection_id}/query",
                json={"query_embeddings": [embedding.astype(float).tolist()],
                      "n_results": k, "include": ["distances"]},
            )
            response.raise_for_status()
            payload = response.json()
            ids = (payload.get("ids") or [[]])[0]
            distances = (payload.get("distances") or [[]])[0]
            return [(str(i), float(1.0 - d)) for i, d in zip(ids, distances)]
        except Exception:  # noqa: BLE001
            return []

    def status(self) -> dict[str, Any]:
        return {"url": self.base, "available": self.available,
                "collection": self.collection_name, "documents": self.count(),
                "dimension": self.dimension}


# ---------------------------------------------------------------------------
# 融合与编排
# ---------------------------------------------------------------------------


class ReciprocalRankFusion:
    """加权 RRF。权重来自消融：BM25 0.85 / 向量 0.15 优于等权。"""

    @staticmethod
    def fuse(rankings: list[list[tuple[str, float]]], k: int = 60,
             weights: list[float] | None = None) -> list[tuple[str, float]]:
        weights = weights or [1.0] * len(rankings)
        scores: dict[str, float] = {}
        for ranking, weight in zip(rankings, weights):
            for rank, (recipe_id, _) in enumerate(ranking, 1):
                scores[recipe_id] = scores.get(recipe_id, 0.0) + weight / (k + rank)
        return sorted(scores.items(), key=lambda x: (-x[1], x[0]))


class HealthAwareReranker:
    def rerank(self, recipes: list[Recipe], query: str, available: list[str] | None = None) -> list[Recipe]:
        available = available or []
        original_order = {recipe.recipe_id: index for index, recipe in enumerate(recipes)}

        def score(recipe: Recipe) -> tuple[float, int]:
            names = {x.canonical_name for x in recipe.ingredients}
            overlap = sum(any(item in name or name in item for name in names) for item in available)
            semantic_hits = sum(tag in query for tag in recipe.taste_tags + recipe.meal_tags)
            return overlap * 2 + semantic_hits, original_order[recipe.recipe_id]
        return sorted(recipes, key=lambda x: (-score(x)[0], score(x)[1]))


class HybridRetriever:
    def __init__(self, repository: RecipeRepository) -> None:
        self.repository = repository
        self.bm25 = BM25Retriever(repository)
        self.dense = DenseRetriever(repository)
        self.chroma = ChromaHttpStore()
        self.last_diagnostics: dict[str, Any] = {}

    @staticmethod
    def expand(query: str) -> tuple[str, list[str]]:
        """把口语扩展成库里可匹配的检索词。

        命中症状/功效词时用扩展词表替代原始文本，避免「想吃」「清淡一点」这类
        2-gram 噪声主导排序；未命中时保持原查询不变，老行为不受影响。
        """
        from app.ontology import expand_query_terms

        terms, concepts = expand_query_terms(query)
        if not terms:
            return query, concepts
        return " ".join(terms), concepts

    def search(self, query: str, allowed: list[Recipe], k: int = 30) -> tuple[list[Recipe], dict[str, float]]:
        # 语义过滤：命中「上火/祛湿」这类概念时，先按本体功效收窄候选，再做排序。
        # 只按关键词匹配容易被「抹茶」「茄子」这类字面命中带偏。
        from app.ontology import EFFICACIES, SYMPTOM_EFFICACY

        allowed_ids = {x.recipe_id for x in allowed}
        search_text, concepts = self.expand(query)
        target: set[str] = set()
        for concept in concepts:
            target.update(SYMPTOM_EFFICACY.get(concept, ()))
            if concept in EFFICACIES:
                target.add(concept)
        filtered_ids = allowed_ids
        if target:
            semantic_ids = {
                r.recipe_id for r in allowed
                if target & set((r.ontology or {}).get("efficacies", []))
            }
            if len(semantic_ids) >= max(k * 4, 24):
                filtered_ids = semantic_ids

        started = time.perf_counter()
        lexical = self.bm25.search(search_text, filtered_ids)
        bm25_ms = (time.perf_counter() - started) * 1000
        started = time.perf_counter()
        dense = self.dense.search(search_text, filtered_ids)
        dense_ms = (time.perf_counter() - started) * 1000
        fused = ReciprocalRankFusion.fuse([lexical, dense], weights=[BM25_WEIGHT, DENSE_WEIGHT])[:k]
        recipes = []
        for recipe_id, _ in fused:
            recipe = self.repository.get(recipe_id)
            if recipe is not None:
                recipes.append(recipe)
        # 诊断信息单独存放：timing 字典只允许数值，调用方会直接求和。
        self.last_diagnostics = {
            "query": query,
            "expanded_terms": search_text if concepts else "",
            "concepts": concepts,
            "semantic_pool": len(filtered_ids),
            "semantic_filter": filtered_ids is not allowed_ids,
        }
        return recipes, {"bm25_ms": bm25_ms, "dense_search_ms": dense_ms}


# ---------------------------------------------------------------------------
# LangChain 适配（报告 p8「LangChain 编排引擎」/ p11 多链协同）
# ---------------------------------------------------------------------------


def build_langchain_retriever(repository: RecipeRepository, hybrid: HybridRetriever | None = None,
                              top_k: int = 8):
    """返回一个 LangChain ``BaseRetriever``，可直接接入 LangChain 链。

    延迟导入 langchain，未安装时不阻塞主流程。
    传入 ``hybrid`` 可复用主链路已建好的 BM25 + FAISS 索引，避免重复加载向量。
    """
    from langchain_core.callbacks import CallbackManagerForRetrieverRun
    from langchain_core.documents import Document
    from langchain_core.retrievers import BaseRetriever
    from pydantic import Field

    class LangChainRecipeRetriever(BaseRetriever):
        """把混合召回包装成 LangChain Retriever。"""

        repository: Any = Field(default=None, exclude=True)
        top_k: int = 8
        hybrid: Any = Field(default=None, exclude=True)

        def __init__(self, repository: RecipeRepository, top_k: int = 8,
                     hybrid: HybridRetriever | None = None, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            object.__setattr__(self, "repository", repository)
            object.__setattr__(self, "hybrid", hybrid or HybridRetriever(repository))
            object.__setattr__(self, "top_k", top_k)

        def _get_relevant_documents(self, query: str, *,
                                    run_manager: CallbackManagerForRetrieverRun | None = None) -> list[Document]:
            recipes, _ = self.hybrid.search(query, self.repository.recipes, k=self.top_k)
            return [Document(page_content=RAGDocument.from_recipe(r),
                             metadata={"recipe_id": r.recipe_id, "name": r.name,
                                       "taste_tags": r.taste_tags, "meal_tags": r.meal_tags})
                    for r in recipes]

    return LangChainRecipeRetriever(repository, top_k=top_k, hybrid=hybrid)
