from __future__ import annotations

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
        "水", "纯净水", "食用油", "植物油", "盐", "糖", "白糖", "冰糖", "淀粉", "生粉",
        "生抽", "老抽", "酱油", "料酒", "醋", "白醋", "香醋", "胡椒粉", "白胡椒粉", "黑胡椒粉",
        "葱", "姜", "蒜", "大蒜", "葱姜水", "味精", "鸡精", "小米辣", "辣椒", "花椒", "豆豉",
        "白砂糖", "芝麻油", "香油",
        "蚝油", "蒸鱼豉油", "辣椒油", "豆瓣酱", "甜面酱", "沙茶酱", "辣椒酱", "番茄酱",
    }

    @classmethod
    def core_ingredients(cls, recipe: Recipe) -> set[str]:
        return {item.canonical_name for item in recipe.ingredients
                if item.canonical_name
                and not any(item.canonical_name == term or item.canonical_name.startswith(term)
                            for term in cls.pantry_terms)}

    @staticmethod
    def overlap_score(selected: list[Recipe]) -> float:
        if len(selected) < 2: return 0.0
        sets = [{x.canonical_name for x in recipe.ingredients} for recipe in selected]
        pair_scores = [len(a & b) / max(1, len(a | b)) for i, a in enumerate(sets) for b in sets[i+1:]]
        return sum(pair_scores) / len(pair_scores) if pair_scores else 0.0

    @classmethod
    def reuse_coverage(cls, selected: list[Recipe]) -> dict[str, Any]:
        sets = [cls.core_ingredients(recipe) for recipe in selected]
        counts: dict[str, int] = {}
        for ingredients in sets:
            for ingredient in ingredients:
                counts[ingredient] = counts.get(ingredient, 0) + 1
        reused = sorted(name for name, count in counts.items() if count >= 2)
        covered_dishes = sum(any(name in reused for name in ingredients) for ingredients in sets)
        return {
            "coverage": covered_dishes / max(1, len(selected)),
            "covered_dishes": covered_dishes,
            "total_dishes": len(selected),
            "reused_core_ingredients": reused,
        }


class BanquetOptimizer:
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
