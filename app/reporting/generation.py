from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.conversation.nutrition import QualitativeNutritionEvaluator
from app.core import AllergenOntology, AllergenValidator, Recipe, RecipeRepository
from app.recommendation import RecommendationEligibilityPolicy, SingleMealRecommendationService


class GroupRecipeGenerator:
    """Generate editable group meal slots from the existing safety-aware recipe pipeline."""

    def __init__(self, repository: RecipeRepository) -> None:
        self.repository = repository
        self.recommender = SingleMealRecommendationService(repository)
        self.nutrition = QualitativeNutritionEvaluator()

    @staticmethod
    def _excluded_ingredients(requirements: list[str]) -> list[str]:
        # Only explicit exclusions are treated as hard constraints. General
        # preferences (e.g. 少盐) remain in the natural-language query.
        excluded = set()
        markers = ("过敏", "不吃", "不能吃", "无", "忌", "避开", "禁用")
        for requirement in requirements:
            if any(marker in requirement for marker in markers):
                excluded.update(term for term in AllergenOntology.descendants
                                if term in requirement)
        return sorted(excluded)

    def generate(self, group: dict[str, Any], start: date, days: int, query: str,
                 existing_meals: list[dict[str, Any]]) -> list[dict[str, Any]]:
        requirements = [str(item).strip() for item in group.get("special_requirements", []) if str(item).strip()]
        excluded = self._excluded_ingredients(requirements)
        profile = {"id": group["id"], "过敏食材": excluded, "特殊人群": [], "健康需求": [], "口味偏好": ""}
        request = " ".join(part for part in [query.strip() or "家常营养均衡", *requirements] if part)
        pools: dict[str, list[Recipe]] = {}
        for meal_type in group["meal_types"]:
            search_type = {"早点": "早餐", "午点": "下午茶", "夜宵": "下午茶"}.get(meal_type, meal_type)
            result = self.recommender.recommend(profile, f"{request} {meal_type}",
                                                meal_type=search_type, dish_count=40)
            if not result["validation"]["hard_constraints_passed"] or not result["validation"]["allergen_passed"]:
                raise ValueError(f"{meal_type} 的安全约束未能满足，请调整需求后重试")
            recipes = [recipe for item in result["menu"]
                       if (recipe := self.repository.get(item["recipe_id"])) is not None
                       and RecommendationEligibilityPolicy.is_recommendable(recipe)
                       and not AllergenValidator.validate(recipe, excluded)]
            recipes = RecommendationEligibilityPolicy.unique_by_name(recipes)
            if meal_type in {"早点", "午点", "夜宵"}:
                tagged = [recipe for recipe in recipes if search_type in recipe.meal_tags]
                if tagged:
                    recipes = tagged
            pools[meal_type] = recipes

        used_names = {RecommendationEligibilityPolicy.normalized_name(recipe)
                      for meal in existing_meals for recipe_id in meal.get("recipe_ids", [])
                      if (recipe := self.repository.get(recipe_id)) is not None}
        generated = []
        for offset in range(days):
            meal_date = start + timedelta(days=offset)
            for meal_type in group["meal_types"]:
                count = 1 if meal_type in {"早点", "午点", "夜宵"} else 3
                pool = pools[meal_type]
                fresh = [recipe for recipe in pool
                         if RecommendationEligibilityPolicy.normalized_name(recipe) not in used_names]
                candidates = fresh if len(fresh) >= count else pool
                selected = self.nutrition.select_balanced(candidates, count)
                if len(selected) < count:
                    raise ValueError(f"{meal_type} 的合规菜谱不足 {count} 道，请调整需求后重试")
                recipe_ids = [recipe.recipe_id for recipe in selected]
                if len({RecommendationEligibilityPolicy.normalized_name(recipe) for recipe in selected}) != len(selected):
                    raise ValueError(f"{meal_type} 生成了重复菜品，请调整需求后重试")
                used_names.update(RecommendationEligibilityPolicy.normalized_name(recipe) for recipe in selected)
                generated.append({"date": meal_date, "meal_type": meal_type, "recipe_ids": recipe_ids})
        return generated
