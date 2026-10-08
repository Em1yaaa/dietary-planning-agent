from __future__ import annotations

import re
from typing import Any

# Menu-entry families are intentionally narrower than ingredients.  They describe
# how many similar dishes appear on the table, rather than how many portions or
# how much of an ingredient should be used.
DISH_GROUP_TERMS: dict[str, tuple[str, ...]] = {
    "包子": ("包子",),
    "饺子": ("饺", "水饺", "蒸饺", "煎饺"),
    "馄饨": ("馄饨", "云吞"),
    "汤": ("汤", "羹"),
    "粥": ("粥",),
    "面食": ("面", "面条", "面片", "面疙瘩"),
    "米饭": ("饭", "盖饭", "炒饭", "焖饭"),
    "饼": ("饼",),
    "糕点": ("糕", "点心"),
    "面包": ("面包", "吐司"),
    "饮品": ("饮", "茶", "奶昔", "果汁", "豆浆"),
    "甜品": ("甜品", "甜点", "冰淇淋", "布丁", "慕斯"),
    "主食": ("饭", "粥", "面", "粉", "包子", "饺", "馄饨", "饼", "馒头", "烧麦", "面包"),
}

_GROUP_ALIASES = {
    "包": "包子",
    "水饺": "饺子",
    "蒸饺": "饺子",
    "煎饺": "饺子",
    "云吞": "馄饨",
    "汤羹": "汤",
    "面": "面食",
    "面条": "面食",
    "饭": "米饭",
    "甜点": "甜品",
    "糕": "糕点",
}

_GENERIC_FRAGMENTS = {
    "家常", "清淡", "营养", "好吃", "菜品", "这个", "那个", "一道", "一个", "一点",
    "香菇", "鸡蛋", "猪肉", "牛肉", "鸡肉", "蔬菜", "素菜", "荤菜",
}


def normalize_dish_group(value: str) -> str:
    token = re.sub(r"[\s，。！？、；：,.!?;:]", "", str(value))
    token = re.sub(r"^(?:这类|这种|这几道|这些|菜单里|其中的)", "", token)
    token = re.sub(r"(?:类|这种|这类|菜品|菜)$", "", token)
    return _GROUP_ALIASES.get(token, token)


def recipe_matches_dish_group(recipe: Any, group: str) -> bool:
    normalized = normalize_dish_group(group)
    name = re.sub(r"\s+", "", str(getattr(recipe, "name", "")))
    terms = DISH_GROUP_TERMS.get(normalized, (normalized,))
    return any(term and term in name for term in terms)


def dish_family_key(recipe: Any) -> str | None:
    """Return a visible dish family used to avoid repetitive menu composition."""
    name = re.sub(r"\s+", "", str(getattr(recipe, "name", "")))
    for group in ("包子", "饺子", "馄饨", "汤", "粥", "面食", "米饭", "饼", "糕点", "面包", "饮品", "甜品"):
        if any(term in name for term in DISH_GROUP_TERMS[group]):
            return group
    return None


def infer_referenced_dish_group(message: str, current_menu: list[Any]) -> str | None:
    """Resolve the category noun from the message and the visible menu.

    Known food-family nouns are preferred.  For dataset-specific names, common
    substrings shared by at least two current dishes are inferred at runtime, so
    this does not depend on enumerating every possible user sentence.
    """
    compact = re.sub(r"\s+", "", message)
    candidates: list[tuple[int, int, int, str]] = []
    for group, terms in DISH_GROUP_TERMS.items():
        mentioned = group in compact or any(term in compact for term in terms)
        if not mentioned:
            continue
        matching_count = sum(recipe_matches_dish_group(recipe, group) for recipe in current_menu)
        if matching_count:
            candidates.append((2, matching_count, len(group), group))

    names = [re.sub(r"\s+", "", str(getattr(recipe, "name", ""))) for recipe in current_menu]
    fragments: set[str] = set()
    for name in names:
        for width in range(2, min(7, len(name) + 1)):
            for start in range(len(name) - width + 1):
                fragment = name[start:start + width]
                if fragment in compact and fragment not in _GENERIC_FRAGMENTS:
                    fragments.add(fragment)
    for fragment in fragments:
        matching_count = sum(fragment in name for name in names)
        if matching_count >= 2:
            candidates.append((1, matching_count, len(fragment), normalize_dish_group(fragment)))

    if not candidates:
        return None
    return max(candidates)[3]
