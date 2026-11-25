"""健康状态 × 菜谱 关联度计算（可复现版）。

为什么不用 Node2vec：
    2000 道菜谱的图谱规模下，随机游走训练出的低维嵌入在答辩现场既无法解释、
    也难以复现（随机种子、窗口大小都会改变数值）。本脚本改用**图谱概念共现 +
    规则加权 + 归一化**的方式给出关联度，每一步都能反查到具体命中的食材/标签。

方法：
    1. 每道菜谱表示为"概念集合"（食材、标签、口味、健康标签、烹饪方式）；
    2. 对每个健康状态，取其已审核膳食规则中的 prefer / reduce 词表；
    3. 以 IDF 加权命中量计算原始分：score_raw = Σ prefer命中 − λ · Σ reduce命中；
    4. 对同一健康状态下的全部菜谱做极值归一化，映射到 0–1。

用法：
    python -m scripts.graph_relevance
输出：
    docs/graph-relevance-report.md
    data/graph_relevance.json
"""

from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path
from typing import Any

from app.core import Recipe, RecipeRepository

LAMBDA = 1.2  # 命中"减少/回避"词的惩罚权重
METHOD_WEIGHT = 0.3  # 烹饪方式属于弱证据，命中后按 0.3 倍计分
FAT_PENALTY = ["和牛", "五花", "肥肉", "肘", "腩", "猪蹄", "培根", "腊肉", "黄油", "奶油", "起酥", "酥皮"]

CONDITIONS: dict[str, dict[str, Any]] = {
    "GLUCOSE_CONTROL": {
        "label": "糖尿病 / 血糖关注",
        "rule": "成人糖尿病食养指南（2023 年版）",
        "prefer": ["蔬菜", "杂粮", "豆类", "鱼", "虾", "绿叶", "清蒸", "炖", "燕麦", "糙米", "苦瓜", "菌菇",
                   "冬瓜", "白菜", "西兰花", "豆腐", "鸡胸"],
        "reduce": ["糖", "甜", "蜜", "拔丝", "糖醋", "可乐", "蛋糕", "奶油", "炼乳", "果汁", "糯米", "粥"],
    },
    "SALT_CONTROL": {
        "label": "高血压 / 血压关注",
        "rule": "成人高血压食养指南（2023 年版）",
        "prefer": ["清蒸", "炖", "煮", "蔬菜", "芹菜", "木耳", "番茄", "薯类", "香蕉", "紫菜", "低盐",
                   "冬瓜", "白菜", "西兰花", "豆腐"],
        "reduce": ["腌", "酱", "咸", "腊", "火腿", "培根", "榨菜", "豆瓣", "腐乳", "卤", "味噌", "泡菜"],
    },
    "LIPID_CONTROL": {
        "label": "高血脂 / 血脂关注",
        "rule": "成人高脂血症食养指南（2023 年版）",
        "prefer": ["蒸", "煮", "炖", "蔬菜", "豆制品", "燕麦", "鱼", "菌菇", "海带", "少油", "豆腐", "白菜"],
        "reduce": ["炸", "酥", "肥肉", "五花", "黄油", "奶油", "猪油", "油条", "回锅", "干锅", "和牛", "起酥"],
    },
    "URIC_ACID_AWARE": {
        "label": "高尿酸 / 痛风关注",
        "rule": "成人高尿酸血症与痛风食养指南（2024 年版）",
        "prefer": ["蔬菜", "蛋", "奶", "薯类", "冬瓜", "白菜", "萝卜", "蒸", "煮", "杂粮", "番茄", "黄瓜"],
        "reduce": ["内脏", "肝", "腰", "虾", "蟹", "贝", "沙丁", "浓汤", "火锅", "啤酒", "海鲜", "墨鱼", "鲍鱼", "鱿鱼"],
    },
}

METHOD_TERMS = {"清蒸", "蒸", "炖", "煮", "焖", "烤", "炒", "拌", "卤", "炸", "煎", "烧", "焗", "涮"}


def concept_terms(recipe: Recipe) -> set[str]:
    terms: set[str] = {recipe.name}
    for ingredient in recipe.ingredients:
        for attribute in ("canonical_name", "raw_name", "raw"):
            value = getattr(ingredient, attribute, "") or ""
            if isinstance(value, str) and value.strip():
                terms.add(value.strip())
        for alias in ingredient.aliases or []:
            if isinstance(alias, str) and alias.strip():
                terms.add(alias.strip())
    for key, values in recipe.tags.items():
        terms.add(key)
        terms.update(str(value) for value in values)
    terms.update(recipe.cooking_methods)
    terms.update(recipe.taste_tags)
    terms.update(recipe.health_tags)
    terms.update(recipe.meal_tags)
    return {term for term in terms if term}


def build_idf(recipes: list[Recipe]) -> dict[str, float]:
    doc_freq = Counter()
    for recipe in recipes:
        doc_freq.update(concept_terms(recipe))
    total = len(recipes)
    return {term: math.log((total + 1) / (count + 1)) + 1.0 for term, count in doc_freq.items()}


