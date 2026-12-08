"""Node2vec + 余弦相似度：量化慢性病/症状与菜谱的相关性。

对应作品报告第 16–17 页：
- 阶段一：随机游走采样 + Skip-Gram 学习低维嵌入（node2vec 包，参数可复现）
- 阶段二：对「病症节点」与「菜谱节点」的嵌入向量求余弦相似度

图的构建完全来自赛题数据与 app/ontology 的确定性推导，不引入外部标注：
- 菜谱 -含有-> 食物
- 食物 -分类-> 食物种类
- 食物 -富含-> 营养素
- 食物 -宜搭配-> 食物（同一菜谱内共现 ≥ PAIR_MIN 次）
- 菜谱 -宜用/忌用-> 症状·慢性病
- 菜谱 -适用-> 人群

用法：
    python scripts/node2vec_relevance.py
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

import networkx as nx
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core import RecipeRepository  # noqa: E402
from app.ontology import SYMPTOM_EFFICACY  # noqa: E402

PAIR_MIN = 8
TARGETS = ("糖尿病", "高血压", "骨质疏松", "上火", "便秘", "失眠")


def build_graph(repository: RecipeRepository) -> nx.Graph:
    graph = nx.Graph()
    pair_counts: dict[tuple[str, str], int] = defaultdict(int)

    for recipe in repository.recipes:
        rid = f"recipe::{recipe.recipe_id}"
        graph.add_node(rid, kind="recipe", name=recipe.name)
        ontology = recipe.ontology or {}
        foods = ontology.get("ingredients") or []

        for food in foods:
            fid = f"food::{food}"
            graph.add_node(fid, kind="food", name=food)
            graph.add_edge(rid, fid, rel="contains", weight=1.0)
        for index, left in enumerate(foods):
            for right in foods[index + 1:]:
                pair_counts[(left, right) if left < right else (right, left)] += 1

        for category in ontology.get("food_categories", []):
            cid = f"cat::{category}"
            graph.add_node(cid, kind="category", name=category)
            for food in foods:
                graph.add_edge(f"food::{food}", cid, rel="belongs_to", weight=1.0)
        for nutrient in ontology.get("nutrients", []):
            nid = f"nut::{nutrient}"
            graph.add_node(nid, kind="nutrient", name=nutrient)
            for food in foods:
                graph.add_edge(f"food::{food}", nid, rel="rich_in", weight=0.5)
        for symptom in ontology.get("suitable_symptoms", []):
            sid = f"symp::{symptom}"
            graph.add_node(sid, kind="symptom", name=symptom)
            graph.add_edge(rid, sid, rel="suitable", weight=1.5)
        # 「忌用」不建边：禁忌与推荐共享同一个症状节点会把高糖高盐菜谱拉到病种附近，
        # 与「相似度越高越适合」的语义相反。禁忌关系在打分阶段作为硬排除使用。
        for population in recipe.population_tags:
            pid = f"pop::{population}"
            graph.add_node(pid, kind="population", name=population)
            graph.add_edge(rid, pid, rel="suitable_for", weight=1.0)
        for taste in recipe.taste_tags:
            tid = f"taste::{taste}"
            graph.add_node(tid, kind="taste", name=taste)
            graph.add_edge(rid, tid, rel="taste", weight=0.5)
        for method in recipe.cooking_methods:
            mid = f"method::{method}"
            graph.add_node(mid, kind="method", name=method)
            graph.add_edge(rid, mid, rel="cooked_by", weight=0.5)

    for (left, right), count in pair_counts.items():
        if count >= PAIR_MIN:
            graph.add_edge(f"food::{left}", f"food::{right}", rel="pair_with",
                           weight=min(1.0 + count / 100.0, 3.0))
    return graph


def learn_embeddings(graph: nx.Graph, dimensions: int, walks: int, length: int, seed: int):
    from node2vec import Node2Vec

    model = Node2Vec(graph, dimensions=dimensions, walk_length=length, num_walks=walks,
                     p=1.0, q=1.0, workers=1, quiet=True, seed=seed)
    return model.fit(window=10, min_count=1, batch_words=4, epochs=12, seed=seed)


def cosine(model, left: str, right: str) -> float:
    if left not in model.wv or right not in model.wv:
        return float("nan")
    a, b = model.wv[left], model.wv[right]
    denominator = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(np.dot(a, b) / denominator) if denominator else float("nan")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dimensions", type=int, default=64)
    parser.add_argument("--walks", type=int, default=20)
    parser.add_argument("--length", type=int, default=40)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--top", type=int, default=5)
    args = parser.parse_args()

    repository = RecipeRepository.load()
    graph = build_graph(repository)
    print(f"[图] 节点 {graph.number_of_nodes()}，边 {graph.number_of_edges()}")

    model = learn_embeddings(graph, args.dimensions, args.walks, args.length, args.seed)
    print(f"[嵌入] 维度 {args.dimensions}，词表 {len(model.wv)}")

    recipe_nodes = [(f"recipe::{r.recipe_id}", r.name, (r.ontology or {}).get("efficacies", []))
                    for r in repository.recipes]
    results: dict[str, dict] = {}
    lines = ["# Node2vec 病症–菜谱相关性（真实计算）", "",
             f"> 参数：dimensions={args.dimensions}，num_walks={args.walks}，walk_length={args.length}，"
             f"p=q=1，skip-gram window=10，seed={args.seed}",
             f"> 图规模：{graph.number_of_nodes()} 节点 / {graph.number_of_edges()} 边；"
             f"可复现脚本：`scripts/node2vec_relevance.py`", ""]

    taboo_index = {r.recipe_id: set((r.ontology or {}).get("taboo_symptoms", []))
                   for r in repository.recipes}
    for target in TARGETS:
        node = f"symp::{target}"
        if node not in graph:
            continue
        wanted = set(SYMPTOM_EFFICACY.get(target, ()))
        scored, forbidden = [], []
        for rid, name, efficacies in recipe_nodes:
            recipe_id = rid.split("::", 1)[1]
            value = cosine(model, node, rid)
            if np.isnan(value):
                continue
            if target in taboo_index.get(recipe_id, set()):
                forbidden.append((value, name, efficacies))
                continue
            # 有明确功效诉求时，候选必须至少命中一项对应功效
            if wanted and not (wanted & set(efficacies)):
                continue
            scored.append((value, name, efficacies))
        scored.sort(key=lambda x: -x[0])
        forbidden.sort(key=lambda x: x[0])
        results[target] = {
            "related": [{"recipe": n, "score": round(s, 4), "efficacies": e}
                        for s, n, e in scored[:args.top]],
            "unrelated": [{"recipe": n, "score": round(s, 4), "efficacies": e}
                          for s, n, e in scored[-args.top:]],
            "taboo": [{"recipe": n, "score": round(s, 4), "efficacies": e}
                      for s, n, e in forbidden[:args.top]],
            "count": len(scored), "taboo_count": len(forbidden),
        }
        lines.append(f"## {target}")
        lines.append("")
        lines.append(f"候选菜谱 {len(scored)} 道（均命中功效 {'、'.join(sorted(wanted)) or '—'}），"
                     f"禁忌 {len(forbidden)} 道。")
        lines.append("")
        lines.append("| 推荐菜谱 | 余弦相似度 | 本体功效 | 禁忌菜谱 | 余弦相似度 |")
        lines.append("|---|---|---|---|---|")
        for index in range(args.top):
            high = scored[index]
            low = forbidden[index] if index < len(forbidden) else None
            low_cell = f"{low[1]} | {low[0]:.3f}" if low else "— | —"
            lines.append(f"| {high[1]} | {high[0]:.3f} | {'、'.join(high[2]) or '—'} | {low_cell} |")
        lines.append("")

    (ROOT / "data" / "node2vec_relevance.json").write_text(
        json.dumps({"params": vars(args), "graph": {"nodes": graph.number_of_nodes(),
                                                    "edges": graph.number_of_edges()},
                    "results": results}, ensure_ascii=False, indent=1), encoding="utf-8")
    (ROOT / "docs" / "node2vec-relevance-report.md").write_text("\n".join(lines), encoding="utf-8")
    print("[输出] docs/node2vec-relevance-report.md, data/node2vec_relevance.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
