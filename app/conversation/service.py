from __future__ import annotations

import copy
import logging
import math
import threading
import time
from itertools import combinations
from typing import Any

from app.conversation import ConversationState, ConversationStore, MinimalChangePlanner
from app.conversation.constraint_reducer import ConstraintReducer
from app.conversation.dish_groups import recipe_matches_dish_group
from app.conversation.intent import (
    ConstraintPatchModel,
    ConversationIntent,
    ConversationIntentParser,
    IntentAction,
    TargetScope,
    normalize_dish_type,
    normalize_ingredient,
    normalize_meal_type,
    normalize_style,
    normalize_sweetness,
)
from app.conversation.interpreter import TurnFrameInterpreter
from app.conversation.menu_diff import calculate_menu_edit_distance
from app.conversation.models import (
    ConstraintKind,
    ConstraintRecord,
    ConversationTraceRecord,
    StateDelta,
    TurnFrame,
    constraint_int_value,
)
from app.conversation.nutrition import QualitativeNutritionEvaluator
from app.conversation.ontology import FoodCategoryOntology, count_target_matches
from app.conversation.patch import ConversationStatePatcher
from app.conversation.response_formatter import ConversationResponseFormatter
from app.conversation.trace import ConversationTraceStore
from app.conversation.validation import CurrentMenuValidator, FinalConstraintValidator
from app.core import AllergenValidator, Recipe, RecipeRepository
from app.llm import LLMParseResult, LLMProvider, LLMRequiredError, LocalRuleFallbackProvider
from app.optimization import SharedIngredientOptimizer
from app.recommendation import RecommendationEligibilityPolicy

logger = logging.getLogger(__name__)


