from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any, ClassVar

from app.health import HealthRuleRegistry, partially_cooked_egg, requires_cooked_eggs


class ConstraintLevel(str, Enum):
    HARD = "HARD"
    CAUTION = "CAUTION"
    SOFT = "SOFT"
    PREFERENCE = "PREFERENCE"


@dataclass(frozen=True)
class CompiledConstraint:
    constraint_id: str
    type: str
    target: str | int
    operator: str
    level: ConstraintLevel
    source: str
    user_id: str | None = None
    priority: int = 0

    def dump(self) -> dict[str, Any]:
        value = asdict(self)
        value["level"] = self.level.value
        return value


class ConstraintParser:
    def parse(self, text: str) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        patterns = [
            (r"(?:不吃|不想吃|不要|不能吃|忌)(花生|鸡蛋|牛奶|虾|蟹|螃蟹|海鲜|豆制品|芒果)", "INGREDIENT", "EXCLUDE", "HARD"),
            (r"(?:必须有|(?<!不)想吃|考虑)(花生|鸡蛋|牛奶|虾|蟹|螃蟹|鱼|鸡翅|豆制品)", "INGREDIENT", "INCLUDE", "SOFT"),
            (r"(?:不辣|一点辣都不|别做辣)", "SPICY", "EXCLUDE", "HARD"),
            (r"(?<!不)(?<!不想)(?:想吃辣|吃辣|偏辣)", "SPICY", "INCLUDE", "SOFT"),
            (r"(\d+)\s*分钟(?:内|以内|左右|完成)?", "TIME_LIMIT", "LTE", "SOFT"),
            (r"(\d+)\s*(?:个人|人)", "PEOPLE_COUNT", "EQ", "SOFT"),
            (r"(\d+)\s*(?:道菜|个菜)", "DISH_COUNT", "EQ", "SOFT"),
        ]
        for pattern, kind, operator, level in patterns:
            for match in re.finditer(pattern, text):
                target = match.group(1) if match.lastindex else "辣"
                found.append({"type": kind, "target": int(target) if target.isdigit() else target,
                              "operator": operator, "level": level})
        if "四菜一汤" in text:
            found.append({"type": "DISH_COUNT", "target": 5, "operator": "EQ", "level": "SOFT"})
        available = re.search(r"(?:只剩|现有|家里有)([^。；;]+)", text)
        if available:
            for name in re.split(r"[、,，和与]", available.group(1)):
                name = name.strip("了 这顿饭还能怎么弄")
                if name:
                    found.append({"type": "AVAILABLE_INGREDIENT", "target": name, "operator": "PREFER", "level": "PREFERENCE"})
        for meal in ("早餐", "午餐", "晚餐", "下午茶", "夜宵"):
            if meal in text:
                found.append({"type": "MEAL_TYPE", "target": meal, "operator": "PREFER", "level": "PREFERENCE"})
        return found


class ConstraintNormalizer:
    aliases: ClassVar[dict[str, str]] = {"蟹": "螃蟹", "虾仁": "虾", "纯牛奶": "牛奶", "花生碎": "花生"}

    def normalize(self, item: dict[str, Any]) -> dict[str, Any]:
        value = dict(item)
        if isinstance(value["target"], str):
            value["target"] = self.aliases.get(value["target"], value["target"])
        return value


