from __future__ import annotations

import copy
from typing import Any, ClassVar

from app.conversation import ConversationState
from app.conversation.nutrition import QualitativeNutritionEvaluator
from app.conversation.validation import ConstraintViolation, CurrentMenuValidator
from app.core import Recipe


class EvaluationNutritionEvaluator(QualitativeNutritionEvaluator):
    """Main food roles, rather than garnish presence or a misleading dish-name token."""

    staple_name_terms = QualitativeNutritionEvaluator.staple_name_terms + ("肠粉", "烧麦", "凉皮", "麻薯", "糯米")

    def classify_recipe(self, recipe: Recipe) -> dict[str, list[str]]:
        if not hasattr(self, "_evaluation_cache"):
            self._evaluation_cache = {}
        if recipe.recipe_id in self._evaluation_cache:
            return self._evaluation_cache[recipe.recipe_id]
        classified = copy.deepcopy(super().classify_recipe(recipe))
        protein_evidence = classified.get("PROTEIN", [])
        # Skin, shrimp powder and stock used as flavouring are not main protein dishes.
        flavour_protein = ("虾皮", "虾米", "肉皮", "猪皮", "鸡汤", "高汤", "鸡粉",
                           "猪油", "牛油", "鸡油", "黄油", "奶油")
        meaningful_protein = [value for value in protein_evidence if any(
            (item.canonical_name or item.raw_name) == value
            and not any(term in item.raw_name for term in flavour_protein)
            for item in recipe.ingredients)]
        if not meaningful_protein:
            classified.pop("PROTEIN", None)
        else:
            classified["PROTEIN"] = meaningful_protein
        names = [item.canonical_name or item.raw_name for item in recipe.ingredients]
        from app.recommendation import RecommendationEligibilityPolicy
        named_staple = any(term in recipe.name for term in self.staple_name_terms) or recipe.name.endswith("饭") or (
            recipe.name.endswith("包") and any(term in recipe.ingredients_raw for term in self.flour_terms))
        if named_staple and "STAPLE" not in classified:
            classified["STAPLE"] = ["菜名：" + recipe.name]
        if "粉丝" in recipe.name and not RecommendationEligibilityPolicy.is_noodle(recipe):
            named_staple = False
        leading_staple = bool(names and any(term in names[0] for term in self.staple_ingredient_terms)
                             and not any(term in names[0] for term in self.staple_ingredient_exceptions))
        if "STAPLE" in classified and not (named_staple or leading_staple):
            classified.pop("STAPLE", None)
        pastry = any(term in recipe.name for term in ("饼", "麻薯", "面包", "吐司", "蛋糕")) or (
            recipe.name.endswith("包") and "包子" not in recipe.name)
        if pastry and meaningful_protein and all(any(term in value for term in (
            "蛋", "奶", "乳")) for value in meaningful_protein):
            # Egg/milk used in dough is not a standalone protein portion.
            classified.pop("PROTEIN", None)
        vegetable_indexes = [index for index, name in enumerate(names)
                             if any(term in name for term in self.vegetable_terms)]
        protein_indexes = [index for index, name in enumerate(names)
                           if name in meaningful_protein]
        if vegetable_indexes and protein_indexes and min(vegetable_indexes) > min(protein_indexes):
            classified.pop("VEGETABLE", None)
        # Ingredient order is not quantity order. A carrot listed first in a
        # shrimp/meat ball can still be a garnish. Require a named vegetable or
        # compatible source weights showing a vegetable-led mixed dish.
        if "VEGETABLE" in classified and meaningful_protein:
            named_vegetable = any(term in recipe.name for term in self.vegetable_terms if term != "辣椒")
            gram_units = {"g", "克", "kg", "千克", "公斤"}
            def grams(index):
                ingredient = recipe.ingredients[index]
                if ingredient.amount is None or ingredient.unit not in gram_units:
                    return 0
                return ingredient.amount * (1000 if ingredient.unit in {"kg", "千克", "公斤"} else 1)
            vegetable_weight = sum(grams(index) for index in vegetable_indexes)
            protein_weight = sum(grams(index) for index in protein_indexes)
            if not named_vegetable and not (vegetable_weight > 0 and protein_weight > 0
                                           and vegetable_weight >= protein_weight):
                classified.pop("VEGETABLE", None)
        # Small pieces of vegetables in bread/dumpling dough are not a vegetable side.
        if "STAPLE" in classified and any(term in recipe.name for term in self.staple_name_terms):
            classified.pop("VEGETABLE", None)
        if any(term in recipe.name for term in ("甜汤", "甜羹", "糖水", "蜜汁", "糖桂花", "果酱")):
            classified.pop("VEGETABLE", None)
        self._evaluation_cache[recipe.recipe_id] = classified
        return classified

    def evaluate(self, menu, health_goals=None):
        result = super().evaluate(menu, health_goals)
        if len(menu) == 2:
            covered = {category for recipe in menu for category in self.categories(recipe)}
            missing = [category for category in self.required_categories if category not in covered]
            result["missing_categories"] = missing
            result["balanced"] = not missing
            result["summary"] = "、".join(self.category_labels[category] for category in self.required_categories
                                           if category in covered) + "；按实际食材作定性搭配判断。"
        return result


