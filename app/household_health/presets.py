"""Initial members of the project's preconfigured household accounts."""
from __future__ import annotations

from typing import Any

from app.household_health.services import GOAL_DEFINITIONS


def _measurement(value: Any, minimum: int, maximum: int) -> float | None:
    # Older profile edits accepted free-form JSON, including numeric text and empty fields.
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return number if minimum <= number <= maximum else None


def _labels(value: Any) -> list[str]:
    entries = value if isinstance(value, list) else [value]
    return [item.strip() for item in entries if isinstance(item, str) and item.strip()]


def initial_members(number: int, profile: dict[str, Any]) -> list[dict[str, Any]]:
    age_value = _measurement(profile.get("年龄"), 0, 120)
    age = int(age_value) if age_value is not None else None
    owner_type = "ADULT"
    if age is not None:
        if age >= 60:
            owner_type = "ELDERLY"
        elif age < 18:
            owner_type = "CHILD"
    goal_labels = _labels(profile.get("健康需求"))
    goals = [code for code, goal in GOAL_DEFINITIONS.items() if code in goal_labels or goal["label"] in goal_labels]
    members = [{
        "display_name": "本人", "relationship": "本人", "member_type": owner_type,
        "profile_id": str(number), "age": age, "sex": profile.get("性别") if isinstance(profile.get("性别"), str) else None,
        "height_cm": _measurement(profile.get("身高_cm"), 30, 250), "weight_kg": _measurement(profile.get("体重_kg"), 1, 400),
        "activity_level": profile.get("劳动强度") if isinstance(profile.get("劳动强度"), str) else None,
        "allergies": _labels(profile.get("过敏食材")), "preferences": _labels(profile.get("口味偏好")),
        "goals": goals or ["GENERAL_HEALTH"],
    }]
    if number > 30:
        return members

    owner_age = age if age is not None else 36
    if owner_age >= 25:
        partner_age = max(21, owner_age + number % 5 - 2)
        partner_preference = ("清蒸", "时蔬", "家常炖菜")[number % 3]
        members.append({
            "display_name": "爱人", "relationship": "配偶", "member_type": "ELDERLY" if partner_age >= 60 else "ADULT",
            "age": partner_age, "preferences": [partner_preference],
            "goals": ["GENERAL_HEALTH"],
        })
        if number % 3:
            child_age = min(16, max(2, owner_age - 24), 5 + number % 12)
            if owner_age >= 55:
                child_age = owner_age - 27
            daughter = number % 2 == 0
            members.append({
                "display_name": "女儿" if daughter else "儿子", "relationship": "女儿" if daughter else "儿子",
                "member_type": "CHILD" if child_age < 18 else "ADULT", "age": child_age, "sex": "女" if daughter else "男",
                "preferences": ["番茄和鸡蛋" if daughter else "玉米和豆腐"],
                "goals": ["CHILD_GROWTH" if child_age < 18 else "GENERAL_HEALTH"],
            })
    if owner_age < 25 or number % 3 == 1:
        parent_age = min(92, owner_age + 24 + number % 5)
        mother = number % 2 == 0
        members.append({
            "display_name": "妈妈" if mother else "爸爸", "relationship": "母亲" if mother else "父亲",
            "member_type": "ELDERLY" if parent_age >= 60 else "ADULT", "age": parent_age, "sex": "女" if mother else "男",
            "preferences": ["家常蒸菜"], "goals": ["ELDERLY_FRIENDLY" if parent_age >= 60 else "GENERAL_HEALTH"],
        })
    return members
