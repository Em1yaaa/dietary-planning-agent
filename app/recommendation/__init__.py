from __future__ import annotations

import re
import time
import uuid
from typing import Any

from app.constraint import ConstraintCompiler, ConstraintConflictDetector, ConstraintValidator
from app.conversation.nutrition import QualitativeNutritionEvaluator
from app.core import AllergenValidator, Recipe, RecipeAuthenticityGuard, RecipeRepository
from app.health import HealthRuleRegistry
from app.nutrition import (NutritionCalculator, NutritionEvaluator, diners, eligible, general_meal_request,
                           meal_from_query, plan_nutrition_for, wants_nutrition_planning)
from app.nutrition.ingredients import has_complete_batch
from app.optimization import HouseholdMenuOptimizer, CompatibilityMatrix
from app.rag import HealthAwareReranker, HybridRetriever


class RecommendationEligibilityPolicy:
    """Keep source records intact while excluding non-dish device programs from recommendations."""

    placeholder_terms = ("自定义少于", "自定义小于")
    non_dish_name_terms = (
        "面团", "派皮", "蔬菜碎", "合辑", "套餐", "高温快煮", "低温慢煮", "慢煮程序",
        "停刀", "颠勺", "烧煮", "烹饪程序", "自定义程序", "设备模式", "测试菜谱",
        "二人食", "三人食", "四人食", "三菜一汤", "四菜一汤", "一周菜单",
        "果蔬清洗", "蒜泥", "蒜油", "蛋白打发",
    )
    beverage_name_terms = ("果蔬汁", "果汁", "蔬菜汁", "饮", "奶昔", "拿铁", "咖啡", "奶茶", "茶饮")
    dessert_name_terms = ("蛋糕", "冰淇淋", "雪糕", "布丁", "慕斯", "奶冻", "果冻", "甜品")
    staple_name_terms = (
        "米饭", "炒饭", "焖饭", "盖饭", "煲仔饭", "粥", "面", "米线", "米粉", "河粉", "凉皮",
        "馒头", "窝头", "包子", "饺", "馄饨", "饼", "吐司", "面包", "饭团", "年糕", "粽",
    )

    @staticmethod
    def normalized_name(recipe: Recipe) -> str:
        return re.sub(r"\s+", "", recipe.name).casefold()

    @classmethod
    def is_recommendable(cls, recipe: Recipe) -> bool:
        name = recipe.name.strip()
        return (
            bool(name and recipe.ingredients)
            and not any(term in recipe.ingredients_raw for term in cls.placeholder_terms)
            and not any(term in name for term in cls.non_dish_name_terms)
        )

    @staticmethod
    def is_soup(recipe: Recipe) -> bool:
        name = recipe.name
        # 汤圆是甜品；蛋羹/蒸蛋是蛋白菜——名字带"汤/羹"但不是一道汤。
        # 不排掉它们，"四菜一汤"里那碗蛋羹会把真汤挤成"多余的那道汤"删掉。
        if any(term in name for term in ("汤圆", "蛋羹", "蒸蛋", "蒸鸡蛋", "炖蛋", "水蒸蛋", "芙蓉蛋")):
            return False
        return any(term in name for term in ("汤", "羹", "炖汤")) or (
            "煲" in name and not any(term in name for term in ("煲仔", "饭", "粥"))
        )

    @classmethod
    def is_liquid_or_beverage(cls, recipe: Recipe) -> bool:
        return cls.is_soup(recipe) or cls.is_beverage(recipe)

    @classmethod
    def is_beverage(cls, recipe: Recipe) -> bool:
        return any(term in recipe.name for term in cls.beverage_name_terms) or (
            "汁" in recipe.name and not any(term in recipe.name for term in ("茄汁", "酱汁", "浇汁", "汁肉"))
        ) or recipe.name.endswith("茶")

    @classmethod
    def is_dessert(cls, recipe: Recipe) -> bool:
        return any(term in recipe.name for term in cls.dessert_name_terms) or (
            set(recipe.meal_tags) == {"下午茶"} and "甜" in recipe.taste_tags
        )

    @staticmethod
    def is_noodle(recipe: Recipe) -> bool:
        name = recipe.name
        # “粉丝蒸鱼/粉丝扇贝”是菜，不是用户所说的一份面食主餐。
        if "粉丝" in name and not any(term in name for term in ("粉丝汤", "粉丝煲", "炒粉丝", "拌粉丝")):
            return False
        return any(term in name for term in (
            "面条", "意面", "拉面", "拌面", "汤面", "炒面", "焖面", "凉面", "牛肉面", "刀削面",
            "米线", "米粉", "河粉", "凉皮", "粉丝汤", "粉丝煲", "炒粉丝", "拌粉丝",
        )) or name.endswith("面")

    @classmethod
    def is_staple(cls, recipe: Recipe) -> bool:
        return cls.is_noodle(recipe) or "饭" in recipe.name or any(term in recipe.name for term in cls.staple_name_terms)

    @classmethod
    def is_side_dish(cls, recipe: Recipe) -> bool:
        return not any((cls.is_soup(recipe), cls.is_noodle(recipe), cls.is_beverage(recipe),
                        cls.is_dessert(recipe), cls.is_staple(recipe)))

    @classmethod
    def unique_by_name(cls, recipes: list[Recipe]) -> list[Recipe]:
        result: list[Recipe] = []
        seen: set[str] = set()
        for recipe in recipes:
            key = cls.normalized_name(recipe)
            if key in seen:
                continue
            seen.add(key)
            result.append(recipe)
        return result