class EvaluationFinalValidator:
    """Decorator adding qualitative composition caps to the existing final checks."""

    def __init__(self, base, nutrition):
        self.base, self.nutrition = base, nutrition
        self.base.nutrition = nutrition

    def validate(self, menu, profile, state):
        result = self.base.validate(menu, profile, state)
        names = ["".join(recipe.name.split()).casefold() for recipe in menu]
        unique_passed = len(names) == len(set(names)) and len({recipe.recipe_id for recipe in menu}) == len(menu)
        result["unique_recipes_passed"] = unique_passed
        if not unique_passed:
            result["all_passed"] = False
            result["failure_reasons"].append("菜品重复")
        staple_count = sum("STAPLE" in self.nutrition.categories(recipe) for recipe in menu)
        # Defaults are composition guidance, NOT a sentence-specific operation.
        requested_count = state.dish_group_counts.get("主食", 1)
        cap_passed = staple_count <= max(1, requested_count)
        result["primary_staple_count"] = staple_count
        result["primary_staple_cap_passed"] = cap_passed
        if not cap_passed:
            result["all_passed"] = False
            result["failure_reasons"].append("重复主食占位")
        goals = self.base.current.diet.goals(profile, state)
        protein_passed = "高蛋白" not in goals or any(
            self.base.current.diet.evidence(recipe)["protein_sources"] for recipe in menu)
        result["protein_requirement_passed"] = protein_passed
        if not protein_passed:
            result["all_passed"] = False
            result["failure_reasons"].append("缺少实际蛋白来源")
        if len(menu) >= 2 and state.meal_type != "夜宵":
            balance = self.nutrition.evaluate(menu)
            result["nutrition_structure_passed"] = balance["balanced"]
            if not balance["balanced"]:
                result["all_passed"] = False
                if "营养结构" not in result["failure_reasons"]:
                    result["failure_reasons"].append("营养结构")
        return result


class QualitativeDietPolicy:
    """Conservative, explainable screening; never calculates nutrient quantities or GI."""

    aliases: ClassVar[dict[str, set[str]]] = {
        "高蛋白": {"高蛋白", "补充蛋白质", "增肌", "HIGH_PROTEIN"},
        "低脂": {"低脂", "减脂", "减重", "控制体重", "体重管理", "LOW_FAT", "FAT_LOSS"},
        "低GI": {"低GI", "低gi", "低糖", "控糖", "控制血糖", "血糖管理", "LOW_GI"},
        "低盐": {"低盐", "低钠", "降压", "降血压", "LOW_SODIUM"},
    }
    fat_terms = ("五花肉", "肥肉", "肥牛", "猪油", "黄油", "奶油", "淡奶油", "奶酪", "芝士", "培根", "猪蹄", "鹅肝")
    fry_terms = ("油炸", "炸制", "炸至", "炸熟", "复炸", "油条", "酥肉", "油锅")
    sugar_terms = ("糖浆", "蜂蜜", "炼乳", "白砂糖", "细砂糖", "冰糖", "白糖", "红糖", "果酱")
    salt_terms = ("咸肉", "腊肉", "培根", "火腿", "香肠", "咸菜", "榨菜", "泡菜", "咸蛋", "腌肉", "叉烧")
    coarse_terms = ("燕麦", "糙米", "荞麦", "全麦", "藜麦", "杂粮", "黑米", "黄豆", "红豆", "鹰嘴豆")
    food_group_choices: ClassVar[dict[str, tuple[str, ...]]] = {
        "全谷杂豆": coarse_terms, "全谷物": coarse_terms[:7], "全谷": coarse_terms[:7],
        "杂粮": coarse_terms[:7], "粗粮": coarse_terms[:7],
        "杂豆": ("黄豆", "红豆", "黑豆", "绿豆", "鹰嘴豆", "芸豆", "蚕豆"),
        "豆类": ("黄豆", "红豆", "黑豆", "绿豆", "鹰嘴豆", "芸豆", "蚕豆"),
    }

    def __init__(self, nutrition=None) -> None:
        self.nutrition = nutrition or EvaluationNutritionEvaluator()
        self._evidence_cache: dict[str, dict[str, Any]] = {}

    def goals(self, profile: dict[str, Any], state: ConversationState) -> set[str]:
        values = set(map(str, profile.get("健康需求", []))) | state.health_goals
        result = {key for key, aliases in self.aliases.items() if values & aliases}
        populations = set(map(str, profile.get("特殊人群", [])))
        if populations & {"高血糖", "糖尿病"}:
            result.add("低GI")
        if "高血压" in populations:
            result.add("低盐")
        if "FAT_LOSS" in state.style_preferences:
            result.add("低脂")
        return result

    def evidence(self, recipe: Recipe) -> dict[str, Any]:
        if recipe.recipe_id in self._evidence_cache:
            return self._evidence_cache[recipe.recipe_id]
        ingredients = recipe.ingredients_raw
        steps = recipe.steps_raw or ""
        fat = [term for term in self.fat_terms if term in ingredients or term in recipe.name]
        fried = [term for term in self.fry_terms if term in recipe.name or term in steps]
        sugar = [term for term in self.sugar_terms if term in ingredients]
        salt = [term for term in self.salt_terms if term in ingredients or term in recipe.name]
        classified = self.nutrition.classify_recipe(recipe)
        coarse = [term for term in self.coarse_terms if term in ingredients]
        result = {"categories": sorted(classified), "category_evidence": classified,
                "protein_sources": classified.get("PROTEIN", []), "high_fat_evidence": fat + fried,
                "added_sugar_evidence": sugar, "salty_processed_evidence": salt,
                "wholegrain_or_legume_evidence": coarse}
        self._evidence_cache[recipe.recipe_id] = result
        return result

    def violations(self, recipe: Recipe, goals: set[str]) -> list[str]:
        evidence = self.evidence(recipe)
        results: list[str] = []
        if "低脂" in goals and evidence["high_fat_evidence"]:
            results.append("低脂：发现明显高脂食材或油炸做法")
        if "低GI" in goals:
            if evidence["added_sugar_evidence"]:
                results.append("控糖：含添加糖，缺少可验证份量")
            # This is an ingredient pattern, NOT a claimed measured GI value.
            if "STAPLE" in evidence["categories"] and not evidence["wholegrain_or_legume_evidence"]:
                results.append("低GI倾向：主食缺少全谷杂豆证据")
        if "低盐" in goals and evidence["salty_processed_evidence"]:
            results.append("低盐：含明显高盐加工食材")
        return results


