from __future__ import annotations

import hashlib
import json
import os
import time
from abc import ABC, abstractmethod
from pathlib import Path

import numpy as np
from rank_bm25 import BM25Okapi

from app.core import Recipe, RecipeRepository

INDEX_SCHEMA_VERSION = 2


def tokenize(text: str) -> list[str]:
    compact = "".join(text.lower().split())
    return [compact[i:i + 2] for i in range(max(0, len(compact) - 1))] or [compact]


class RAGDocument:
    @staticmethod
    def from_recipe(recipe: Recipe) -> str:
        ingredients = " ".join(x.canonical_name for x in recipe.ingredients)
        return (
            f"名称：{recipe.name}\n食材：{ingredients}\n原始食材：{recipe.ingredients_raw}\n"
            f"餐次：{' '.join(recipe.meal_tags)}\n口味：{' '.join(recipe.taste_tags)}\n"
            f"健康：{' '.join(recipe.health_tags)}\n适用人群：{' '.join(recipe.population_tags)}\n"
            f"方式：{' '.join(recipe.cooking_methods)}\n标签：{recipe.labels_raw or ''}\n"
            f"步骤：{(recipe.steps_raw or '')[:200]}"
        )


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


class DenseRetriever:
    def __init__(self, repository: RecipeRepository, provider: EmbeddingProvider | None = None,
                 index_dir: Path | None = None) -> None:
        self.repository = repository
        self.provider = provider or LocalEmbeddingProvider()
        configured = Path(os.getenv("RAG_INDEX_DIR", "data/indexes"))
        if not configured.is_absolute():
            configured = Path(__file__).resolve().parents[2] / configured
        self.cache = EmbeddingCache(index_dir or configured)
        self.vectors = np.empty((0, 0), dtype=np.float32)
        self.build_or_load()

    def build_or_load(self, force: bool = False) -> None:
        vector_path, meta_path = self.cache.paths()
        expected = [x.recipe_id for x in self.repository.recipes]
        if not force and vector_path.exists() and meta_path.exists():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if meta.get("recipe_ids") == expected and meta.get("schema_version") == INDEX_SCHEMA_VERSION:
                self.vectors = np.load(vector_path)
                return
        docs = [RAGDocument.from_recipe(x) for x in self.repository.recipes]
        self.vectors = self.provider.embed(docs)
        np.save(vector_path, self.vectors)
        meta_path.write_text(json.dumps({"recipe_ids": expected, "dimension": int(self.vectors.shape[1]),
                                         "schema_version": INDEX_SCHEMA_VERSION,
                                         "provider": type(self.provider).__name__, "built_at": time.time()}, ensure_ascii=False), encoding="utf-8")

    def search(self, query: str, allowed_ids: set[str] | None = None, k: int = 50) -> list[tuple[str, float]]:
        query_vector = self.provider.embed([query])[0]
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


class ReciprocalRankFusion:
    @staticmethod
    def fuse(rankings: list[list[tuple[str, float]]], k: int = 60) -> list[tuple[str, float]]:
        scores: dict[str, float] = {}
        for ranking in rankings:
            for rank, (recipe_id, _) in enumerate(ranking, 1):
                scores[recipe_id] = scores.get(recipe_id, 0.0) + 1.0 / (k + rank)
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
        self.repository, self.bm25, self.dense = repository, BM25Retriever(repository), DenseRetriever(repository)

    def search(self, query: str, allowed: list[Recipe], k: int = 30) -> tuple[list[Recipe], dict[str, float]]:
        allowed_ids = {x.recipe_id for x in allowed}
        started = time.perf_counter(); lexical = self.bm25.search(query, allowed_ids); bm25_ms = (time.perf_counter()-started)*1000
        started = time.perf_counter(); dense = self.dense.search(query, allowed_ids); dense_ms = (time.perf_counter()-started)*1000
        fused = ReciprocalRankFusion.fuse([lexical, dense])[:k]
        recipes = []
        for recipe_id, _ in fused:
            recipe = self.repository.get(recipe_id)
            if recipe is not None:
                recipes.append(recipe)
        return recipes, {"bm25_ms": bm25_ms, "dense_search_ms": dense_ms}

    def add_recipe(self, recipe: Recipe) -> None:
        """Incrementally append the dense vector and refresh the small lexical index."""
        self.dense.append(recipe)
        self.bm25 = BM25Retriever(self.repository)
