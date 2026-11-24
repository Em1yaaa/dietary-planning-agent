from __future__ import annotations

from typing import Any, ClassVar

from pydantic import BaseModel, Field

from app.conversation import ConversationState
from app.conversation.dish_groups import recipe_matches_dish_group
from app.conversation.models import ConstraintKind, ConstraintRecord, constraint_int_value
from app.conversation.nutrition import QualitativeNutritionEvaluator
from app.conversation.ontology import FoodCategoryOntology, count_target_matches
from app.core import AllergenValidator, Recipe
from app.optimization import SharedIngredientOptimizer
from app.recommendation import RecommendationEligibilityPolicy, SingleMealRecommendationService


class ConstraintViolation(BaseModel):
    type: str
    expected: str | int
    actual: str | int
    reason: str


class DishValidationResult(BaseModel):
    recipe_id: str
    recipe_name: str
    passed: bool
    violations: list[ConstraintViolation] = Field(default_factory=list)
    evidence: dict[str, Any] = Field(default_factory=dict)


class MenuValidationResult(BaseModel):
    passed: bool
    dish_results: list[DishValidationResult]
    invalid_recipe_ids: list[str]


class SweetnessConstraintEvaluator:
    strong_labels: ClassVar[set[str]] = {"甜", "甜品", "甜点", "糖水"}
    strong_ingredients: ClassVar[tuple[str, ...]] = ("白砂糖", "细砂糖", "红糖", "冰糖", "蜂蜜", "炼乳", "糖浆", "果酱")

    def evaluate(self, recipe: Recipe) -> tuple[bool, dict[str, Any]]:
        labels = set(recipe.taste_tags) | {x for values in recipe.tags.values() for x in values}
        label_hits = sorted(labels & self.strong_labels)
        ingredient_hits = sorted({term for term in self.strong_ingredients if term in recipe.ingredients_raw})
        too_sweet = bool(label_hits) or len(ingredient_hits) >= 2 or any(x in labels for x in ("甜品", "糖水"))
        return not too_sweet, {"sweetness_passed": not too_sweet, "sweet_labels": label_hits,
                               "sweet_ingredients": ingredient_hits, "source": "RECIPE_DATA"}


class SpicyConstraintEvaluator:
    spicy_labels: ClassVar[set[str]] = {"辣", "麻辣", "香辣", "酸辣", "中辣", "重辣"}
    spicy_ingredients: ClassVar[tuple[str, ...]] = ("辣椒", "干辣椒", "朝天椒", "小米椒", "泡椒", "剁椒", "辣椒油", "辣椒酱", "辣椒粉", "七星椒", "二荆条")
    non_spicy_peppers: ClassVar[tuple[str, ...]] = ("彩椒", "甜椒", "青甜椒")

    def evaluate(self, recipe: Recipe) -> tuple[bool, dict[str, Any]]:
        labels = set(recipe.taste_tags) | {x for values in recipe.tags.values() for x in values}
        label_hits = sorted(labels & self.spicy_labels)
        raw = recipe.ingredients_raw
        spicy_raw = raw
        for non_spicy in self.non_spicy_peppers:
            spicy_raw = spicy_raw.replace(non_spicy, "")
        ingredient_hits = sorted({term for term in self.spicy_ingredients if term in spicy_raw})
        spicy = bool(label_hits or ingredient_hits)
        return not spicy, {"spicy": spicy, "spicy_labels": label_hits, "spicy_ingredients": ingredient_hits,
                           "source": "RECIPE_DATA"}


class TimeConstraintEvaluator:
    def evaluate(self, recipe: Recipe, maximum: int, tolerance: int = 2) -> tuple[bool, dict[str, Any]]:
        passed = recipe.estimated_cooking_time <= maximum + tolerance
        return passed, {"time_minutes": recipe.estimated_cooking_time, "time_limit": maximum,
                        "time_tolerance": tolerance, "time_passed": passed,
                        "confidence": recipe.cooking_time_confidence, "source": "COOKING_TIME_ESTIMATOR"}


