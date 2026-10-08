from __future__ import annotations

from dataclasses import dataclass, field

from app.conversation import ConversationState
from app.conversation.intent import ConversationIntent, IntentAction


@dataclass
class ConstraintPatch:
    added: dict[str,list[str]]=field(default_factory=dict)
    removed: dict[str,list[str]]=field(default_factory=dict)


class ConversationStatePatcher:
    def apply(self,state:ConversationState,intent:ConversationIntent,turn_id:int)->ConstraintPatch:
        patch=ConstraintPatch()
        if intent.action==IntentAction.INCLUDE_INGREDIENT:
            for value in intent.include_ingredients:
                state.excluded_ingredients.discard(value);state.desired_ingredients.add(value)
            patch.added["desired_ingredients"]=intent.include_ingredients;patch.removed["excluded_ingredients"]=intent.include_ingredients
        elif intent.action==IntentAction.EXCLUDE_INGREDIENT:
            for value in intent.exclude_ingredients:
                state.desired_ingredients.discard(value);state.excluded_ingredients.add(value)
            patch.added["excluded_ingredients"]=intent.exclude_ingredients;patch.removed["desired_ingredients"]=intent.exclude_ingredients
        elif intent.action==IntentAction.REMOVE_CONSTRAINT:
            for value in intent.include_ingredients:
                state.excluded_ingredients.discard(value)
            for value in intent.include_tastes:
                state.excluded_tastes.discard(value)
            patch.removed={"excluded_ingredients":intent.include_ingredients,"excluded_tastes":intent.include_tastes}
        elif intent.action==IntentAction.EXCLUDE_TASTE:
            state.desired_tastes.difference_update(intent.exclude_tastes);state.excluded_tastes.update(intent.exclude_tastes)
            patch.added["excluded_tastes"]=intent.exclude_tastes
        elif intent.action in {IntentAction.INCLUDE_TASTE,IntentAction.UPDATE_CONSTRAINT}:
            state.excluded_tastes.difference_update(intent.include_tastes);state.desired_tastes.update(intent.include_tastes)
            patch.added["desired_tastes"]=intent.include_tastes
        if intent.health_goals:state.health_goals.update(intent.health_goals);patch.added["health_goals"]=intent.health_goals
        if intent.style_preferences:state.style_preferences.update(intent.style_preferences);patch.added["style_preferences"]=intent.style_preferences
        if intent.meal_type:state.meal_type=intent.meal_type;patch.added["meal_type"]=[intent.meal_type]
        if intent.max_dish_time_minutes is not None:
            state.max_dish_time_minutes=intent.max_dish_time_minutes;state.time_limit=intent.max_dish_time_minutes
            state.time_tolerance_minutes=2 if any(x.tolerance for x in intent.patches if x.type=="MAX_DISH_TIME") else 0
            patch.added["max_dish_time_minutes"]=[str(intent.max_dish_time_minutes)]
        if intent.max_total_time_minutes is not None:
            state.max_total_time_minutes=intent.max_total_time_minutes;state.time_limit=intent.max_total_time_minutes
            patch.added["max_total_time_minutes"]=[str(intent.max_total_time_minutes)]
        if intent.sweetness_level:
            state.sweetness_level=intent.sweetness_level;patch.added["sweetness_level"]=[intent.sweetness_level]
        if intent.dish_count is not None:state.dish_count=intent.dish_count
        if intent.people_count is not None:state.people_count=intent.people_count;patch.added["people_count"]=[str(intent.people_count)]
        if intent.member_constraints:state.member_constraints.update(intent.member_constraints);patch.added["member_constraints"]=intent.member_constraints
        if intent.participant_contexts:
            state.participant_contexts.extend(x for x in intent.participant_contexts if x not in state.participant_contexts)
            patch.added["participant_contexts"]=[str(x) for x in intent.participant_contexts]
        if intent.available_ingredients:
            state.available_ingredients=list(dict.fromkeys(state.available_ingredients+intent.available_ingredients));patch.added["available_ingredients"]=intent.available_ingredients
        if intent.ingredient_policy:
            state.ingredient_policy=intent.ingredient_policy;patch.added["ingredient_policy"]=[intent.ingredient_policy]
        if intent.choice_groups:
            for group in intent.choice_groups:
                if group not in state.choice_groups:state.choice_groups.append(group)
            patch.added["choice_groups"]=[str(x) for x in intent.choice_groups]
        if intent.menu_blueprint:
            state.menu_blueprint.update(intent.menu_blueprint);patch.added["menu_blueprint"]=[str(intent.menu_blueprint)]
        if intent.dish_group_counts:
            state.dish_group_counts.update(intent.dish_group_counts)
            patch.added["dish_group_counts"]=[str(intent.dish_group_counts)]
        if intent.desired_dish_types:
            state.desired_dish_types.update(intent.desired_dish_types);patch.added["desired_dish_types"]=intent.desired_dish_types
        state.current_operation=intent.model_dump(mode="json") if intent.action in {IntentAction.REPLACE_ONE,IntentAction.REPLACE_SPECIFIC_DISH,IntentAction.REPLAN_ALL} else None
        if intent.action==IntentAction.ADD_CONSTRAINT and intent.include_ingredients:
            state.desired_ingredients.update(intent.include_ingredients);patch.added["desired_ingredients"]=intent.include_ingredients
        return patch