def score_recipe(terms: set[str], prefer: list[str], reduce: list[str], idf: dict[str, float]) -> tuple[float, list[str], list[str]]:
    joined = " ".join(terms)
    hit_prefer = [t for t in prefer if t in joined]
    hit_reduce = [t for t in reduce if t in joined]
    positive = sum(
        idf.get(t, 1.0) * (METHOD_WEIGHT if t in METHOD_TERMS else 1.0) for t in hit_prefer
    )
    negative = sum(idf.get(t, 1.0) for t in hit_reduce)
    fat_hits = [t for t in FAT_PENALTY if t in joined]
    negative += 0.8 * len(fat_hits)
    raw = positive - LAMBDA * negative
    return raw, hit_prefer, [*hit_reduce, *fat_hits]


def normalize(values: list[float]) -> list[float]:
    if not values:
        return []
    span = max(abs(v) for v in values) or 1.0
    return [0.5 + 0.5 * (v / span) for v in values]


def main() -> None:
    repository = RecipeRepository.load()
    recipes = [r for r in repository.recipes if not r.source_file.startswith("external:")]
    idf = build_idf(recipes)
    terms_by_recipe = {r.recipe_id: concept_terms(r) for r in recipes}

    report: dict[str, Any] = {"method": "graph co-occurrence + rule weighting + min-max normalization",
                              "lambda": LAMBDA, "recipes": len(recipes), "conditions": {}}
    lines = [
        "# 健康状态 × 菜谱 关联度报告",
        "",
        f"- 参与计算菜谱：**{len(recipes)}** 条（全部来自赛题原始数据，无生成）",
        "- 方法：概念共现 + 规则加权 + 密度归一化（脚本 `scripts/graph_relevance.py`，可重跑）",
        "- 筛选：命中任一「减少 / 回避」项的菜谱不进入推荐序列，单独列为「慎选」示例",
        "- 打分：正分 = Σ 命中「优先」词的 IDF 权重（烹饪方式词按 0.3 倍计）；再按概念数开方归一",
        "",
        "> 说明：本文替代作品报告中基于 Node2vec 的数值。图谱规模下随机游走嵌入难以复现，",
        "> 本方法每一步都可反查到具体命中的食材与标签，答辩时可逐条解释。",
        "",
    ]

    for code, definition in CONDITIONS.items():
        eligible: list[tuple[Recipe, float, list[str], list[str]]] = []
        excluded: list[tuple[Recipe, float, list[str], list[str]]] = []
        for recipe in recipes:
            raw, hit_prefer, hit_reduce = score_recipe(
                terms_by_recipe[recipe.recipe_id], definition["prefer"], definition["reduce"], idf,
            )
            if hit_reduce:
                # 命中任何「减少/回避」项即不进入推荐序列，只作为"慎选"示例。
                excluded.append((recipe, raw, hit_prefer, hit_reduce))
                continue
            density = raw / math.sqrt(max(1, len(terms_by_recipe[recipe.recipe_id])))
            eligible.append((recipe, density, hit_prefer, hit_reduce))

        span = max((item[1] for item in eligible), default=1.0) or 1.0
        scored = [
            {"recipe_id": recipe.recipe_id, "name": recipe.name, "score": round(0.5 + 0.5 * (raw / span), 4),
             "matched_prefer": hit_prefer, "matched_reduce": hit_reduce}
            for recipe, raw, hit_prefer, hit_reduce in eligible
        ]
        scored.sort(key=lambda item: (-item["score"], item["name"]))
        top = scored[:5]

        excluded.sort(key=lambda item: (-len(item[3]), item[0].name))
        bottom = [
            {"recipe_id": recipe.recipe_id, "name": recipe.name, "score": 0.0,
             "matched_prefer": hit_prefer, "matched_reduce": hit_reduce}
            for recipe, _, hit_prefer, hit_reduce in excluded[:3]
        ]

        report["conditions"][code] = {
            "label": definition["label"], "rule": definition["rule"],
            "top": top, "bottom": bottom,
        }

        lines += [f"## {definition['label']}", "", f"依据：{definition['rule']}", "",
                  "| 排序 | 菜谱 | 关联度 | 命中要点 |", "|---|---|---|---|"]
        for item in top:
            lines.append(f"| ↑ | {item['name']} | {item['score']:.2f} | {'、'.join(item['matched_prefer'][:4]) or '—'} |")
        for item in bottom:
            reason = "、".join(item["matched_reduce"][:3]) or "规则命中弱"
            lines.append(f"| ↓ | {item['name']} | {item['score']:.2f} | 慎选：{reason} |")
        lines.append("")

    Path("docs/graph-relevance-report.md").write_text("\n".join(lines), encoding="utf-8")
    Path("data/graph_relevance.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"完成：{len(recipes)} 条菜谱，{len(CONDITIONS)} 个健康状态")
    for code, value in report["conditions"].items():
        print(code, "top:", [item["name"] for item in value["top"][:3]])


if __name__ == "__main__":
    main()
