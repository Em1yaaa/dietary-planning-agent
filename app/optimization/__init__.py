from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, ClassVar

from ortools.sat.python import cp_model

from app.core import AllergenValidator, Recipe


@dataclass(frozen=True)
class CompatibilityCell:
    allowed: bool
    hard_violation: bool
    reasons: list[str]
    preference_score: float
    health_score: float


class CompatibilityMatrix:
    def build(self, users: list[dict[str, Any]], recipes: list[Recipe]) -> dict[str, dict[str, CompatibilityCell]]:
        matrix = {}
        for user in users:
            row = {}
            for recipe in recipes:
                allergens = AllergenValidator.validate(recipe, user.get("过敏食材", []))
                preference = 1.0 if user.get("口味偏好", "") in (recipe.labels_raw or "") else 0.5
                row[recipe.recipe_id] = CompatibilityCell(not allergens, bool(allergens),
                                                          [f"过敏原: {x}" for x in allergens], preference, 0.5)
            matrix[str(user["id"])] = row
        return matrix


class SharedIngredientOptimizer:
    pantry_terms: ClassVar[set[str]] = {
        "水", "清水", "纯净水", "温水", "开水", "冷水", "热水", "凉水", "冰水",
        "食用油", "植物油", "盐", "食盐", "食用盐", "精盐", "细盐", "粗盐", "低钠盐", "碘盐",
        "糖", "白糖", "冰糖", "淀粉", "生粉",
        "生抽", "老抽", "酱油", "料酒", "醋", "白醋", "香醋", "胡椒粉", "白胡椒粉", "黑胡椒粉",
        "葱", "姜", "蒜", "大蒜", "葱姜水", "味精", "鸡精", "小米辣", "辣椒", "花椒", "豆豉",
        "白砂糖", "芝麻油", "香油", "鸡粉", "陈醋", "米醋", "香葱", "葱花", "蒜末", "姜片",
        "蚝油", "蒸鱼豉油", "辣椒油", "豆瓣酱", "甜面酱", "沙茶酱", "辣椒酱", "番茄酱",
        "小葱", "蒜头", "蒜瓣", "生姜", "胡椒", "鱼露", "海盐", "细砂糖", "玉米淀粉", "干辣椒",
        "玉米油", "花生油", "大豆油", "菜籽油", "色拉油", "橄榄油", "茶油", "麻油", "黄油",
        "黑胡椒", "白胡椒", "肉桂", "肉豆蔻", "香叶", "八角", "五香粉", "十三香", "孜然粉",
    }

    # "去皮土豆"和"土豆"是同一笔采购。菜谱里写了加工状态的（去皮/水发/新鲜…），
    # 在"食材能不能共用"这件事上必须归一，否则同一颗土豆会被算成两种食材。
    _PURCHASE_PREFIXES: ClassVar[tuple[str, ...]] = (
        "去皮", "水发", "洗净", "新鲜", "冷冻", "速冻", "罐装", "盒装", "袋装",
    )
    # 食材名后面常带着份量："鲜香菇2朵"、"鳊鱼一条"、"米2人份"。
    # 这些尾缀和"买哪种食材"无关，留着会让同一份香菇分成两种。
    _QUANTITY_SUFFIX = re.compile(
        r"(?:\d+(?:\.\d+)?\s*(?:克|千克|公斤|毫升|升|两|斤|寸|人份|份|个|只|条|根|片|朵|颗|粒|"
        r"勺|大勺|小勺|茶匙|汤匙|杯|碗|把|块|张|段|瓣|头|颗|颗|g|kg|ml|l))+\s*$",
        re.IGNORECASE,
    )
    _VAGUE_SUFFIXES: ClassVar[tuple[str, ...]] = (
        "适量", "少许", "少量", "数个", "若干", "一把", "各适量", "半根", "半片", "半条",
        "一个", "一条", "一根", "一片", "两个", "三根",
    )

    @classmethod
    def _canonical(cls, name: str) -> str:
        result = "".join(str(name or "").split())
        for _ in range(3):
            for prefix in cls._PURCHASE_PREFIXES:
                if result.startswith(prefix) and len(result) > len(prefix) + 1:
                    result = result[len(prefix):]
                    break
            else:
                break
        for _ in range(3):
            stripped = cls._QUANTITY_SUFFIX.sub("", result)
            for suffix in cls._VAGUE_SUFFIXES:
                if stripped.endswith(suffix) and len(stripped) > len(suffix) + 1:
                    stripped = stripped[: -len(suffix)]
                    break
            if stripped == result:
                break
            result = stripped
        return {"西红柿": "番茄", "蕃茄": "番茄", "马铃薯": "土豆"}.get(result, result)

    @classmethod
    def core_ingredients(cls, recipe: Recipe) -> set[str]:
        names = {cls._canonical(item.canonical_name) for item in recipe.ingredients if item.canonical_name}
        return {name for name in names if name and name != "油"
                and not any(name == term or name.startswith(term) for term in cls.pantry_terms)}

    @classmethod
    def overlap_score(cls, selected: list[Recipe]) -> float:
        if len(selected) < 2: return 0.0
        sets = [cls.core_ingredients(recipe) for recipe in selected]
        pair_scores = [len(a & b) / max(1, len(a | b)) for i, a in enumerate(sets) for b in sets[i+1:]]
        return sum(pair_scores) / len(pair_scores) if pair_scores else 0.0

    @staticmethod
    def shared_ingredients(sets: list[set[str]]) -> tuple[list[str], int]:
        counts: dict[str, int] = {}
        for ingredients in sets:
            for ingredient in ingredients:
                counts[ingredient] = counts.get(ingredient, 0) + 1
        reused = sorted(name for name, count in counts.items() if count >= 2)
        covered_dishes = sum(any(name in reused for name in ingredients) for ingredients in sets)
        return reused, covered_dishes

    @classmethod
    def reuse_coverage(cls, selected: list[Recipe]) -> dict[str, Any]:
        sets = [cls.core_ingredients(recipe) for recipe in selected]
        reused, covered_dishes = cls.shared_ingredients(sets)
        return {
            "coverage": covered_dishes / max(1, len(selected)),
            "covered_dishes": covered_dishes,
            "total_dishes": len(selected),
            "reused_core_ingredients": reused,
            "shared_dishes": {name: [recipe.name for recipe, ingredients in zip(selected, sets)
                                     if name in ingredients] for name in reused},
        }