class ConversationAgentService:
    def __init__(self, repository: RecipeRepository, recommender: Any,
                 store: ConversationStore, semantic_provider: LLMProvider | None = None,
                 require_llm: bool = False, generate_model_reply: bool = True) -> None:
        self.repository, self.recommender, self.store = repository, recommender, store
        self.ontology = FoodCategoryOntology(repository.recipes)
        self.parser = ConversationIntentParser(self.ontology)
        self.patcher, self.planner = ConversationStatePatcher(), MinimalChangePlanner()
        self.interpreter = TurnFrameInterpreter(self.ontology)
        self.reducer = ConstraintReducer(self.ontology)
        self.current_validator = CurrentMenuValidator(recommender, self.ontology)
        self.final_validator = FinalConstraintValidator(self.current_validator)
        self.qualitative_nutrition = QualitativeNutritionEvaluator()
        self.response_formatter = ConversationResponseFormatter()
        self.semantic_provider = semantic_provider or LocalRuleFallbackProvider()
        self.require_llm = require_llm
        self.generate_model_reply = generate_model_reply
        self.trace_store = ConversationTraceStore()
        self._idempotency: dict[tuple[str, str], dict[str, Any]] = {}
        self._idempotency_lock = threading.RLock()

    def turn(self, conversation_id: str, profile: dict[str, Any], message: str, dish_count: int,
             client_message_id: str | None = None,
             remove_constraint_id: str | None = None) -> dict[str, Any]:
        turn_started = time.perf_counter()
        cache_key = (conversation_id, client_message_id) if client_message_id else None
        if cache_key:
            with self._idempotency_lock:
                cached = self._idempotency.get(cache_key)
            if cached is not None:
                return copy.deepcopy(cached)
        committed_state = self.store.get(conversation_id)
        state = copy.deepcopy(committed_state)
        state_checkpoint = copy.deepcopy(committed_state)
        group_mode = profile.get("_planning_mode") in {"GROUP_QUERY_ONLY", "HOUSEHOLD_SHARED_MEAL"}
        if group_mode and state.people_count is None:
            state.people_count = max(1, min(30, int(profile.get("participant_count", 1))))
        if group_mode and not state.participant_contexts and profile.get("participant_contexts"):
            state.participant_contexts = copy.deepcopy(list(profile.get("participant_contexts", [])))
        state.profile_context = {key: profile.get(key) for key in ("id", "过敏食材", "特殊人群", "健康需求", "体检指标", "口味偏好")}
        state_before = state_checkpoint.dump()
        old_ids = list(state.current_menu)
        old_menu = self._recipes(old_ids)
        intent = self.parser.parse(message, old_menu, bool(old_ids))
        semantic_analysis: dict[str, Any] | None = None
        semantic_metrics: dict[str, float | None] = {"llm_ttft_ms": None, "llm_total_ms": 0.0}
        semantic_error: str | None = None
        if self.require_llm and isinstance(self.semantic_provider, LocalRuleFallbackProvider):
            raise LLMRequiredError("智能对话要求真实千问调用，但后端未读取到有效 DASHSCOPE_API_KEY。")
        if not isinstance(self.semantic_provider, LocalRuleFallbackProvider):
            try:
                parsed, semantic_metrics = self.semantic_provider.parse_turn(
                    message, self._semantic_context(state, profile, old_menu)
                )
                semantic_analysis = parsed.model_dump()
                intent = self._merge_semantic_intent(intent, parsed, old_menu, bool(old_ids), message)
            except Exception as exc:
                if self.require_llm:
                    raise LLMRequiredError(
                        f"本轮千问调用未成功，已自动重试且未修改菜单，未使用本地模板替代。"
                        f"请稍后重试；若持续出现，再检查 API Key、模型和网络配置：{exc}"
                    ) from exc
                semantic_error = type(exc).__name__
                logger.warning("semantic_parser_provider=QWEN failed; fallback=RULE", exc_info=True)
        frame = self.interpreter.interpret(message, intent, state, old_menu)
        turn_id = state.turn_sequence + 1
        state.turn_sequence = turn_id
        focused = next((target.recipe_id for target in frame.targets if target.recipe_id), None)
        if focused:
            state.last_focus = focused
            state.last_mentioned_recipe = focused
        state_delta = StateDelta(reset_mode=frame.reset_mode)
        if frame.requires_confirmation and not frame.menu_mutation_allowed:
            intent = intent.model_copy(update={
                "action": IntentAction.CLARIFY,
                "needs_clarification": True,
                "clarification_question": "当前有多道可能符合指代的菜，请告诉我菜名或第几道。",
            })
        if intent.needs_clarification:
            response = self._response(conversation_id, profile, message, state, intent, old_ids, old_ids, None, state_before)
            response["reason_codes"] = ["CLARIFICATION_REQUIRED"]
            response["commit_status"] = "COMMITTED_NO_MENU_CHANGE"
            return self._finish_turn(response, state, profile, message, semantic_analysis, semantic_metrics,
                                     semantic_error, state_checkpoint, turn_started, frame, state_delta,
                                     client_message_id)

        if not frame.menu_mutation_allowed or intent.action in {
            IntentAction.ASK_ABOUT_DISH,
            IntentAction.ASK_ABOUT_MENU,
            IntentAction.QUERY_PLAN,
            IntentAction.CONFIRM,
            IntentAction.GENERAL_CHAT,
        }:
            response = self._response(
                conversation_id, profile, message, state, intent, old_ids, old_ids, None, state_before
            )
            response["reason_codes"] = ["NO_MUTATION_QUERY"]
            response["commit_status"] = "COMMITTED_NO_MENU_CHANGE"
            return self._finish_turn(
                response, state, profile, message, semantic_analysis, semantic_metrics,
                semantic_error, state_checkpoint, turn_started, frame, state_delta,
                client_message_id,
            )

        if intent.action in {IntentAction.UNDO, IntentAction.ROLLBACK}:
            restored = state.rollback() or old_ids
            response = self._response(conversation_id, profile, message, state, intent, old_ids, restored, None, state_before)
            response["reason_codes"] = ["ROLLBACK"]
            response["commit_status"] = "COMMITTED"
            return self._finish_turn(response, state, profile, message, semantic_analysis, semantic_metrics,
                                     semantic_error, state_checkpoint, turn_started, frame, state_delta,
                                     client_message_id)

        patch = self.patcher.apply(state, intent, turn_id)
        state_delta = self.reducer.apply(
            state, frame, turn_id, remove_constraint_id=remove_constraint_id, current_menu=old_menu,
        )
        if intent.action == IntentAction.REMOVE_CONSTRAINT:
            for event in reversed(state.events):
                if event.get("active") and any(term in str(event.get("message", "")) for term in ("不辣", "别做辣", "不吃", "不要")):
                    event["active"] = False
                    break
        default_dish_count = min(dish_count, 3) if not group_mode and intent.meal_type == "早餐" else dish_count
        if not group_mode and intent.meal_type == "夜宵":
            default_dish_count = min(dish_count, 2)
        state.dish_count = intent.dish_count or state.dish_count or default_dish_count
        if intent.people_count is not None and intent.people_count > 1 and intent.dish_count is None:
            state.dish_count = min(12, max(4, math.ceil(intent.people_count * 1.1)))
        if group_mode:
            profile["participant_count"] = state.people_count or int(profile.get("participant_count", 1))
        query = self._effective_query(state, message)
        pool_result = self.recommender.recommend(profile, query, dish_count=max(30, state.dish_count * 8))
        candidate_ids = [x["recipe_id"] for x in pool_result["menu"]]
        candidate_ids.extend(x.recipe_id for x in self.repository.recipes if x.recipe_id not in candidate_ids)
        candidate_ids = self._rank_candidates(candidate_ids, intent, state, profile)
        menu_validation = self.current_validator.validate(old_menu, profile, state)
        invalid = set(menu_validation.invalid_recipe_ids)
        seen_old_names: set[str] = set()
        for recipe in old_menu:
            normalized_name = "".join(recipe.name.split()).casefold()
            if not self.recommender._is_recommendable(recipe) or normalized_name in seen_old_names:
                invalid.add(recipe.recipe_id)
            seen_old_names.add(normalized_name)
        if state.max_total_time_minutes is not None and old_menu:
            total_cap = state.max_total_time_minutes - max(0, (state.dish_count or len(old_menu)) - 1) * 3
            invalid.update(x.recipe_id for x in old_menu if x.estimated_cooking_time > total_cap)
        invalid.update(state.rejected_recipe_ids)
        invalid.update(self._intent_targets(intent, old_menu))
        invalid.update(self._dish_group_adjustment_ids(old_menu, state))
        invalid.update(self._cardinality_adjustment_ids(old_menu, state))
        if "SHARED_INGREDIENTS" in state.style_preferences and old_menu:
            reuse = SharedIngredientOptimizer.reuse_coverage(old_menu)
            if reuse["coverage"] < .60:
                reused = set(reuse["reused_core_ingredients"])
                invalid.update(
                    recipe.recipe_id for recipe in old_menu
                    if not (SharedIngredientOptimizer.core_ingredients(recipe) & reused)
                )

        if intent.action == IntentAction.REPLAN_ALL:
            invalid.update(old_ids)
            state.rejected_recipe_ids.extend(x for x in old_ids if x not in state.rejected_recipe_ids)
        elif intent.action == IntentAction.REPLACE_ONE and old_ids:
            invalid.add(self._replacement_slot(old_menu, intent, state))
        elif intent.action in {IntentAction.INCLUDE_INGREDIENT, IntentAction.INCLUDE_TASTE,
                              IntentAction.UPDATE_CONSTRAINT, IntentAction.ADD_CONSTRAINT}:
            if old_ids and not self._menu_satisfies(old_menu, intent):
                invalid.add(self._replacement_slot(old_menu, intent, state))
        candidate_ids = self._filter_dish_group_candidates(candidate_ids, old_menu, invalid, state)
        candidate_ids = self._filter_cardinality_candidates(candidate_ids, old_menu, invalid, state)
        new_ids, diff = self.planner.patch(old_ids, candidate_ids, invalid, state.dish_count)
        if not old_ids:
            new_ids = self._select_initial(candidate_ids, state)
            diff = self.planner.patch([], candidate_ids, set(), state.dish_count)[1]
        elif group_mode and "SHARED_INGREDIENTS" in state.style_preferences:
            improved = self._improve_shared_ingredient_coverage(
                self._recipes(new_ids), self._recipes(candidate_ids[:500])
            )
            improved_ids = [recipe.recipe_id for recipe in improved]
            if improved_ids != new_ids:
                reuse_replacements = set(new_ids) - set(improved_ids)
                new_ids, diff = self.planner.patch(new_ids, improved_ids, reuse_replacements, state.dish_count)
        nutrition_improved = self._improve_nutrition_structure(
            self._recipes(new_ids), self._recipes([
                recipe_id for recipe_id in candidate_ids[:500] if recipe_id not in invalid
            ]), protected_ids=set(old_ids) - invalid
        )
        improved_ids = [recipe.recipe_id for recipe in nutrition_improved]
        if improved_ids != new_ids:
            new_ids = improved_ids
            _, diff = self.planner.patch(
                old_ids, new_ids, set(old_ids) - set(new_ids), state.dish_count
            )
        repaired = self._repair_menu_constraints(
            self._recipes(new_ids), self._recipes(candidate_ids[:800]), state, profile,
            protected_ids=set(old_ids) - invalid,
        )
        repaired_ids = [recipe.recipe_id for recipe in repaired]
        if repaired_ids != new_ids:
            new_ids = repaired_ids
            _, diff = self.planner.patch(old_ids, new_ids, set(old_ids) - set(new_ids), state.dish_count)
        final_validation = self.final_validator.validate(self._recipes(new_ids), profile, state)
        if not self._hard_commit_passed(final_validation):
            rollback_state = copy.deepcopy(state_checkpoint)
            rollback_state.turn_sequence = turn_id
            rollback_state.events.append({
                "turn_id": turn_id,
                "message": message,
                "intent": intent.action.value,
                "active": False,
                "rolled_back": True,
                "constraint_patch": {"added": {}, "removed": {}},
            })
            rollback_intent = intent.model_copy(update={
                "needs_clarification": True,
                "clarification_question": "现有真实菜谱暂时无法在不违反安全和数量要求的前提下完成调整，请换一种要求。",
            })
            response = self._response(
                conversation_id, profile, message, rollback_state, rollback_intent,
                old_ids, old_ids, pool_result, state_before, menu_validation.model_dump(mode="json"),
            )
            response["commit_status"] = "ROLLED_BACK"
            return self._finish_turn(
                response, rollback_state, profile, message, semantic_analysis, semantic_metrics,
                semantic_error, state_checkpoint, turn_started, frame, state_delta, client_message_id,
                violations=final_validation.get("dish_results", []),
            )
        edit_distance = calculate_menu_edit_distance(
            old_ids, new_ids, self._minimal_required_edits(old_menu, state),
            self._reason_codes(intent, old_menu, state),
        )
        state.save_version(new_ids, reason=intent.action.value,
                           delta=edit_distance.model_dump(mode="json"))
        state.last_replaced_recipe = edit_distance.removed[-1] if edit_distance.removed else state.last_replaced_recipe
        state.last_action = intent.action.value
        state.events.append({"turn_id": turn_id, "message": message, "intent": intent.action.value,
                             "active": True, "constraint_patch": {"added": patch.added, "removed": patch.removed}})
        state.previous_intents.append(intent.action.value)
        logger.info("conversation=%s message=%r intent=%s confidence=%.2f patch=%s old=%s keep=%s remove=%s add=%s new=%s",
                    conversation_id, message, intent.action.value, intent.confidence, patch, old_ids,
                    diff.keep, diff.remove, diff.add, new_ids)
        response = self._response(conversation_id, profile, message, state, intent, old_ids, new_ids, pool_result, state_before,
                                  menu_validation.model_dump(mode="json"))
        response["menu_edit_distance"] = edit_distance.model_dump(mode="json")
        response["reason_codes"] = edit_distance.reason_codes
        response["commit_status"] = "COMMITTED"
        return self._finish_turn(response, state, profile, message, semantic_analysis, semantic_metrics,
                                 semantic_error, state_checkpoint, turn_started, frame, state_delta,
                                 client_message_id, violations=menu_validation.model_dump(mode="json").get("dish_results", []))

    def _semantic_context(self, state: ConversationState, profile: dict[str, Any],
                          current_menu: list[Recipe]) -> dict[str, Any]:
        return {
            "profile": {key: profile.get(key) for key in
                        ("过敏食材", "特殊人群", "健康需求", "体检指标", "口味偏好")},
            "current_menu": [{"name": recipe.name, "meal_tags": recipe.meal_tags,
                              "ingredients": [item.raw_name for item in recipe.ingredients[:12]]}
                             for recipe in current_menu],
            "effective_state": {
                "meal_type": state.meal_type,
                "dish_count": state.dish_count,
                "excluded_ingredients": sorted(state.excluded_ingredients),
                "desired_ingredients": sorted(state.desired_ingredients),
                "excluded_tastes": sorted(state.excluded_tastes),
                "desired_tastes": sorted(state.desired_tastes),
                "health_goals": sorted(state.health_goals),
                "style_preferences": sorted(state.style_preferences),
                "max_dish_time_minutes": state.max_dish_time_minutes,
                "max_total_time_minutes": state.max_total_time_minutes,
                "available_ingredients": list(state.available_ingredients),
                "ingredient_policy": state.ingredient_policy,
                "choice_groups": list(state.choice_groups),
                "menu_blueprint": dict(state.menu_blueprint),
                "dish_group_counts": dict(state.dish_group_counts),
                "desired_dish_types": sorted(state.desired_dish_types),
                "people_count": state.people_count,
                "member_constraints": sorted(state.member_constraints),
            },
            "recent_history": [{"role": item.get("role"), "content": str(item.get("content", ""))[:180]}
                               for item in state.conversation_history[-6:]],
            "planning_mode": profile.get("_planning_mode", "PROFILE_AWARE_SINGLE"),
            "participant_count": state.people_count,
            "participant_contexts": state.participant_contexts,
        }

    def _merge_semantic_intent(self, local: ConversationIntent, parsed: LLMParseResult,
                               current_menu: list[Recipe], has_plan: bool, message: str = "") -> ConversationIntent:
        merged = local.model_copy(deep=True)
        semantic_action: IntentAction | None = None
        action_name = str(parsed.intent or "").strip().upper()
        action_aliases = {"NEW_PLAN": "INITIAL_PLAN", "REJECT_PLAN": "REPLAN_ALL",
                          "REPLACE_DISH": "REPLACE_ONE", "CHANGE_TASTE": "UPDATE_CONSTRAINT",
                          "CHANGE_TIME": "UPDATE_CONSTRAINT", "CLARIFICATION": "CLARIFY",
                          "ASK_DISH": "ASK_ABOUT_DISH", "ASK_MENU": "ASK_ABOUT_MENU",
                          "QUESTION_DISH": "ASK_ABOUT_DISH", "QUESTION_MENU": "ASK_ABOUT_MENU"}
        try:
            semantic_action = IntentAction(action_aliases.get(action_name, action_name))
        except ValueError:
            semantic_action = None

        deterministic_structure = bool(
            local.dish_group_counts or local.cardinality or local.exclude_categories or local.allow_categories
        )
        if semantic_action and not deterministic_structure and (local.confidence < .8 or local.action in {
            IntentAction.INITIAL_PLAN, IntentAction.ADD_CONSTRAINT, IntentAction.UPDATE_CONSTRAINT,
            IntentAction.QUERY_PLAN, IntentAction.CLARIFY,
        }):
            merged.action = semantic_action
            if has_plan and merged.action == IntentAction.INITIAL_PLAN:
                merged.action = IntentAction.ADD_CONSTRAINT

        if parsed.target_scope and not deterministic_structure:
            try:
                merged.target_scope = TargetScope(str(parsed.target_scope).strip().upper())
            except ValueError:
                pass
        current_names = {recipe.name for recipe in current_menu}
        semantic_targets = [name for name in parsed.target_recipe_names if name in current_names]
        merged.target_recipe_names = list(dict.fromkeys(merged.target_recipe_names + semantic_targets))

        def values(raw: Any) -> list[str]:
            items = raw if isinstance(raw, list) else [raw]
            return [str(item).strip() for item in items if item is not None and str(item).strip()]

        def extend_unique(target: list[str], additions: list[str]) -> None:
            target[:] = list(dict.fromkeys(target + additions))

        semantic_excluded_ingredients = False
        semantic_included_ingredients = False
        semantic_excluded_tastes = False
        semantic_included_tastes = False
        for item in parsed.constraints:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("type", "")).strip().upper()
            operator = str(item.get("operator", "SET")).strip().upper()
            raw_value = item.get("value")
            item_values = values(raw_value)
            if kind in {"INGREDIENT", "INCLUDE_INGREDIENT", "EXCLUDE_INGREDIENT"}:
                is_exclusion = operator in {"EXCLUDE", "REMOVE", "NOT"} or kind == "EXCLUDE_INGREDIENT"
                if is_exclusion:
                    semantic_excluded_ingredients = True
                    extend_unique(merged.exclude_ingredients, item_values)
                    merged.include_ingredients = [x for x in merged.include_ingredients if x not in item_values]
                else:
                    semantic_included_ingredients = True
                    extend_unique(merged.include_ingredients, [x for x in item_values if x not in merged.exclude_ingredients])
            elif kind in {"TASTE", "INCLUDE_TASTE", "EXCLUDE_TASTE"}:
                is_exclusion = operator in {"EXCLUDE", "REMOVE", "NOT"} or kind == "EXCLUDE_TASTE"
                if is_exclusion:
                    semantic_excluded_tastes = True
                    extend_unique(merged.exclude_tastes, item_values)
                    merged.include_tastes = [x for x in merged.include_tastes if x not in item_values]
                else:
                    semantic_included_tastes = True
                    extend_unique(merged.include_tastes, [x for x in item_values if x not in merged.exclude_tastes])
            elif kind in {"MAX_DISH_TIME", "MAX_TOTAL_TIME", "DISH_COUNT", "PEOPLE_COUNT"} and item_values:
                try:
                    number = int(float(item_values[0]))
                except ValueError:
                    continue
                if kind == "MAX_DISH_TIME" and 1 <= number <= 300 and local.max_total_time_minutes is None:
                    merged.max_dish_time_minutes = number
                elif kind == "MAX_TOTAL_TIME" and 1 <= number <= 600 and local.max_dish_time_minutes is None:
                    merged.max_total_time_minutes = number
                elif kind == "DISH_COUNT" and not deterministic_structure and 1 <= number <= 12:
                    merged.dish_count = number
                elif kind == "PEOPLE_COUNT" and 1 <= number <= 30:
                    merged.people_count = number
            elif kind == "MEAL_TYPE" and item_values:
                normalized_meal = normalize_meal_type(item_values[0])
                if normalized_meal:
                    merged.meal_type = local.meal_type or normalized_meal
            elif kind == "HEALTH_GOAL":
                mentioned = [value for value in item_values if value in message or value in local.health_goals]
                extend_unique(merged.health_goals, mentioned)
            elif kind == "SWEETNESS" and item_values:
                merged.sweetness_level = local.sweetness_level or normalize_sweetness(item_values[0])
            elif kind in {"AVAILABLE_INGREDIENT", "AVAILABLE_INGREDIENTS"}:
                extend_unique(merged.available_ingredients, [normalize_ingredient(value) for value in item_values])
                if operator in {"ONLY", "EXACT", "REQUIRE", "SET"}:
                    merged.ingredient_policy = local.ingredient_policy or "ONLY_AVAILABLE"
            elif kind in {"INGREDIENT_POLICY", "AVAILABLE_POLICY"} and item_values:
                policy = item_values[0].upper()
                if policy in {"ONLY", "ONLY_AVAILABLE", "EXACT"}:
                    merged.ingredient_policy = "ONLY_AVAILABLE"
                elif policy in {"PREFER", "PREFER_AVAILABLE"}:
                    merged.ingredient_policy = "PREFER_AVAILABLE"
            elif kind in {"CHOICE_GROUP", "INGREDIENT_CHOICE"}:
                choice_values = []
                if isinstance(raw_value, dict):
                    choice_values = values(raw_value.get("values"))
                    operator = str(raw_value.get("operator", operator)).upper()
                else:
                    choice_values = item_values
                if choice_values:
                    group = {"type": "INGREDIENT", "operator": "ANY_OF" if operator != "ALL_OF" else "ALL_OF",
                             "values": [normalize_ingredient(value) for value in choice_values]}
                    if group not in merged.choice_groups:
                        merged.choice_groups.append(group)
            elif kind in {"MENU_BLUEPRINT", "MENU_ROLE"}:
                if isinstance(raw_value, dict):
                    for role, count in raw_value.items():
                        normalized_role = normalize_dish_type(str(role)) or str(role).upper()
                        try:
                            merged.menu_blueprint[normalized_role] = int(count)
                        except (TypeError, ValueError):
                            continue
            elif kind in {"DISH_GROUP_COUNT", "DISH_CATEGORY_COUNT"}:
                group_name = ""
                group_count: int | None = None
                if isinstance(raw_value, dict):
                    group_name = str(raw_value.get("group") or raw_value.get("category") or "").strip()
                    raw_count = raw_value.get("count")
                    try:
                        group_count = int(raw_count) if raw_count is not None else None
                    except (TypeError, ValueError):
                        group_count = None
                elif len(item_values) >= 2:
                    group_name = item_values[0]
                    try:
                        group_count = int(item_values[1])
                    except ValueError:
                        group_count = None
                if group_name and group_count is not None and 0 <= group_count <= 12:
                    merged.dish_group_counts[group_name] = group_count
            elif kind in {"MEMBER_CONSTRAINT", "PARTICIPANT_CONSTRAINT"}:
                if isinstance(raw_value, dict):
                    context = dict(raw_value)
                    if context not in merged.participant_contexts:
                        merged.participant_contexts.append(context)
                else:
                    extend_unique(merged.member_constraints, item_values)
            if kind and raw_value is not None:
                patch_value: str | int | list[str] = item_values if isinstance(raw_value, list) else (
                    int(raw_value) if isinstance(raw_value, int) else str(raw_value)
                )
                patch = ConstraintPatchModel(type=kind, operator=operator, value=patch_value)
                if patch not in merged.patches:
                    merged.patches.append(patch)

        for item in parsed.preferences:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("type", "")).strip().upper()
            item_values = values(item.get("value"))
            if kind == "STYLE":
                extend_unique(merged.style_preferences, [value for item_value in item_values
                                                         if (value := normalize_style(item_value))])
            elif kind == "DISH_TYPE":
                extend_unique(merged.desired_dish_types, [value for item_value in item_values
                                                         if (value := normalize_dish_type(item_value))])
            elif kind == "AVAILABLE_INGREDIENT":
                extend_unique(merged.available_ingredients, [normalize_ingredient(value) for value in item_values])

        merged.meal_type = normalize_meal_type(merged.meal_type)
        merged.sweetness_level = normalize_sweetness(merged.sweetness_level)
        merged.style_preferences = list(dict.fromkeys(
            value for item in merged.style_preferences if (value := normalize_style(item))
        ))
        merged.desired_dish_types = list(dict.fromkeys(
            value for item in merged.desired_dish_types if (value := normalize_dish_type(item))
        ))
        merged.available_ingredients = list(dict.fromkeys(normalize_ingredient(value)
                                                          for value in merged.available_ingredients))
        choice_set = {str(value) for group in merged.choice_groups if group.get("operator") == "ANY_OF"
                      for value in group.get("values", [])}
        if choice_set:
            merged.include_ingredients = [value for value in merged.include_ingredients if value not in choice_set]

        if merged.action in {IntentAction.INITIAL_PLAN, IntentAction.ADD_CONSTRAINT, IntentAction.UPDATE_CONSTRAINT}:
            if semantic_excluded_ingredients:
                merged.action = IntentAction.EXCLUDE_INGREDIENT
            elif semantic_excluded_tastes:
                merged.action = IntentAction.EXCLUDE_TASTE
            elif semantic_included_ingredients:
                merged.action = IntentAction.INCLUDE_INGREDIENT
            elif semantic_included_tastes:
                merged.action = IntentAction.INCLUDE_TASTE

        actionable_structure = bool(
            merged.member_constraints or merged.choice_groups or merged.menu_blueprint or merged.dish_group_counts
            or merged.cardinality or merged.exclude_categories or merged.allow_categories
        )
        if local.dish_group_counts:
            # A deterministic menu-grounded category count is more specific than a
            # model-proposed whole-menu count or replan action.
            merged.action = local.action
            merged.target_scope = local.target_scope
            merged.dish_count = local.dish_count
            merged.dish_group_counts.update(local.dish_group_counts)
        if local.cardinality or local.exclude_categories or local.allow_categories:
            merged.action = local.action
            merged.target_scope = local.target_scope
            merged.cardinality = list(local.cardinality)
            merged.exclude_categories = list(local.exclude_categories)
            merged.allow_categories = list(local.allow_categories)
        if parsed.clarification_needed and local.confidence < .8 and not actionable_structure:
            merged.action = IntentAction.CLARIFY
            merged.needs_clarification = True
            merged.clarification_question = parsed.clarification_question or "请再具体说明一下你希望如何调整当前菜单。"
        elif actionable_structure:
            merged.needs_clarification = False
            merged.clarification_question = None
        merged.confidence = max(merged.confidence, .9)
        return merged

    def _finish_turn(self, response: dict[str, Any], state: ConversationState, profile: dict[str, Any],
                     message: str, semantic_analysis: dict[str, Any] | None,
                     semantic_metrics: dict[str, float | None], semantic_error: str | None,
                     state_checkpoint: ConversationState, turn_started: float,
                     turn_frame: TurnFrame, state_delta: StateDelta,
                     client_message_id: str | None = None,
                     violations: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        local_provider = isinstance(self.semantic_provider, LocalRuleFallbackProvider)
        provider_name = type(self.semantic_provider).__name__.removesuffix("Provider").upper()
        parser_provider = provider_name if semantic_analysis is not None else ("RULE" if local_provider else "RULE_FALLBACK")
        reply_provider = "TEMPLATE" if self.generate_model_reply or local_provider else "GROUNDED"
        reply_metrics: dict[str, float | None] = {"llm_ttft_ms": None, "llm_total_ms": 0.0}
        reply_error: str | None = None

        if self.generate_model_reply and not local_provider:
            reply_context = {
                "user_message": message,
                "profile_constraints": {key: profile.get(key) for key in
                                        ("过敏食材", "特殊人群", "健康需求", "口味偏好")},
                "recent_history": state.conversation_history[-8:],
                "intent": response.get("intent"),
                "effective_constraints": response.get("effective_constraints"),
                "current_menu": [{"name": item.get("name"),
                                  "ingredients": list(item.get("ingredients", []))[:12],
                                  "estimated_minutes": item.get("estimated_minutes"),
                                  "matched_evidence": item.get("evidence", {}).get("matched_preferences", [])}
                                 for item in response.get("current_menu", [])],
                "plan_diff": self._named_plan_diff(response.get("plan_diff", {})),
                "validation": response.get("validation"),
                "constraint_validation": {
                    "all_passed": response.get("constraint_validation", {}).get("all_passed"),
                    "estimated_total_minutes": response.get("constraint_validation", {}).get("estimated_total_minutes"),
                    "total_time_passed": response.get("constraint_validation", {}).get("total_time_passed"),
                },
                "needs_clarification": response.get("needs_clarification", False),
                "safe_template_reply": response.get("assistant_message"),
            }
            try:
                generated_reply, reply_metrics = self.semantic_provider.generate_reply(reply_context)
                if generated_reply and self._reply_respects_menu(generated_reply, response):
                    response["assistant_message"] = generated_reply
                    reply_provider = provider_name
                elif generated_reply:
                    reply_error = "UNVALIDATED_RECIPE_REFERENCE"
                    logger.warning("llm_reply_rejected reason=unvalidated_recipe_reference")
            except Exception as exc:
                reply_error = type(exc).__name__
                logger.warning("response_generator_provider=QWEN failed; fallback=TEMPLATE", exc_info=True)

        if self.require_llm and self.generate_model_reply and reply_provider != provider_name:
            self.store.replace(state.conversation_id, state_checkpoint)
            reason = reply_error or "EMPTY_MODEL_REPLY"
            raise LLMRequiredError(
                f"本轮千问回答生成失败，菜单与对话状态已回滚，未使用本地模板替代：{reason}"
            )

        state.conversation_history.append({"role": "user", "content": message})
        state.conversation_history.append({"role": "assistant", "content": str(response["assistant_message"])})
        state.conversation_history[:] = state.conversation_history[-20:]
        self.store.replace(state.conversation_id, state)
        response["state_after"] = state.dump()
        response["turn_id"] = state.turn_sequence
        response["client_message_id"] = client_message_id
        response["turn_frame"] = turn_frame.model_dump(mode="json")
        response["state_delta"] = state_delta.model_dump(mode="json")
        response["semantic_parser_provider"] = parser_provider
        response["response_generator_provider"] = reply_provider
        response["semantic_analysis"] = semantic_analysis
        response["llm_used"] = semantic_analysis is not None or reply_provider == provider_name
        response["model_call_count"] = int(semantic_analysis is not None) + int(reply_provider == provider_name)
        response["llm_fallback_reason"] = semantic_error or reply_error
        response["llm_metrics"] = {"semantic_parse": semantic_metrics, "response_generation": reply_metrics}
        end_to_end_ms = (time.perf_counter() - turn_started) * 1000
        model_total_ms = float(semantic_metrics.get("llm_total_ms") or 0) + float(reply_metrics.get("llm_total_ms") or 0)
        response["performance_ms"] = {
            "llm_first_response_ms": semantic_metrics.get("llm_ttft_ms"),
            "semantic_parse_ms": semantic_metrics.get("llm_total_ms"),
            "reply_generation_ms": reply_metrics.get("llm_total_ms"),
            "model_total_ms": round(model_total_ms, 3),
            "application_ms": round(max(0.0, end_to_end_ms - model_total_ms), 3),
            "end_to_end_ms": round(end_to_end_ms, 3),
        }
        self.trace_store.append(ConversationTraceRecord(
            conversation_id=state.conversation_id,
            turn_id=state.turn_sequence,
            client_message_id=client_message_id,
            message=message,
            turn_frame=turn_frame.model_dump(mode="json"),
            state_before=state_checkpoint.dump(),
            state_delta=state_delta.model_dump(mode="json"),
            state_after=state.dump(),
            menu_before=list(state_checkpoint.current_menu),
            violations=violations or [],
            planner_decision={
                "plan_diff": response.get("plan_diff", {}),
                "menu_edit_distance": response.get("menu_edit_distance", {}),
                "reason_codes": response.get("reason_codes", []),
                "commit_status": response.get("commit_status", "COMMITTED"),
            },
            menu_after=list(state.current_menu),
            validation=response.get("constraint_validation", {}),
            response_evidence={
                "assistant_message": response.get("assistant_message"),
                "semantic_parser_provider": parser_provider,
                "response_generator_provider": reply_provider,
            },
        ))
        if client_message_id:
            with self._idempotency_lock:
                self._idempotency[(state.conversation_id, client_message_id)] = copy.deepcopy(response)
                if len(self._idempotency) > 2000:
                    for key in list(self._idempotency)[:500]:
                        self._idempotency.pop(key, None)
        return response

    def _named_plan_diff(self, diff: dict[str, Any]) -> dict[str, Any]:
        result = dict(diff)
        for key in ("kept", "removed", "added"):
            result[key] = [recipe.name for recipe in self._recipes(list(diff.get(key, [])))]
        return result

    def _reply_respects_menu(self, reply: str, response: dict[str, Any]) -> bool:
        diff = response.get("plan_diff", {})
        allowed_ids = set(diff.get("kept", [])) | set(diff.get("removed", [])) | set(diff.get("added", []))
        allowed_names = {recipe.name for recipe in self._recipes(list(allowed_ids))}
        allowed_names.update(str(item.get("name", "")) for item in response.get("current_menu", []))
        mentioned_known_names = {recipe.name for recipe in self.repository.recipes if recipe.name in reply}
        foreign_names = mentioned_known_names - allowed_names
        return all(any(name in allowed_name for allowed_name in allowed_names) for name in foreign_names)

    def _response(self, conversation_id: str, profile: dict[str, Any], message: str, state: ConversationState,
                  intent: ConversationIntent, old_ids: list[str], new_ids: list[str], base: dict[str, Any] | None,
                  state_before: dict[str, Any], previous_validation: dict[str, Any] | None = None) -> dict[str, Any]:
        kept = [x for x in old_ids if x in new_ids]
        removed = [x for x in old_ids if x not in new_ids]
        added = [x for x in new_ids if x not in old_ids]
        menu = [self.recommender._menu_item(x, profile, message, [str(v) for v in profile.get("过敏食材", [])], [], [])
                for x in self._recipes(new_ids)]
        changed_count = max(len(removed), len(added))
        diff = {"kept": kept, "removed": removed, "added": added, "changed_count": changed_count,
                "change_count": changed_count,
                "kept_count": len(kept), "minimal_change_score": len(kept) / len(old_ids) if old_ids else 1.0}
        constraint_validation = self.final_validator.validate(self._recipes(new_ids), profile, state)
        inventory_shortage = (
            state.ingredient_policy == "ONLY_AVAILABLE"
            and not constraint_validation.get("available_ingredients_coverage_passed", True)
        )
        assistant = self.response_formatter.render(
            intent=intent,
            message=message,
            menu=self._recipes(new_ids),
            kept=self._recipes(kept),
            removed=self._recipes(removed),
            added=self._recipes(added),
            constraint_validation=constraint_validation,
            inventory_shortage=inventory_shortage,
        )
        validation = {"allergen_passed": all(not any(x["type"] == "ALLERGEN" for x in dish["violations"])
                                              for dish in constraint_validation["dish_results"]),
                      "taboo_ingredients_passed": all(not any(x["type"] == "EXCLUDE_INGREDIENT" for x in dish["violations"])
                                                      for dish in constraint_validation["dish_results"]),
                      "recipe_authenticity_passed": self.recommender.authenticity.validate(self._recipes(new_ids))}
        response = {"conversation_id": conversation_id, "assistant_message": assistant,
                "intent": intent.model_dump(mode="json"), "effective_constraints": self._effective_constraints(state),
                "current_menu": menu, "menu": menu, "plan_diff": diff, "menu_version": state.menu_version,
                "needs_clarification": intent.needs_clarification or inventory_shortage,
                "conflicts": (base or {}).get("conflicts", []) + ([{
                    "type": "RECIPE_COVERAGE_SHORTAGE",
                    "message": "现有真实菜谱不足以仅用当前食材组成完整正餐",
                }] if inventory_shortage else []),
                "validation": validation, "state_before": state_before, "state_after": state.dump(),
                "constraint_validation": constraint_validation, "previous_menu_validation": previous_validation,
                "qualitative_nutrition": self.qualitative_nutrition.evaluate(self._recipes(new_ids), state.health_goals),
                "active_requirements": [x["message"] for x in state.events if x.get("active", True)],
                "suggestions": self._next_suggestions(state, self._recipes(new_ids))}
        if profile.get("_planning_mode") in {"GROUP_QUERY_ONLY", "HOUSEHOLD_SHARED_MEAL"} or (state.people_count or 0) > 1:
            participant_count = state.people_count or int(profile.get("participant_count", 1))
            response.update({
                "participant_count": participant_count,
                "planning_mode": ("GROUP_QUERY_ONLY_CONVERSATION" if profile.get("_planning_mode") == "GROUP_QUERY_ONLY"
                                  else "PROFILE_AWARE_MULTI_PERSON_CONVERSATION"),
                "group_analysis": self._group_analysis(self._recipes(new_ids), participant_count, state),
                "optimization": (base or {}).get("optimization", {}),
            })
        return response

    @staticmethod
    def _next_suggestions(state: ConversationState, menu: list[Recipe]) -> list[str]:
        """Offer contextual next turns without exposing parser or planner internals."""
        values: list[str] = []
        if menu:
            values.append("只换一道菜")
            values.append("看看还缺哪些食材")
        if state.time_limit is None and state.max_dish_time_minutes is None and state.max_total_time_minutes is None:
            values.append("半小时内做好")
        if not state.excluded_ingredients:
            values.append("我有一种食材不想吃")
        if not state.desired_tastes:
            values.append("口味清淡一点")
        elif any("辣" in str(value) for value in state.desired_tastes):
            values.append("少一点辣")
        if state.menu_history:
            values.append("回到上一版")
        return list(dict.fromkeys(values))[:4]

    def _group_analysis(self, menu: list[Recipe], participant_count: int,
                        state: ConversationState) -> dict[str, Any]:
        dish_classification: list[dict[str, Any]] = []
        temperature_classification: list[dict[str, Any]] = []
        method_classification: list[dict[str, Any]] = []
        meat: list[str] = []
        vegetarian: list[str] = []
        hot: list[str] = []
        cold: list[str] = []
        unknown_temperature: list[str] = []
        methods: set[str] = set()

        for recipe in menu:
            animal_evidence = self._animal_ingredient_evidence(recipe)
            dish_type = "MEAT" if animal_evidence else "VEGETARIAN"
            (meat if animal_evidence else vegetarian).append(recipe.name)
            dish_classification.append({
                "recipe_id": recipe.recipe_id,
                "name": recipe.name,
                "category": dish_type,
                "category_label": "荤菜" if animal_evidence else "素菜",
                "evidence": animal_evidence,
            })

            temperature, temperature_evidence = self._temperature_classification(recipe)
            if temperature == "COLD":
                cold.append(recipe.name)
            elif temperature == "HOT":
                hot.append(recipe.name)
            else:
                unknown_temperature.append(recipe.name)
            temperature_classification.append({
                "recipe_id": recipe.recipe_id,
                "name": recipe.name,
                "category": temperature,
                "category_label": {"HOT": "热菜", "COLD": "冷菜", "UNKNOWN": "未识别"}[temperature],
                "evidence": temperature_evidence,
            })

            dish_methods = self._dish_methods(recipe)
            methods.update(dish_methods)
            method_classification.append({
                "recipe_id": recipe.recipe_id,
                "name": recipe.name,
                "methods": dish_methods,
            })
        spicy_results = [self.current_validator.spicy.evaluate(recipe)[0] for recipe in menu]
        needs_spicy_choice = "MEMBER_SPICY" in state.member_constraints
        needs_non_spicy_choice = "MEMBER_NO_SPICY" in state.member_constraints
        member_checks = {
            "spicy_option_available": (not needs_spicy_choice) or any(not passed for passed in spicy_results),
            "non_spicy_option_available": (not needs_non_spicy_choice) or any(spicy_results),
        }
        qualitative = self.qualitative_nutrition.evaluate(menu, state.health_goals)
        ingredient_reuse = SharedIngredientOptimizer.reuse_coverage(menu)
        per_person = [
            {"participant": f"guest-{index}", "mode": "EQUAL_SHARE_QUALITATIVE",
             "assessment": qualitative["summary"], "quantitative_available": False,
             "reason": "正式菜谱未提供可验证份量及营养数值，不生成伪精确摄入量。"}
            for index in range(1, participant_count + 1)
        ]
        return {
            "constraint_satisfaction": all(member_checks.values()),
            "member_checks": member_checks,
            "dish_balance": {
                # 荤菜和素菜采用互斥分类，同一道菜不再被重复计入两边。
                "meat_dish_count": len(meat), "vegetarian_dish_count": len(vegetarian),
                "protein_dish_count": len(meat), "vegetable_dish_count": len(vegetarian),
                "meat_vegetable_ratio": f"{len(meat)}:{len(vegetarian)}",
                "dish_classification": dish_classification,
                "hot_dish_count": len(hot), "cold_dish_count": len(cold),
                "temperature_unknown_count": len(unknown_temperature),
                "hot_cold_ratio": f"{len(hot)}:{len(cold)}",
                "temperature_classification": temperature_classification,
                "cooking_methods": sorted(methods),
                "cooking_method_diversity": len(methods),
                "method_classification": method_classification,
            },
            "ingredient_reuse": {
                **ingredient_reuse,
                "requested": "SHARED_INGREDIENTS" in state.style_preferences,
                "target": .60 if "SHARED_INGREDIENTS" in state.style_preferences else None,
                "metric": "菜单中至少共享一种非基础调味食材的菜品覆盖率",
            },
            "nutrition_by_participant": per_person,
            "nutrition_confidence": 0.0,
            "meal_structure": qualitative,
        }

    @staticmethod
    def _animal_ingredient_evidence(recipe: Recipe) -> list[str]:
        """Return concrete animal-ingredient evidence for an exclusive meat/vegetarian split."""
        animal_terms = (
            "猪", "牛", "羊", "鸡", "鸭", "鹅", "鸽", "兔",
            "鱼", "虾", "蟹", "螃蟹", "鱿鱼", "章鱼", "墨鱼", "贝", "蛤", "蚝", "花甲",
            "肉", "排骨", "火腿", "培根", "腊肠", "香肠", "肝", "肚", "蹄", "骨",
        )
        plant_exceptions = ("鸡腿菇", "鸡精", "鱼腥草", "牛蒡", "素鸡", "素肉", "猪油", "牛油", "黄油", "动物油")
        evidence: list[str] = []
        for ingredient in recipe.ingredients:
            name = ingredient.canonical_name or ingredient.raw_name
            if not name or any(exception in name for exception in plant_exceptions):
                continue
            if any(name == term or name.startswith(term) for term in SharedIngredientOptimizer.pantry_terms):
                continue
            if any(term in name for term in animal_terms):
                evidence.append(name)
        return list(dict.fromkeys(evidence))

    @staticmethod
    def _temperature_classification(recipe: Recipe) -> tuple[str, list[str]]:
        cold_terms = ("凉拌", "冷盘", "冷菜", "沙拉", "刺身", "生腌", "冰镇", "冰淇淋", "凉粉", "冷面")
        hot_terms = ("蒸", "煮", "炒", "炖", "焖", "烤", "煎", "炸", "烧", "焗", "汆", "烫", "煲")
        cold_evidence = [term for term in cold_terms if term in recipe.name]
        if cold_evidence:
            return "COLD", cold_evidence
        hot_evidence = [method for method in ConversationAgentService._dish_methods(recipe) if method in hot_terms]
        if not hot_evidence and any(term in recipe.name for term in ("饺", "包子", "馒头", "粥", "汤", "羹")):
            hot_evidence = ["热食菜名"]
        return ("HOT", hot_evidence) if hot_evidence else ("UNKNOWN", [])

    @staticmethod
    def _dish_methods(recipe: Recipe) -> list[str]:
        # 以结构化步骤为主，仅从菜名补足明确方式；不把“烧热锅”“拌匀”等准备动作误计为烹饪方式。
        vocabulary = ("蒸", "煮", "炒", "炖", "焖", "烤", "煎", "炸", "烧", "焗", "汆", "烫", "煲", "拌")
        return list(dict.fromkeys([
            *[method for method in recipe.cooking_methods if method],
            *[method for method in vocabulary if method in recipe.name],
        ]))

    def _invalid_ids(self, menu: list[Recipe], profile: dict[str, Any], state: ConversationState) -> set[str]:
        allergens = [str(x) for x in profile.get("过敏食材", [])]
        return {recipe.recipe_id for recipe in menu if AllergenValidator.validate(recipe, allergens)
                or any(self.recommender._has_ingredient(recipe, x) for x in state.excluded_ingredients)
                or any(x in recipe.taste_tags or x in (recipe.labels_raw or "") for x in state.excluded_tastes)
                or (state.time_limit is not None and recipe.estimated_cooking_time > state.time_limit)}

    def _intent_targets(self, intent: ConversationIntent, menu: list[Recipe]) -> set[str]:
        names = set(intent.target_recipe_names)
        return {x.recipe_id for x in menu if x.recipe_id in intent.target_recipe_ids or x.name in names}

    @staticmethod
    def _dish_group_adjustment_ids(menu: list[Recipe], state: ConversationState) -> set[str]:
        """Legacy category caps are MAX constraints; never add a dish to reach the cap."""
        invalid: set[str] = set()
        for group, expected in state.dish_group_counts.items():
            matching = [recipe for recipe in menu if recipe_matches_dish_group(recipe, group)]
            if len(matching) > expected:
                invalid.update(recipe.recipe_id for recipe in matching[expected:])
        return invalid

    def _filter_dish_group_candidates(
        self,
        candidate_ids: list[str],
        old_menu: list[Recipe],
        invalid_ids: set[str],
        state: ConversationState,
    ) -> list[str]:
        if not state.dish_group_counts:
            return candidate_ids
        kept = [recipe for recipe in old_menu if recipe.recipe_id not in invalid_ids]
        counts = {
            group: sum(recipe_matches_dish_group(recipe, group) for recipe in kept)
            for group in state.dish_group_counts
        }
        kept_ids = {recipe.recipe_id for recipe in kept}
        filtered: list[str] = []
        for recipe_id in candidate_ids:
            if recipe_id in invalid_ids:
                continue
            if recipe_id in kept_ids:
                filtered.append(recipe_id)
                continue
            recipe = self.repository.get(recipe_id)
            if recipe is None:
                continue
            exceeds = any(
                recipe_matches_dish_group(recipe, group) and counts[group] >= expected
                for group, expected in state.dish_group_counts.items()
            )
            if exceeds:
                continue
            filtered.append(recipe_id)
            for group in state.dish_group_counts:
                if recipe_matches_dish_group(recipe, group):
                    counts[group] += 1
        return filtered

    def _cardinality_adjustment_ids(self, menu: list[Recipe], state: ConversationState) -> set[str]:
        invalid: set[str] = set()
        for raw in state.count_constraints:
            record = ConstraintRecord.model_validate(raw)
            if record.target_type.value == "DISH":
                continue
            matching = [recipe for recipe in menu if count_target_matches(
                recipe, record.target_type.value, record.target, self.ontology,
            )]
            expected = constraint_int_value(record.value)
            if record.type in {ConstraintKind.MAX_COUNT, ConstraintKind.EXACT_COUNT} and len(matching) > expected:
                invalid.update(recipe.recipe_id for recipe in matching[expected:])
            if record.type in {ConstraintKind.MIN_COUNT, ConstraintKind.EXACT_COUNT} and len(matching) < expected:
                shortage = expected - len(matching)
                replaceable = [recipe for recipe in reversed(menu)
                               if recipe.recipe_id not in invalid and recipe not in matching]
                invalid.update(recipe.recipe_id for recipe in replaceable[:shortage])
        return invalid

    def _filter_cardinality_candidates(
        self,
        candidate_ids: list[str],
        old_menu: list[Recipe],
        invalid_ids: set[str],
        state: ConversationState,
    ) -> list[str]:
        records = [ConstraintRecord.model_validate(item) for item in state.count_constraints]
        records = [item for item in records if item.target_type.value != "DISH"]
        if not records:
            return candidate_ids
        kept = [recipe for recipe in old_menu if recipe.recipe_id not in invalid_ids]
        counts = {
            item.constraint_id: sum(count_target_matches(
                recipe, item.target_type.value, item.target, self.ontology,
            ) for recipe in kept)
            for item in records
        }
        accepted: list[str] = []
        for recipe_id in candidate_ids:
            recipe = self.repository.get(recipe_id)
            if recipe is None or recipe_id in invalid_ids:
                continue
            blocked = False
            for record in records:
                matches = count_target_matches(recipe, record.target_type.value, record.target, self.ontology)
                if (matches and record.type in {ConstraintKind.MAX_COUNT, ConstraintKind.EXACT_COUNT}
                        and counts[record.constraint_id] >= constraint_int_value(record.value)):
                    blocked = True
                    break
            if blocked:
                continue
            accepted.append(recipe_id)
        shortages = [record for record in records if record.type in {ConstraintKind.MIN_COUNT, ConstraintKind.EXACT_COUNT}
                     and counts[record.constraint_id] < constraint_int_value(record.value)]
        if shortages:
            def satisfies_shortage(recipe_id: str) -> bool:
                recipe = self.repository.get(recipe_id)
                return bool(recipe and any(count_target_matches(
                    recipe, record.target_type.value, record.target, self.ontology,
                ) for record in shortages))

            accepted.sort(key=lambda recipe_id: not satisfies_shortage(recipe_id))
        return accepted

    def _repair_cardinality(self, menu: list[Recipe], candidates: list[Recipe],
                            state: ConversationState, protected_ids: set[str]) -> list[Recipe]:
        result = list(menu)
        for raw in state.count_constraints:
            record = ConstraintRecord.model_validate(raw)
            if record.target_type.value == "DISH":
                continue
            expected = constraint_int_value(record.value)

            def matches(recipe: Recipe, target_type: str = record.target_type.value,
                        target: str = record.target) -> bool:
                return count_target_matches(recipe, target_type, target, self.ontology)

            matching_indexes = [index for index, recipe in enumerate(result) if matches(recipe)]
            if record.type in {ConstraintKind.MAX_COUNT, ConstraintKind.EXACT_COUNT}:
                for index in matching_indexes[expected:]:
                    candidate = next((item for item in candidates if item not in result and not matches(item)), None)
                    if candidate is not None:
                        result[index] = candidate
            if record.type in {ConstraintKind.MIN_COUNT, ConstraintKind.EXACT_COUNT}:
                while sum(matches(recipe) for recipe in result) < expected:
                    candidate = next((item for item in candidates if item not in result and matches(item)), None)
                    replaceable = [index for index, recipe in enumerate(result)
                                   if not matches(recipe) and recipe.recipe_id not in protected_ids]
                    if candidate is None or not replaceable:
                        break
                    result[replaceable[-1]] = candidate
        return result

    def _minimal_required_edits(self, menu: list[Recipe], state: ConversationState) -> int:
        target_count = state.dish_count or len(menu)
        required = abs(target_count - len(menu))
        required = max(
            required,
            len(self.current_validator.validate(menu, state.profile_context, state).invalid_recipe_ids),
        )
        missing_ingredients = sum(
            not any(self.recommender._has_ingredient(recipe, target) for recipe in menu)
            for target in state.desired_ingredients
        )
        required = max(required, missing_ingredients)
        if any(
            not any(self.current_validator.supports_style(recipe, style) for recipe in menu)
            for style in state.style_preferences
        ):
            required = max(required, 1)
        for raw in state.count_constraints:
            record = ConstraintRecord.model_validate(raw)
            if record.target_type.value == "DISH":
                actual = len(menu)
            else:
                actual = sum(count_target_matches(
                    recipe, record.target_type.value, record.target, self.ontology,
                ) for recipe in menu)
            expected = constraint_int_value(record.value)
            if record.type == ConstraintKind.MAX_COUNT:
                required = max(required, max(0, actual - expected))
            elif record.type == ConstraintKind.MIN_COUNT:
                required = max(required, max(0, expected - actual))
            else:
                required = max(required, abs(actual - expected))
        return required

    @staticmethod
    def _reason_codes(intent: ConversationIntent, menu: list[Recipe], state: ConversationState) -> list[str]:
        codes: list[str] = []
        if state.excluded_categories:
            codes.append("REPLACE_CATEGORY_EXCLUDED")
        if state.count_constraints:
            codes.append("REPLACE_COUNT_OVERFLOW")
        if intent.action in {IntentAction.REPLACE_ONE, IntentAction.REPLACE_SPECIFIC_DISH}:
            codes.append("REPLACE_USER_REJECTION")
        if not codes and menu:
            codes.append("KEEP_ALREADY_VALID")
        return codes

    @staticmethod
    def _hard_commit_passed(validation: dict[str, Any]) -> bool:
        blocking_types = {"ALLERGEN", "EXCLUDE_INGREDIENT", "EXCLUDE_CATEGORY", "MEAL_TYPE"}
        hard_dishes_pass = all(
            not any(item.get("type") in blocking_types for item in dish.get("violations", []))
            for dish in validation.get("dish_results", [])
        )
        return bool(
            hard_dishes_pass
            and validation.get("recommendation_eligibility_passed", True)
            and validation.get("count_constraints_passed", True)
            and validation.get("dish_count_passed", True)
            and validation.get("menu_blueprint", {}).get("passed", True)
            and validation.get("member_constraints", {}).get("passed", True)
            and validation.get("total_time_passed", True)
        )

    def _replacement_slot(
        self,
        menu: list[Recipe],
        intent: ConversationIntent,
        state: ConversationState,
    ) -> str:
        protected: set[str] = set()
        for target in (*state.desired_ingredients, *state.available_ingredients):
            supporters = [recipe for recipe in menu if self.recommender._has_ingredient(recipe, target)]
            if len(supporters) == 1:
                protected.add(supporters[0].recipe_id)
        for choice_group in state.choice_groups:
            supporters = [recipe for recipe in menu if any(
                self.recommender._has_ingredient(recipe, str(value))
                for value in choice_group.get("values", [])
            )]
            if len(supporters) == 1:
                protected.add(supporters[0].recipe_id)
        for style in state.style_preferences:
            supporters = [
                recipe for recipe in menu if self.current_validator.supports_style(recipe, style)
            ]
            if len(supporters) == 1:
                protected.add(supporters[0].recipe_id)
        replaceable = [recipe for recipe in reversed(menu) if recipe.recipe_id not in protected]
        for recipe in replaceable:
            if intent.include_tastes and not any(x in recipe.taste_tags or x in (recipe.labels_raw or "") for x in intent.include_tastes):
                return recipe.recipe_id
            if intent.include_ingredients and not any(self.recommender._has_ingredient(recipe, x) for x in intent.include_ingredients):
                return recipe.recipe_id
        return (replaceable[0] if replaceable else menu[-1]).recipe_id

    def _rank_candidates(self, ids: list[str], intent: ConversationIntent, state: ConversationState,
                         profile: dict[str, Any]) -> list[str]:
        recipes = self._recipes(ids)
        total_cap = (state.max_total_time_minutes - max(0, (state.dish_count or 1) - 1) * 3
                     if state.max_total_time_minutes is not None else None)
        condiment_suffixes = ("酱", "蘸料", "调味汁", "油醋汁", "辣椒油")
        specifically_requested = set(intent.include_ingredients) | set(state.desired_ingredients)
        allowed = [x for x in recipes if self.recommender._is_recommendable(x)
                   and self.current_validator.validate([x], profile, state).passed
                   and not x.name.endswith(condiment_suffixes)
                   and (not RecommendationEligibilityPolicy.is_beverage(x)
                        or any(self.recommender._has_ingredient(x, item) for item in specifically_requested))
                   and (not RecommendationEligibilityPolicy.is_dessert(x)
                        or any(self.recommender._has_ingredient(x, item) for item in specifically_requested))
                   and (total_cap is None or x.estimated_cooking_time <= total_cap)]
        unique_allowed: list[Recipe] = []
        seen_names: set[str] = set()
        for recipe in allowed:
            normalized_name = "".join(recipe.name.split()).casefold()
            if normalized_name in seen_names:
                continue
            seen_names.add(normalized_name)
            unique_allowed.append(recipe)
        allowed = unique_allowed
        wanted_tastes = intent.include_tastes or sorted(state.desired_tastes)
        wanted_ingredients = intent.include_ingredients or sorted(state.desired_ingredients)
        def score(recipe: Recipe) -> int:
            value = 10 * sum(x in recipe.taste_tags or x in (recipe.labels_raw or "") for x in wanted_tastes)
            value += 10 * sum(self.recommender._has_ingredient(recipe, x) for x in wanted_ingredients)
            for group in state.choice_groups:
                if group.get("operator") == "ANY_OF" and any(
                    self.recommender._has_ingredient(recipe, str(target)) for target in group.get("values", [])
                ):
                    value += 20
            if "LOW_COMPLEXITY" in state.style_preferences: value += max(0, 30-recipe.estimated_cooking_time)//5
            if "HOME_STYLE" in state.style_preferences and "家常" in recipe.document: value += 3
            if "LIGHT" in state.style_preferences and any(x in recipe.document for x in ("清淡", "清爽")): value += 3
            if "LIGHT_FRESH" in state.style_preferences:
                value += 6 * sum(x in recipe.document for x in ("清淡", "清爽", "凉拌", "白灼", "清蒸"))
            if "SUMMER_FRIENDLY" in state.style_preferences:
                value += 5 * sum(x in recipe.document for x in ("清爽", "凉拌", "白灼", "黄瓜", "冬瓜"))
            if "WARM_STOMACH" in state.style_preferences and any(x in recipe.document for x in ("粥", "汤", "羹", "炖")): value += 3
            if "SOFT_TEXTURE" in state.style_preferences and any(x in recipe.document for x in ("粥", "羹", "蒸", "炖", "软")): value += 3
            if "BLOOD_QI_SUPPORT" in state.style_preferences:
                value += 4 * sum(x in recipe.document for x in ("红枣", "红豆", "牛肉", "瘦肉", "猪肝", "菠菜", "木耳"))
            if "FAT_LOSS" in state.style_preferences:
                value += 5 * sum(x in recipe.document for x in ("减脂", "清蒸", "白灼", "蔬菜", "鸡胸"))
            if "PRESENTABLE" in state.style_preferences and any(x in recipe.document for x in ("宴请", "节日", "家宴")): value += 4
            if "HOT_SERVING" in state.style_preferences and self._temperature_classification(recipe)[0] == "HOT": value += 8
            if "MILD_SIDE_DISH" in state.style_preferences and RecommendationEligibilityPolicy.is_side_dish(recipe):
                value += 8 if self.current_validator.spicy.evaluate(recipe)[0] else -12
                value += 4 * sum(x in recipe.document for x in ("清淡", "清爽", "凉拌", "白灼"))
            if "SOUP" in state.desired_dish_types and RecommendationEligibilityPolicy.is_soup(recipe): value += 12
            if "NOODLE" in state.desired_dish_types and RecommendationEligibilityPolicy.is_noodle(recipe): value += 12
            if "SIDE_DISH" in state.desired_dish_types and RecommendationEligibilityPolicy.is_side_dish(recipe): value += 6
            if state.available_ingredients:
                value += 3 * sum(self.recommender._has_ingredient(recipe, x) for x in state.available_ingredients)
                value -= sum(not self.recommender._has_ingredient(recipe, x) for x in state.available_ingredients)
            if state.meal_type:
                value += 30 if state.meal_type in recipe.meal_tags else (2 if not recipe.meal_tags else -30)
            value += 40 * sum(
                recipe_matches_dish_group(recipe, group)
                for group, expected in state.dish_group_counts.items() if expected > 0
            )
            return value
        return [x.recipe_id for x in sorted(allowed, key=lambda x: (-score(x), ids.index(x.recipe_id)))]

    def _menu_satisfies(self, menu: list[Recipe], intent: ConversationIntent) -> bool:
        base = (not intent.include_ingredients or all(any(self.recommender._has_ingredient(x, target) for x in menu)
                                                      for target in intent.include_ingredients)) and (
            not intent.include_tastes or all(any(target in x.taste_tags or target in (x.labels_raw or "") for x in menu)
                                             for target in intent.include_tastes))
        if not base:
            return False
        evidence_terms = {
            "HOME_STYLE": ("家常",), "LIGHT_FRESH": ("清淡", "清爽", "白灼", "清蒸"),
            "BLOOD_QI_SUPPORT": ("红枣", "红豆", "牛肉", "瘦肉", "猪肝", "菠菜", "木耳"),
            "FAT_LOSS": ("减脂", "清蒸", "白灼", "鸡胸", "蔬菜"),
            "WARM_STOMACH": ("粥", "汤", "羹", "炖"), "HOT_SERVING": ("蒸", "煮", "炖", "热"),
        }
        return all(
            style not in evidence_terms or any(any(term in recipe.document for term in evidence_terms[style])
                                               for recipe in menu)
            for style in intent.style_preferences
        )

    def _effective_query(self, state: ConversationState, message: str) -> str:
        style_terms = {
            "LOW_COMPLEXITY": "简单快手", "HOME_STYLE": "家常", "LIGHT_FRESH": "清爽",
            "BLOOD_QI_SUPPORT": "补气血", "SHARED_INGREDIENTS": "食材共用", "SOFT_TEXTURE": "软烂",
            "WARM_STOMACH": "暖胃", "LIGHT": "清淡", "BALANCED": "营养均衡",
            "MILD_SIDE_DISH": "清淡不抢味的小菜", "PRESENTABLE": "适合待客有仪式感",
            "PACKABLE": "适合携带",
        }
        style_query = " ".join(style_terms.get(value, value) for value in state.style_preferences)
        chunks = [message, state.meal_type or "", " ".join(state.health_goals), style_query]
        chunks += [f"想吃{x}" for x in state.desired_ingredients]
        chunks += [f"不想吃{x}" for x in state.excluded_ingredients]
        if state.available_ingredients:
            prefix = "只能使用" if state.ingredient_policy == "ONLY_AVAILABLE" else "优先使用"
            chunks.append(prefix + "、".join(state.available_ingredients))
        for group in state.choice_groups:
            if group.get("operator") == "ANY_OF":
                chunks.append("或".join(str(value) for value in group.get("values", [])) + "任选一个")
        if state.desired_dish_types:
            chunks.append("菜品类型" + "、".join(sorted(state.desired_dish_types)))
        if state.menu_blueprint:
            chunks.append("菜单结构" + "、".join(f"{role}{count}" for role, count in state.menu_blueprint.items()))
        if state.dish_group_counts:
            chunks.append("同类菜数量" + "、".join(
                f"{group}最多{count}道" for group, count in sorted(state.dish_group_counts.items())
            ))
        if state.excluded_categories:
            chunks.append("不要" + "、".join(self.ontology.label(value)
                                               for value in sorted(state.excluded_categories)))
        if state.people_count:
            chunks.append(f"{state.people_count}人用餐")
        if state.member_constraints:
            chunks.append("成员口味" + "、".join(sorted(state.member_constraints)))
        if state.max_dish_time_minutes: chunks.append(f"每道{state.max_dish_time_minutes}分钟内")
        if state.max_total_time_minutes: chunks.append(f"整体{state.max_total_time_minutes}分钟内")
        if state.sweetness_level: chunks.append("别太甜")
        return " ".join(x for x in chunks if x)

    @staticmethod
    def _effective_constraints(state: ConversationState) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for item in state.active_constraints:
            kind = str(item.get("type", ""))
            entity = str(item.get("target_type", ""))
            display_type = kind
            if kind in {"INCLUDE", "EXCLUDE"} and entity in {"INGREDIENT", "TASTE", "FOOD_CATEGORY"}:
                display_type = f"{kind}_{entity}"
            elif kind == "SET":
                display_type = {
                    "STYLE": "STYLE", "HEALTH_ATTRIBUTE": "HEALTH_GOAL",
                    "MEAL_TYPE": "MEAL_TYPE", "TIME": str(item.get("target", "TIME")),
                    "SWEETNESS": "SWEETNESS", "PEOPLE_COUNT": "PEOPLE_COUNT",
                }.get(entity, kind)
            result.append({
                "constraint_id": item.get("constraint_id"),
                "type": display_type,
                "target_type": entity,
                "target": item.get("target"),
                "value": item.get("value") if item.get("value") is not None else item.get("target"),
                "label": item.get("label"),
                "active": True,
                "source": "conversation",
                "removable": True,
            })
        tracked = {(str(item.get("target_type")), str(item.get("target")))
                   for item in state.active_constraints}
        for kind, values in (("INCLUDE_INGREDIENT", state.desired_ingredients), ("EXCLUDE_INGREDIENT", state.excluded_ingredients),
                             ("INCLUDE_TASTE", state.desired_tastes), ("EXCLUDE_TASTE", state.excluded_tastes),
                             ("HEALTH_GOAL", state.health_goals), ("STYLE", state.style_preferences)):
            entity = {"INCLUDE_INGREDIENT": "INGREDIENT", "EXCLUDE_INGREDIENT": "INGREDIENT",
                      "INCLUDE_TASTE": "TASTE", "EXCLUDE_TASTE": "TASTE",
                      "HEALTH_GOAL": "HEALTH_ATTRIBUTE", "STYLE": "STYLE"}[kind]
            result.extend({"type": kind, "value": x, "active": True, "source": "conversation"}
                          for x in sorted(values) if (entity, str(x)) not in tracked)
        if state.meal_type and ("MEAL_TYPE", "MEAL_TYPE") not in tracked:
            result.append({"type": "MEAL_TYPE", "value": state.meal_type, "active": True, "source": "conversation"})
        if state.max_dish_time_minutes and ("TIME", "MAX_DISH_TIME") not in tracked:
            result.append({"type": "MAX_DISH_TIME", "value": state.max_dish_time_minutes, "tolerance": state.time_tolerance_minutes, "active": True, "source": "conversation"})
        if state.max_total_time_minutes and ("TIME", "MAX_TOTAL_TIME") not in tracked:
            result.append({"type": "MAX_TOTAL_TIME", "value": state.max_total_time_minutes, "active": True, "source": "conversation"})
        if state.sweetness_level and ("SWEETNESS", "SWEETNESS") not in tracked:
            result.append({"type": "SWEETNESS", "value": "不过甜", "active": True, "source": "conversation"})
        if state.people_count: result.append({"type": "PEOPLE_COUNT", "value": state.people_count, "active": True, "source": "conversation"})
        if state.available_ingredients:
            result.append({"type": "AVAILABLE_INGREDIENTS", "value": list(state.available_ingredients),
                           "operator": state.ingredient_policy or "PREFER_AVAILABLE", "active": True,
                           "source": "conversation"})
        result.extend({"type": "CHOICE_GROUP", "value": group, "active": True, "source": "conversation"}
                      for group in state.choice_groups)
        if state.menu_blueprint:
            result.append({"type": "MENU_BLUEPRINT", "value": dict(state.menu_blueprint),
                           "active": True, "source": "conversation"})
        result.extend({"type": "MEMBER_CONSTRAINT", "value": x, "active": True, "source": "conversation"}
                      for x in sorted(state.member_constraints))
        return result

    def _recipes(self, ids: list[str]) -> list[Recipe]:
        return [x for recipe_id in ids if (x := self.repository.get(recipe_id)) is not None]

    def _select_initial(self, candidate_ids: list[str], state: ConversationState) -> list[str]:
        count = state.dish_count or 3
        if state.people_count:
            return self._select_balanced_group_initial(candidate_ids, count, state)
        candidates = self._recipes(candidate_ids[:500])
        pinned: list[Recipe] = []
        for ingredient in sorted(state.desired_ingredients):
            match = next((recipe for recipe in candidates
                          if recipe not in pinned and self.recommender._has_ingredient(recipe, ingredient)), None)
            if match is not None:
                pinned.append(match)
        # A requested ingredient needs representation, not three near-duplicate dishes built around it.
        if state.desired_ingredients and pinned:
            additional_matches = [recipe for recipe in candidates if recipe not in pinned and any(
                self.recommender._has_ingredient(recipe, target) for target in state.desired_ingredients
            )]
            other_candidates = [recipe for recipe in candidates if recipe not in pinned
                                and recipe not in additional_matches]
            candidates = pinned + other_candidates + additional_matches
        for group in state.choice_groups:
            if group.get("operator") != "ANY_OF":
                continue
            match = next((recipe for recipe in candidates if recipe not in pinned and any(
                self.recommender._has_ingredient(recipe, str(target)) for target in group.get("values", [])
            )), None)
            if match is not None:
                pinned.append(match)
        if state.menu_blueprint.get("SOUP") == 1 or "SOUP" in state.desired_dish_types:
            soup = next((recipe for recipe in candidates
                         if recipe not in pinned and RecommendationEligibilityPolicy.is_soup(recipe)), None)
            if soup is not None:
                pinned.append(soup)
                candidates = [soup] + [recipe for recipe in candidates
                                       if not RecommendationEligibilityPolicy.is_soup(recipe)]
        return [recipe.recipe_id for recipe in
                self.qualitative_nutrition.select_balanced(candidates, count, pinned)]

    def _select_balanced_group_initial(self, candidate_ids: list[str], count: int,
                                       state: ConversationState) -> list[str]:
        """Preserve retrieval relevance while avoiding an all-meat opening banquet menu."""
        candidates = self._recipes(candidate_ids[:500])
        meat_target = max(1, round(count * .57))
        vegetarian_target = max(1, count - meat_target)
        selected: list[Recipe] = []
        methods: set[str] = set()
        shared_requested = "SHARED_INGREDIENTS" in state.style_preferences

        def take(pool: list[Recipe], amount: int) -> None:
            remaining = [recipe for recipe in pool if recipe not in selected]
            while remaining and amount > 0:
                original_order = {recipe.recipe_id: index for index, recipe in enumerate(candidates)}
                chosen = max(
                    remaining,
                    key=lambda recipe: (
                        len(set(self._dish_methods(recipe)) - methods) * 10
                        + (18 * len(SharedIngredientOptimizer.core_ingredients(recipe)
                                    & {ingredient for chosen_recipe in selected
                                       for ingredient in SharedIngredientOptimizer.core_ingredients(chosen_recipe)})
                           if shared_requested else 0)
                        - original_order[recipe.recipe_id] * .12,
                        -original_order[recipe.recipe_id],
                    ),
                )
                selected.append(chosen)
                methods.update(self._dish_methods(chosen))
                remaining.remove(chosen)
                amount -= 1

        meat = [recipe for recipe in candidates if self._animal_ingredient_evidence(recipe)]
        vegetarian = [recipe for recipe in candidates
                      if not self._animal_ingredient_evidence(recipe)
                      and "VEGETABLE" in self.qualitative_nutrition.categories(recipe)]
        vegetarian.extend(recipe for recipe in candidates
                          if not self._animal_ingredient_evidence(recipe) and recipe not in vegetarian)
        take(meat, meat_target)
        take(vegetarian, vegetarian_target)
        take(candidates, count - len(selected))
        selected = self._improve_nutrition_structure(selected, candidates)
        if shared_requested:
            selected = self._improve_shared_ingredient_coverage(selected, candidates)
            selected = self._improve_nutrition_structure(selected, candidates)
        selected_ids = {recipe.recipe_id for recipe in selected[:count]}
        return [recipe_id for recipe_id in candidate_ids if recipe_id in selected_ids][:count]

    def _improve_nutrition_structure(self, selected: list[Recipe], candidates: list[Recipe],
                                     protected_ids: set[str] | None = None) -> list[Recipe]:
        """Replace only redundant dishes needed to cover staple, protein and vegetables."""
        selected = list(selected)
        if not selected:
            return selected
        candidate_order = {recipe.recipe_id: index for index, recipe in enumerate(candidates)}
        for _ in range(len(self.qualitative_nutrition.required_categories)):
            current = self.qualitative_nutrition.evaluate(selected)
            if current["balanced"]:
                break
            best: tuple[float, int, Recipe] | None = None
            current_score = float(str(current["structure_score"]))
            for index, old in enumerate(selected):
                if protected_ids and old.recipe_id in protected_ids:
                    continue
                old_is_meat = bool(self._animal_ingredient_evidence(old))
                for candidate in candidates[:300]:
                    if candidate in selected:
                        continue
                    trial = [candidate if trial_index == index else recipe
                             for trial_index, recipe in enumerate(selected)]
                    assessment = self.qualitative_nutrition.evaluate(trial)
                    structure_score = float(str(assessment["structure_score"]))
                    if structure_score <= current_score:
                        continue
                    same_dish_class = old_is_meat == bool(self._animal_ingredient_evidence(candidate))
                    score = (structure_score * 1000 + int(bool(assessment["balanced"])) * 100
                             + int(same_dish_class) * 20
                             - candidate_order.get(candidate.recipe_id, 9999) * .03)
                    if best is None or score > best[0]:
                        best = score, index, candidate
            if best is None:
                break
            selected[best[1]] = best[2]
        return selected

    def _repair_menu_constraints(self, selected: list[Recipe], candidates: list[Recipe],
                                 state: ConversationState, profile: dict[str, Any],
                                 protected_ids: set[str] | None = None) -> list[Recipe]:
        """Deterministically repair menu-level constraints after minimal-change patching."""
        count = state.dish_count or len(selected) or 3
        candidates = list(selected) + [recipe for recipe in candidates if recipe not in selected]
        allowed: list[Recipe] = []
        seen: set[str] = set()
        for recipe in candidates:
            key = RecommendationEligibilityPolicy.normalized_name(recipe)
            if key in seen or not self.current_validator.validate([recipe], profile, state).passed:
                continue
            seen.add(key)
            allowed.append(recipe)
        allowed_ids = {recipe.recipe_id for recipe in allowed}
        result: list[Recipe] = []
        selected_names: set[str] = set()
        for recipe in selected:
            key = RecommendationEligibilityPolicy.normalized_name(recipe)
            if recipe.recipe_id in allowed_ids and key not in selected_names and len(result) < count:
                result.append(recipe)
                selected_names.add(key)

        def group_caps_hold(menu: list[Recipe]) -> bool:
            return all(
                sum(recipe_matches_dish_group(recipe, group) for recipe in menu) <= expected
                for group, expected in state.dish_group_counts.items()
            )

        def add_or_replace(candidate: Recipe, replace_filter: Any | None = None) -> None:
            if candidate in result:
                return
            if len(result) < count:
                if group_caps_hold([*result, candidate]):
                    result.append(candidate)
                return
            replaceable = [index for index, recipe in enumerate(result)
                           if not protected_ids or recipe.recipe_id not in protected_ids]
            if replace_filter is not None:
                preferred = [index for index in replaceable if replace_filter(result[index])]
                if preferred:
                    replaceable = preferred
            for index in reversed(replaceable):
                trial = [candidate if item_index == index else recipe
                         for item_index, recipe in enumerate(result)]
                if group_caps_hold(trial):
                    result[index] = candidate
                    return

        for group_name, expected in state.dish_group_counts.items():
            matching_indexes = [
                index for index, recipe in enumerate(result)
                if recipe_matches_dish_group(recipe, group_name)
            ]
            for index in matching_indexes[expected:]:
                replacement = next((
                    recipe for recipe in allowed
                    if recipe not in result
                    and not recipe_matches_dish_group(recipe, group_name)
                    and group_caps_hold([
                        recipe if item_index == index else item
                        for item_index, item in enumerate(result)
                    ])
                ), None)
                if replacement is not None:
                    result[index] = replacement
        soup_target = state.menu_blueprint.get("SOUP")
        if soup_target is not None:
            soups = [recipe for recipe in result if RecommendationEligibilityPolicy.is_soup(recipe)]
            for extra in soups[soup_target:]:
                result.remove(extra)
            while sum(RecommendationEligibilityPolicy.is_soup(recipe) for recipe in result) < soup_target:
                soup = next((recipe for recipe in allowed if recipe not in result
                             and RecommendationEligibilityPolicy.is_soup(recipe)), None)
                if soup is None:
                    break
                add_or_replace(soup, lambda recipe: not RecommendationEligibilityPolicy.is_soup(recipe))

        noodle_target = state.menu_blueprint.get("NOODLE")
        if noodle_target is not None:
            noodles = [recipe for recipe in result if RecommendationEligibilityPolicy.is_noodle(recipe)]
            for extra in noodles[noodle_target:]:
                result.remove(extra)
            while sum(RecommendationEligibilityPolicy.is_noodle(recipe) for recipe in result) < noodle_target:
                noodle = next((recipe for recipe in allowed if recipe not in result
                               and RecommendationEligibilityPolicy.is_noodle(recipe)), None)
                if noodle is None:
                    break
                add_or_replace(noodle, lambda recipe: not RecommendationEligibilityPolicy.is_noodle(recipe))

        side_target = state.menu_blueprint.get("SIDE_DISH")
        if side_target is not None:
            def is_mild_vegetable_side(recipe: Recipe) -> bool:
                categories = self.qualitative_nutrition.categories(recipe)
                return (RecommendationEligibilityPolicy.is_side_dish(recipe)
                        and "VEGETABLE" in categories and "PROTEIN" not in categories
                        and self.current_validator.spicy.evaluate(recipe)[0])

            sides = [recipe for recipe in result if is_mild_vegetable_side(recipe)]
            while len(sides) < side_target:
                side = next((recipe for recipe in allowed if recipe not in result
                             and is_mild_vegetable_side(recipe)), None)
                if side is None:
                    break
                add_or_replace(side, lambda recipe: not RecommendationEligibilityPolicy.is_side_dish(recipe))
                sides = [recipe for recipe in result if is_mild_vegetable_side(recipe)]

        for group in state.choice_groups:
            values = [str(value) for value in group.get("values", [])]
            if group.get("operator") != "ANY_OF" or any(
                self.recommender._has_ingredient(recipe, value) for recipe in result for value in values
            ):
                continue
            candidate = next((recipe for recipe in allowed if recipe not in result and any(
                self.recommender._has_ingredient(recipe, value) for value in values
            )), None)
            if candidate is not None:
                add_or_replace(candidate)

        # “家里只剩这些”既限制了候选范围，也要求菜单实际覆盖这些现有核心食材。
        if state.ingredient_policy == "ONLY_AVAILABLE":
            for target in state.available_ingredients:
                if any(self.recommender._has_ingredient(recipe, target) for recipe in result):
                    continue
                candidate = next((recipe for recipe in allowed if recipe not in result
                                  and self.recommender._has_ingredient(recipe, target)), None)
                if candidate is not None:
                    add_or_replace(candidate, lambda recipe, target=target: not any(
                        self.recommender._has_ingredient(recipe, other)
                        for other in state.available_ingredients if other != target
                    ))

        if "MEMBER_SPICY" in state.member_constraints and not any(
            not self.current_validator.spicy.evaluate(recipe)[0] for recipe in result
        ):
            spicy = next((recipe for recipe in allowed if recipe not in result
                          and not self.current_validator.spicy.evaluate(recipe)[0]), None)
            if spicy is not None:
                add_or_replace(spicy)
        if "MEMBER_NO_SPICY" in state.member_constraints and not any(
            self.current_validator.spicy.evaluate(recipe)[0] for recipe in result
        ):
            mild = next((recipe for recipe in allowed if recipe not in result
                         and self.current_validator.spicy.evaluate(recipe)[0]), None)
            if mild is not None:
                add_or_replace(mild)

        for style in state.style_preferences:
            if any(self.current_validator.supports_style(recipe, style) for recipe in result):
                continue
            supporter = next((recipe for recipe in allowed if recipe not in result
                              and self.current_validator.supports_style(recipe, style)), None)
            if supporter is not None:
                add_or_replace(supporter)

        for recipe in allowed:
            if len(result) >= count:
                break
            if recipe not in result and group_caps_hold([*result, recipe]):
                result.append(recipe)

        semantic_protected = set(protected_ids or set())
        for target in (*state.desired_ingredients, *state.available_ingredients):
            supporters = [recipe for recipe in result if self.recommender._has_ingredient(recipe, target)]
            if len(supporters) == 1:
                semantic_protected.add(supporters[0].recipe_id)
        for group in state.choice_groups:
            supporters = [recipe for recipe in result if any(
                self.recommender._has_ingredient(recipe, str(value)) for value in group.get("values", [])
            )]
            if len(supporters) == 1:
                semantic_protected.add(supporters[0].recipe_id)
        for style in state.style_preferences:
            supporters = [recipe for recipe in result if self.current_validator.supports_style(recipe, style)]
            if len(supporters) == 1:
                semantic_protected.add(supporters[0].recipe_id)
        if soup_target is not None:
            semantic_protected.update(recipe.recipe_id for recipe in result
                                      if RecommendationEligibilityPolicy.is_soup(recipe))
        spicy_supporters = [recipe for recipe in result if not self.current_validator.spicy.evaluate(recipe)[0]]
        mild_supporters = [recipe for recipe in result if self.current_validator.spicy.evaluate(recipe)[0]]
        if "MEMBER_SPICY" in state.member_constraints and len(spicy_supporters) == 1:
            semantic_protected.add(spicy_supporters[0].recipe_id)
        if "MEMBER_NO_SPICY" in state.member_constraints and len(mild_supporters) == 1:
            semantic_protected.add(mild_supporters[0].recipe_id)
        if count >= 3 and not ({"NOODLE", "SIDE_DISH"} <= set(state.menu_blueprint)):
            result = self._improve_nutrition_structure(result[:count], allowed, semantic_protected)

        if (state.people_count or 0) > 1 and len(result) >= 2:
            vegetable_target = max(1, round(len(result) * .4))
            while sum(
                not self._animal_ingredient_evidence(recipe)
                and "VEGETABLE" in self.qualitative_nutrition.categories(recipe)
                for recipe in result
            ) < vegetable_target:
                vegetable = next((recipe for recipe in allowed if recipe not in result
                                  and not self._animal_ingredient_evidence(recipe)
                                  and "VEGETABLE" in self.qualitative_nutrition.categories(recipe)), None)
                replace_indexes = [index for index, recipe in enumerate(result)
                                   if self._animal_ingredient_evidence(recipe)
                                   and recipe.recipe_id not in semantic_protected]
                if vegetable is None or not replace_indexes:
                    break
                result[replace_indexes[-1]] = vegetable
            if not any(self._animal_ingredient_evidence(recipe) for recipe in result):
                meat = next((recipe for recipe in allowed if recipe not in result
                             and self._animal_ingredient_evidence(recipe)), None)
                replace_indexes = [index for index, recipe in enumerate(result)
                                   if recipe.recipe_id not in semantic_protected]
                if meat is not None and replace_indexes:
                    result[replace_indexes[-1]] = meat
            meat_target = max(1, round(len(result) * .45))
            while sum(bool(self._animal_ingredient_evidence(recipe)) for recipe in result) < meat_target:
                meat = next((recipe for recipe in allowed if recipe not in result
                             and self._animal_ingredient_evidence(recipe)), None)
                vegetable_count = sum(
                    not self._animal_ingredient_evidence(recipe)
                    and "VEGETABLE" in self.qualitative_nutrition.categories(recipe)
                    for recipe in result
                )
                replace_indexes = [
                    index for index, recipe in enumerate(result)
                    if not self._animal_ingredient_evidence(recipe)
                    and recipe.recipe_id not in semantic_protected
                    and not (
                        "VEGETABLE" in self.qualitative_nutrition.categories(recipe)
                        and vegetable_count <= vegetable_target
                    )
                ]
                if meat is None or not replace_indexes:
                    break
                result[replace_indexes[-1]] = meat

        if "SHARED_INGREDIENTS" in state.style_preferences:
            result = self._improve_shared_ingredient_coverage(result, allowed, semantic_protected)

        if soup_target is not None:
            soups = [recipe for recipe in result if RecommendationEligibilityPolicy.is_soup(recipe)]
            if len(soups) > soup_target:
                for extra in soups[soup_target:]:
                    replacement = next((recipe for recipe in allowed if recipe not in result
                                        and not RecommendationEligibilityPolicy.is_soup(recipe)), None)
                    if replacement is not None:
                        result[result.index(extra)] = replacement
            while sum(RecommendationEligibilityPolicy.is_soup(recipe) for recipe in result) < soup_target:
                soup = next((recipe for recipe in allowed if recipe not in result
                             and RecommendationEligibilityPolicy.is_soup(recipe)), None)
                replace_indexes = [index for index, recipe in enumerate(result)
                                   if not RecommendationEligibilityPolicy.is_soup(recipe)
                                   and recipe.recipe_id not in semantic_protected]
                if soup is None or not replace_indexes:
                    break
                result[replace_indexes[-1]] = soup
        result = self._repair_cardinality(result, allowed, state, semantic_protected)
        result = result[:count]
        if not self.final_validator.validate(result, profile, state)["all_passed"]:
            result = self._optimize_final_validity(
                result, allowed, state, profile, protected_ids=semantic_protected,
            )
        return result[:count]

    def _optimize_final_validity(self, selected: list[Recipe], candidates: list[Recipe],
                                 state: ConversationState, profile: dict[str, Any],
                                 protected_ids: set[str] | None = None) -> list[Recipe]:
        """Small deterministic local search across independent final validation signals.

        Sequential repairs can otherwise fix a new style while accidentally removing the
        only nutrition or member option.  This search only accepts strict score improvements,
        so already-correct and previously confirmed dishes remain untouched.
        """
        selected = list(selected)
        pool = candidates[:180]

        def quality(menu: list[Recipe]) -> tuple[float, ...]:
            validation = self.final_validator.validate(menu, profile, state)
            hard_passes = (
                sum(item["passed"] for item in validation["dish_results"])
                + int(validation["recommendation_eligibility_passed"])
                + sum(validation["desired_ingredients"].values())
                + sum(item["passed"] for item in validation["choice_groups"])
                + sum(validation["available_ingredients_used"].values())
                + int(validation["menu_blueprint"]["passed"])
                + int(validation["dish_group_counts_passed"])
                + int(validation["dish_count_passed"])
                + sum(validation["member_constraints"]["checks"].values())
                + int(validation["meal_components_passed"])
                + int(validation["total_time_passed"])
            )
            style_passes = sum(validation["style_checks"].values())
            nutrition_roles = int(validation["nutrition_structure"]["covered_required_count"])
            reuse = (SharedIngredientOptimizer.reuse_coverage(menu)["coverage"]
                     if "SHARED_INGREDIENTS" in state.style_preferences else 0.0)
            return (
                float(validation["all_passed"]), float(hard_passes), float(style_passes),
                float(nutrition_roles), float(reuse >= .60), reuse,
            )

        current_quality = quality(selected)
        for _ in range(max(1, len(selected) * 2)):
            best: tuple[tuple[float, ...], int, Recipe] | None = None
            for index in range(len(selected)):
                if protected_ids and selected[index].recipe_id in protected_ids:
                    continue
                for candidate in pool:
                    if candidate in selected:
                        continue
                    trial = [candidate if trial_index == index else recipe
                             for trial_index, recipe in enumerate(selected)]
                    trial_quality = quality(trial)
                    if trial_quality <= current_quality:
                        continue
                    if best is None or trial_quality > best[0]:
                        best = trial_quality, index, candidate
            if best is None:
                break
            current_quality, index, candidate = best
            selected[index] = candidate
            if current_quality[0] == 1.0:
                break
        final_validation = self.final_validator.validate(selected, profile, state)
        if protected_ids and not self._hard_commit_passed(final_validation):
            # Phase two: satisfy verified requirements with the smallest number of
            # additional changes only when a hard requirement still has no solution.
            # Soft nutrition/style improvements never justify changing a valid protected dish.
            return self._optimize_final_validity(
                selected, candidates, state, profile, protected_ids=None,
            )
        return selected

    def _improve_shared_ingredient_coverage(self, selected: list[Recipe], candidates: list[Recipe],
                                            protected_ids: set[str] | None = None) -> list[Recipe]:
        """Raise business-level reuse coverage without turning the table into near-duplicate dishes."""
        target_coverage = .60
        selected = list(selected)
        candidate_order = {recipe.recipe_id: index for index, recipe in enumerate(candidates)}
        for _ in range(len(selected) * 2):
            current = SharedIngredientOptimizer.reuse_coverage(selected)
            if current["coverage"] >= target_coverage:
                break
            reused = set(current["reused_core_ingredients"])
            uncovered_indexes = [
                index for index, recipe in enumerate(selected)
                if not (SharedIngredientOptimizer.core_ingredients(recipe) & reused)
                and (not protected_ids or recipe.recipe_id not in protected_ids)
            ]
            best: tuple[float, int, Recipe] | None = None
            for index in uncovered_indexes:
                old = selected[index]
                old_is_meat = bool(self._animal_ingredient_evidence(old))
                other_core = {ingredient for other_index, other in enumerate(selected) if other_index != index
                              for ingredient in SharedIngredientOptimizer.core_ingredients(other)}
                for candidate in candidates[:120]:
                    if candidate in selected or bool(self._animal_ingredient_evidence(candidate)) != old_is_meat:
                        continue
                    shared_count = len(SharedIngredientOptimizer.core_ingredients(candidate) & other_core)
                    if not shared_count:
                        continue
                    trial = [candidate if trial_index == index else recipe
                             for trial_index, recipe in enumerate(selected)]
                    if len(trial) >= 3 and not self.qualitative_nutrition.evaluate(trial)["balanced"]:
                        continue
                    coverage = SharedIngredientOptimizer.reuse_coverage(trial)["coverage"]
                    method_loss = len(set(self._dish_methods(old)) - set(self._dish_methods(candidate)))
                    score = coverage * 100 + shared_count * 5 - method_loss * 2 - candidate_order[candidate.recipe_id] * .03
                    if best is None or score > best[0]:
                        best = score, index, candidate
            if best is None:
                break
            selected[best[1]] = best[2]
        current = SharedIngredientOptimizer.reuse_coverage(selected)
        if current["coverage"] < target_coverage:
            reused = set(current["reused_core_ingredients"])
            uncovered_indexes = [
                index for index, recipe in enumerate(selected)
                if not (SharedIngredientOptimizer.core_ingredients(recipe) & reused)
                and (not protected_ids or recipe.recipe_id not in protected_ids)
            ]
            best_pair: tuple[float, int, int, Recipe, Recipe] | None = None
            for first_index, second_index in combinations(uncovered_indexes, 2):
                first_is_meat = bool(self._animal_ingredient_evidence(selected[first_index]))
                second_is_meat = bool(self._animal_ingredient_evidence(selected[second_index]))
                first_pool = [recipe for recipe in candidates[:200] if recipe not in selected
                              and bool(self._animal_ingredient_evidence(recipe)) == first_is_meat]
                second_pool = [recipe for recipe in candidates[:200] if recipe not in selected
                               and bool(self._animal_ingredient_evidence(recipe)) == second_is_meat]
                for first in first_pool:
                    first_core = SharedIngredientOptimizer.core_ingredients(first)
                    if not first_core:
                        continue
                    for second in second_pool:
                        if first.recipe_id == second.recipe_id:
                            continue
                        shared_count = len(first_core & SharedIngredientOptimizer.core_ingredients(second))
                        if not shared_count:
                            continue
                        trial = [first if index == first_index else second if index == second_index else recipe
                                 for index, recipe in enumerate(selected)]
                        if len(trial) >= 3 and not self.qualitative_nutrition.evaluate(trial)["balanced"]:
                            continue
                        coverage = SharedIngredientOptimizer.reuse_coverage(trial)["coverage"]
                        if coverage <= current["coverage"]:
                            continue
                        score = (coverage * 100 + shared_count * 6
                                 - candidate_order[first.recipe_id] * .03
                                 - candidate_order[second.recipe_id] * .03)
                        if best_pair is None or score > best_pair[0]:
                            best_pair = score, first_index, second_index, first, second
            if best_pair is not None:
                selected[best_pair[1]], selected[best_pair[2]] = best_pair[3], best_pair[4]
        return selected
