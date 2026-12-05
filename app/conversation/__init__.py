from __future__ import annotations

import copy
import threading
import time
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, ClassVar

from app.constraint import CompiledConstraint


class Intent(str, Enum):
    NEW_PLAN = "NEW_PLAN"; ADD_CONSTRAINT = "ADD_CONSTRAINT"; REMOVE_CONSTRAINT = "REMOVE_CONSTRAINT"
    REPLACE_DISH = "REPLACE_DISH"; REJECT_DISH = "REJECT_DISH"; REJECT_PLAN = "REJECT_PLAN"
    CHANGE_TASTE = "CHANGE_TASTE"; CHANGE_TIME = "CHANGE_TIME"; CHANGE_PEOPLE_COUNT = "CHANGE_PEOPLE_COUNT"
    CHANGE_DISH_COUNT = "CHANGE_DISH_COUNT"; AVAILABLE_INGREDIENTS = "AVAILABLE_INGREDIENTS"
    CLARIFICATION = "CLARIFICATION"; REFER_PREVIOUS = "REFER_PREVIOUS"; ROLLBACK = "ROLLBACK"
    CONFLICT = "CONFLICT"; UNKNOWN = "UNKNOWN"


class IntentParser:
    def parse(self, message: str, has_plan: bool = False) -> Intent:
        if any(x in message for x in ("回到上一版", "撤销刚才", "撤回上一步", "回滚")): return Intent.ROLLBACK
        if any(x in message for x in ("取消不辣", "可以吃辣", "不用清淡", "取消限制", "去掉要求")): return Intent.REMOVE_CONSTRAINT
        if any(x in message for x in ("只剩", "现有", "家里有")): return Intent.AVAILABLE_INGREDIENTS
        if "分钟" in message and has_plan: return Intent.CHANGE_TIME
        if any(x in message for x in ("这道不要", "这个不要", "不喜欢这道", "不想吃这个", "不想吃这道", "拒绝这道")): return Intent.REJECT_DISH
        if any(x in message for x in ("这个方案不要", "整套不要", "重新来", "都不要")): return Intent.REJECT_PLAN
        if any(x in message for x in ("换掉", "换一道", "替换")): return Intent.REPLACE_DISH
        if any(x in message for x in ("别做", "不要", "不吃", "一点辣都")): return Intent.ADD_CONSTRAINT
        if any(x in message for x in ("几个人", "个人吃", "两个人", "六个人")) and has_plan: return Intent.CHANGE_PEOPLE_COUNT
        if any(x in message for x in ("刚才", "之前", "上一版", "前面的")): return Intent.REFER_PREVIOUS
        if message.strip() in {"简单点", "随便", "都行", "看着办"}: return Intent.CLARIFICATION
        return Intent.NEW_PLAN if not has_plan else Intent.ADD_CONSTRAINT


class SemanticPreferenceResolver:
    mapping: ClassVar[dict[str, dict[str, str]]] = {"简单": {"complexity": "low"}, "清爽": {"taste": "light"}, "夏天": {"temperature": "cool"},
               "暖胃": {"temperature": "warm", "cooking_method": "煮炖"}, "热乎": {"temperature": "warm"},
               "家常": {"scene": "home"}, "仪式感": {"scene": "formal"}, "胃口不好": {"taste": "light"}}

    def resolve(self, message: str) -> dict[str, str]:
        result: dict[str, str] = {}
        for phrase, values in self.mapping.items():
            if phrase in message: result.update(values)
        return result


@dataclass
class PlanDiff:
    keep: list[str] = field(default_factory=list)
    remove: list[str] = field(default_factory=list)
    add: list[str] = field(default_factory=list)
    change_count: int = 0
    reason: str = ""

    @property
    def minimal_change_score(self) -> float:
        baseline = len(self.keep) + len(self.remove)
        return len(self.keep) / baseline if baseline else 1.0


class MinimalChangePlanner:
    def patch(self, old_ids: list[str], candidates: list[str], invalid_ids: set[str], dish_count: int) -> tuple[list[str], PlanDiff]:
        keep = [x for x in old_ids if x not in invalid_ids][:dish_count]
        add = [x for x in candidates if x not in keep and x not in invalid_ids][:max(0, dish_count-len(keep))]
        remove = [x for x in old_ids if x not in keep]
        result = keep + add
        return result, PlanDiff(keep, remove, add, len(remove) + len(add), "仅替换违反新增约束或缺少的菜品")


