from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class SpeechAct(str, Enum):
    COMMAND = "COMMAND"
    QUESTION = "QUESTION"
    CONFIRMATION = "CONFIRMATION"
    CORRECTION = "CORRECTION"
    CHAT = "CHAT"


class EntityType(str, Enum):
    SPECIFIC_RECIPE = "SPECIFIC_RECIPE"
    FOOD_CATEGORY = "FOOD_CATEGORY"
    INGREDIENT = "INGREDIENT"
    TASTE = "TASTE"
    COOKING_METHOD = "COOKING_METHOD"
    MEAL_TYPE = "MEAL_TYPE"
    NUTRITION_ROLE = "NUTRITION_ROLE"
    HEALTH_ATTRIBUTE = "HEALTH_ATTRIBUTE"
    DISH = "DISH"
    STYLE = "STYLE"
    TIME = "TIME"
    SWEETNESS = "SWEETNESS"
    PEOPLE_COUNT = "PEOPLE_COUNT"


class ConstraintKind(str, Enum):
    INCLUDE = "INCLUDE"
    EXCLUDE = "EXCLUDE"
    EXACT_COUNT = "EXACT_COUNT"
    MIN_COUNT = "MIN_COUNT"
    MAX_COUNT = "MAX_COUNT"
    ADD_COUNT = "ADD_COUNT"
    SET = "SET"


class ConstraintScope(str, Enum):
    SPECIFIC_DISH = "SPECIFIC_DISH"
    CURRENT_MENU = "CURRENT_MENU"
    CURRENT_MEAL = "CURRENT_MEAL"
    SESSION = "SESSION"
    FUTURE_MEALS = "FUTURE_MEALS"
    PLAN_DAY = "PLAN_DAY"
    PLAN_ALL = "PLAN_ALL"


class ResetMode(str, Enum):
    NONE = "NONE"
    REPLAN_ONLY = "REPLAN_ONLY"
    RESET_CONSTRAINTS = "RESET_CONSTRAINTS"


class TurnTarget(BaseModel):
    type: EntityType
    raw: str
    canonical: str
    recipe_id: str | None = None
    source: str = "RULE"
    confidence: float = Field(default=1.0, ge=0, le=1)


class TurnConstraint(BaseModel):
    type: ConstraintKind
    target_type: EntityType
    target: str
    value: int | str | list[str] | None = None
    scope: ConstraintScope = ConstraintScope.SESSION
    persistence: str = "UNTIL_EXPLICITLY_REMOVED"
    priority: int = 70
    source: str = "USER_EXPLICIT"
    confidence: float = Field(default=1.0, ge=0, le=1)


class CardinalitySpec(BaseModel):
    type: ConstraintKind
    target_type: EntityType
    target: str
    value: int = Field(ge=0, le=12)
    raw_target: str = ""


class TurnFrame(BaseModel):
    intent: str
    speech_act: SpeechAct
    targets: list[TurnTarget] = Field(default_factory=list)
    constraints: list[TurnConstraint] = Field(default_factory=list)
    cardinality: list[CardinalitySpec] = Field(default_factory=list)
    scope: ConstraintScope = ConstraintScope.CURRENT_MEAL
    references: list[str] = Field(default_factory=list)
    preferences: list[str] = Field(default_factory=list)
    reset_mode: ResetMode = ResetMode.NONE
    confidence: float = Field(default=1.0, ge=0, le=1)
    ambiguities: list[str] = Field(default_factory=list)
    requires_confirmation: bool = False
    menu_mutation_allowed: bool = True


class ConstraintRecord(BaseModel):
    constraint_id: str = Field(default_factory=lambda: f"constraint-{uuid.uuid4().hex}")
    type: ConstraintKind
    target_type: EntityType
    target: str
    value: int | str | list[str] | None = None
    scope: ConstraintScope
    source_turn: int
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    active: bool = True
    priority: int = 70
    persistence: str = "UNTIL_EXPLICITLY_REMOVED"
    confidence: float = Field(default=1.0, ge=0, le=1)
    label: str

    @property
    def dimension(self) -> str:
        return f"{self.target_type.value}:{self.target}"


class StateDelta(BaseModel):
    added: list[ConstraintRecord] = Field(default_factory=list)
    deactivated: list[ConstraintRecord] = Field(default_factory=list)
    reaffirmed: list[str] = Field(default_factory=list)
    reset_mode: ResetMode = ResetMode.NONE
    reason_codes: list[str] = Field(default_factory=list)


class MenuEditDistance(BaseModel):
    kept: list[str] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)
    added: list[str] = Field(default_factory=list)
    reordered: int = 0
    minimal_edit_required: int = 0
    actual_edit_count: int = 0
    unnecessary_edit_count: int = 0
    minimal_change_score: float = 1.0
    reason_codes: list[str] = Field(default_factory=list)


class ConversationTraceRecord(BaseModel):
    conversation_id: str
    turn_id: int
    client_message_id: str | None = None
    message: str
    turn_frame: dict[str, Any]
    state_before: dict[str, Any]
    state_delta: dict[str, Any]
    state_after: dict[str, Any]
    menu_before: list[str]
    violations: list[dict[str, Any]]
    planner_decision: dict[str, Any]
    menu_after: list[str]
    validation: dict[str, Any]
    response_evidence: dict[str, Any]
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


def constraint_int_value(value: int | str | list[str] | None, default: int = 0) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return default
    return default
