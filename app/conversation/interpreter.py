from __future__ import annotations

import re

from app.conversation import ConversationState
from app.conversation.intent import ConversationIntent, IntentAction
from app.conversation.models import (
    CardinalitySpec,
    ConstraintKind,
    ConstraintScope,
    EntityType,
    ResetMode,
    SpeechAct,
    TurnConstraint,
    TurnFrame,
    TurnTarget,
)
from app.conversation.ontology import FoodCategoryOntology
from app.conversation.reference_resolver import ReferenceResolver
from app.core import Recipe


class TurnFrameInterpreter:
    """Deterministic semantic envelope around rule/LLM intent candidates."""

    def __init__(self, ontology: FoodCategoryOntology) -> None:
        self.ontology = ontology
        self.references = ReferenceResolver(ontology)

    def interpret(
        self,
        message: str,
        intent: ConversationIntent,
        state: ConversationState,
        menu: list[Recipe],
    ) -> TurnFrame:
        query_actions = {
            IntentAction.ASK_ABOUT_DISH, IntentAction.ASK_ABOUT_MENU,
            IntentAction.QUERY_PLAN, IntentAction.CONFIRM, IntentAction.GENERAL_CHAT,
        }
        reference_text = message
        subject = None
        if intent.action in {IntentAction.REPLACE_ONE, IntentAction.REPLACE_SPECIFIC_DISH}:
            subject = re.search(r"(?:把|将)([^，,。；;]+?)(?:替换|换)(?!的)", message)
            reference_text = subject.group(1) if subject else re.split(r"[，,。；;]", message, maxsplit=1)[0]
        resolved = self.references.resolve(reference_text, state, menu)
        if subject and not resolved.recipe_ids and not resolved.ambiguities:
            aliases = [r for r in menu if reference_text in r.name and r.name in intent.target_recipe_names]
            if len(aliases) == 1:
                resolved.recipe_ids.append(aliases[0].recipe_id)
                resolved.references.append(reference_text)
            elif not re.fullmatch(r"(?:其中)?(?:一|1)(?:道|个)(?:菜)?", reference_text):
                resolved.ambiguities.append("未能在当前菜单中定位指定菜品")
        is_query = intent.action in query_actions or bool(re.search(
            r"(?:吗|呢|为什么|多久|几分钟|辣不辣|甜不甜|是什么|有没有|适合我吗)[？?。 ]*$", message,
        ))
        reset_mode = ResetMode.NONE
        if re.search(r"清空(?:之前|前面)?(?:的)?(?:要求|条件)|不要前面的要求|从头重新开始", message):
            reset_mode = ResetMode.RESET_CONSTRAINTS
        elif intent.action == IntentAction.REPLAN_ALL:
            reset_mode = ResetMode.REPLAN_ONLY

        speech_act = SpeechAct.QUESTION if is_query else SpeechAct.COMMAND
        if re.search(r"说错了|不是.*是|改口", message):
            speech_act = SpeechAct.CORRECTION
        elif intent.action == IntentAction.CONFIRM:
            speech_act = SpeechAct.CONFIRMATION

        frame = TurnFrame(
            intent=intent.action.value,
            speech_act=speech_act,
            references=resolved.references,
            reset_mode=reset_mode,
            confidence=intent.confidence,
            ambiguities=resolved.ambiguities,
            requires_confirmation=bool(resolved.ambiguities),
            menu_mutation_allowed=not is_query,
            preferences=list(intent.style_preferences),
        )
        for recipe_id in resolved.recipe_ids:
            recipe = next((item for item in menu if item.recipe_id == recipe_id), None)
            if recipe:
                frame.targets.append(TurnTarget(
                    type=EntityType.SPECIFIC_RECIPE,
                    raw=recipe.name,
                    canonical=recipe.name,
                    recipe_id=recipe.recipe_id,
                    source="REFERENCE_RESOLVER",
                ))

        scope = ConstraintScope.SPECIFIC_DISH if resolved.recipe_ids else ConstraintScope.SESSION
        frame.scope = scope
        for ingredient in intent.exclude_ingredients:
            frame.constraints.append(TurnConstraint(
                type=ConstraintKind.EXCLUDE, target_type=EntityType.INGREDIENT,
                target=ingredient, scope=ConstraintScope.SESSION, priority=100,
            ))
        for ingredient in intent.include_ingredients:
            frame.constraints.append(TurnConstraint(
                type=ConstraintKind.INCLUDE, target_type=EntityType.INGREDIENT,
                target=ingredient, scope=ConstraintScope.CURRENT_MEAL, priority=75,
            ))
        for taste in intent.exclude_tastes:
            frame.constraints.append(TurnConstraint(
                type=ConstraintKind.EXCLUDE, target_type=EntityType.TASTE,
                target=taste, scope=ConstraintScope.SESSION, priority=90,
            ))
        for taste in intent.include_tastes:
            frame.constraints.append(TurnConstraint(
                type=ConstraintKind.INCLUDE, target_type=EntityType.TASTE,
                target=taste, scope=ConstraintScope.CURRENT_MEAL, priority=70,
            ))
        for style in intent.style_preferences:
            frame.constraints.append(TurnConstraint(
                type=ConstraintKind.SET, target_type=EntityType.STYLE,
                target=style, value=style, scope=ConstraintScope.SESSION, priority=55,
            ))
        for goal in intent.health_goals:
            frame.constraints.append(TurnConstraint(
                type=ConstraintKind.SET, target_type=EntityType.HEALTH_ATTRIBUTE,
                target=goal, value=goal, scope=ConstraintScope.SESSION, priority=80,
            ))
        if intent.meal_type:
            frame.constraints.append(TurnConstraint(
                type=ConstraintKind.SET, target_type=EntityType.MEAL_TYPE,
                target="MEAL_TYPE", value=intent.meal_type,
                scope=ConstraintScope.CURRENT_MEAL, priority=65,
            ))
        if intent.max_dish_time_minutes is not None:
            frame.constraints.append(TurnConstraint(
                type=ConstraintKind.SET, target_type=EntityType.TIME,
                target="MAX_DISH_TIME", value=intent.max_dish_time_minutes,
                scope=ConstraintScope.CURRENT_MEAL, priority=80,
            ))
        if intent.max_total_time_minutes is not None:
            frame.constraints.append(TurnConstraint(
                type=ConstraintKind.SET, target_type=EntityType.TIME,
                target="MAX_TOTAL_TIME", value=intent.max_total_time_minutes,
                scope=ConstraintScope.CURRENT_MEAL, priority=80,
            ))
        if intent.sweetness_level:
            frame.constraints.append(TurnConstraint(
                type=ConstraintKind.SET, target_type=EntityType.SWEETNESS,
                target="SWEETNESS", value=intent.sweetness_level,
                scope=ConstraintScope.SESSION, priority=75,
            ))
        if intent.people_count is not None:
            frame.constraints.append(TurnConstraint(
                type=ConstraintKind.SET, target_type=EntityType.PEOPLE_COUNT,
                target="PEOPLE_COUNT", value=intent.people_count,
                scope=ConstraintScope.CURRENT_MEAL, priority=70,
            ))
        for category in intent.exclude_categories:
            label = self.ontology.label(category)
            frame.targets.append(TurnTarget(
                type=EntityType.FOOD_CATEGORY, raw=label, canonical=category,
                source="FOOD_CATEGORY_ONTOLOGY",
            ))
            frame.constraints.append(TurnConstraint(
                type=ConstraintKind.EXCLUDE,
                target_type=EntityType.FOOD_CATEGORY,
                target=category,
                scope=ConstraintScope.SESSION,
                priority=90,
            ))
        for category in intent.allow_categories:
            frame.constraints.append(TurnConstraint(
                type=ConstraintKind.INCLUDE,
                target_type=EntityType.FOOD_CATEGORY,
                target=category,
                scope=ConstraintScope.SESSION,
                priority=90,
            ))
        for raw in intent.cardinality:
            try:
                kind = ConstraintKind[f"{str(raw['type']).upper()}_COUNT"]
                target_type = EntityType(str(raw.get("target_type", "FOOD_CATEGORY")).upper())
                spec = CardinalitySpec(
                    type=kind,
                    target_type=target_type,
                    target=str(raw["target"]),
                    value=int(raw["value"]),
                    raw_target=self.ontology.label(str(raw["target"])),
                )
            except (KeyError, TypeError, ValueError):
                continue
            frame.cardinality.append(spec)
            frame.constraints.append(TurnConstraint(
                type=kind,
                target_type=target_type,
                target=spec.target,
                value=spec.value,
                scope=ConstraintScope.CURRENT_MEAL,
                priority=85,
            ))
        if not frame.cardinality and re.search(r"[一二两三四五六七八九十\d]+(?:个|道|份|碗)?(?:就行|就够|够了|即可)", message):
            active = [item for item in state.active_constraints
                      if item.get("target_type") == "FOOD_CATEGORY"]
            number = re.search(r"([一二两三四五六七八九十\d]+)", message)
            number_map = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
                          "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
            value = int(number.group(1)) if number and number.group(1).isdigit() else number_map.get(
                number.group(1) if number else "", 0,
            )
            if active and value:
                target = str(active[-1].get("target"))
                spec = CardinalitySpec(
                    type=ConstraintKind.MAX_COUNT,
                    target_type=EntityType.FOOD_CATEGORY,
                    target=target,
                    value=value,
                    raw_target=self.ontology.label(target),
                )
                frame.cardinality.append(spec)
                frame.constraints.append(TurnConstraint(
                    type=ConstraintKind.MAX_COUNT,
                    target_type=EntityType.FOOD_CATEGORY,
                    target=target,
                    value=value,
                    scope=ConstraintScope.CURRENT_MEAL,
                    priority=85,
                ))
        if frame.ambiguities and intent.action in {
            IntentAction.REPLACE_SPECIFIC_DISH, IntentAction.REPLACE_ONE,
        }:
            frame.menu_mutation_allowed = False
        return frame
