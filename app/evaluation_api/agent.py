from __future__ import annotations

import copy
import re
import time
from typing import Any, ClassVar

from app.conversation import ConversationState, ConversationStore
from app.conversation.intent import ConversationIntentParser, IntentAction, normalize_meal_type
from app.conversation.interpreter import TurnFrameInterpreter
from app.conversation.ontology import FoodCategoryOntology
from app.conversation.response_formatter import ConversationResponseFormatter
from app.conversation.service import ConversationAgentService
from app.conversation.taste import only_taste_request, taste_request
from app.conversation.validation import FinalConstraintValidator, parallel_cooking_minutes
from app.core import RecipeRepository
from app.nutrition import diners
from app.evaluation_api.dimensions import defaultable_question, dining_roles, explicit_dimensions, participant_profile
from app.evaluation_api.policy import (
    EvaluationFinalValidator,
    EvaluationMenuValidator,
    QualitativeDietPolicy,
)
from app.evaluation_api.store import EvaluationSessionStore
from app.llm import LLMParseResult, LLMProvider, LLMRequiredError, LocalRuleFallbackProvider
from app.planner.dish_profile import COURSE_LABELS, DishProfileBook
from app.planner.structure import DINNER_FORBIDDEN_COURSES, dish_target
from app.recommendation import RecommendationEligibilityPolicy, SingleMealRecommendationService


class ParsedTurnProvider(LLMProvider):
    """Reuse ONE live model interpretation across the meals of the same user turn."""

    def __init__(self, parsed: LLMParseResult, metrics: dict[str, Any]) -> None:
        self.parsed, self.metrics = parsed, metrics

    def structured_parse(self, message: str):
        return self.parsed.model_copy(deep=True), dict(self.metrics)


class EvaluationFrameInterpreter(TurnFrameInterpreter):
    """Question grammar does not turn a live-model planning request into a query."""

    def interpret(self, message, intent, state, menu):
        frame = super().interpret(message, intent, state, menu)
        from app.conversation.models import ConstraintKind, EntityType, TurnConstraint
        for patch in intent.patches:
            if patch.type == "COOKING_METHOD" and patch.operator in {"EXCLUDE", "INCLUDE"}:
                values = patch.value if isinstance(patch.value, list) else [patch.value]
                for value in values:
                    frame.constraints.append(TurnConstraint(type=ConstraintKind(patch.operator),
                        target_type=EntityType.COOKING_METHOD, target=str(value), priority=90))
        queries = {IntentAction.ASK_ABOUT_DISH, IntentAction.ASK_ABOUT_MENU, IntentAction.QUERY_PLAN,
                   IntentAction.CONFIRM, IntentAction.GENERAL_CHAT, IntentAction.CLARIFY}
        if intent.action not in queries and not intent.needs_clarification and not frame.requires_confirmation:
            frame.menu_mutation_allowed = True
        return frame