def scenario_exclusions(scenario: dict[str, Any] | None) -> tuple[list[str], list[str]]:
    """把场景模板翻译成硬过滤参数：文本回避词 + 需要整类剔除的标签。

    所有场景都面向正餐，因此固定剔除「下午茶」标签；若场景回避清单里出现
    甜味类词，则连同 taste_tags 中的「甜」一起剔除，避免甜品从标签维度漏进来。
    """
    if not scenario:
        return [], []
    terms = [str(term) for term in (scenario.get("avoid") or []) if term]
    tags = ["下午茶"]
    if any(term in terms for term in ("甜品", "蛋糕", "酥皮", "高糖", "甜")):
        tags.append("甜")
    return terms, sorted(set(tags))


class EvidenceGroundedExplanation:
    @staticmethod
    def render(menu: list[dict[str, Any]]) -> str:
        reasons = []
        for item in menu:
            evidence = item["evidence"]
            fragments = evidence["matched_tags"] + evidence["matched_preferences"]
            reasons.append(f"{item['name']}：" + ("、".join(fragments) if fragments else "通过安全与真实性校验"))
        return "；".join(reasons)


class SingleMealRecommendationService:
    def __init__(self, repository: RecipeRepository) -> None:
        self.repository, self.retriever = repository, HybridRetriever(repository)
        self.disabled_recipe_ids: set[str] = set()
        self.authenticity, self.nutrition = RecipeAuthenticityGuard(repository), NutritionCalculator()
        self.qualitative_nutrition = QualitativeNutritionEvaluator()
        self.compiler = ConstraintCompiler()

    def _is_recommendable(self, recipe: Recipe) -> bool:
        return (
            recipe.recipe_id not in self.disabled_recipe_ids
            and RecommendationEligibilityPolicy.is_recommendable(recipe)
        )

    def recommend(self, profile: dict[str, Any], query: str, meal_type: str | None = None,
                  dish_count: int = 3, previous_ids: list[str] | None = None,
                  exclude_terms: list[str] | None = None,
                  exclude_tags: list[str] | None = None) -> dict[str, Any]:
        total_started = time.perf_counter(); started = time.perf_counter()
        constraints = self.compiler.compile(profile, " ".join(filter(None, [query, meal_type])))
        constraint_ms = (time.perf_counter()-started)*1000
        allergens = [str(x.target) for x in constraints if x.type == "ALLERGEN"]
        excluded_ingredients = [str(x.target) for x in constraints
                                if x.type == "INGREDIENT" and x.operator == "EXCLUDE"]
        hard_validator = ConstraintValidator()
        started = time.perf_counter(); allowed = [
            x for x in self.repository.recipes
            if self._is_recommendable(x)
            and not AllergenValidator.validate(x, allergens)
            and not any(self._has_ingredient(x, target) for target in excluded_ingredients)
            and hard_validator.validate([x], constraints)["passed"]
        ]
        allergen_ms = (time.perf_counter()-started)*1000
        # 膳食场景的「回避清单」按硬过滤执行：命中任一回避词的菜谱不进入候选。
        # 若过滤后可用菜谱过少，则退回不过滤，避免场景导致无菜可出。
        scenario_terms = [term for term in (exclude_terms or []) if term]
        floor = max(dish_count * 4, 16)
        scenario_filter = {"terms": scenario_terms, "tags": sorted(set(exclude_tags or [])),
                           "candidates_before": len(allowed), "candidates_after": len(allowed),
                           "applied": False, "reason": ""}
        if scenario_terms:
            filtered = [
                x for x in allowed
                if not any(term in x.document for term in scenario_terms)
            ]
            if len(filtered) >= floor:
                allowed = filtered
            else:
                scenario_filter["reason"] = "回避词过滤后候选不足，已退回未过滤候选"
        if exclude_tags:
            tagged = [
                x for x in allowed
                if not (set(exclude_tags) & set(x.taste_tags)) and not (set(exclude_tags) & set(x.meal_tags))
            ]
            if len(tagged) >= floor:
                allowed = tagged
        scenario_filter["candidates_after"] = len(allowed)
        scenario_filter["removed"] = scenario_filter["candidates_before"] - len(allowed)
        scenario_filter["applied"] = scenario_filter["removed"] > 0
        started = time.perf_counter(); candidates, retrieval_timing = self.retriever.search(query, allowed, 50)
        requested = [str(x.target) for x in constraints
                     if x.operator == "INCLUDE" and x.type == "INGREDIENT"
                     and str(x.target) not in excluded_ingredients]
        available = [str(x.target) for x in constraints if x.type == "AVAILABLE_INGREDIENT"]
        candidates = HealthAwareReranker().rerank(candidates, query, available)
        requested_candidates = [x for x in allowed if any(self._has_ingredient(x, target) for target in requested)]
        requested_candidates = HealthAwareReranker().rerank(requested_candidates, query, available)
        if requested_candidates:
            requested_ids = {x.recipe_id for x in requested_candidates}
            candidates = requested_candidates + [x for x in candidates if x.recipe_id not in requested_ids]
        candidates = self._health_rank(candidates, profile, requested)
        meal_type = next((str(x.target) for x in constraints if x.type == "MEAL_TYPE"), meal_type)
        candidates = self._meal_aware_order(candidates, meal_type, dish_count, query)
        time_limit = next((int(x.target) for x in constraints if x.type == "TIME_LIMIT"), None)
        if time_limit:
            candidates = [x for x in candidates if x.estimated_cooking_time <= time_limit] or candidates
        candidates = RecommendationEligibilityPolicy.unique_by_name(candidates)
        selection_candidates = candidates
        meal_tagged = [recipe for recipe in candidates if meal_type and meal_type in recipe.meal_tags]
        if not requested and len(meal_tagged) >= dish_count:
            selection_candidates = meal_tagged
        pinned: list[Recipe] = []
        for target in requested:
            match = next((recipe for recipe in selection_candidates
                          if recipe not in pinned and self._has_ingredient(recipe, target)), None)
            if match is not None:
                pinned.append(match)
        recipes = self.qualitative_nutrition.select_balanced(selection_candidates, dish_count, pinned)
        retrieval_ms = (time.perf_counter()-started)*1000
        nutrition_started = time.perf_counter()
        people = diners(profile, int(profile.get("participant_count") or 1), profile.get("participant_contexts") or [])
        meal = meal_type or meal_from_query(query)
        if not previous_ids and dish_count <= 12 and plan_nutrition_for(query, meal):
            from app.planner.dish_profile import DishProfileBook
            book = DishProfileBook.from_repository(self.repository)
            roles = self.qualitative_nutrition.assign_required_roles(recipes)
            def menu_goals(menu):
                return {goal for dish in menu for goal in self._matched_health_goals(dish, profile)}
            existing_goals = menu_goals(recipes)
            # Scenario, allergen, taboo and health filters have already narrowed allowed.
            # Explicit taste/ingredient cues retain their original retrieval priority.
            nutrition_focus = wants_nutrition_planning(query)
            stay_in_pool = not nutrition_focus and not general_meal_request(query)
            pool = selection_candidates if (stay_in_pool or requested or available or scenario_terms or exclude_tags or time_limit) else [
                *selection_candidates, *allowed]
            def accepts(trial):
                return (roles.keys() <= self.qualitative_nutrition.assign_required_roles(trial).keys()
                        and existing_goals <= menu_goals(trial)
                        and hard_validator.validate(trial, constraints)["passed"])
            def compatible(original, option):
                if time_limit and option.estimated_cooking_time > time_limit:
                    return False
                if not {m for m in original.cooking_methods if m in query} <= set(option.cooking_methods):
                    return False
                requested_tags = {tag for tags in original.tags.values() for tag in tags if tag in query}
                if not requested_tags <= {tag for tags in option.tags.values() for tag in tags}:
                    return False
                if roles.get("VEGETABLE") == original.recipe_id:
                    return book.of(option).course == "VEG_SIDE" and "VEGETABLE" in self.qualitative_nutrition.categories(option)
                return book.of(original).course == book.of(option).course
            refined = self.nutrition.refine_initial(recipes, pool, people, meal, compatible, accepts, pinned)
            if nutrition_focus or all(map(has_complete_batch, refined)):
                recipes = refined
        nutrition = self.nutrition.calculate(recipes, people, meal)
        qualitative_nutrition = self.qualitative_nutrition.evaluate(
            recipes, {str(value) for value in profile.get("健康需求", [])}
        )
        nutrition_ms = (time.perf_counter() - nutrition_started) * 1000
        validation = ConstraintValidator().validate(recipes, constraints)
        authentic = self.authenticity.validate(recipes)
        menu = [self._menu_item(x, profile, query, allergens, available, requested) for x in recipes]
        request_satisfied = all(any(self._has_ingredient(recipe, target) for recipe in recipes) for target in requested)
        return {"request_id": str(uuid.uuid4()), "menu": menu, "constraints": [x.dump() for x in constraints],
                "conflicts": ConstraintConflictDetector().detect(constraints), "nutrition": nutrition,
                "qualitative_nutrition": qualitative_nutrition,
                "nutrition_evaluation": NutritionEvaluator.evaluate(nutrition),
                "explanation": EvidenceGroundedExplanation.render(menu),
                "medical_notices": HealthRuleRegistry.indicator_notices(profile),
                "scenario_filter": scenario_filter,
                "validation": {"hard_constraints_passed": validation["passed"],
                               "allergen_passed": all(not x["allergen_violations"] for x in menu),
                               "recipe_authenticity_passed": authentic,
                               "requested_ingredients_satisfied": request_satisfied,
                               "taboo_ingredients_passed": all(
                                   not any(self._has_ingredient(recipe, target) for target in excluded_ingredients)
                                   for recipe in recipes
                               )},
                "timing": {"profile_load_ms": 0.0, "intent_parse_ms": 0.0, "constraint_compile_ms": constraint_ms,
                           "allergen_filter_ms": allergen_ms, **retrieval_timing, "rerank_ms": max(0.0, retrieval_ms-sum(retrieval_timing.values())),
                           "optimizer_ms": 0.0, "nutrition_ms": nutrition_ms, "llm_ttft_ms": None, "llm_total_ms": 0.0,
                           "total_ms": (time.perf_counter()-total_started)*1000}}

    @staticmethod
    def _has_ingredient(recipe: Recipe, target: str) -> bool:
        aliases = {
            "螃蟹": {"螃蟹", "蟹"}, "虾": {"虾"}, "鱼": {"鱼"}, "鸡翅": {"鸡翅"},
            "番茄": {"番茄", "西红柿", "蕃茄"}, "鸡蛋": {"鸡蛋", "蛋液", "全蛋", "蛋"},
            "土豆": {"土豆", "马铃薯"}, "面条": {"面条", "挂面", "意面"},
        }
        terms = aliases.get(target, {target})
        return any(any(term in ingredient.raw_name or term in ingredient.canonical_name for term in terms)
                   for ingredient in recipe.ingredients)

    def _health_rank(self, candidates: list[Recipe], profile: dict[str, Any], requested: list[str]) -> list[Recipe]:
        populations = set(profile.get("特殊人群", []))
        health_goals = set(profile.get("健康需求", []))
        preference = str(profile.get("口味偏好", ""))
        original_order = {recipe.recipe_id: index for index, recipe in enumerate(candidates)}
        def score(recipe: Recipe) -> tuple[float, int]:
            value = 0.0
            if preference and preference in (recipe.labels_raw or ""): value += 3
            if "高尿酸" in populations and any(self._has_ingredient(recipe, x) for x in ("虾", "螃蟹", "鱼")): value -= 4
            if "高血压" in populations and any(x in recipe.ingredients_raw for x in ("腌", "咸菜", "酱油")): value -= 2
            if "高血糖" in populations and any(x in recipe.ingredients_raw for x in ("白砂糖", "细砂糖", "糖浆")): value -= 2
            if health_goals & {"增肌", "补充蛋白质"} and self._has_protein_source(recipe): value += 4
            if health_goals & {"减脂", "体重管理"} and not any(x in recipe.document for x in ("油炸", "炸制", "煎炸")): value += 2
            if health_goals & {"控糖", "血糖管理"} and any(x in recipe.ingredients_raw for x in ("白砂糖", "细砂糖", "糖浆", "冰糖")): value -= 4
            value += 2 * sum(goal in recipe.health_tags for goal in health_goals)
            if any(self._has_ingredient(recipe, x) for x in requested): value += 10
            return value, original_order[recipe.recipe_id]
        return sorted(candidates, key=lambda x: (-score(x)[0], score(x)[1]))

    @staticmethod
    def _has_protein_source(recipe: Recipe) -> bool:
        terms = ("鸡蛋", "牛奶", "豆", "鸡", "鱼", "虾", "肉", "牛", "羊")
        return any(any(term in ingredient.canonical_name or term in ingredient.raw_name for term in terms)
                   for ingredient in recipe.ingredients)

    @classmethod
    def _matched_health_goals(cls, recipe: Recipe, profile: dict[str, Any]) -> list[str]:
        goals = [str(value) for value in profile.get("健康需求", [])]
        matched = [goal for goal in goals if goal in recipe.health_tags]
        if cls._has_protein_source(recipe):
            matched.extend(goal for goal in goals if goal in {"增肌", "补充蛋白质"})
        if not any(term in recipe.document for term in ("油炸", "炸制", "煎炸")):
            matched.extend(goal for goal in goals if goal in {"减脂", "体重管理"})
        return list(dict.fromkeys(matched))

    def _meal_aware_order(self, candidates: list[Recipe], meal_type: str | None,
                          dish_count: int, query: str) -> list[Recipe]:
        if not meal_type or not candidates:
            return candidates
        condiment_suffixes = ("酱", "蘸料", "调味汁", "油醋汁", "辣椒油")
        condiments = [recipe for recipe in candidates if recipe.name.endswith(condiment_suffixes)
                      and recipe.name not in query]
        candidates = [recipe for recipe in candidates if recipe not in condiments]
        exact = [recipe for recipe in candidates if meal_type in recipe.meal_tags]
        if meal_type == "早餐":
            quick = [recipe for recipe in exact if recipe.estimated_cooking_time <= 20]
            slow = [recipe for recipe in exact if recipe.estimated_cooking_time > 20]
            exact = quick + slow
        untagged = [recipe for recipe in candidates if not recipe.meal_tags]
        mismatched = [recipe for recipe in candidates if recipe not in exact and recipe not in untagged]
        ordered = exact + untagged + mismatched
        if meal_type != "早餐" or len(exact) < min(dish_count, 2):
            return ordered + condiments

        category_terms = {
            "staple": ("米", "饭", "粥", "面", "粉", "饼", "包", "馒头", "糕", "夹", "薯"),
            "protein": ("蛋", "奶", "豆", "鸡", "鱼", "虾", "肉", "牛", "羊"),
            "produce": ("菜", "瓜", "笋", "菇", "萝卜", "番茄", "水果", "苹果", "香蕉"),
            "drink": ("粥", "羹", "汤", "饮", "奶", "浆"),
        }
        original_order = {recipe.recipe_id: index for index, recipe in enumerate(ordered)}
        selected: list[Recipe] = []
        covered: set[str] = set()
        methods: set[str] = set()
        spicy_count = sweet_count = 0
        remaining = list(exact)
        while remaining and len(selected) < min(dish_count, len(exact)):
            def marginal(
                recipe: Recipe,
                spicy_count: int = spicy_count,
                sweet_count: int = sweet_count,
            ) -> tuple[float, int]:
                document = recipe.document
                categories = {kind for kind, terms in category_terms.items()
                              if any(term in document for term in terms)}
                new_categories = len(categories - covered)
                new_methods = len(set(recipe.cooking_methods) - methods)
                spicy = "辣" in recipe.taste_tags
                sweet = "甜" in recipe.taste_tags
                cold_heavy = any(term in recipe.name for term in ("冰", "凉粉", "冷盘"))
                value = 18 * new_categories + 4 * new_methods - original_order[recipe.recipe_id] * .15
                value -= max(0, recipe.estimated_cooking_time - 20) * 2
                if spicy and spicy_count >= 1: value -= 45
                if sweet and sweet_count >= 1: value -= 24
                if cold_heavy: value -= 35
                return value, -original_order[recipe.recipe_id]
            chosen = max(remaining, key=marginal)
            selected.append(chosen); remaining.remove(chosen)
            covered.update(kind for kind, terms in category_terms.items()
                           if any(term in chosen.document for term in terms))
            methods.update(chosen.cooking_methods)
            spicy_count += int("辣" in chosen.taste_tags)
            sweet_count += int("甜" in chosen.taste_tags)
        selected_ids = {recipe.recipe_id for recipe in selected}
        return selected + [recipe for recipe in ordered if recipe.recipe_id not in selected_ids] + condiments

    @staticmethod
    def _menu_item(recipe: Recipe, profile: dict[str, Any], query: str, allergens: list[str], available: list[str], requested: list[str] | None = None) -> dict[str, Any]:
        matched_tags = [x for values in recipe.tags.values() for x in values if x in query]
        ingredient_names = [x.canonical_name for x in recipe.ingredients]
        matched_available = [x for x in available if any(x in name or name in x for name in ingredient_names)]
        matched_requested = [x for x in (requested or []) if SingleMealRecommendationService._has_ingredient(recipe, x)]
        matched_health = SingleMealRecommendationService._matched_health_goals(recipe, profile)
        return {"recipe_id": recipe.recipe_id, "name": recipe.name, "ingredients": ingredient_names,
                "ingredients_raw": recipe.ingredients_raw, "steps": recipe.steps, "steps_raw": recipe.steps_raw,
                "estimated_minutes": recipe.estimated_cooking_time, "cooking_time_confidence": recipe.cooking_time_confidence,
                "tags": recipe.tags, "health_adaptation": matched_health,
                "allergen_violations": AllergenValidator.validate(recipe, allergens),
                "provenance": {"recipe_id": recipe.recipe_id, "source_file": recipe.source_file,
                               "source_row": recipe.source_row, "content_hash": recipe.content_hash, "authentic": True},
                "evidence": {"matched_tags": matched_tags, "matched_preferences": matched_available + matched_requested + matched_health,
                             "safe_for_users": [str(profile.get("id"))], "excluded_constraints": []}}


