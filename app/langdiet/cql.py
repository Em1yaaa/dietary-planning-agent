"""LangDiet-Qwen 的 CQL 模板层：意图 + 词槽 -> 可在图谱上执行的查询。

报告要求「将自然语言问题转换为结构化知识图谱能够检索的指令」。这一层把识别结果落到
第 14/15 页定义的 8 概念（菜谱/食物/食物种类/营养素/人群/慢性病/症状/食物图片）上，
生成 Cypher 及其参数。模板只覆盖**结构**，取值仍走参数绑定，不拼接用户原文，避免注入。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

DATASET = "fotile-dietary-v1"


@dataclass(frozen=True)
class CQLQuery:
    """一条待执行的图谱查询。``cypher`` 中只有 ``$param``，不内联任何用户输入。"""

    cypher: str
    params: dict[str, Any] = field(default_factory=dict)
    purpose: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"purpose": self.purpose, "cypher": self.cypher, "params": self.params}


def _recipe_projection(extra: str = "") -> str:
    return (
        "MATCH (r:FotileRecipe {dataset: $dataset})\n"
        + extra
        + "\nRETURN r.key AS key, r.name AS name, r.minutes AS minutes"
    )


class CQLTemplates:
    """意图 -> 查询模板。没有对应模板的意图返回 ``None``（不需要查图谱）。"""

    def __init__(self, category_members: dict[str, set[str]] | None = None) -> None:
        # 菜品类目 -> 菜名集合。图谱里没有「菜谱-属于菜品类别」这条边，
        # 所以按类目批量替换时，先在内存里把类目展开成菜名，再交给 Cypher 排除。
        self.category_members = category_members or {}

    def build(self, intent: str, slots: dict[str, Any]) -> CQLQuery | None:
        builder = getattr(self, f"_on_{intent.lower()}", None)
        if builder is None:
            return None
        return builder(slots)

    # -- 配餐类：按约束召回候选池 -------------------------------------------
    def _on_initial_plan(self, slots: dict[str, Any]) -> CQLQuery:
        conditions: list[str] = ["r.dataset = $dataset"]
        if slots.get("minutes"):
            conditions.append("r.minutes <= $minutes")
        if slots.get("populations"):
            conditions.append(
                "EXISTS { MATCH (r)-[:SUITABLE_FOR]->(t:FotileTag) "
                "WHERE t.name IN $populations }"
            )
        if slots.get("symptoms") or slots.get("efficacies"):
            conditions.append(
                "EXISTS { MATCH (r)-[:SUITABLE_FOR_FOOD]->(s:FotileSymptom) "
                "WHERE s.name IN $symptoms }"
            )
        if slots.get("exclude_ingredients") or slots.get("ingredients"):
            conditions.append(
                "NOT EXISTS { MATCH (r)-[:CONTAINS]->(f:FotileIngredient) "
                "WHERE f.name IN $exclude_ingredients }"
            )
        return CQLQuery(
            "MATCH (r:FotileRecipe)\nWHERE " + " AND ".join(conditions)
            + "\nRETURN r.key AS key, r.name AS name, r.minutes AS minutes",
            {
                "dataset": DATASET,
                "minutes": slots.get("minutes") or 999,
                "populations": slots.get("populations") or [],
                "symptoms": (slots.get("symptoms") or []) + (slots.get("efficacies") or []),
                "exclude_ingredients": (slots.get("exclude_ingredients") or []) + (slots.get("ingredients") or []),
            },
            "INITIAL_PLAN 候选池",
        )

    def _on_add_constraint(self, slots: dict[str, Any]) -> CQLQuery:
        return self._on_initial_plan(slots)

    def _on_update_constraint(self, slots: dict[str, Any]) -> CQLQuery:
        return self._on_initial_plan(slots)

    # -- 成分类：某食材/某类目能落到哪些菜 -----------------------------------
    def _on_include_ingredient(self, slots: dict[str, Any]) -> CQLQuery:
        return CQLQuery(
            "MATCH (r:FotileRecipe)-[:CONTAINS]->(f:FotileIngredient)\n"
            "WHERE r.dataset = $dataset\n"
            "  AND ANY(term IN $ingredients WHERE f.name CONTAINS term)\n"
            "RETURN r.key AS key, r.name AS name, collect(DISTINCT f.name) AS matched",
            {"dataset": DATASET,
             "ingredients": slots.get("include_ingredients") or slots.get("ingredients") or []},
            "按食材召回菜品",
        )

    def _on_exclude_ingredient(self, slots: dict[str, Any]) -> CQLQuery:
        return CQLQuery(
            "MATCH (r:FotileRecipe)\nWHERE r.dataset = $dataset\n"
            "  AND NOT EXISTS { MATCH (r)-[:CONTAINS]->(f:FotileIngredient) "
            "WHERE f.name IN $ingredients }\n"
            "RETURN r.key AS key, r.name AS name",
            {"dataset": DATASET,
             "ingredients": slots.get("exclude_ingredients") or slots.get("ingredients") or []},
            "排除食材后的安全菜品",
        )

    # -- 营养语义类：沿 营养素/功效 反向找菜 ---------------------------------
    def _on_ask_about_menu(self, slots: dict[str, Any]) -> CQLQuery:
        return CQLQuery(
            "MATCH (r:FotileRecipe {dataset: $dataset})-[]->(n)\n"
            "WHERE n:FotileNutrient OR n:FotileSymptom\n"
            "RETURN r.key AS key, r.name AS name, "
            "collect(DISTINCT n.name) AS signals LIMIT $limit",
            {"dataset": DATASET, "limit": int(slots.get("limit") or 50)},
            "整桌营养语义标签",
        )

    def _on_ask_about_dish(self, slots: dict[str, Any]) -> CQLQuery:
        names = slots.get("recipe_names") or []
        return CQLQuery(
            "MATCH (r:FotileRecipe {dataset: $dataset})\n"
            "WHERE r.name IN $names\n"
            "OPTIONAL MATCH (r)-[:CONTAINS]->(f:FotileIngredient)\n"
            "OPTIONAL MATCH (r)-[:RICH_IN|SUITABLE_FOR_FOOD|TABOO_FOR_FOOD]->(n)\n"
            "RETURN r.name AS name, collect(DISTINCT f.name) AS ingredients, "
            "collect(DISTINCT n.name) AS labels",
            {"dataset": DATASET, "names": names},
            "单菜画像",
        )

    def _on_query_plan(self, slots: dict[str, Any]) -> CQLQuery:
        return CQLQuery(
            "MATCH (r:FotileRecipe {dataset: $dataset})\n"
            "RETURN count(r) AS total",
            {"dataset": DATASET},
            "菜谱总量",
        )

    # -- 替换类：找同类可替代项 ---------------------------------------------
    def _on_replace_one(self, slots: dict[str, Any]) -> CQLQuery:
        return self._replacement_query(slots, [])

    def _on_replace_specific_dish(self, slots: dict[str, Any]) -> CQLQuery:
        return self._replacement_query(slots, slots.get("recipe_names") or [])

    def _on_replace_matching_dishes(self, slots: dict[str, Any]) -> CQLQuery:
        return self._replacement_query(slots, [])

    def _replacement_query(self, slots: dict[str, Any], excluded_names: list[str]) -> CQLQuery:
        excluded = set(excluded_names)
        for category in slots.get("categories") or []:
            excluded.update(self.category_members.get(category, set()))
        return CQLQuery(
            "MATCH (r:FotileRecipe {dataset: $dataset})\n"
            "WHERE NOT r.name IN $excluded\n"
            "  AND ($minutes IS NULL OR r.minutes <= $minutes)\n"
            "RETURN r.key AS key, r.name AS name, r.minutes AS minutes\n"
            "LIMIT $limit",
            {"dataset": DATASET, "excluded": sorted(excluded),
             "minutes": slots.get("minutes"), "limit": int(slots.get("limit") or 30)},
            "同约束下的替补候选",
        )

    # -- 其余意图不需要图查询 -----------------------------------------------
    def _fallback(self, slots: dict[str, Any]) -> CQLQuery | None:
        return None