class EvaluationConversationService(ConversationAgentService):
    prefer_measurable_courses = True

    def __init__(self, repository: RecipeRepository, recommender: Any, store: ConversationStore,
                 provider: LLMProvider, diet=None) -> None:
        super().__init__(repository, recommender, store, provider, require_llm=True, generate_model_reply=False)
        self.interpreter = EvaluationFrameInterpreter(self.ontology)
        self.current_validator = EvaluationMenuValidator(recommender, self.ontology, diet)
        self.final_validator = FinalConstraintValidator(self.current_validator)
        self.qualitative_nutrition = self.current_validator.diet.nutrition
        self.final_validator = EvaluationFinalValidator(self.final_validator, self.qualitative_nutrition)

    def _merge_semantic_intent(self, local, parsed, current_menu, has_plan, message=""):
        # The legacy extractor applies a negation to every food word in a whole
        # sentence. In evaluation, the live semantic constraint operations own
        # those scopes; keep local menu-grounded targets/counts, not broad negation.
        local = local.model_copy(deep=True)
        parsed = parsed.model_copy(deep=True)
        category_labels = {**FoodCategoryOntology.labels, "SIDE_DISH": "素菜", "VEGETABLE": "素菜"}
        for constraint in parsed.constraints:
            if constraint.get("type") in {"DISH_GROUP_COUNT", "DISH_CATEGORY_COUNT"} and isinstance(constraint.get("value"), dict):
                value = constraint["value"]
                field = "group" if "group" in value else "category"
                value[field] = category_labels.get(str(value.get(field, "")).upper(), value.get(field, ""))
        local.include_ingredients = local.exclude_ingredients = []
        local.include_tastes = local.exclude_tastes = []
        # "我不吃肉、蛋、奶和豆制品"这类整类忌口，本地是按"不吃＋类目词"精确识别的，
        # 语义解析只会拆成几个食材词（肉/蛋/奶），拿不到"整类"语义，所以必须保留。
        # 只有模糊的整句否定才交给语义层。
        if not re.search(r"不吃|不想吃|不要吃|别吃|不碰|忌口|戒掉|戒了"
                         r"|素食|吃素|吃斋|纯素|全素|净素|不沾荤|不吃荤", message):
            local.exclude_categories = local.allow_categories = []
        local.spiciness_level = None
        local.patches = [patch for patch in local.patches if patch.type not in {"INGREDIENT", "TASTE"}]
        merged = super()._merge_semantic_intent(local, parsed, current_menu, has_plan, message)
        for group in list(merged.include_ingredients):
            choices = QualitativeDietPolicy.food_group_choices.get(group)
            if choices:
                merged.include_ingredients.remove(group)
                merged.choice_groups.append({"type": "INGREDIENT", "operator": "ANY_OF", "values": list(choices)})
                merged.patches = [patch for patch in merged.patches if not (
                    patch.type == "INGREDIENT" and patch.operator == "INCLUDE" and str(patch.value) == group)]
        if (merged.max_dish_time_minutes and not merged.max_total_time_minutes
                and re.search(r"(?:分钟|小时)(?:以?内|之内|左右)?.{0,6}(?:早|午|晚)(?:餐|饭)", message)
                and not re.search(r"每(?:一)?道|单[道菜]|每个菜", message)):
            merged.max_total_time_minutes, merged.max_dish_time_minutes = merged.max_dish_time_minutes, None
            for patch in merged.patches:
                if patch.type == "MAX_DISH_TIME":
                    patch.type = "MAX_TOTAL_TIME"
        for item in parsed.constraints:
            if item.get("type") == "HEALTH_GOAL" and item.get("operator") != "REMOVE":
                values = item.get("value", [])
                merged.health_goals.extend(values if isinstance(values, list) else [str(values)])
            if item.get("type") == "MEAL_TYPE":
                merged.meal_type = normalize_meal_type(str(item.get("value")))
        return merged

    def _rank_candidates(self, ids, intent, state, profile):
        # Parent filtering examines actual ingredients before deduplicating visible names;
        # a safe same-name variant is NOT discarded in favour of an unsafe variant.
        ranked = super()._rank_candidates(ids, intent, state, profile)
        ranked = [recipe_id for recipe_id in ranked
                  if not self.repository.get(recipe_id).source_file.startswith("external:")
                  and self.repository.get(recipe_id).steps_raw
                  and not any(term in self.repository.get(recipe_id).name
                              for term in ("甜汤", "甜羹", "糖水", "糖桂花", "蜜汁水果"))]
        positions = {recipe_id: index for index, recipe_id in enumerate(ranked)}
        diet = self.current_validator.diet
        goals = diet.goals(profile, state)

        def score(recipe_id: str) -> float:
            recipe = self.repository.get(recipe_id)
            assert recipe
            value = 0.0
            if "高蛋白" in goals and diet.evidence(recipe)["protein_sources"]:
                value += 20
            if "HOME_STYLE" in state.style_preferences:
                value += max(0, 10 - len(recipe.ingredients))
                value += 8 if any(term in recipe.name for term in ("清炒", "家常", "蒸蛋", "番茄")) else 0
            if "LOW_COMPLEXITY" in state.style_preferences:
                value += max(0, 8 - len(recipe.steps))
            # Main courses with real ingredients, not condiment/fruit/sweet soups.
            if RecommendationEligibilityPolicy.is_soup(recipe) and not (
                diet.nutrition.categories(recipe) & {"PROTEIN", "VEGETABLE"}
            ):
                value -= 40
            return value - positions[recipe_id] * .08

        return sorted(ranked, key=lambda recipe_id: -score(recipe_id))

    def _optimize_final_validity(self, selected, candidates, state, profile, protected_ids=None):
        """Bounded coordinate search. Preserve valid dishes unless a real requirement is missing."""
        selected = list(selected)
        # Bounded search must include representatives of required roles even if
        # retrieval ranks many other dishes above them. A plain top-N truncation
        # can falsely report that an available noodle/soup choice does not exist.
        probes = list(candidates[:40])
        role_predicates = {
            "NOODLE": RecommendationEligibilityPolicy.is_noodle,
            "SOUP": RecommendationEligibilityPolicy.is_soup,
            "NON_SOUP": lambda recipe: not RecommendationEligibilityPolicy.is_soup(recipe),
            "SIDE_DISH": lambda recipe: RecommendationEligibilityPolicy.is_side_dish(recipe)
                and "VEGETABLE" in self.qualitative_nutrition.categories(recipe)
                and "PROTEIN" not in self.qualitative_nutrition.categories(recipe),
        }
        predicates = [role_predicates[role] for role in state.menu_blueprint if role in role_predicates]
        for plate_predicate in list(predicates):
            predicates.extend(lambda recipe, role=role, plate_predicate=plate_predicate:
                plate_predicate(recipe) and role in self.qualitative_nutrition.categories(recipe)
                for role in self.qualitative_nutrition.required_categories)
        predicates += [lambda recipe, role=role: role in self.qualitative_nutrition.categories(recipe)
                       for role in self.qualitative_nutrition.required_categories]
        predicates += [lambda recipe, style=style: self.current_validator.supports_style(recipe, style)
                       for style in state.style_preferences]
        if "MEMBER_SPICY" in state.member_constraints:
            predicates.append(self.current_validator.spicy.spicy_option)
        if "MEMBER_NO_SPICY" in state.member_constraints:
            predicates.append(lambda recipe: self.current_validator.spicy.evaluate(recipe)[0])
        # 一桌菜缺主食时，替换任何一个位置都修不好，必须让主食本身进入候选。
        # 但候选必须守住"这几天已经上过的菜"，否则修复会把它重新塞回来。
        meal = state.meal_type
        excluded_ids = set(state.rejected_recipe_ids)
        probe_ids = {recipe.recipe_id for recipe in probes}
        extra_staples = 0
        for recipe in self._without_swapped_dishes(self.book.staples, state):
            if recipe.recipe_id in probe_ids or recipe.recipe_id in excluded_ids:
                continue
            if meal != "早餐" and self.book.of(recipe).course in DINNER_FORBIDDEN_COURSES:
                continue
            probes.append(recipe)
            probe_ids.add(recipe.recipe_id)
            extra_staples += 1
            if extra_staples >= 60:
                break
        for predicate in predicates:
            representatives = [recipe for recipe in candidates if predicate(recipe)][:8]
            probes.extend(recipe for recipe in representatives if recipe not in probes)

        def score(menu):
            result = self.final_validator.validate(menu, profile, state)
            blueprint = result["menu_blueprint"]
            structure_distance = sum(abs(blueprint["actual"].get(role, 0) - count)
                                     for role, count in blueprint["expected"].items())
            nutrition_missing = len(result["nutrition_structure"].get("missing_categories", []))
            return (int(result["all_passed"]), int(result["nutrition_structure_passed"]),
                    -len(result["failure_reasons"]), -structure_distance, -nutrition_missing)

        for _ in range(min(len(selected), 6)):
            baseline = score(selected)
            if baseline[0]:
                break
            best = baseline
            replacement = None
            for index, old in enumerate(selected):
                if old.recipe_id in (protected_ids or set()):
                    continue
                for candidate in probes:
                    if candidate in selected:
                        continue
                    trial = list(selected)
                    trial[index] = candidate
                    quality = score(trial)
                    if quality > best:
                        best, replacement = quality, trial
                        if quality[0]:
                            break
                if best[0]:
                    break
            if replacement is None:
                break
            selected = replacement
        if protected_ids and not self.final_validator.validate(selected, profile, state)["all_passed"]:
            # A newly required member option can make all unchanged dishes
            # provisionally protected. Relax only after the protected search
            # fails, still accepting one-slot score-improving replacements.
            return self._optimize_final_validity(selected, candidates, state, profile, protected_ids=None)
        return selected


