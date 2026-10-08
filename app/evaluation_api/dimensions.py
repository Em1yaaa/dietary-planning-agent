"""Explicit planning dimensions: lexical validation, not conversation templates."""
from __future__ import annotations

import re

MEAL_TERMS = {"早餐": ("早餐", "早饭"), "午餐": ("午餐", "午饭", "中饭"),
              "晚餐": ("晚餐", "晚饭"), "夜宵": ("夜宵", "宵夜")}
NUMBERS = {value: index for index, value in enumerate("一二三四五六七八九", 1)}
NUMBERS["两"] = 2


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
