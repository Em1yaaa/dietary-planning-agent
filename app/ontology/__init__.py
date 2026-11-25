"""食谱本体：把 CSV 原始字段提升为图谱可用标签。

对外只暴露两个函数：
- ``enrich_recipe``：单道菜 -> 标签字典
- ``build_ontology``：全量 2000 道菜 -> sidecar JSON

sidecar 与原始 CSV 分离存放，保证菜谱内容哈希不变（评测里的「菜谱真实性 1.0」依赖它）。
"""

from __future__ import annotations

import csv
import json
import pathlib
import re
from typing import Any, Iterable

from app.ontology.foods import (
    EFFICACIES,
    FOOD_CATEGORIES,
    NUTRIENTS,
    SYMPTOM_EFFICACY,
    expand_query,
    expand_query_terms,
    lookup,
    normalize_ingredient,
    symptoms_for,
)

__all__ = [
    "EFFICACIES",
    "FOOD_CATEGORIES",
    "NUTRIENTS",
    "SYMPTOM_EFFICACY",
    "enrich_recipe",
    "expand_query",
    "expand_query_terms",
    "parse_ingredients",
    "risk_symptoms",
    "symptoms_for",
]

_SPLIT = re.compile(r"[；;\n]")
_TASTE_WORDS = ("清淡", "甜", "咸", "辣", "酸", "香", "鲜", "微辣", "咸香", "香辣", "甜点", "甜品", "油腻")
_MEAL_WORDS = ("早餐", "午餐", "晚餐", "下午茶", "夜宵")
_METHOD_WORDS = ("烤", "蒸", "煮", "炒", "煎", "炖", "炸", "焖", "拌", "焗", "卤")
# 高钠/高糖/高脂的判定词：用于推导「忌用」关系
_HIGH_SODIUM = ("盐", "生抽", "酱油", "老抽", "蚝油", "豆瓣酱", "腐乳", "火腿", "培根", "腊肉",
                "香肠", "咸蛋黄", "豆豉", "鱼露", "蒸鱼豉油", "泡椒", "剁椒", "海盐")
_HIGH_SUGAR = ("糖", "冰糖", "红糖", "蜂蜜", "奶油", "炼乳", "红豆沙", "豆沙", "巧克力", "糖粉")
_HIGH_FAT = ("黄油", "猪油", "淡奶油", "五花肉", "培根", "奶油奶酪", "酥皮", "起酥", "食用油")
_STIMULANT = ("辣椒", "干辣椒", "小米椒", "小米辣", "花椒", "泡椒", "剁椒", "辣椒油")
# 香辛料与调味品不参与功效推导：一碟菜里的两片姜不足以把整道菜定性为「温补」。
_AROMATICS = {"姜", "蒜", "香葱", "大葱", "香菜", "辣椒", "干辣椒", "小米椒", "小米辣",
              "泡椒", "剁椒", "花椒", "胡椒", "八角", "桂皮", "香叶", "孜然", "陈皮"}
_NON_EFFICACY_CATEGORIES = {"调味品", "油脂类", "其他"}


_NOISE_INGREDIENTS = {
    "主料", "辅料", "配料", "调料", "其他", "腌料", "酱汁", "调味料", "酱料", "料汁",
    "面糊", "馅料", "适量", "少许", "若干", "清水", "水",
}


def parse_ingredients(text: str) -> list[str]:
    """从食材清单里抽出规范化食材名（去重保序）。

    允许单字食材（姜/蒜/葱/盐/糖），它们承担了大量味型与功效信号。
    """
    seen: list[str] = []
    for chunk in _SPLIT.split(text or ""):
        for part in re.split(r"[：:]", chunk):
            name = normalize_ingredient(part)
            if not name or name in _NOISE_INGREDIENTS:
                continue
            if len(name) <= 8 and name not in seen:
                seen.append(name)
    return seen


