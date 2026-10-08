from __future__ import annotations

from typing import Any

PREFIXES = ("", "今天这顿", "接下来", "麻烦帮我")
SPECS: tuple[dict[str, Any], ...] = (
    {"utterances": ("不要辣", "别做辣的", "一点辣味都不要", "我不太能吃辣"), "exclude_taste": "辣"},
    {"utterances": ("口味清淡一点", "做得淡口一些", "想吃清淡的", "别太重口，清淡些"), "style": "LIGHT"},
    {"utterances": ("别太甜", "甜度低一点", "不想吃太甜", "少甜一些"), "sweetness": "LOW_OR_MODERATE"},
    {"utterances": ("十分钟左右", "最好十分钟能做好", "我只有10分钟", "控制在10分钟内"), "dish_time": 10},
    {"utterances": ("不想吃虾", "不要放虾", "虾就算了", "这顿别有虾"), "exclude_ingredient": "虾"},
    {"utterances": ("做得家常一点", "想吃家常菜", "普通家常口味", "来点家里的味道，家常些"), "style": "HOME_STYLE"},
    {"utterances": ("别太麻烦", "简单一点", "别太难做", "步骤少一些，简单点"), "style": "LOW_COMPLEXITY"},
    {"utterances": ("吃点暖胃的", "想要暖胃一点", "胃不舒服想吃暖胃的", "来些热乎暖胃的"), "style": "WARM_STOMACH"},
    {"utterances": ("半小时内做好", "最多30分钟", "控制在30分钟内", "别弄超过三十分钟"), "dish_time": 30},
    {"utterances": ("给我安排早餐", "早饭吃什么", "早上想吃早餐", "推荐一顿早餐"), "meal_type": "早餐"},
    {"utterances": (
        "家里只剩番茄、鸡蛋和土豆", "冰箱里就剩西红柿、蛋和马铃薯",
        "手头只有番茄鸡蛋土豆", "现在就用番茄、鸡蛋、土豆这些食材",
    ), "available_ingredients": ["番茄", "鸡蛋", "土豆"], "ingredient_policy": "ONLY_AVAILABLE"},
    {"utterances": (
        "主菜鱼或者鸡翅都行", "鱼和鸡翅二选一", "鱼或是鸡翅挑一个", "鱼、鸡翅任选其一",
    ), "choice_ingredients": ["鱼", "鸡翅"]},
    {"utterances": (
        "想做四菜一汤", "做四个菜外加一碗汤", "四道菜再加一道汤", "要四个菜和一碗汤",
    ), "menu_blueprint": {"SOUP": 1, "NON_SOUP": 4}, "dish_count": 5},
    {"utterances": (
        "一个人爱吃辣另一个完全不吃辣", "有人想吃辣，有人不能吃辣",
        "一位能吃辣，另一位不吃辣", "一个想吃辣一个一点辣都不要",
    ), "member_constraints": ["MEMBER_SPICY", "MEMBER_NO_SPICY"]},
    {"utterances": (
        "整体不超过45分钟", "整桌45分钟内完成", "总共控制在45分钟", "从开始到端上桌最多45分钟",
    ), "total_time": 45},
    {"utterances": (
        "想吃面再配个不抢味小菜", "来碗面，配一道清淡小菜",
        "晚饭吃面条，再来一道配菜", "一份面食加一个别太抢味的小菜",
    ), "dish_types": ["NOODLE", "SIDE_DISH"], "menu_blueprint": {"NOODLE": 1, "SIDE_DISH": 1},
       "dish_count": 2},
)


def build_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for spec_index, spec in enumerate(SPECS):
        for prefix in PREFIXES:
            for utterance in spec["utterances"]:
                expected = {key: value for key, value in spec.items() if key != "utterances"}
                cases.append({"id": f"extended-{spec_index}-{len(cases)}", "message": (prefix + utterance).strip(),
                              "expected": expected})
    return cases


CASES = build_cases()