class HouseholdMenuOptimizer:
    def optimize(self, recipes: list[Recipe], users: list[dict[str, Any]], matrix: dict[str, dict[str, CompatibilityCell]],
                 dish_count: int, time_limit: int | None = None) -> tuple[list[Recipe], dict[str, Any]]:
        model = cp_model.CpModel(); variables = [model.new_bool_var(f"dish_{i}") for i in range(len(recipes))]
        model.add(sum(variables) == min(dish_count, len(recipes)))
        for i, recipe in enumerate(recipes):
            if any(not matrix[str(user["id"])][recipe.recipe_id].allowed for user in users): model.add(variables[i] == 0)
            if time_limit and recipe.estimated_cooking_time > time_limit: model.add(variables[i] == 0)
        objective = []
        for i, recipe in enumerate(recipes):
            preference = sum(matrix[str(user["id"])][recipe.recipe_id].preference_score for user in users)
            diversity = len(set(recipe.cooking_methods)) + len(recipe.tags.get("TASTE", []))
            complexity_penalty = recipe.estimated_cooking_time / 60
            objective.append(int((preference + diversity - complexity_penalty) * 100) * variables[i])
        model.maximize(sum(objective)); solver = cp_model.CpSolver(); solver.parameters.max_time_in_seconds = 2.0
        solver.parameters.num_search_workers = 1
        status = solver.solve(model)
        selected = [recipe for variable, recipe in zip(variables, recipes) if solver.value(variable)] if status in (cp_model.OPTIMAL, cp_model.FEASIBLE) else []
        return selected, {"solver": "OR-Tools CP-SAT", "status": solver.status_name(status),
                          "ingredient_overlap_score": SharedIngredientOptimizer.overlap_score(selected)}
