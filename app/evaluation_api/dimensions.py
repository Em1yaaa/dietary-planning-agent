"""Explicit planning dimensions: lexical validation, not conversation templates."""
from __future__ import annotations

import re

MEAL_TERMS = {"早餐": ("早餐", "早饭"), "午餐": ("午餐", "午饭", "中饭"),
              "晚餐": ("晚餐", "晚饭"), "夜宵": ("夜宵", "宵夜")}
NUMBERS = {value: index for index, value in enumerate("一二三四五六七八九", 1)}
NUMBERS["两"] = 2


DINING_ROLES = (
    ("本人", "self", r"我(?=和|跟|也吃|自己吃)|(?<=[和跟])我(?![们家的爸妈爷奶])"),
    ("爸爸", "", r"爸爸|我爸|父亲"), ("妈妈", "", r"妈妈|我妈|母亲"),
    ("爷爷", "elderly", r"爷爷"), ("奶奶", "elderly", r"奶奶"),
    ("老人", "elderly", r"老人|长辈|老年人"),
    ("小孩", "children", r"小孩(?:子)?|孩子|儿童|宝宝"),
)


def dining_roles(query: str) -> dict[str, str]:
    roles = {}
    for label, group, pattern in DINING_ROLES:
        for match in re.finditer(pattern, query):
            if re.match(r"(?:今天|今晚|这次)?(?:不在|不来|不参加|不回家|不吃这顿)|"
                        r"(?:的)?(?:拿手|做的|常做|菜谱|餐具|朋友|同学)|教(?:给)?我", query[match.end():]):
                continue
            roles[label] = group
    if "老人" in roles and any(role in roles for role in ("爷爷", "奶奶")):
        roles.pop("老人")
    return roles


def participant_profile(profile: dict, plan: dict) -> dict:
    roles = plan.get("dining_roles") or {}
    if not roles:
        return profile
    people = []
    if "本人" not in roles and len(roles) < plan["people_count"]:
        people.append(dict(profile))
    for label, group in roles.items():
        person = dict(profile) if group == "self" else {}
        person.update(display_name=label, dining_group=group)
        people.append(person)
    return {**profile, "_participant_profiles": people}


def defaultable_question(question: str) -> bool:
    # Only absorb questions about dimensions for which the endpoint has defaults.
    # Mixed questions about a dish, an allergy or conflicting preferences stay pending.
    parts = [p for p in re.split(r"[，,。？?；;、]|以及|或者", question) if p.strip()]
    return bool(parts) and all(re.search(r"几(?:个|位|口)?人|几位|多少人|人数|人份|一个人吃|"
                                         r"哪一?餐|什么餐次|哪顿|用餐时段|[早午晚]餐.{0,4}[早午晚]餐", p)
                               and not re.search(r"过敏|忌口|哪道|哪种|冲突|矛盾|食材|辣|咸|甜|口味|替换", p) for p in parts)


def explicit_dimensions(query: str) -> dict:
    meals = [meal for meal, terms in MEAL_TERMS.items() if any(term in query for term in terms)]
    match = re.search(r"(?<![第\d一二三四五六七八九十两])(\d+|[一二三四五六七八九十两]{1,3})\s*(?:天|日)", query)
    def number(raw):
        if raw.isdigit():
            return int(raw)
        if "十" in raw:
            tens, _, units = raw.partition("十")
            return NUMBERS.get(tens, 1) * 10 + NUMBERS.get(units, 0)
        return NUMBERS.get(raw)
    days = number(match[1]) if match else None
    if "一周" in query:
        days = 7
    whole_day = bool(re.search(r"三餐|早中晚|全天|一整天", query)) or (
        "一天" in query and len(meals) != 1)
    # A breakfast-to-dinner range or explicitly listed meals is not a single dinner.
    if (whole_day or len(meals) >= 2) and (whole_day or "从" in query and "到" in query):
        meals = ["早餐", "午餐", "晚餐"]
    if days is not None and not meals:
        meals = ["早餐", "午餐", "晚餐"]
    return {"days": days, "meals": meals, "horizon_explicit": whole_day or days is not None or len(meals) >= 2}