class CurrentMenuValidator:
    def __init__(self, recommender: SingleMealRecommendationService,
                 ontology: FoodCategoryOntology | None = None) -> None:
        self.recommender = recommender
        self.ontology = ontology or FoodCategoryOntology()
        self.sweetness = SweetnessConstraintEvaluator()
        self.spicy = SpicyConstraintEvaluator()
        self.time = TimeConstraintEvaluator()

    def validate(self, menu: list[Recipe], profile: dict[str, Any], state: ConversationState) -> MenuValidationResult:
        allergens = [str(x) for x in profile.get("过敏食材", [])]
        low_sodium = "高血压" in profile.get("特殊人群", []) or "降压" in profile.get("健康需求", [])
        results = [self._validate_recipe(recipe, allergens, state, low_sodium) for recipe in menu]
        invalid = [x.recipe_id for x in results if not x.passed]
        return MenuValidationResult(passed=not invalid, dish_results=results, invalid_recipe_ids=invalid)

    def supports_style(self, recipe: Recipe, style: str) -> bool:
        evidence_terms = {
            "HOME_STYLE": ("家常", "家常菜"),
            "LIGHT_FRESH": ("清淡", "清爽", "凉拌", "白灼", "清蒸"),
            "LIGHT": ("清淡", "清爽", "白灼", "清蒸", "蒸", "炖"),
            "BLOOD_QI_SUPPORT": ("红枣", "红豆", "牛肉", "瘦肉", "猪肝", "菠菜", "木耳", "当归", "枸杞"),
            "FAT_LOSS": ("减脂", "清蒸", "白灼", "鸡胸", "蔬菜", "低脂"),
            "WARM_STOMACH": ("粥", "汤", "羹", "炖", "养胃"),
            "HOT_SERVING": ("蒸", "煮", "炖", "焖", "煲", "热"),
            "PRESENTABLE": ("宴请", "家宴", "节日", "宴客", "聚会"),
            "SOFT_TEXTURE": ("蒸", "炖", "煮", "粥", "羹", "软", "烂"),
        }
        terms = evidence_terms.get(style)
        return True if terms is None else any(term in recipe.document for term in terms)

    def _validate_recipe(self, recipe: Recipe, allergens: list[str], state: ConversationState,
                         low_sodium: bool = False) -> DishValidationResult:
        violations: list[ConstraintViolation] = []
        evidence: dict[str, Any] = {}
        allergen_hits = AllergenValidator.validate(recipe, allergens)
        if allergen_hits:
            violations.append(ConstraintViolation(type="ALLERGEN", expected="不含过敏原", actual="、".join(allergen_hits), reason="用户档案安全约束"))
        excluded = [x for x in state.excluded_ingredients if self.recommender._has_ingredient(recipe, x)]
        if excluded:
            violations.append(ConstraintViolation(type="EXCLUDE_INGREDIENT", expected="不含" + "、".join(excluded), actual="包含", reason="会话忌口"))
        excluded_categories = [
            category for category in state.excluded_categories
            if self.ontology.matches(recipe, category)
        ]
        if excluded_categories:
            evidence["excluded_category_evidence"] = [
                self.ontology.evidence(recipe, category) for category in excluded_categories
            ]
            violations.append(ConstraintViolation(
                type="EXCLUDE_CATEGORY",
                expected="不含" + "、".join(self.ontology.label(value) for value in excluded_categories),
                actual=recipe.name,
                reason="会话食品类别排除约束",
            ))
        if state.ingredient_policy == "ONLY_AVAILABLE" and state.available_ingredients:
            disallowed = self._disallowed_core_ingredients(recipe, state.available_ingredients)
            evidence["disallowed_core_ingredients"] = disallowed
            if disallowed:
                violations.append(ConstraintViolation(
                    type="ONLY_AVAILABLE_INGREDIENTS", expected="核心食材仅限" + "、".join(state.available_ingredients),
                    actual="、".join(disallowed), reason="用户明确表示只能使用现有食材",
                ))
        if "PACKABLE" in state.style_preferences and RecommendationEligibilityPolicy.is_liquid_or_beverage(recipe):
            violations.append(ConstraintViolation(type="PACKABLE", expected="适合携带的固体菜品",
                                                  actual=recipe.name, reason="汤羹或饮品不适合作为带饭菜品"))
        if low_sodium and any(term in recipe.name for term in (
            "腊", "咸", "盐水", "香肠", "泡菜", "榨菜", "酱肉", "麻辣香锅", "火锅", "腌制",
        )):
            violations.append(ConstraintViolation(type="LOW_SODIUM", expected="避免明显高盐加工食材",
                                                  actual=recipe.name, reason="用户档案包含高血压或降压需求"))
        if "LOW_COMPLEXITY" in state.style_preferences and recipe.estimated_cooking_time > 30:
            violations.append(ConstraintViolation(type="LOW_COMPLEXITY", expected="单道30分钟内",
                                                  actual=recipe.estimated_cooking_time, reason="用户要求操作简单省时"))
        if "HOT_SERVING" in state.style_preferences and any(term in recipe.name for term in ("冰", "冷", "凉拌", "凉粉")):
            violations.append(ConstraintViolation(type="HOT_SERVING", expected="温热食物",
                                                  actual=recipe.name, reason="用户要求热乎食物"))
        if "FAT_LOSS" in state.style_preferences and any(term in recipe.name for term in ("炸", "油条", "酥肉", "五花肉")):
            violations.append(ConstraintViolation(type="FAT_LOSS", expected="避免明显油炸或高脂菜品",
                                                  actual=recipe.name, reason="当前需求包含体重管理"))
        if "LIGHT_FRESH" in state.style_preferences and any(
            term in recipe.name for term in ("炸", "五花肉", "蹄", "咸蛋黄", "红烧肉", "甜烧白")
        ):
            violations.append(ConstraintViolation(type="LIGHT_FRESH", expected="清爽少油",
                                                  actual=recipe.name, reason="胃口不佳或清爽需求"))
        if "辣" in state.excluded_tastes:
            passed, spicy_evidence = self.spicy.evaluate(recipe); evidence.update(spicy_evidence)
            if not passed: violations.append(ConstraintViolation(type="EXCLUDE_TASTE", expected="不辣", actual="辣", reason="标签或标准食材命中辣味 ontology"))
        if state.sweetness_level:
            passed, sweet_evidence = self.sweetness.evaluate(recipe); evidence.update(sweet_evidence)
            if not passed: violations.append(ConstraintViolation(type="SWEETNESS", expected="不过甜", actual="明显甜", reason="甜味标签或高可信甜味食材"))
        if state.max_dish_time_minutes is not None:
            passed, time_evidence = self.time.evaluate(recipe, state.max_dish_time_minutes, state.time_tolerance_minutes)
            evidence.update(time_evidence)
            if not passed: violations.append(ConstraintViolation(type="MAX_DISH_TIME", expected=state.max_dish_time_minutes,
                                                                  actual=recipe.estimated_cooking_time, reason="单菜制作时间超限"))
        if state.meal_type and recipe.meal_tags and state.meal_type not in recipe.meal_tags:
            violations.append(ConstraintViolation(type="MEAL_TYPE", expected=state.meal_type,
                                                  actual="、".join(recipe.meal_tags), reason="菜谱餐次标签与当前场景不匹配"))
        evidence.setdefault("spicy", False)
        evidence.setdefault("sweetness_passed", True)
        evidence.setdefault("time_minutes", recipe.estimated_cooking_time)
        evidence.setdefault("time_passed", True)
        return DishValidationResult(recipe_id=recipe.recipe_id, recipe_name=recipe.name,
                                    passed=not violations, violations=violations, evidence=evidence)

    @staticmethod
    def _disallowed_core_ingredients(recipe: Recipe, allowed: list[str]) -> list[str]:
        pantry_terms = (
            "水", "纯净水", "清水", "温水", "开水", "温开水", "冷水", "食用油", "植物油", "橄榄油", "油", "盐", "糖", "白糖", "细砂糖",
            "白砂糖", "冰糖", "淀粉", "玉米淀粉", "生粉", "生抽", "老抽", "酱油", "醋", "料酒", "蚝油",
            "葱", "小葱", "大葱", "葱花", "葱白", "葱绿", "姜", "姜片", "姜末", "蒜", "大蒜", "蒜末", "蒜蓉",
            "胡椒", "胡椒粉", "黑胡椒", "黑胡椒粉", "白胡椒", "白胡椒粉", "花椒", "花椒粉",
            "辣椒", "辣椒粉", "干辣椒", "鸡精", "味精", "鸡粉", "酵母", "泡打粉",
            "豆瓣酱", "番茄酱", "甜面酱", "芝麻", "香油", "香菜", "高汤", "清汤",
        )
        aliases = {
            "番茄": ("番茄", "西红柿", "蕃茄"), "鸡蛋": ("鸡蛋", "蛋液", "全蛋", "蛋黄", "蛋白"),
            "土豆": ("土豆", "马铃薯"), "鱼": ("鱼",), "鸡翅": ("鸡翅",), "虾": ("虾",),
        }
        result: list[str] = []

        def is_pantry(name: str) -> bool:
            for term in pantry_terms:
                if name == term:
                    return True
                if not name.startswith(term):
                    continue
                suffix = name[len(term):]
                if (not suffix or suffix.startswith(("适量", "少许", "若干", "约", "各", "半", "一", "二", "两", "三", "四", "五"))
                        or suffix[:1].isdigit()):
                    return True
            return False

        for ingredient in recipe.ingredients:
            name = (ingredient.canonical_name or ingredient.raw_name or "").strip()
            if not name or is_pantry(name):
                continue
            if any(any(alias in name for alias in aliases.get(target, (target,))) for target in allowed):
                continue
            result.append(name)
        return list(dict.fromkeys(result))