@dataclass
class ConversationState:
    conversation_id: str
    profile_context: dict[str, Any] = field(default_factory=dict)
    participant_contexts: list[dict[str, Any]] = field(default_factory=list)
    conversation_history: list[dict[str, str]] = field(default_factory=list)
    previous_intents: list[str] = field(default_factory=list)
    participants: list[str] = field(default_factory=list)
    hard_constraints: list[dict[str, Any]] = field(default_factory=list)
    cautions: list[dict[str, Any]] = field(default_factory=list)
    soft_constraints: list[dict[str, Any]] = field(default_factory=list)
    preferences: list[dict[str, Any]] = field(default_factory=list)
    meal_type: str | None = None
    dish_count: int | None = None
    time_limit: int | None = None
    max_dish_time_minutes: int | None = None
    max_total_time_minutes: int | None = None
    no_soup: bool = False
    time_tolerance_minutes: int = 0
    sweetness_level: str | None = None
    available_ingredients: list[str] = field(default_factory=list)
    ingredient_policy: str | None = None
    choice_groups: list[dict[str, Any]] = field(default_factory=list)
    menu_blueprint: dict[str, int] = field(default_factory=dict)
    dish_group_counts: dict[str, int] = field(default_factory=dict)
    excluded_categories: set[str] = field(default_factory=set)
    count_constraints: list[dict[str, Any]] = field(default_factory=list)
    active_constraints: list[dict[str, Any]] = field(default_factory=list)
    inactive_constraints: list[dict[str, Any]] = field(default_factory=list)
    confirmed_recipe_ids: list[str] = field(default_factory=list)
    rejected_recipe_ids: list[str] = field(default_factory=list)
    current_menu: list[str] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    menu_version: int = 0
    menu_history: list[dict[str, Any]] = field(default_factory=list)
    desired_ingredients: set[str] = field(default_factory=set)
    excluded_ingredients: set[str] = field(default_factory=set)
    desired_tastes: set[str] = field(default_factory=set)
    excluded_tastes: set[str] = field(default_factory=set)
    health_goals: set[str] = field(default_factory=set)
    style_preferences: set[str] = field(default_factory=set)
    people_count: int | None = None
    member_constraints: set[str] = field(default_factory=set)
    desired_dish_types: set[str] = field(default_factory=set)
    current_operation: dict[str, Any] | None = None
    last_focus: str | None = None
    last_mentioned_recipe: str | None = None
    last_replaced_recipe: str | None = None
    display_order: list[str] = field(default_factory=list)
    last_action: str | None = None
    pending_clarification: dict[str, Any] | None = None
    turn_sequence: int = 0

    def dump(self) -> dict[str, Any]:
        value=asdict(self)
        for key in ("desired_ingredients","excluded_ingredients","excluded_categories","desired_tastes","excluded_tastes","health_goals","style_preferences","member_constraints","desired_dish_types"):
            value[key]=sorted(value[key])
        return value

    def save_version(self, menu: list[str], *, reason: str = "", delta: dict[str, Any] | None = None) -> None:
        if menu == self.current_menu:
            return
        if self.current_menu:
            self.menu_history.append({
                "version": self.menu_version,
                "menu": list(self.current_menu),
                "reason": reason,
                "delta": copy.deepcopy(delta or {}),
            })
        self.menu_version += 1
        self.current_menu = list(menu)
        self.display_order = list(menu)

    def rollback(self) -> list[str] | None:
        if not self.menu_history:
            return None
        previous=self.menu_history.pop()
        taste_change = (previous.get("delta") or {}).get("taste_change")
        if taste_change:
            self.active_constraints = [r for r in self.active_constraints if r["constraint_id"] not in taste_change["added"]]
            restored = [dict(r, active=True) for r in taste_change["removed"] if r["target"] not in self.excluded_tastes]
            restored_ids = {r["constraint_id"] for r in restored}
            self.inactive_constraints = [r for r in self.inactive_constraints if r["constraint_id"] not in restored_ids]
            self.active_constraints.extend(restored)
            self.desired_tastes.difference_update(taste_change["axes"])
            self.desired_tastes.update(set(taste_change["previous"]) - self.excluded_tastes)
        self.current_menu=list(previous["menu"])
        self.display_order = list(self.current_menu)
        self.menu_version=int(previous["version"])
        return self.current_menu


class ConversationStore:
    def __init__(self, ttl_seconds: int = 3600) -> None:
        self.states: dict[str, ConversationState] = {}
        self.last_access: dict[str, float] = {}
        self.ttl_seconds = ttl_seconds
        self._lock = threading.RLock()
    def get(self, conversation_id: str) -> ConversationState:
        with self._lock:
            self._evict_expired()
            self.last_access[conversation_id] = time.monotonic()
            return self.states.setdefault(conversation_id, ConversationState(conversation_id))
    def snapshot(self, conversation_id: str) -> dict[str, Any]: return copy.deepcopy(self.get(conversation_id).dump())
    def replace(self, conversation_id: str, state: ConversationState) -> None:
        with self._lock:
            self.states[conversation_id] = copy.deepcopy(state)
            self.last_access[conversation_id] = time.monotonic()
    def _evict_expired(self) -> None:
        threshold = time.monotonic() - self.ttl_seconds
        expired = [key for key, accessed in self.last_access.items() if accessed < threshold]
        for key in expired:
            self.states.pop(key, None); self.last_access.pop(key, None)


class ConstraintMemory:
    def update(self, state: ConversationState, constraints: list[CompiledConstraint]) -> None:
        state.hard_constraints = [x.dump() for x in constraints if x.level.value == "HARD"]
        state.cautions = [x.dump() for x in constraints if x.level.value == "CAUTION"]
        state.soft_constraints = [x.dump() for x in constraints if x.level.value == "SOFT"]
        state.preferences = [x.dump() for x in constraints if x.level.value == "PREFERENCE"]
        for item in constraints:
            if item.type == "TIME_LIMIT": state.time_limit = int(item.target)
            elif item.type == "DISH_COUNT": state.dish_count = int(item.target)
            elif item.type == "MEAL_TYPE": state.meal_type = str(item.target)
            elif item.type == "AVAILABLE_INGREDIENT" and str(item.target) not in state.available_ingredients:
                state.available_ingredients.append(str(item.target))