def _label_tokens(label: str) -> list[str]:
    tokens = []
    for raw in re.split(r"[、，,]", label or ""):
        token = raw.strip()
        # 原始数据里混入了生成式解释文本，长度异常的丢弃
        if token and len(token) <= 6 and "。" not in token:
            tokens.append(token)
    return tokens


def risk_symptoms(ingredients: Iterable[str], tastes: Iterable[str], methods: Iterable[str]) -> list[str]:
    """推导该菜谱对哪些症状/慢性病「忌用」。"""
    ing = list(ingredients)
    taste_set, method_set = set(tastes), set(methods)
    risks: list[str] = []

    def hits(words: tuple[str, ...]) -> int:
        return sum(any(word in item or item in word for item in ing) for word in words)

    spicy = "辣" in taste_set or "香辣" in taste_set or hits(_STIMULANT) > 0
    fried = "炸" in method_set or any("炸" in m for m in method_set)
    if spicy or fried:
        risks.extend(["上火", "口疮"])
    if hits(_HIGH_SODIUM) >= 3:
        risks.append("高血压")
    if "甜" in taste_set or hits(_HIGH_SUGAR) >= 2:
        risks.append("糖尿病")
    if hits(("黄油", "猪油", "淡奶油", "五花肉", "奶油奶酪", "起酥", "酥皮", "培根")) >= 2 or fried:
        risks.append("高血脂")
    return list(dict.fromkeys(risks))


def enrich_recipe(name: str, ingredient_text: str, label: str) -> dict[str, Any]:
    """单道菜 -> 标签字典（全部确定性推导）。"""
    ingredients = parse_ingredients(ingredient_text)
    categories: list[str] = []
    nutrients: list[str] = []
    natures: list[str] = []
    efficacies: list[str] = []

    for item in ingredients:
        info = lookup(item)
        if info is None:
            continue
        category, rich, nature, effs = info
        if category in FOOD_CATEGORIES and category not in categories:
            categories.append(category)
        for nutrient in rich:
            if nutrient not in nutrients:
                nutrients.append(nutrient)
        if category not in _NON_EFFICACY_CATEGORIES and item not in _AROMATICS:
            if nature not in natures:
                natures.append(nature)
            for eff in effs:
                if eff not in efficacies:
                    efficacies.append(eff)

    tokens = _label_tokens(label)
    tastes = [t for t in tokens if t in _TASTE_WORDS]
    meals = [t for t in tokens if t in _MEAL_WORDS]
    methods = [t for t in tokens if t in _METHOD_WORDS]

    return {
        "name": name,
        "ingredients": ingredients,
        "food_categories": categories,
        "nutrients": nutrients,
        "natures": natures,
        "efficacies": efficacies,
        "suitable_symptoms": symptoms_for(efficacies),
        "taboo_symptoms": risk_symptoms(ingredients, tastes, methods),
        "tastes": tastes,
        "meals": meals,
        "methods": methods,
        "labels": tokens,
    }


def build_ontology(csv_path: pathlib.Path, out_path: pathlib.Path) -> dict[str, Any]:
    """扫描 2000 道菜谱，生成 sidecar 本体文件。"""
    records: list[dict[str, Any]] = []
    with csv_path.open(encoding="gb18030") as handle:
        for row in csv.DictReader(handle):
            records.append(enrich_recipe(row["名称"], row["食材清单"], row.get("label", "")))

    coverage = {
        "recipes": len(records),
        "with_category": sum(1 for r in records if r["food_categories"]),
        "with_nutrient": sum(1 for r in records if r["nutrients"]),
        "with_efficacy": sum(1 for r in records if r["efficacies"]),
        "with_suitable": sum(1 for r in records if r["suitable_symptoms"]),
        "with_taboo": sum(1 for r in records if r["taboo_symptoms"]),
    }
    payload = {
        "meta": {
            "source": str(csv_path).replace("\\", "/"),
            "recipe_count": len(records),
            "coverage": coverage,
            "note": "确定性推导，未改动原始 CSV，菜谱真实性校验不受影响。",
        },
        "recipes": records,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return payload
