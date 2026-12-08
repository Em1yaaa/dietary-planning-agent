"""校验图谱语义层：8 概念 + 7 关系是否齐备，并打印增量统计。

用法：.venv/Scripts/python.exe scripts/verify_semantic_layer.py [--sync]
不带 --sync 只做只读核对。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from app.core import RecipeRepository  # noqa: E402
from app.knowledge_graph import DATASET, Neo4jSettings, Neo4jKnowledgeGraph  # noqa: E402

EXPECTED_LABELS = {
    "FotileRecipe": "菜谱",
    "FotileFoodCategory": "食物种类",
    "FotileIngredient": "食物",
    "FotileFoodImage": "食物图片",
    "FotileNutrient": "营养素",
    "FotileTag": "人群",
    "FotileHealthStatus": "慢性病",
    "FotileSymptom": "症状",
}
EXPECTED_RELATIONS = {
    "CONTAINS": "含有",
    "BELONGS_TO": "分类",
    "RICH_IN": "富含",
    "PAIR_WITH": "宜搭配",
    "HAS_IMAGE": "有图像",
    "SUITABLE_FOR_FOOD": "宜用",
    "TABOO_FOR_FOOD": "忌用",
    "RESTRICTED_FOR": "限制",
}


def snapshot(store: Neo4jKnowledgeGraph) -> tuple[dict[str, int], dict[str, int]]:
    rows = store._execute("MATCH (n) WHERE n.dataset = $d RETURN labels(n) AS l, count(*) AS c", {"d": DATASET})
    labels: dict[str, int] = {}
    for record in rows:
        for label in record["l"]:
            labels[label] = labels.get(label, 0) + record["c"]
    rows = store._execute("MATCH ()-[r]->() WHERE r.dataset = $d RETURN type(r) AS t, count(*) AS c", {"d": DATASET})
    rels = {record["t"]: record["c"] for record in rows}
    return labels, rels


def main() -> int:
    do_sync = "--sync" in sys.argv
    repository = RecipeRepository.load()
    tagged = sum(1 for recipe in repository.recipes if recipe.ontology)
    print(f"repository: {len(repository.recipes)} recipes | ontology attached: {tagged}")

    store = Neo4jKnowledgeGraph(repository, Neo4jSettings.from_env())
    if not store.configured:
        print("Neo4j 未配置，跳过")
        return 2

    before_labels, before_rels = snapshot(store)
    print(f"before: {len(before_labels)} labels / {len(before_rels)} rel types")

    if do_sync:
        started = time.perf_counter()
        result = store.sync_semantic_layer()
        print(f"sync_semantic_layer -> {result}  ({time.perf_counter() - started:.1f}s)")

    after_labels, after_rels = snapshot(store)
    print(f"after : {len(after_labels)} labels / {len(after_rels)} rel types")

    print("\n-- 8 概念核对 --")
    ok = 0
    for label, alias in EXPECTED_LABELS.items():
        count = after_labels.get(label, 0)
        flag = "OK " if count else "!! "
        ok += 1 if count else 0
        print(f"  {flag}{alias:<6} {label:<22} {count:>6}  ({before_labels.get(label, 0)} -> {count})")
    print(f"  概念覆盖 {ok}/{len(EXPECTED_LABELS)}")

    print("\n-- 7 关系核对 --")
    ok = 0
    for rel, alias in EXPECTED_RELATIONS.items():
        count = after_rels.get(rel, 0)
        flag = "OK " if count else "!! "
        ok += 1 if count else 0
        print(f"  {flag}{alias:<5} {rel:<20} {count:>6}  ({before_rels.get(rel, 0)} -> {count})")
    print(f"  关系覆盖 {ok}/{len(EXPECTED_RELATIONS)}")

    print("\n-- 抽样 --")
    samples = [
        ("菜谱-含有->食物", "MATCH (r:FotileRecipe)-[:CONTAINS]->(f) WHERE r.dataset=$d RETURN r.name AS a, f.name AS b LIMIT 3"),
        ("食物-分类->种类", "MATCH (f:FotileIngredient)-[:BELONGS_TO]->(c:FotileFoodCategory) WHERE f.dataset=$d RETURN f.name AS a, c.name AS b LIMIT 3"),
        ("食物-富含->营养素", "MATCH (f:FotileIngredient)-[:RICH_IN]->(n:FotileNutrient) WHERE f.dataset=$d RETURN f.name AS a, n.name AS b LIMIT 3"),
        ("菜谱-宜用->症状", "MATCH (r:FotileRecipe)-[:SUITABLE_FOR_FOOD]->(s:FotileSymptom) WHERE r.dataset=$d RETURN r.name AS a, s.name AS b LIMIT 3"),
        ("菜谱-忌用->症状", "MATCH (r:FotileRecipe)-[:TABOO_FOR_FOOD]->(s:FotileSymptom) WHERE r.dataset=$d RETURN r.name AS a, s.name AS b LIMIT 3"),
        ("菜谱-限制->症状", "MATCH (r:FotileRecipe)-[:RESTRICTED_FOR]->(s:FotileSymptom) WHERE r.dataset=$d RETURN r.name AS a, s.name AS b LIMIT 3"),
        ("菜谱-有图像->图片", "MATCH (r:FotileRecipe)-[:HAS_IMAGE]->(i:FotileFoodImage) WHERE r.dataset=$d RETURN r.name AS a, i.alt AS b LIMIT 3"),
    ]
    for title, cypher in samples:
        try:
            rows = store._execute(cypher, {"d": DATASET})
        except Exception as exc:  # noqa: BLE001
            print(f"  {title}: 查询失败 {exc}")
            continue
        pairs = [f"{r['a']} -> {r['b']}" for r in rows]
        print(f"  {title}: {' | '.join(pairs) if pairs else '（空）'}")

    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