class HouseholdMenuRecommender:
    def __init__(self, single: SingleMealRecommendationService) -> None:
        self.repository, self.single = single.repository, single

    def recommend(self, users: list[dict[str, Any]], query: str, dish_count: int = 6) -> dict[str, Any]:
        merged = {"id": "household", "过敏食材": sorted({x for user in users for x in (user.get("过敏食材") or user.get("allergies") or [])}),
                  "特殊人群": sorted({str(x) for user in users for x in user.get("特殊人群", []) if x}),
                  "口味偏好": "",
                  "健康需求": sorted({str(x) for user in users for x in user.get("健康需求", []) if x})}
        base = self.single.recommend(merged, query, dish_count=max(30, dish_count * 5))
        recipes: list[Recipe] = []
        for item in base["menu"]:
            recipe = self.repository.get(item["recipe_id"])
            if recipe is not None:
                recipes.append(recipe)
        focused = dish_count <= 12 and plan_nutrition_for(query, meal_from_query(query))
        seed = []
        if focused:
            shared_profile = {**merged, "_participant_profiles": users, "participant_count": len(users)}
            target = self.single.recommend(shared_profile, query, dish_count=dish_count)
            seed = [self.repository.get(item["recipe_id"]) for item in target["menu"]]
            seen = {r.recipe_id for r in recipes}
            recipes.extend(r for r in seed if r.recipe_id not in seen)
        matrix = CompatibilityMatrix().build(users, recipes)
        time_limit = next((int(x["target"]) for x in base["constraints"] if x["type"] == "TIME_LIMIT"), None)
        started = time.perf_counter(); selected, optimization = HouseholdMenuOptimizer().optimize(recipes, users, matrix, dish_count, time_limit)
        base["timing"]["optimizer_ms"] = (time.perf_counter()-started)*1000
        selected_ids = {recipe.recipe_id for recipe in selected}
        balanced_pool = [r for r in selected + [recipe for recipe in recipes if recipe.recipe_id not in selected_ids]
                         if (not time_limit or r.estimated_cooking_time <= time_limit) and all(eligible(r, p) for p in users)]
        selected = self.single.qualitative_nutrition.select_balanced(balanced_pool, dish_count)
        constraints = self.single.compiler.compile(merged, query)
        if (focused and len(seed) == dish_count and all(r in balanced_pool for r in seed)
                and len(self.single.qualitative_nutrition.assign_required_roles(seed))
                    >= len(self.single.qualitative_nutrition.assign_required_roles(selected))
                and sum(map(has_complete_batch, seed)) > sum(map(has_complete_batch, selected))
                and ConstraintValidator().validate(seed, constraints)["passed"]):
            selected = seed
        allergens = [str(x) for x in merged["过敏食材"]]
        requested = [str(x["target"]) for x in base["constraints"] if x["operator"] == "INCLUDE" and x["type"] == "INGREDIENT"]
        base["menu"] = [self.single._menu_item(x, merged, query, allergens, [], requested) for x in selected]
        base["validation"] = {"hard_constraints_passed": bool(selected) and ConstraintValidator().validate(selected, constraints)["passed"],
                              "allergen_passed": all(not item["allergen_violations"] for item in base["menu"]),
                              "recipe_authenticity_passed": self.single.authenticity.validate(selected),
                              "requested_ingredients_satisfied": all(any(self.single._has_ingredient(r, t) for r in selected) for t in requested),
                              "taboo_ingredients_passed": all(eligible(r, p) for r in selected for p in users)}
        base["nutrition"] = self.single.nutrition.calculate(selected, users, meal_from_query(query))
        base["nutrition_evaluation"] = NutritionEvaluator.evaluate(base["nutrition"])
        base["qualitative_nutrition"] = self.single.qualitative_nutrition.evaluate(
            selected, set(merged["健康需求"]),
        )
        base["compatibility_matrix"] = {uid: {rid: cell.__dict__ for rid, cell in row.items()} for uid, row in matrix.items()}
        from app.optimization import SharedIngredientOptimizer
        base["optimization"] = {**optimization, "ingredient_overlap_score": SharedIngredientOptimizer.overlap_score(selected),
                                "meal_structure": base["qualitative_nutrition"]}
        base["participants"] = [str(x["id"]) for x in users]
        base["explanation"] = EvidenceGroundedExplanation.render(base["menu"])
        return base
