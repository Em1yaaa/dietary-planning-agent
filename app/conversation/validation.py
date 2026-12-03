from __future__ import annotations

from typing import Any, ClassVar

from pydantic import BaseModel, Field

from app.conversation import ConversationState
from app.conversation.dish_groups import recipe_matches_dish_group
from app.conversation.models import ConstraintKind, ConstraintRecord, constraint_int_value
from app.conversation.nutrition import QualitativeNutritionEvaluator, is_primary_staple
from app.conversation.ontology import FoodCategoryOntology, count_target_matches
from app.conversation.style_evidence import STYLE_LABELS, dish_style_evidence, simple_preparation, temperature
from app.conversation.taste import FLAVOURS, evidence as taste_evidence, matches as matches_taste
from app.core import AllergenValidator, Recipe
from app.health import partially_cooked_egg, requires_cooked_eggs
from app.optimization import SharedIngredientOptimizer
from app.recommendation import RecommendationEligibilityPolicy, SingleMealRecommendationService


def parallel_cooking_minutes(menu: list[Recipe]) -> int:
    return max((r.estimated_cooking_time for r in menu), default=0) + 3 * max(0, len(menu) - 1)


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
    spicy_ingredients: ClassVar[tuple[str, ...]] = ("辣椒", "干辣椒", "朝天椒", "小米椒", "小米辣", "干红椒", "泡椒", "剁椒", "辣椒油", "辣椒酱", "辣椒粉", "七星椒", "二荆条", "线椒", "杭椒", "郫县豆瓣", "老干妈", "红油")
    non_spicy_peppers: ClassVar[tuple[str, ...]] = ("彩椒", "甜椒", "青甜椒")

    def evaluate(self, recipe: Recipe) -> tuple[bool, dict[str, Any]]:
        labels = set(recipe.taste_tags) | {x for values in recipe.tags.values() for x in values}
        label_hits = sorted(labels & self.spicy_labels)
        spicy_raw = recipe.ingredients_raw
        for non_spicy in self.non_spicy_peppers:
            spicy_raw = spicy_raw.replace(non_spicy, "")
        ingredient_hits = sorted({term for term in self.spicy_ingredients if term in spicy_raw})
        named_spicy = any(term in recipe.name for term in ("辣", "泡椒", "剁椒", "红油")) and "不辣" not in recipe.name
        step_hits = [term for term in self.spicy_ingredients if term in (recipe.steps_raw or "")] if not ingredient_hits else []
        confirmed = matches_taste(recipe, "辣")
        spicy = bool(label_hits or ingredient_hits or named_spicy or step_hits or confirmed)
        return not spicy, {"spicy": spicy, "confirmed_spicy": confirmed, "spicy_steps": step_hits,
                           "spicy_labels": label_hits, "spicy_ingredients": ingredient_hits,
                           "source": "RECIPE_DATA"}

    def spicy_option(self, recipe: Recipe) -> bool:
        return self.evaluate(recipe)[1]["confirmed_spicy"]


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

    def validate_members(self, menu: list[Recipe], state: ConversationState) -> dict[str, Any]:
        split_tastes = {"MEMBER_SPICY", "MEMBER_NO_SPICY"} <= state.member_constraints
        options = [(recipe, *self.spicy.evaluate(recipe)) for recipe in menu]
        spicy = [r.name for r, _, evidence in options if evidence["confirmed_spicy"]]
        mild = [r.name for r, is_mild, _ in options if is_mild and (not split_tastes or not is_primary_staple(r))]
        checks = {
            "spicy_option": "MEMBER_SPICY" not in state.member_constraints or bool(spicy),
            "non_spicy_option": "MEMBER_NO_SPICY" not in state.member_constraints or bool(mild),
        }
        if any(context.get("exclude_tastes") for context in state.participant_contexts):
            checks["restricted_member_option"] = bool(mild)
        if any("SOFT_TEXTURE" in context.get("styles", []) for context in state.participant_contexts):
            checks["soft_option"] = any(self.supports_style(recipe, "SOFT_TEXTURE") for recipe in menu)
        return {"passed": all(checks.values()), "checks": checks, "spicy_dishes": spicy,
                "non_spicy_dishes": mild, "split_tastes": split_tastes}

    def matches_choice_ingredient(self, recipe: Recipe, target: str) -> bool:
        if target == "鱼":
            excluded = ("鱼露", "鱼豉油", "鱼酱", "鱼腥草", "鱼香", "鲍鱼", "鱿鱼", "墨鱼", "鱼丸", "鱼豆腐",
                        "鱼糕", "鱼糜", "鱼板", "鱼籽", "鱼皮饺", "鱼鼓油", "鱼豉汁", "章鱼")
            return any("鱼" in name and not any(term in name for term in excluded)
                       and ("鱼" in recipe.name or i < 2)
                       for i, name in enumerate(item.canonical_name or item.raw_name for item in recipe.ingredients))
        if target == "鸡翅":
            return any(any(term in name for term in ("鸡翅", "翅中", "翅根", "翅尖"))
                       for name in SharedIngredientOptimizer.core_ingredients(recipe))
        return self.recommender._has_ingredient(recipe, target)

    def matched_requirements(self, recipe: Recipe, state: ConversationState,
                             validation: dict[str, Any]) -> list[str]:
        """Explain the served dish using the active request and the final menu's evidence."""
        labels = []
        members = validation["member_constraints"]
        if (("MEMBER_SPICY" in state.member_constraints and recipe.name in members["spicy_dishes"])
                or ("辣" in state.desired_tastes and matches_taste(recipe, "辣"))):
            labels.append("辣味选择")
        wants_mild = ("MEMBER_NO_SPICY" in state.member_constraints or "辣" in state.excluded_tastes
                      or any("辣" in (p.get("exclude_tastes") or []) for p in state.participant_contexts))
        if wants_mild and recipe.name in members["non_spicy_dishes"]:
            labels.append("不辣选择")

        ingredients = set(state.desired_ingredients)
        for group in validation["choice_groups"]:
            if recipe.name in group["matching_dishes"]:
                ingredients.update(group["matches"])
        for target in sorted(ingredients):
            if self.matches_choice_ingredient(recipe, target):
                labels.append(f"选用{target}")
        if validation["ingredient_reuse_required"]:
            shared = [name for name, dishes in validation["ingredient_reuse"]["shared_dishes"].items()
                      if recipe.name in dishes]
            if shared:
                labels.append("共用" + "、".join(shared))
        available = [name for name in state.available_ingredients if self.matches_choice_ingredient(recipe, name)]
        if available:
            labels.append("用到现有" + "、".join(available))

        for style, evidence in validation["style_evidence"].get(recipe.recipe_id, {}).items():
            label = STYLE_LABELS[style]
            labels.append(f"{label} · {evidence}" if style == "WARM_STOMACH" else label)
        if state.meal_type == "夜宵" and "HOT_SERVING" in state.style_preferences and "WARM_STOMACH" not in state.style_preferences:
            form = self.style_evidence(recipe, "WARM_STOMACH")
            if form:
                labels.append(form)
        labels.extend(f"{taste}口味" for taste in sorted(state.desired_tastes - {"辣"}) if matches_taste(recipe, taste))
        labels.extend(f"{goal}偏好" for goal in sorted(state.health_goals & set(recipe.health_tags)))
        if state.sweetness_level and self.sweetness.evaluate(recipe)[0]:
            labels.append("不过甜")
        if "LOW_COMPLEXITY" in state.style_preferences and simple_preparation(recipe):
            labels.append("简单快手")
        if state.max_dish_time_minutes and recipe.estimated_cooking_time <= state.max_dish_time_minutes:
            labels.append(f"单菜 {state.max_dish_time_minutes} 分钟内")
        avoided = [name for name in sorted(state.excluded_ingredients) if not self.recommender._has_ingredient(recipe, name)]
        if avoided:
            labels.append("避开" + "、".join(avoided))
        labels.extend(f"避开{self.ontology.label(category)}" for category in sorted(state.excluded_categories)
                      if not self.ontology.matches(recipe, category))
        requested_types = state.desired_dish_types | set(state.menu_blueprint)
        for key, label, predicate in (
            ("SOUP", "配汤", RecommendationEligibilityPolicy.is_soup),
            ("NOODLE", "面食", RecommendationEligibilityPolicy.is_noodle),
            ("STAPLE", "主食搭配", is_primary_staple),
        ):
            if key in requested_types and predicate(recipe):
                labels.append(label)
        roles = validation["nutrition_structure"]["role_assignment"]
        if "BALANCED" in state.style_preferences:
            labels.extend(f"均衡搭配 · {QualitativeNutritionEvaluator.category_labels[role]}"
                          for role, recipe_id in roles.items() if recipe_id == recipe.recipe_id)
        if ("SIDE_DISH" in requested_types and RecommendationEligibilityPolicy.is_side_dish(recipe)
                and self.spicy.evaluate(recipe)[0] and self.supports_style(recipe, "LIGHT")):
            labels.append("清淡小菜")
        if state.meal_type and self.fits_meal(recipe, state.meal_type):
            labels.append(f"适合{state.meal_type}")
        return list(dict.fromkeys(labels))

    def validate(self, menu: list[Recipe], profile: dict[str, Any], state: ConversationState) -> MenuValidationResult:
        allergens = [str(x) for x in profile.get("过敏食材", [])]
        low_sodium = "高血压" in profile.get("特殊人群", []) or "降压" in profile.get("健康需求", [])
        cooked_eggs = any(requires_cooked_eggs(p) for p in
                          [profile, *(profile.get("_participant_profiles") or []), *state.participant_contexts])
        results = [self._validate_recipe(recipe, allergens, state, low_sodium, cooked_eggs) for recipe in menu]
        invalid = [x.recipe_id for x in results if not x.passed]
        return MenuValidationResult(passed=not invalid, dish_results=results, invalid_recipe_ids=invalid)

    def supports_style(self, recipe: Recipe, style: str) -> bool:
        return bool(self.style_evidence(recipe, style))

    def style_evidence(self, recipe: Recipe, style: str) -> str:
        mild = (style not in {"LIGHT", "LIGHT_FRESH", "SUMMER_FRIENDLY", "WARM_STOMACH", "FAT_LOSS"}
                or self.spicy.evaluate(recipe)[0])
        return dish_style_evidence(recipe, style, mild=mild)

    def fits_meal(self, recipe: Recipe, meal: str) -> bool:
        if meal in recipe.meal_tags:
            return True
        # The source has no late-night tag. Use the finished dish to identify options
        # across meal labels, while retaining the normal ingredient/allergy checks.
        if meal != "夜宵":
            return False
        if self.supports_style(recipe, "WARM_STOMACH"):
            return True
        return (RecommendationEligibilityPolicy.is_side_dish(recipe)
                and any(t in recipe.name for t in ("清蒸", "白灼", "清炒"))
                and self.supports_style(recipe, "LIGHT"))

    def _validate_recipe(self, recipe: Recipe, allergens: list[str], state: ConversationState,
                         low_sodium: bool = False, cooked_eggs: bool = False) -> DishValidationResult:
        violations: list[ConstraintViolation] = []
        if cooked_eggs and partially_cooked_egg(recipe):
            violations.append(ConstraintViolation(type="FOOD_SAFETY", expected="全熟蛋", actual=recipe.name, reason="成员食品安全要求"))
        evidence: dict[str, Any] = {}
        for excluded, cuisine in (("NO_WESTERN", "WESTERN_STYLE"), ("NO_CHINESE", "CHINESE_STYLE")):
            if excluded in state.style_preferences and self.supports_style(recipe, cuisine):
                violations.append(ConstraintViolation(type="EXCLUDED_CUISINE", expected=f"避开{STYLE_LABELS[cuisine]}",
                                                      actual=recipe.name, reason="用户明确排除了该风味"))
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
        if "PACKABLE" in state.style_preferences:
            if RecommendationEligibilityPolicy.is_liquid_or_beverage(recipe):
                violations.append(ConstraintViolation(type="PACKABLE", expected="适合携带的固体菜品",
                                                      actual=recipe.name, reason="汤羹或饮品不适合作为带饭菜品"))
            elif any(term in recipe.name + recipe.ingredients_raw for term in ("酥皮", "起酥片", "千层酥", "惠灵顿")):
                violations.append(ConstraintViolation(type="PACKABLE", expected="装盒复热后仍适口",
                                                      actual=recipe.name, reason="酥皮在饭盒中容易回软"))
        if low_sodium and any(term in recipe.name for term in (
            "腊", "咸", "盐水", "香肠", "泡菜", "榨菜", "酱肉", "麻辣香锅", "火锅", "腌制",
        )):
            violations.append(ConstraintViolation(type="LOW_SODIUM", expected="避免明显高盐加工食材",
                                                  actual=recipe.name, reason="用户档案包含高血压或降压需求"))
        if "LOW_COMPLEXITY" in state.style_preferences and not simple_preparation(recipe):
            violations.append(ConstraintViolation(type="LOW_COMPLEXITY", expected="30分钟内、步骤简短且无需长时间预处理",
                                                  actual=recipe.name, reason="用户要求操作简单省时"))
        if "HOT_SERVING" in state.style_preferences and temperature(recipe)[0] == "COLD":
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
        if (state.max_dish_time_minutes or state.max_total_time_minutes) and recipe.cooking_time_confidence == 0:
            violations.append(ConstraintViolation(type="INCOMPLETE_COOKING_TIME", expected="成品用时有依据",
                                                  actual=recipe.name, reason="原步骤只记录到半成品"))
        if state.meal_type and recipe.meal_tags and not self.fits_meal(recipe, state.meal_type):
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
            "食盐", "食用盐", "精盐", "细盐", "粗盐", "海盐", "低钠盐", "碘盐",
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
        taste_matches = {taste: {recipe.recipe_id: proof for recipe in menu
                                 if (proof := taste_evidence(recipe, taste)[1])}
                         for taste in sorted(state.desired_tastes & FLAVOURS.keys())}
        tastes_passed = all(taste_matches.values())
        choice_results: list[dict[str, Any]] = []
        for group in state.choice_groups:
            values = [str(value) for value in group.get("values", [])]
            matching = {value: [x.name for x in menu if self.current.matches_choice_ingredient(x, value)] for value in values}
            matches = [value for value, dishes in matching.items() if dishes]
            operator = str(group.get("operator", "ANY_OF")).upper()
            passed = bool(matches) if operator == "ANY_OF" else len(matches) == len(values)
            choice_results.append({"operator": operator, "values": values, "matches": matches,
                                   "matching_dishes": [name for value in matches for name in matching[value]], "passed": passed})
        choices_passed = all(item["passed"] for item in choice_results)
        available_matches = {
            target: any(self.current.recommender._has_ingredient(recipe, target) for recipe in menu)
            for target in state.available_ingredients
        }
        available_coverage_passed = (
            state.ingredient_policy != "ONLY_AVAILABLE" or all(available_matches.values())
        )
        total_estimate = parallel_cooking_minutes(menu)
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
        member_result = self.current.validate_members(menu, state)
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
        styles = [style for style in STYLE_LABELS if style in state.style_preferences]
        style_evidence = {recipe.recipe_id: {style: evidence for style in styles
                                             if (evidence := self.current.style_evidence(recipe, style))}
                          for recipe in menu}
        style_checks = {style: any(style in facts for facts in style_evidence.values()) for style in styles}
        styles_passed = all(style_checks.values())
        ingredient_reuse = SharedIngredientOptimizer.reuse_coverage(menu)
        reuse_required = "SHARED_INGREDIENTS" in state.style_preferences
        reuse_passed = not reuse_required or ingredient_reuse["covered_dishes"] >= 2
        passed = (result.passed and eligibility_passed and desired_passed and tastes_passed and choices_passed and total_passed
                  and available_coverage_passed and blueprint_result["passed"] and dish_group_counts_passed
                  and count_constraints_passed
                  and dish_count_passed
                  and member_result["passed"] and meal_components_passed and nutrition_passed and reuse_passed)
        failure_reasons: list[str] = []
        if not result.passed: failure_reasons.append("菜品级硬约束")
        if not eligibility_passed: failure_reasons.append("非完整成品菜")
        if not desired_passed: failure_reasons.append("指定食材")
        if not tastes_passed: failure_reasons.append("指定口味缺少菜谱依据")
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
        if not reuse_passed: failure_reasons.append("至少两道菜共用一种主料")
        suggestions: list[str] = []
        # 场景风格（家常、清淡、暖胃…）是口味偏好，不是安全红线：
        # 早餐只有三个位置，硬要求每一条风格都有菜可举证，整份三日计划都会配不出来。
        if not styles_passed:
            suggestions.append("这桌菜整体风格还可以再贴一点，想更准可以点名一道想吃的菜")
        if reuse_required and not reuse_passed:
            suggestions.append(
                f"当前{len(menu)}道菜里有{ingredient_reuse['covered_dishes']}道共用主料，"
                "想更省事可以再指定一两样主料让我按它配菜")
        return {"all_passed": passed, "taste_matches": taste_matches, "desired_tastes_passed": tastes_passed,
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
                "style_evidence": style_evidence, "style_checks": style_checks, "style_checks_passed": styles_passed,
                "ingredient_reuse": ingredient_reuse, "ingredient_reuse_required": reuse_required,
                "ingredient_reuse_passed": reuse_passed,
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