SET_FIELDS = {"desired_ingredients", "excluded_ingredients", "excluded_categories", "desired_tastes",
              "excluded_tastes", "health_goals", "style_preferences", "member_constraints", "desired_dish_types"}


def restore_state(value: dict[str, Any]) -> ConversationState:
    restored = copy.deepcopy(value)
    for field in SET_FIELDS:
        restored[field] = set(restored.get(field, []))
    return ConversationState(**restored)


class EvaluationAgent:
    """Profile-bound, transactional single/multi-meal conversation orchestrator."""

    meal_order: ClassVar[dict[str, int]] = {"早餐": 0, "午餐": 1, "晚餐": 2, "夜宵": 3}

    def __init__(self, repository: RecipeRepository, recommender: SingleMealRecommendationService,
                 provider: LLMProvider, sessions: EvaluationSessionStore) -> None:
        self.repository, self.recommender = repository, recommender
        self.provider, self.sessions = provider, sessions
        self.parser = ConversationIntentParser(FoodCategoryOntology(repository.recipes))
        # Source-derived evidence is immutable across users. Warm it once instead
        # of reclassifying 2000 recipes for every meal of every request.
        self.diet = QualitativeDietPolicy()
        for recipe in repository.recipes:
            self.diet.evidence(recipe)
        self.book = DishProfileBook.from_repository(repository)

    def turn(self, session_id: str, user_id: str, profile: dict[str, Any], query: str,
             request_id: str | None = None) -> dict[str, Any]:
        started = time.perf_counter()
        committed = self.sessions.load(session_id, user_id)
        if request_id and committed.get("last_request_id") == request_id:
            if committed.get("last_query") != query:
                raise ValueError("相同 request_id 不能用于不同的 query。")
            return committed["result"]
        if isinstance(self.provider, LocalRuleFallbackProvider):
            raise LLMRequiredError("评测接口要求真实大模型；服务器未配置有效模型凭证。")
        try:
            parsed, llm_metrics = self.provider.parse_turn(query, {
                "evaluation_contract": "2026-10-08",
                "profile": {key: profile.get(key) for key in ("过敏食材", "特殊人群", "健康需求", "口味偏好")},
                "current_plan": committed.get("plan", {}),
                "current_menu": self._context_menu(committed),
                "effective_state": [{"slot": key, **{field: value.get(field) for field in
                    ("desired_ingredients", "excluded_ingredients", "excluded_categories", "desired_tastes",
                     "excluded_tastes", "health_goals", "style_preferences", "dish_group_counts", "dish_count",
                     "available_ingredients", "ingredient_policy", "choice_groups", "member_constraints",
                     "max_dish_time_minutes", "max_total_time_minutes")}}
                    for key, value in committed.get("states", {}).items()],
                "recent_history": committed.get("history", [])[-8:],
                "pending_request": committed.get("pending_request"),
            })
        except Exception as exc:
            # Never leak upstream credentials/response bodies, nor substitute local text.
            raise LLMRequiredError(f"真实模型语义解析失败（{type(exc).__name__}），本轮未修改方案。") from exc
        # Enforce semantic field types as well as JSON shape. Profile health
        # attributes are not ingredient alternatives; the model may otherwise
        # leak e.g. a copied health-goal list into CHOICE_GROUP and make a valid
        # meal falsely infeasible. Real ingredient choices remain unchanged.
        non_food_attributes = set(map(str, profile.get("健康需求", []))) | {
            alias for aliases in QualitativeDietPolicy.aliases.values() for alias in aliases}
        repaired_constraints = []
        for constraint in parsed.constraints:
            if constraint.get("type") in {"CHOICE_GROUP", "INGREDIENT_CHOICE"}:
                raw = constraint.get("value")
                choices = raw.get("values", []) if isinstance(raw, dict) else raw
                if isinstance(choices, list) and choices and all(
                    str(value) in non_food_attributes and str(value) not in query for value in choices):
                    continue
            repaired_constraints.append(constraint)
        parsed.constraints = repaired_constraints
        working = copy.deepcopy(committed)
        pending_taste = (committed.get("pending_request") or {}).get("taste_direction")
        directions, _ = taste_request(query, bool(pending_taste))
        if committed.get("result") and directions and only_taste_request(query):
            parsed = parsed.model_copy(update={"intent": "UPDATE_CONSTRAINT", "planning": {},
                "target_recipe_names": [], "ambiguity": False, "clarification_needed": False, "clarification_question": None})
        if not committed.get("result") and parsed.planning.get("meals") and parsed.intent in {"QUERY_PLAN", "ASK_ABOUT_MENU"}:
            # There is no existing menu to query; a specified meal is a request
            # for a first plan, not an empty-menu status enquiry.
            parsed.intent = "INITIAL_PLAN"
        if defaultable_question(parsed.clarification_question or ""):
            parsed.clarification_question = None
            parsed.clarification_needed = parsed.ambiguity = False
            if parsed.intent == "CLARIFY":
                parsed.intent = "ADD_CONSTRAINT" if committed.get("plan") else "INITIAL_PLAN"
        working["last_semantic"] = parsed.model_dump(mode="json")
        plan = copy.deepcopy(working.get("plan") or {"days": 1, "meals": ["晚餐"], "people_count": 1,
                                                    "alternatives": 1})
        options = parsed.planning
        local_dimensions = self.parser.parse(query, [], bool(committed.get("result")))
        # Only an explicit horizon/meal request may enlarge the planning task.
        # Otherwise maintain the previous layout (or a single default dinner).
        explicit = explicit_dimensions(query)
        horizon_explicit = explicit["horizon_explicit"]
        if explicit["days"] is not None:
            options = {**options, "days": explicit["days"]}
        if explicit["meals"] and (horizon_explicit or not committed.get("result")) and not options.get("target_meals"):
            options = {**options, "meals": explicit["meals"]}
        if not horizon_explicit:
            options = {**options}
            proposed = options.get("meals") or []
            if len(proposed) > 1:
                options.pop("meals", None)
            options.pop("days", None)
        if not re.search(r"(?:方案|备选|选择|选项|套|种搭配)", query):
            options = {**options}
            options.pop("alternatives", None)
        for key in ("days", "alternatives"):
            if options.get(key) is not None:
                try:
                    plan[key] = int(options[key])
                except (TypeError, ValueError):
                    return self._clarify(session_id, user_id, committed, query,
                        "请确认规划天数、用餐人数和备选方案数量。", llm_metrics, parsed)
        roles = {**plan.get("dining_roles", {}), **dining_roles(query)}
        plan["dining_roles"] = roles
        split_tastes = {"MEMBER_SPICY", "MEMBER_NO_SPICY"} <= set(local_dimensions.member_constraints)
        numeric = re.search(r"(\d+|[一二两三四五六七八九十]+)\s*(?:个?人|位|口)", query)
        if (not numeric and committed.get("pending_request") and committed.get("history")
                and defaultable_question(committed["history"][-1]["content"].split("？")[0])):
            numeric = re.fullmatch(r"\s*(\d+|[一二两三四五六七八九十]+)[。！!\s]*", query)
        if split_tastes and numeric and numeric[1] in {"1", "一"}:
            numeric = None  # “一个人要辣，另一个人不吃” describes preferences for two.
        count = self.parser._number(numeric[1]) if numeric else local_dimensions.people_count
        if count is None and re.search(r"我们俩|夫妻俩|两口子", query):
            count = 2
        if count is None:
            # A semantic default of one on a later turn cannot shrink the known table.
            plan["people_count"] = max((committed.get("plan") or {}).get("people_count", 1),
                                       len(roles), 2 if split_tastes else 1)
        else:
            plan["people_count"] = count
        meals = options.get("meals")
        if meals:
            normalized = list(dict.fromkeys(normalize_meal_type(str(value)) for value in meals))
            if any(value is None for value in normalized):
                raise ValueError("大模型返回了不支持的餐次。")
            plan["meals"] = sorted(normalized, key=self.meal_order.get)
        elif not committed.get("plan"):
            meal = next((normalize_meal_type(str(item.get("value"))) for item in parsed.constraints
                         if item.get("type") == "MEAL_TYPE"), None)
            # The shared type parser supplies a missing dimension, not a default
            # user profile or a sentence-specific planning template.
            meal = meal or self.parser.parse(query, [], False).meal_type
            if meal:
                plan["meals"] = [meal]
        question = parsed.clarification_question if parsed.clarification_needed or parsed.ambiguity else None
        if re.search(r"(?:几|若干|一些)\s*(?:个|位|口)?(?:人|客人|朋友|同事|家人|亲友)", query) and count is None:
            question = "这桌饭预计一共几个人吃？确认人数后我会结合你的档案和大家的要求安排。"
        if not 1 <= plan["people_count"] <= 10:
            question = "评测接口面向1到10人的家庭用餐，请确认实际人数。"
        elif len(roles) > plan["people_count"]:
            question = "提到的用餐成员比总人数多，这顿饭具体是哪几位一起吃？"
        if not 1 <= plan["days"] <= 7 or not 1 <= plan["alternatives"] <= 3:
            question = "请确认规划1到7天，并选择最多3套备选方案。"
        if question:
            return self._clarify(session_id, user_id, committed, query, question, llm_metrics, parsed)
        if parsed.intent in {"UNDO", "ROLLBACK"}:
            versions = working.get("versions", [])
            if not versions:
                return self._clarify(session_id, user_id, committed, query, "目前没有可回溯的上一版方案。", llm_metrics)
            previous = versions.pop()
            working.update(copy.deepcopy(previous))
            working["versions"] = versions
            result = self._result(session_id, user_id, working, "已恢复上一版菜单及当时的有效约束。", llm_metrics, profile)
        elif options.get("select_alternative") is not None:
            number = int(options["select_alternative"])
            if not 1 <= number <= plan["alternatives"]:
                return self._clarify(session_id, user_id, committed, query, "请选择已有备选方案的编号。", llm_metrics)
            working["selected_alternative"] = number
            result = self._result(session_id, user_id, working, f"已选择方案{number}，菜单与约束均已保留。", llm_metrics, profile)
        else:
            result = self._plan_turn(session_id, user_id, profile, query, parsed, llm_metrics, working, plan)
            if result.get("status") == "needs_clarification":
                return self._clarify(session_id, user_id, committed, query, result["message"], llm_metrics, parsed,
                                     taste_direction=result.get("taste_direction"))
            snapshot = {key: copy.deepcopy(committed.get(key)) for key in
                        ("states", "plan", "selected_alternative", "guest_requirements", "result")}
            if committed.get("result") and snapshot["states"] != working["states"]:
                working["versions"] = (working.get("versions", []) + [snapshot])[-12:]
        result["timing"] = {"llm_ttft_ms": llm_metrics.get("llm_ttft_ms"),
                            "llm_total_ms": llm_metrics.get("llm_total_ms"),
                            "llm_model": llm_metrics.get("llm_model"),
                            "llm_failover": llm_metrics.get("llm_failover", False),
                            "llm_upstream_attempts": llm_metrics.get("llm_upstream_attempts", 1),
                            "agent_total_ms": round((time.perf_counter() - started) * 1000, 2)}
        working["history"] = (working.get("history", []) + [{"role": "user", "content": query},
                               {"role": "assistant", "content": result["message"]}])[-24:]
        working.update({"result": result, "last_request_id": request_id, "last_query": query})
        working.pop("pending_request", None)
        self.sessions.save(session_id, user_id, working)
        return result

    def _plan_turn(self, session_id, user_id, profile, query, parsed, metrics, working, plan):
        # Each meal has its own constraint state; editing dinner cannot mutate breakfast.
        working["plan"] = plan
        working.setdefault("states", {})
        # Explicit guest safety requirements persist and are merged with the host;
        # no health records are fetched for invented participant IDs.
        guest_requirements = working.get("guest_requirements") or []
        working["guest_requirements"] = guest_requirements
        for item in parsed.constraints:
            if (item.get("type") == "PARTICIPANT_CONSTRAINT" and isinstance(item.get("value"), dict)
                    and item["value"] not in guest_requirements):
                guest_requirements.append(item["value"])
        host_profile = profile
        profile = copy.deepcopy(participant_profile(profile, plan))
        for guest in guest_requirements:
            for key, target in (("allergens", "过敏食材"), ("health_goals", "健康需求")):
                profile[target] = list(dict.fromkeys(profile.get(target, []) + guest.get(key, [])))
        targets = parsed.planning.get("target_meals")
        target_day = parsed.planning.get("target_day")
        all_diffs: list[dict[str, Any]] = []
        replies: list[str] = []
        used_ids: set[str] = set()
        for alternative in range(1, plan["alternatives"] + 1):
            for day in range(1, plan["days"] + 1):
                for meal in plan["meals"]:
                    key = f"{alternative}:{day}:{meal}"
                    previous = working["states"].get(key)
                    if previous and ((targets and meal not in targets) or (target_day and day != int(target_day))):
                        used_ids.update(previous["current_menu"])
                        continue
                    store = ConversationStore()
                    state = restore_state(previous) if previous else ConversationState(key)
                    pending = (working.get("pending_request") or {}).get("taste_direction")
                    if pending and previous:
                        state.pending_clarification = pending
                    if not previous:
                        # Global persistent constraints from the prior plan also apply to new meal slots.
                        source = next(iter(working["states"].values()), None)
                        if source:
                            baseline = restore_state(source)
                            for field in ("excluded_ingredients", "excluded_categories", "excluded_tastes",
                                          "health_goals", "style_preferences", "member_constraints",
                                          "participant_contexts", "available_ingredients", "ingredient_policy"):
                                setattr(state, field, copy.deepcopy(getattr(baseline, field)))
                        # 同名菜在题库里有多条来源行，按菜名整组排除，避免同一天重复上桌。
                        used_names = {recipe.name for recipe in
                                      (self.repository.get(recipe_id) for recipe_id in used_ids) if recipe}
                        state.rejected_recipe_ids = list(used_ids) + [
                            recipe.recipe_id for recipe in self.repository.recipes
                            if recipe.name in used_names and recipe.recipe_id not in used_ids]
                    state.people_count = plan["people_count"]
                    state.meal_type = meal
                    store.replace(key, state)
                    per_meal = parsed.model_copy(deep=True)
                    per_meal.constraints = [item for item in per_meal.constraints
                                            if item.get("type") not in {"MEAL_TYPE", "PEOPLE_COUNT"}]
                    per_meal.constraints.append({"type": "MEAL_TYPE", "operator": "SET", "value": meal})
                    per_meal.constraints.append({"type": "PEOPLE_COUNT", "operator": "SET", "value": plan["people_count"]})
                    for guest in guest_requirements:
                        for ingredient in guest.get("exclude_ingredients", []):
                            per_meal.constraints.append({"type": "INGREDIENT", "operator": "EXCLUDE", "value": ingredient})
                    service = EvaluationConversationService(
                        self.repository, self.recommender, store, ParsedTurnProvider(per_meal, metrics), self.diet,
                    )
                    dish_count = dish_target(plan["people_count"], meal)
                    response = service.turn(key, copy.deepcopy(profile), query, dish_count)
                    if response["needs_clarification"] or not response["current_menu"]:
                        return {"status": "needs_clarification", "message": response["assistant_message"],
                                "taste_direction": response["state_after"].get("pending_clarification")}
                    after = store.get(key)
                    menu = [self.repository.get(recipe_id) for recipe_id in after.current_menu]
                    final_validation = service.final_validator.validate(menu, profile, after)
                    if not final_validation["all_passed"]:
                        # The shared product core considers some composition
                        # checks soft. Evaluation requires a final qualitative
                        # composition gate, with a complete safe candidate pool.
                        repair_intent = service._merge_semantic_intent(service.parser.parse(query, menu, True),
                            per_meal, menu, True, query)
                        ranked_ids = service._rank_candidates(
                            [recipe.recipe_id for recipe in self.repository.recipes
                             if recipe.recipe_id not in after.rejected_recipe_ids], repair_intent, after, profile)
                        pool = [self.repository.get(recipe_id) for recipe_id in ranked_ids]
                        repaired = service._optimize_final_validity(menu, pool, after, profile,
                            protected_ids=set(previous.get("current_menu", [])) if previous else None)
                        final_validation = service.final_validator.validate(repaired, profile, after)
                        if final_validation["all_passed"]:
                            menu = repaired
                            after.current_menu = after.display_order = [recipe.recipe_id for recipe in menu]
                            old_ids = previous.get("current_menu", []) if previous else []
                            kept = [recipe_id for recipe_id in old_ids if recipe_id in after.current_menu]
                            removed = [recipe_id for recipe_id in old_ids if recipe_id not in after.current_menu]
                            added = [recipe_id for recipe_id in after.current_menu if recipe_id not in old_ids]
                            response["plan_diff"] = {"kept": kept, "removed": removed, "added": added,
                                "kept_count": len(kept), "changed_count": max(len(removed), len(added))}
                            response["assistant_message"] = "已结合安全约束与餐桌结构安排：" + "、".join(recipe.name for recipe in menu) + "。"
                    if not final_validation["all_passed"]:
                        if after.ingredient_policy == "ONLY_AVAILABLE" and after.available_ingredients:
                            inventory = "、".join(after.available_ingredients)
                            return {"status": "needs_clarification", "message":
                                f"只用{inventory}，现有菜谱没能配出满足本餐要求的组合。家里还有哪些主食或配菜可以一起用？"}
                        return {"status": "needs_clarification", "message": "真实菜谱无法同时满足全部安全与定性饮食要求，请放宽一项偏好。"}
                    working["states"][key] = after.dump()
                    used_ids.update(after.current_menu)
                    all_diffs.append(response["plan_diff"])
                    replies.append(response["assistant_message"])
        # Removed days/alternatives/meal types are not carried into final output.
        valid_keys = {f"{alt}:{day}:{meal}" for alt in range(1, plan["alternatives"] + 1)
                      for day in range(1, plan["days"] + 1) for meal in plan["meals"]}
        working["states"] = {key: value for key, value in working["states"].items() if key in valid_keys}
        message = (replies[0] if len(replies) == 1 else
                   "已按各餐需求完成套餐规划或局部调整，按每天早中晚顺序展示；其余已确认餐次保留。")
        result = self._result(session_id, user_id, working, message, metrics, host_profile)
        result["changes"] = all_diffs
        return result

    def _result(self, session_id, user_id, working, message, metrics, profile):
        alternatives: list[dict[str, Any]] = []
        plan = working.get("plan") or {}
        profile = participant_profile(profile, plan)
        for alternative in range(1, plan.get("alternatives", 1) + 1):
            meals = []
            for day in range(1, plan.get("days", 1) + 1):
                for meal in plan.get("meals", ["晚餐"]):
                    state = restore_state(working["states"][f"{alternative}:{day}:{meal}"])
                    recipes = [self.repository.get(recipe_id) for recipe_id in state.current_menu]
                    nutrition = self.diet.nutrition.evaluate(recipes)
                    courses = [self.book.of(recipe).course for recipe in recipes if recipe]
                    contexts = [*state.participant_contexts, *(working.get("guest_requirements") or [])]
                    intake = self.recommender.nutrition.calculate(recipes, diners(profile, plan.get("people_count", 1), contexts), meal)
                    temperatures = [ConversationAgentService._temperature_classification(r)[0] for r in recipes]
                    meat_count = sum(bool(ConversationAgentService._animal_ingredient_evidence(r)) for r in recipes)
                    meals.append({"day": day, "meal_type": meal,
                                  "cooking_time": {"estimated_total_minutes": parallel_cooking_minutes(recipes),
                                                   "max_total_time_minutes": state.max_total_time_minutes,
                                                   "max_dish_time_minutes": state.max_dish_time_minutes,
                                                   "prepared_bases": list(dict.fromkeys(base for r in recipes for base
                                                       in ConversationResponseFormatter.prepared_bases(r))),
                                                   "basis": "按菜谱步骤估时。并行制作取最长一道，每多一道加3分钟。"},
                                  "recipes": [{"id": recipe.recipe_id, "name": recipe.name,
                                               "estimated_minutes": recipe.estimated_cooking_time,
                                               "course": self.book.of(recipe).course,
                                               "course_label": COURSE_LABELS.get(self.book.of(recipe).course, "其他")}
                                              for recipe in recipes],
                                  "structure": {"dish_count": len(recipes),
                                                "meat_count": meat_count, "vegetarian_count": len(recipes) - meat_count,
                                                "hot_count": temperatures.count("HOT"), "cold_count": temperatures.count("COLD"),
                                                "unknown_temperature_count": temperatures.count("UNKNOWN"),
                                                "cooking_methods": sorted({m for r in recipes for m in ConversationAgentService._dish_methods(r)}),
                                                "vegetable_count": sum(course == "VEG_SIDE" for course in courses),
                                                "soup_count": sum(course == "SOUP" for course in courses),
                                                "staple_count": sum(course in {"RICE", "NOODLE", "DUMPLING"} for course in courses)},
                                  "nutrition": {key: nutrition[key] for key in
                                                ("mode", "balanced", "has_staple", "has_protein", "has_vegetable", "summary")},
                                  "intake_plan": intake,
                                  "effective_constraints": EvaluationConversationService._effective_constraints(state)})
            alternatives.append({"index": alternative, "meals": meals})
        selected = working.get("selected_alternative") or 1
        selected = min(selected, len(alternatives))
        meals = alternatives[selected - 1]["meals"]
        return {"session_id": session_id, "userid": user_id, "status": "ok", "message": message,
                "participant_count": plan.get("people_count", 1), "selected_alternative": selected,
                # 比赛协议约定顶层 recipes 只有 id/name；角色等扩展信息放在 meals 里，
                # 免得严格的校验器因为多出 course 字段判我们不合法。
                "recipes": [{"id": recipe["id"], "name": recipe["name"]}
                            for meal in meals for recipe in meal["recipes"]], "meals": meals,
                "alternatives": alternatives, "llm_used": True, "llm_calls": 1,
                "intent": working.get("last_semantic", {}).get("intent"),
                "notices": ["营养估算以原方可食部投料及计划份量为依据，缺少重量或成分时仅列已知小计。"]}

    def _clarify(self, session_id, user_id, committed, query, question, metrics, parsed=None, taste_direction=None):
        result = copy.deepcopy(committed.get("result") or {
            "session_id": session_id, "userid": user_id, "recipes": [], "meals": [], "alternatives": [],
        })
        result.update({"status": "needs_clarification", "message": question, "llm_used": True, "llm_calls": 1,
                       "timing": metrics})
        committed["history"] = (committed.get("history", []) + [{"role": "user", "content": query},
                                  {"role": "assistant", "content": question}])[-24:]
        # History persists; active constraints/menu/version are unchanged.
        if parsed is not None:
            committed["pending_request"] = {"query": query, "interpretation": parsed.model_dump(mode="json")}
            if taste_direction:
                committed["pending_request"]["taste_direction"] = taste_direction
        self.sessions.save(session_id, user_id, committed)
        return result

    def _context_menu(self, committed):
        menus = []
        for key, value in committed.get("states", {}).items():
            menus.append({"slot": key, "recipes": [{"id": recipe.recipe_id, "name": recipe.name,
                           "ingredients": recipe.ingredients_raw} for recipe_id in value.get("current_menu", [])
                           if (recipe := self.repository.get(recipe_id))]})
        return menus