class FinalConstraintValidator:
    def __init__(self, current: CurrentMenuValidator) -> None:
        self.current = current
        self.nutrition = QualitativeNutritionEvaluator()

    def validate(self, menu: list[Recipe], profile: dict[str, Any], state: ConversationState) -> dict[str, Any]:
        result = self.current.validate(menu, profile, state)
        eligibility = {recipe.recipe_id: RecommendationEligibilityPolicy.is_recommendable(recipe) for recipe in menu}
        eligibility_passed = all(eligibility.values())
        matching_ingredients = {target: any(self.current.recommender._has_ingredient(x, target) for x in menu)
                                for target in state.desired_ingredients}
        desired_passed = all(matching_ingredients.values())
        choice_results: list[dict[str, Any]] = []
        for group in state.choice_groups:
            values = [str(value) for value in group.get("values", [])]
            matches = [value for value in values if any(self.current.recommender._has_ingredient(x, value) for x in menu)]
            operator = str(group.get("operator", "ANY_OF")).upper()
            passed = bool(matches) if operator == "ANY_OF" else len(matches) == len(values)
            choice_results.append({"operator": operator, "values": values, "matches": matches, "passed": passed})
        choices_passed = all(item["passed"] for item in choice_results)
        available_matches = {
            target: any(self.current.recommender._has_ingredient(recipe, target) for recipe in menu)
            for target in state.available_ingredients
        }
        available_coverage_passed = (
            state.ingredient_policy != "ONLY_AVAILABLE" or all(available_matches.values())
        )
        total_estimate = max((x.estimated_cooking_time for x in menu), default=0) + max(0, len(menu) - 1) * 3
        total_passed = state.max_total_time_minutes is None or total_estimate <= state.max_total_time_minutes
        blueprint_result = self._validate_blueprint(menu, state.menu_blueprint)
        dish_group_results: list[dict[str, Any]] = [{
            "group": group,
            "expected": expected,
            "actual": sum(recipe_matches_dish_group(recipe, group) for recipe in menu),
        } for group, expected in sorted(state.dish_group_counts.items())]
        for item in dish_group_results:
            item["passed"] = int(item["actual"]) <= int(item["expected"])
        dish_group_counts_passed = all(item["passed"] for item in dish_group_results)
        count_constraint_results: list[dict[str, Any]] = []
        for raw in state.count_constraints:
            record = ConstraintRecord.model_validate(raw)
            actual = sum(count_target_matches(
                recipe, record.target_type.value, record.target, self.current.ontology,
            ) for recipe in menu)
            expected = constraint_int_value(record.value)
            if record.type == ConstraintKind.MAX_COUNT:
                passed_count = actual <= expected
            elif record.type == ConstraintKind.MIN_COUNT:
                passed_count = actual >= expected
            else:
                passed_count = actual == expected
            count_constraint_results.append({
                "constraint_id": record.constraint_id,
                "type": record.type.value,
                "target_type": record.target_type.value,
                "target": record.target,
                "label": record.label,
                "expected": expected,
                "actual": actual,
                "passed": passed_count,
            })
        count_constraints_passed = all(item["passed"] for item in count_constraint_results)
        dish_count_passed = state.dish_count is None or len(menu) == state.dish_count
        member_result = self._validate_members(menu, state)
        meal_components = {
            recipe.recipe_id: not (
                RecommendationEligibilityPolicy.is_beverage(recipe)
                or RecommendationEligibilityPolicy.is_dessert(recipe)
            )
            for recipe in menu
        }
        meal_components_passed = all(meal_components.values())
        nutrition_result = self.nutrition.evaluate(menu, state.health_goals)
        nutrition_required = len(menu) >= 3 and not (
            state.menu_blueprint.get("NOODLE") == 1 and state.menu_blueprint.get("SIDE_DISH") == 1
        )
        nutrition_passed = not nutrition_required or bool(nutrition_result["balanced"])
        style_checks = {
            style: any(self.current.supports_style(recipe, style) for recipe in menu)
            for style in state.style_preferences
            if style in {
                "HOME_STYLE", "LIGHT_FRESH", "LIGHT", "BLOOD_QI_SUPPORT", "FAT_LOSS",
                "WARM_STOMACH", "HOT_SERVING", "PRESENTABLE", "SOFT_TEXTURE",
            }
        }
        styles_passed = all(style_checks.values())
        ingredient_reuse = SharedIngredientOptimizer.reuse_coverage(menu)
        reuse_required = "SHARED_INGREDIENTS" in state.style_preferences
        reuse_passed = not reuse_required or ingredient_reuse["coverage"] >= .60
        passed = (result.passed and eligibility_passed and desired_passed and choices_passed and total_passed
                  and available_coverage_passed and blueprint_result["passed"] and dish_group_counts_passed
                  and count_constraints_passed
                  and dish_count_passed
                  and member_result["passed"] and meal_components_passed and nutrition_passed)
        failure_reasons: list[str] = []
        if not result.passed: failure_reasons.append("菜品级硬约束")
        if not eligibility_passed: failure_reasons.append("非完整成品菜")
        if not desired_passed: failure_reasons.append("指定食材")
        if not choices_passed: failure_reasons.append("备选主菜")
        if not available_coverage_passed: failure_reasons.append("现有食材覆盖")
        if not total_passed: failure_reasons.append("整体时间限制")
        if not blueprint_result["passed"]: failure_reasons.append("菜单结构")
        if not dish_group_counts_passed: failure_reasons.append("同类菜数量")
        if not count_constraints_passed: failure_reasons.append("数量约束")
        if not dish_count_passed: failure_reasons.append("菜品数量")
        if not member_result["passed"]: failure_reasons.append("成员口味覆盖")
        if not meal_components_passed: failure_reasons.append("饮品或甜点不能替代正餐菜品")
        if not nutrition_passed: failure_reasons.append("主食蛋白质蔬菜结构")
        if not styles_passed: failure_reasons.append("场景风格证据")
        # 食材复用是"最好能共用"的偏好，不是安全红线：达不到就如实说明，
        # 不能因为一句"别做两套"就把整桌菜退回去让用户重说一遍。
        suggestions: list[str] = []
        # 场景风格（家常、清淡、暖胃…）是口味偏好，不是安全红线：
        # 早餐只有三个位置，硬要求每一条风格都有菜可举证，整份三日计划都会配不出来。
        if not styles_passed:
            suggestions.append("这桌菜整体风格还可以再贴一点，想更准可以点名一道想吃的菜")
        if reuse_required and not reuse_passed:
            suggestions.append(
                f"当前{len(menu)}道菜里有{ingredient_reuse['covered_dishes']}道共用主料，"
                "想更省事可以再指定一两样主料让我按它配菜")
        return {"all_passed": passed,
                "dish_results": [x.model_dump(mode="json") for x in result.dish_results],
                "invalid_recipe_ids": result.invalid_recipe_ids, "desired_ingredients": matching_ingredients,
                "recommendation_eligibility": eligibility, "recommendation_eligibility_passed": eligibility_passed,
                "choice_groups": choice_results, "menu_blueprint": blueprint_result,
                "dish_group_counts": dish_group_results,
                "dish_group_counts_passed": dish_group_counts_passed,
                "count_constraints": count_constraint_results,
                "count_constraints_passed": count_constraints_passed,
                "available_ingredients_used": available_matches,
                "available_ingredients_coverage_passed": available_coverage_passed,
                "dish_count_passed": dish_count_passed, "member_constraints": member_result,
                "meal_components": meal_components, "meal_components_passed": meal_components_passed,
                "nutrition_structure": nutrition_result, "nutrition_structure_passed": nutrition_passed,
                "style_checks": style_checks, "style_checks_passed": styles_passed,
                "ingredient_reuse": ingredient_reuse, "ingredient_reuse_passed": reuse_passed,
                "suggestions": suggestions,
                "estimated_total_minutes": total_estimate, "max_total_time_minutes": state.max_total_time_minutes,
                "total_time_passed": total_passed,
                "failure_reasons": failure_reasons,
                "total_time_method": "max(single_dish_minutes) + 3 minutes per additional dish (parallel cooking estimate)"}

    def _validate_blueprint(self, menu: list[Recipe], blueprint: dict[str, int]) -> dict[str, Any]:
        if not blueprint:
            return {"passed": True, "expected": {}, "actual": {}}
        soup_count = sum(RecommendationEligibilityPolicy.is_soup(recipe) for recipe in menu)
        noodle_count = sum(RecommendationEligibilityPolicy.is_noodle(recipe) for recipe in menu)
        side_count = sum(
            RecommendationEligibilityPolicy.is_side_dish(recipe)
            and "VEGETABLE" in self.nutrition.categories(recipe)
            and "PROTEIN" not in self.nutrition.categories(recipe)
            for recipe in menu
        )
        actual = {"SOUP": soup_count, "NON_SOUP": len(menu) - soup_count,
                  "NOODLE": noodle_count, "SIDE_DISH": side_count}
        passed = all(actual.get(role) == expected for role, expected in blueprint.items())
        return {"passed": passed, "expected": dict(blueprint), "actual": actual}

    def _validate_members(self, menu: list[Recipe], state: ConversationState) -> dict[str, Any]:
        spicy_flags = [not self.current.spicy.evaluate(recipe)[0] for recipe in menu]
        checks = {
            "spicy_option": "MEMBER_SPICY" not in state.member_constraints or any(spicy_flags),
            "non_spicy_option": "MEMBER_NO_SPICY" not in state.member_constraints or any(not x for x in spicy_flags),
        }
        if any(context.get("exclude_tastes") for context in state.participant_contexts):
            checks["restricted_member_option"] = any(not x for x in spicy_flags)
        if any("SOFT_TEXTURE" in context.get("styles", []) for context in state.participant_contexts):
            checks["soft_option"] = any(any(term in recipe.document for term in ("蒸", "炖", "煮", "粥", "羹", "软"))
                                        for recipe in menu)
        return {"passed": all(checks.values()), "checks": checks}