class EvaluationMenuValidator(CurrentMenuValidator):
    """Same profile safety checks with competition-specific qualitative diet rules."""

    def __init__(self, recommender: Any, ontology: Any, diet=None) -> None:
        super().__init__(recommender, ontology)
        self.diet = diet or QualitativeDietPolicy()

    def validate(self, menu: list[Recipe], profile: dict[str, Any], state: ConversationState):
        # Validation is read-only. Do not deep-copy full menu/history for each of
        # the 2000 candidates; copy only the fields whose evaluation view changes.
        safe_state = copy.copy(state)
        safe_state.style_preferences = set(state.style_preferences)
        # Official data has no duration column. Inferred minutes cannot veto dishes.
        safe_state.max_dish_time_minutes = safe_state.max_total_time_minutes = safe_state.time_limit = None
        safe_state.style_preferences.discard("LOW_COMPLEXITY")
        result = super().validate(menu, profile, safe_state)
        goals = self.diet.goals(profile, state)
        for recipe, item in zip(menu, result.dish_results):
            item.evidence["qualitative_diet"] = self.diet.evidence(recipe)
            if "肥肉" in state.excluded_ingredients and any(term in recipe.ingredients_raw
                for term in ("肥肉", "肥牛", "五花肉", "猪油", "牛油")):
                item.violations.append(ConstraintViolation(type="INGREDIENT_CATEGORY", expected="不含肥肉类",
                    actual=recipe.name, reason="肥肉类别包含五花肉、肥牛及动物脂肪"))
            for reason in self.diet.violations(recipe, goals):
                item.violations.append(ConstraintViolation(
                    type="QUALITATIVE_DIET", expected="、".join(sorted(goals)), actual=recipe.name, reason=reason,
                ))
            excluded_methods = {record["target"] for record in state.active_constraints
                                if record.get("target_type") == "COOKING_METHOD" and record.get("type") == "EXCLUDE"}
            if "炸" in excluded_methods and any(term in (recipe.steps_raw or "") or term in recipe.name
                                                 for term in self.diet.fry_terms):
                item.violations.append(ConstraintViolation(type="COOKING_METHOD", expected="不油炸",
                    actual=recipe.name, reason="实际步骤含油炸做法"))
            if any(method != "炸" and (method in recipe.cooking_methods or method in recipe.name)
                   for method in excluded_methods):
                item.violations.append(ConstraintViolation(type="COOKING_METHOD", expected="排除指定烹饪方式",
                    actual=recipe.name, reason="菜谱做法命中排除项"))
            item.passed = not item.violations
        result.invalid_recipe_ids = [item.recipe_id for item in result.dish_results if not item.passed]
        result.passed = not result.invalid_recipe_ids
        return result
