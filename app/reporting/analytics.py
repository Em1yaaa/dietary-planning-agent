from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.conversation.nutrition import QualitativeNutritionEvaluator
from app.core import Recipe, RecipeRepository

ROLE_LABELS = {
    "STAPLE": "主食", "PROTEIN": "蛋白类", "VEGETABLE": "蔬菜",
    "FRUIT": "水果", "DAIRY": "奶类", "OTHER": "其他",
}
ROLE_ORDER = ("STAPLE", "PROTEIN", "VEGETABLE", "FRUIT", "DAIRY", "OTHER")


class DietaryStructureAnalyzer:
    """Structural observations only; never estimate kcal or nutrient grams."""

    def __init__(self, repository: RecipeRepository) -> None:
        self.repository = repository
        self.evaluator = QualitativeNutritionEvaluator()

    def _recipes(self, recipe_ids: list[str]) -> list[Recipe]:
        return [item for recipe_id in recipe_ids if (item := self.repository.get(recipe_id)) is not None]

    def _primary_role(self, recipe: Recipe, categories: set[str]) -> str:
        """Give a mixed dish one chart category using its name before minor ingredients."""
        name = recipe.name
        if "STAPLE" in categories and self.evaluator._contains(name, self.evaluator.staple_name_terms):
            return "STAPLE"
        has_vegetable_name = self.evaluator._contains(name, self.evaluator.vegetable_terms)
        has_protein_name = (self.evaluator._contains(name, self.evaluator.protein_terms)
                            and not self.evaluator._contains(name, self.evaluator.protein_exceptions))
        if "VEGETABLE" in categories and has_vegetable_name and not has_protein_name:
            return "VEGETABLE"
        if "PROTEIN" in categories and has_protein_name:
            return "PROTEIN"
        if "FRUIT" in categories and self.evaluator._contains(name, self.evaluator.fruit_terms):
            return "FRUIT"
        if "DAIRY" in categories and self.evaluator._contains(name, self.evaluator.dairy_terms):
            return "DAIRY"
        evidence = self.evaluator.classify_recipe(recipe)
        return max((role for role in ROLE_ORDER if role in categories),
                   key=lambda role: (len(evidence.get(role, [])), -ROLE_ORDER.index(role)), default="OTHER")

    @staticmethod
    def _core_ingredients(recipe: Recipe) -> set[str]:
        return {ingredient.canonical_name for ingredient in recipe.ingredients
                if ingredient.canonical_name and len(ingredient.canonical_name) > 1}

    def meal(self, recipe_ids: list[str]) -> dict[str, Any]:
        recipes = self._recipes(recipe_ids)
        if not recipes:
            return {"recipe_count": 0, "roles": [], "missing_roles": [], "methods": [],
                    "ingredient_count": 0, "recipes": []}
        evaluated = self.evaluator.evaluate(recipes)
        covered = evaluated.get("covered_categories")
        missing = evaluated.get("missing_categories")
        return {
            "recipe_count": len(recipes),
            "roles": [ROLE_LABELS[role] for role in covered if role in ROLE_LABELS]
            if isinstance(covered, (list, set, tuple)) else [],
            "missing_roles": [ROLE_LABELS[role] for role in missing if role in ROLE_LABELS]
            if isinstance(missing, (list, set, tuple)) else [],
            "methods": sorted({method for recipe in recipes for method in recipe.cooking_methods}),
            "ingredient_count": len(set().union(*(self._core_ingredients(recipe) for recipe in recipes))),
            "recipes": [{"id": recipe.recipe_id, "name": recipe.name,
                         "minutes": recipe.estimated_cooking_time} for recipe in recipes],
        }

    def summarize(self, meals: list[dict[str, Any]]) -> dict[str, Any]:
        """Analyze saved meal slots; percentages always have a concrete denominator."""
        if not meals:
            return {"meal_count": 0, "dish_count": 0, "role_counts": [], "radar": [],
                    "daily_trend": [], "method_counts": [], "repeated_dishes": [],
                    "repeat_rate": 0.0, "ingredient_count": 0, "ingredient_categories": [],
                    "protein_sources": [], "issues": [], "summary": "还没有可分析的膳食方案"}
        role_dishes: dict[str, list[str]] = defaultdict(list)
        role_coverage: Counter[str] = Counter()
        method_counts: Counter[str] = Counter()
        ingredients: set[str] = set()
        ingredient_categories: dict[str, set[str]] = defaultdict(set)
        protein_sources: Counter[str] = Counter()
        dish_counts: Counter[str] = Counter()
        names: dict[str, str] = {}
        dates: dict[str, dict[str, Any]] = defaultdict(lambda: {"meal_count": 0, "vegetable_meals": 0,
                                                              "protein_meals": 0, "dish_count": 0})
        valid_meals = 0
        for meal in meals:
            recipes = self._recipes([str(value) for value in meal.get("recipe_ids", [])])
            if not recipes:
                continue
            valid_meals += 1
            day = str(meal.get("date") or meal.get("meal_date") or "")
            dates[day]["meal_count"] += 1
            dates[day]["dish_count"] += len(recipes)
            covered = set()
            assigned = set(self.evaluator.assign_required_roles(recipes))
            for recipe in recipes:
                categories = self.evaluator.categories(recipe)
                covered.update(categories)
                primary = self._primary_role(recipe, categories)
                role_dishes[primary].append(recipe.name)
                for role, evidence in self.evaluator.classify_recipe(recipe).items():
                    ingredient_categories[role].update(item for item in evidence if not item.startswith("菜名："))
                protein_ingredients = [ingredient.canonical_name for ingredient in recipe.ingredients
                                       if ingredient.canonical_name and not self.evaluator._is_pantry(ingredient.canonical_name)]
                for label, terms in (("畜禽肉", ("猪", "牛肉", "羊肉", "鸡肉", "鸭肉", "排骨")),
                                     ("水产", ("鱼", "虾", "蟹", "贝", "鱿鱼", "海参")),
                                     ("蛋类", ("鸡蛋", "鸭蛋", "鹌鹑蛋", "蛋液")),
                                     ("豆类及制品", ("豆腐", "豆干", "黄豆", "黑豆", "毛豆")),
                                     ("乳类", ("牛奶", "酸奶", "奶酪"))):
                    if any(any(term in name for term in terms) for name in protein_ingredients):
                        protein_sources[label] += 1
                method_counts.update(set(recipe.cooking_methods))
                ingredients.update(self._core_ingredients(recipe))
                dish_counts[recipe.recipe_id] += 1
                names[recipe.recipe_id] = recipe.name
            role_coverage.update(assigned | (covered & {"FRUIT", "DAIRY"}))
            dates[day]["vegetable_meals"] += int("VEGETABLE" in assigned)
            dates[day]["protein_meals"] += int("PROTEIN" in assigned)
        if not valid_meals:
            return self.summarize([])
        radar = [{"name": ROLE_LABELS[role] + "覆盖", "covered": role_coverage[role],
                  "total": valid_meals, "ratio": round(role_coverage[role] / valid_meals, 4)}
                 for role in ("STAPLE", "PROTEIN", "VEGETABLE")]
        issues: list[dict[str, str]] = []
        for role in ("STAPLE", "PROTEIN", "VEGETABLE"):
            missing = valid_meals - role_coverage[role]
            if missing:
                issues.append({"title": f"{ROLE_LABELS[role]}覆盖待补充",
                               "evidence": f"{valid_meals} 餐中有 {missing} 餐未识别到{ROLE_LABELS[role]}",
                               "suggestion": f"在对应餐次补充有{ROLE_LABELS[role]}来源的菜品"})
        repeated = [{"name": names[recipe_id], "count": count} for recipe_id, count in dish_counts.items() if count > 1]
        duplicate_placements = sum(count - 1 for count in dish_counts.values())
        repeat_rate = round(duplicate_placements / sum(dish_counts.values()), 4)
        if repeated:
            issues.append({"title": "菜品出现重复", "evidence": f"{len(repeated)} 道菜出现超过一次",
                           "suggestion": "调整重复餐次，优先使用不同食材和做法"})
        return {
            "meal_count": valid_meals, "dish_count": sum(dish_counts.values()),
            "role_counts": [{"key": role, "name": ROLE_LABELS[role], "count": len(role_dishes[role]),
                             "dishes": role_dishes[role]} for role in ROLE_ORDER if role_dishes[role]],
            "radar": radar,
            "daily_trend": [{"date": day, **values} for day, values in sorted(dates.items())],
            "method_counts": [{"name": name, "count": count} for name, count in method_counts.most_common()],
            "repeated_dishes": repeated, "repeat_rate": repeat_rate,
            "ingredient_count": len(ingredients),
            "ingredient_categories": [{"name": ROLE_LABELS[role], "count": len(values)}
                                      for role in ROLE_ORDER if (values := ingredient_categories[role])],
            "protein_sources": [{"name": name, "count": count} for name, count in protein_sources.most_common()],
            "issues": issues,
            "summary": f"已分析 {valid_meals} 餐、{sum(dish_counts.values())} 道菜；"
                       f"主食、蛋白类、蔬菜分别覆盖 {role_coverage['STAPLE']}、"
                       f"{role_coverage['PROTEIN']}、{role_coverage['VEGETABLE']} 餐。",
            "reference": "基于菜谱食材与烹饪方式的定性结构分析；不推算热量或营养素摄入量。",
        }

    def today_meals(self, meals: list[dict[str, Any]], today: date | None = None) -> list[dict[str, Any]]:
        target = (today or datetime.now(ZoneInfo("Asia/Shanghai")).date()).isoformat()
        return [{**meal, "structure": self.meal([str(value) for value in meal.get("recipe_ids", [])])}
                for meal in meals if str(meal.get("date") or meal.get("meal_date")) == target]
