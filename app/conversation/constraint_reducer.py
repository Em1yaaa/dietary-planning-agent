from __future__ import annotations

from app.conversation import ConversationState
from app.conversation.models import (
    ConstraintKind,
    ConstraintRecord,
    StateDelta,
    TurnFrame,
    constraint_int_value,
)
from app.conversation.ontology import FoodCategoryOntology


CUISINE_CONFLICTS = {"WESTERN_STYLE": {"CHINESE_STYLE", "NO_WESTERN"},
                    "CHINESE_STYLE": {"WESTERN_STYLE", "NO_CHINESE"},
                    "NO_WESTERN": {"WESTERN_STYLE"}, "NO_CHINESE": {"CHINESE_STYLE"}}


class ConstraintReducer:
    """Apply a TurnFrame as an explicit delta while preserving unrelated constraints."""

    def __init__(self, ontology: FoodCategoryOntology) -> None:
        self.ontology = ontology

    def apply(
        self,
        state: ConversationState,
        frame: TurnFrame,
        turn_id: int,
        remove_constraint_id: str | None = None,
        current_menu: list | None = None,
    ) -> StateDelta:
        delta = StateDelta(reset_mode=frame.reset_mode)
        if frame.reset_mode.value == "RESET_CONSTRAINTS":
            for raw in state.active_constraints:
                record = ConstraintRecord.model_validate(raw)
                record.active = False
                self._clear_legacy_record(state, record)
                delta.deactivated.append(record)
                state.inactive_constraints.append(record.model_dump(mode="json"))
            state.active_constraints.clear()
            state.excluded_categories.clear()
            state.count_constraints.clear()

        if remove_constraint_id:
            self._deactivate(state, lambda item: item.constraint_id == remove_constraint_id, delta)

        for constraint in frame.constraints:
            dimension = f"{constraint.target_type.value}:{constraint.target}"
            if constraint.target_type.value == "STYLE" and constraint.target in CUISINE_CONFLICTS:
                conflict = CUISINE_CONFLICTS[constraint.target]
                self._deactivate(state, lambda item, conflict=conflict:
                                 item.target_type.value == "STYLE" and item.target in conflict, delta)
                state.style_preferences.difference_update(conflict)
            if constraint.type == ConstraintKind.INCLUDE:
                self._deactivate(
                    state,
                    lambda item, dimension=dimension: item.dimension == dimension and item.type == ConstraintKind.EXCLUDE,
                    delta,
                )
                if constraint.target_type.value == "FOOD_CATEGORY":
                    continue

            existing = [ConstraintRecord.model_validate(item) for item in state.active_constraints]
            same = next((item for item in existing if item.dimension == dimension
                         and item.type == constraint.type and item.value == constraint.value), None)
            if same:
                delta.reaffirmed.append(same.constraint_id)
                continue

            if constraint.type in {
                ConstraintKind.EXCLUDE, ConstraintKind.EXACT_COUNT,
                ConstraintKind.MIN_COUNT, ConstraintKind.MAX_COUNT,
            }:
                conflict_types = {
                    ConstraintKind.INCLUDE,
                    ConstraintKind.EXCLUDE, ConstraintKind.EXACT_COUNT,
                    ConstraintKind.MIN_COUNT, ConstraintKind.MAX_COUNT, ConstraintKind.SET,
                }
                self._deactivate(
                    state,
                    lambda item, dimension=dimension, conflict_types=conflict_types:
                    item.dimension == dimension and item.type in conflict_types,
                    delta,
                )

            value = constraint.value
            if constraint.type == ConstraintKind.ADD_COUNT:
                current = self._current_count(current_menu or [], constraint.target_type.value, constraint.target)
                value = current + constraint_int_value(constraint.value, 1)
                kind = ConstraintKind.MIN_COUNT
            else:
                kind = constraint.type
            record = ConstraintRecord(
                type=kind,
                target_type=constraint.target_type,
                target=constraint.target,
                value=value,
                scope=constraint.scope,
                source_turn=turn_id,
                priority=constraint.priority,
                persistence=constraint.persistence,
                confidence=constraint.confidence,
                label=self._label(kind, constraint.target, value),
            )
            state.active_constraints.append(record.model_dump(mode="json"))
            delta.added.append(record)
            self._apply_legacy_record(state, record)

        self._sync_legacy(state)
        dish_records = [ConstraintRecord.model_validate(item) for item in state.count_constraints
                        if item.get("target_type") == "DISH"]
        if dish_records:
            latest = dish_records[-1]
            expected = constraint_int_value(latest.value)
            current = len(current_menu or [])
            if latest.type == ConstraintKind.EXACT_COUNT or latest.type == ConstraintKind.MAX_COUNT and current > expected or latest.type == ConstraintKind.MIN_COUNT and current < expected:
                state.dish_count = expected
        return delta

    def relax_tastes(self, state: ConversationState, tastes: set[str], delta: StateDelta) -> None:
        self._deactivate(state, lambda record: record.target_type.value == "TASTE"
                         and record.type == ConstraintKind.INCLUDE and record.target in tastes, delta)
        state.desired_tastes.difference_update(tastes)

    def _deactivate(self, state: ConversationState, predicate, delta: StateDelta) -> None:
        kept: list[dict] = []
        for raw in state.active_constraints:
            record = ConstraintRecord.model_validate(raw)
            if predicate(record):
                record.active = False
                self._clear_legacy_record(state, record)
                state.inactive_constraints.append(record.model_dump(mode="json"))
                delta.deactivated.append(record)
            else:
                kept.append(raw)
        state.active_constraints = kept

    def _sync_legacy(self, state: ConversationState) -> None:
        records = [ConstraintRecord.model_validate(item) for item in state.active_constraints]
        state.excluded_categories = {
            item.target for item in records
            if item.active and item.type == ConstraintKind.EXCLUDE and item.target_type.value == "FOOD_CATEGORY"
        }
        state.count_constraints = [item.model_dump(mode="json") for item in records if item.active and item.type in {
            ConstraintKind.EXACT_COUNT, ConstraintKind.MIN_COUNT, ConstraintKind.MAX_COUNT,
        }]
        dish_exact = next((item for item in reversed(records)
                           if item.target_type.value == "DISH" and item.type == ConstraintKind.EXACT_COUNT), None)
        if dish_exact is not None:
            state.dish_count = constraint_int_value(dish_exact.value)
        state.dish_group_counts = {
            self.ontology.label(item.target): constraint_int_value(item.value)
            for item in records
            if item.type == ConstraintKind.MAX_COUNT and item.target_type.value == "FOOD_CATEGORY"
        }

    def _current_count(self, menu: list, target_type: str, target: str) -> int:
        if target_type == "DISH":
            return len(menu)
        return sum(self.ontology.matches(recipe, target) for recipe in menu)

    @staticmethod
    def _apply_legacy_record(state: ConversationState, record: ConstraintRecord) -> None:
        entity = record.target_type.value
        if entity == "INGREDIENT":
            if record.type == ConstraintKind.EXCLUDE:
                state.desired_ingredients.discard(record.target)
                state.excluded_ingredients.add(record.target)
            elif record.type == ConstraintKind.INCLUDE:
                state.excluded_ingredients.discard(record.target)
                state.desired_ingredients.add(record.target)
        elif entity == "TASTE":
            if record.type == ConstraintKind.EXCLUDE:
                state.desired_tastes.discard(record.target)
                state.excluded_tastes.add(record.target)
            elif record.type == ConstraintKind.INCLUDE:
                state.excluded_tastes.discard(record.target)
                state.desired_tastes.add(record.target)
        elif entity == "STYLE":
            state.style_preferences.add(record.target)
        elif entity == "HEALTH_ATTRIBUTE":
            state.health_goals.add(record.target)
        elif entity == "MEAL_TYPE":
            state.meal_type = str(record.value)
        elif entity == "TIME" and record.target == "MAX_DISH_TIME":
            state.max_dish_time_minutes = constraint_int_value(record.value)
        elif entity == "TIME" and record.target == "MAX_TOTAL_TIME":
            state.max_total_time_minutes = constraint_int_value(record.value)
        elif entity == "SWEETNESS":
            state.sweetness_level = str(record.value)
        elif entity == "PEOPLE_COUNT":
            state.people_count = constraint_int_value(record.value, 1)

    @staticmethod
    def _clear_legacy_record(state: ConversationState, record: ConstraintRecord) -> None:
        entity = record.target_type.value
        if entity == "INGREDIENT":
            state.excluded_ingredients.discard(record.target)
            state.desired_ingredients.discard(record.target)
        elif entity == "TASTE":
            state.excluded_tastes.discard(record.target)
            state.desired_tastes.discard(record.target)
        elif entity == "STYLE":
            state.style_preferences.discard(record.target)
        elif entity == "HEALTH_ATTRIBUTE":
            state.health_goals.discard(record.target)
        elif entity == "MEAL_TYPE":
            state.meal_type = None
        elif entity == "TIME" and record.target == "MAX_DISH_TIME":
            state.max_dish_time_minutes = None
        elif entity == "TIME" and record.target == "MAX_TOTAL_TIME":
            state.max_total_time_minutes = None
        elif entity == "SWEETNESS":
            state.sweetness_level = None
        elif entity == "PEOPLE_COUNT":
            state.people_count = None

    def _label(self, kind: ConstraintKind, target: str, value: object) -> str:
        label = self.ontology.label(target)
        if kind == ConstraintKind.EXCLUDE:
            return f"不吃{label}"
        if kind == ConstraintKind.INCLUDE:
            return f"想吃{label}"
        if kind == ConstraintKind.SET:
            labels = {
                "MEAL_TYPE": f"餐次：{value}",
                "MAX_DISH_TIME": f"单道不超过{value}分钟",
                "MAX_TOTAL_TIME": f"整餐不超过{value}分钟",
                "SWEETNESS": "不过甜",
                "PEOPLE_COUNT": f"{value}人用餐",
                "HOME_STYLE": "家常",
                "LIGHT": "清淡",
                "LIGHT_FRESH": "清爽",
                "LOW_COMPLEXITY": "简单快手",
                "BLOOD_QI_SUPPORT": "补气血",
                "WARM_STOMACH": "暖胃",
                "HOT_SERVING": "趁热吃",
                "SOFT_TEXTURE": "口感软烂",
                "SUMMER_FRIENDLY": "夏日清爽",
                "PRESENTABLE": "用餐有仪式感",
                "HOSTING": "适合待客",
                "WESTERN_STYLE": "西式风味",
                "CHINESE_STYLE": "中式风味",
                "NO_WESTERN": "避开西式",
                "NO_CHINESE": "避开中式",
                "FAT_LOSS": "控制体重",
                "BALANCED": "营养均衡",
            }
            return labels.get(target, str(value or target))
        names = {
            ConstraintKind.MAX_COUNT: "最多",
            ConstraintKind.MIN_COUNT: "至少",
            ConstraintKind.EXACT_COUNT: "正好",
        }
        return f"{names.get(kind, '需要')}{value}道{label}"
