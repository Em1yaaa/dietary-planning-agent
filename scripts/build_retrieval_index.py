"""重建检索索引：FAISS 向量索引 + Chroma 文档库。

用法：
    python scripts/build_retrieval_index.py            # 增量同步 Chroma，重建 FAISS
    python scripts/build_retrieval_index.py --force    # 全部重建

设计说明：
- FAISS 索引落在 data/indexes/recipes.faiss，供进程内召回；
- Chroma 通过 HTTP 写入，服务地址由 CHROMA_URL 指定（默认 http://127.0.0.1:8010），
  对应部署时的独立容器；服务不可用时脚本仍会完成 FAISS 部分并给出提示。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core import RecipeRepository  # noqa: E402
from app.rag import ChromaHttpStore, DenseRetriever, RAGDocument  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="强制重建向量与索引")
    parser.add_argument("--batch", type=int, default=256, help="Chroma 写入批大小")
    args = parser.parse_args()

    repository = RecipeRepository.load()
    dense = DenseRetriever(repository)
    if args.force:
        dense.build_or_load(force=True)
    print(f"[FAISS] 向量 {dense.vectors.shape}，索引 {type(dense.faiss_index).__name__}")

    store = ChromaHttpStore()
    if not store.available:
        print(f"[Chroma] 服务不可用（{store.base}），已跳过。启动方式：chroma run --path data/chroma --port 8010")
        return 0

    ids = [r.recipe_id for r in repository.recipes]
    documents = [RAGDocument.from_recipe(r) for r in repository.recipes]
    metadatas = []
    for recipe in repository.recipes:
        ontology = recipe.ontology or {}
        metadatas.append({
            "name": recipe.name,
            "meal": ",".join(recipe.meal_tags),
            "taste": ",".join(recipe.taste_tags),
            "efficacy": ",".join(ontology.get("efficacies", [])),
            "category": ",".join(ontology.get("food_categories", [])),
            "source_row": recipe.source_row,
        })

    written = 0
    for start in range(0, len(ids), args.batch):
        stop = start + args.batch
        ok = store.upsert(ids[start:stop], documents[start:stop],
                          metadatas[start:stop], dense.vectors[start:stop])
        if not ok:
            print(f"[Chroma] 第 {start} 批写入失败，服务可能已退出")
            break
        written += stop - start if stop <= len(ids) else len(ids) - start

    status = store.status()
    print(f"[Chroma] 写入 {written} 条，当前集合文档数 {status['documents']}，维度 {status['dimension']}")
    (ROOT / "data" / "indexes" / "retrieval_status.json").write_text(
        json.dumps({"faiss": {"vectors": list(dense.vectors.shape)}, "chroma": status},
                   ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