class ConstraintCompiler:
    priorities: ClassVar[dict[str, int]] = {"SYSTEM_POLICY": 700, "PROFILE": 600, "CURRENT_QUERY": 500, "CONVERSATION": 400,
                  "HEALTH_GOAL": 300, "PREFERENCE": 200}

    def __init__(self) -> None:
        self.parser, self.normalizer, self.health = ConstraintParser(), ConstraintNormalizer(), HealthRuleRegistry()

    def compile(self, profile: dict[str, Any] | None, query: str, memory: list[CompiledConstraint] | None = None) -> list[CompiledConstraint]:
        items: list[dict[str, Any]] = []
        if profile:
            if any(requires_cooked_eggs(p) for p in [profile, *(profile.get("_participant_profiles") or [])]):
                items.append({"type": "FOOD_SAFETY", "target": "半熟蛋", "operator": "EXCLUDE",
                              "level": "HARD", "source": "PROFILE", "user_id": str(profile.get("id"))})
            for allergen in profile.get("过敏食材", []):
                items.append({"type": "ALLERGEN", "target": allergen, "operator": "EXCLUDE", "level": "HARD",
                              "source": "PROFILE", "user_id": str(profile.get("id"))})
            for rule in self.health.for_profile(profile):
                for target in rule["constraints"]:
                    items.append({"type": "HEALTH_CONDITION", "target": target, "operator": "PREFER",
                                  "level": rule["level"], "source": "HEALTH_GOAL", "user_id": str(profile.get("id"))})
        # 对话里说的"我对X过敏"必须和档案里的过敏一样硬生效（安全优先，不能只认档案）。
        spoken_allergens: list[str] = []
        for _m in re.finditer(r"(?:我对|对|我吃|吃了)?([\u4e00-\u9fa5]{1,6}?)(?:会)?过敏", query or ""):
            _name = re.sub(r"^(?:我|对|吃|了|会|就|一|是)+", "", _m.group(1) or "")
            if _name and _name not in spoken_allergens:
                spoken_allergens.append(_name)
        for _name in spoken_allergens:
            if not profile or _name not in (profile.get("过敏食材") or []):
                items.append({"type": "ALLERGEN", "target": _name, "operator": "EXCLUDE", "level": "HARD",
                              "source": "CURRENT_QUERY",
                              "user_id": str(profile.get("id")) if profile else None})
        for parsed in self.parser.parse(query):
            items.append({**parsed, "source": "CURRENT_QUERY", "user_id": str(profile.get("id")) if profile else None})
        result = list(memory or [])
        for index, raw in enumerate(items):
            item = self.normalizer.normalize(raw)
            fingerprint = hashlib.sha1(f"{item['type']}|{item['target']}|{item['operator']}|{item['source']}|{item.get('user_id')}".encode()).hexdigest()[:12]
            result.append(CompiledConstraint(f"c-{fingerprint}", item["type"], item["target"], item["operator"],
                                             ConstraintLevel(item["level"]), item["source"], item.get("user_id"),
                                             self.priorities.get(item["source"], 100) + (50 if item["level"] == "HARD" else 0)))
        return ConstraintMerger().merge(result)


class ConstraintMerger:
    def merge(self, constraints: list[CompiledConstraint]) -> list[CompiledConstraint]:
        best: dict[tuple[str, str, str, str | None], CompiledConstraint] = {}
        for item in constraints:
            key = item.type, str(item.target), item.operator, item.user_id
            if key not in best or item.priority > best[key].priority:
                best[key] = item
        return sorted(best.values(), key=lambda x: (-x.priority, x.constraint_id))


class ConstraintConflictDetector:
    ingredient_types: ClassVar[set[str]] = {"ALLERGEN", "INGREDIENT", "AVAILABLE_INGREDIENT"}
    seafood_terms: ClassVar[set[str]] = {
        "海鲜", "鱼", "虾", "螃蟹", "蟹", "贝", "蛤", "蚝", "花甲", "鱿鱼", "章鱼", "墨鱼",
    }

    @classmethod
    def _comparable(cls, excluded: CompiledConstraint, included: CompiledConstraint) -> bool:
        if excluded.type == included.type and str(excluded.target) == str(included.target):
            return True
        if excluded.type not in cls.ingredient_types or included.type not in cls.ingredient_types:
            return False
        excluded_target, included_target = str(excluded.target), str(included.target)
        if excluded_target == included_target:
            return True
        return excluded_target == "海鲜" and included_target in cls.seafood_terms

    def detect(self, constraints: list[CompiledConstraint]) -> list[dict[str, Any]]:
        conflicts: list[dict[str, Any]] = []
        excludes = [item for item in constraints if item.operator == "EXCLUDE"]
        includes = [item for item in constraints if item.operator in {"INCLUDE", "REQUIRE"}]
        seen: set[tuple[str, str]] = set()
        for excluded in excludes:
            for included in includes:
                if not self._comparable(excluded, included):
                    continue
                key = excluded.constraint_id, included.constraint_id
                if key in seen:
                    continue
                seen.add(key)
                target = str(included.target)
                conflicts.append({"target": target, "constraints": [excluded.dump(), included.dump()],
                                  "related_users": sorted({x.user_id for x in (excluded, included) if x.user_id}),
                                  "reason": "同一目标同时被要求包含和排除",
                                  "unexecutable": [included.constraint_id],
                                  "alternative": "保留安全排除，选择同类非过敏食材"})
        return conflicts


class ConstraintValidator:
    def validate(self, menu: list[Any], constraints: list[CompiledConstraint]) -> dict[str, Any]:
        violations = []
        for constraint in constraints:
            if constraint.level != ConstraintLevel.HARD:
                continue
            if constraint.type == "SPICY" and any("辣" in (recipe.labels_raw or "") for recipe in menu):
                violations.append(constraint.constraint_id)
            if constraint.type == "FOOD_SAFETY" and constraint.target == "半熟蛋" and any(map(partially_cooked_egg, menu)):
                violations.append(constraint.constraint_id)
        return {"passed": not violations, "violations": violations}


class ConstraintExplainer:
    @staticmethod
    def explain(constraints: list[CompiledConstraint]) -> list[str]:
        return [f"{x.level.value}: {x.type} {x.operator} {x.target}（来源 {x.source}）" for x in constraints]
