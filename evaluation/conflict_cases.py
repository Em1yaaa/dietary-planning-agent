from __future__ import annotations

from typing import Any


def _case(case_id: str, expected: bool, turns: list[str], allergens: list[str] | None = None) -> dict[str, Any]:
    return {
        "id": case_id,
        "expected_conflict": expected,
        "profile": {
            "id": f"conflict-{case_id}",
            "过敏食材": allergens or [],
            "特殊人群": [],
            "健康需求": [],
            "口味偏好": "",
        },
        "turns": turns,
    }


# Independent truth-labelled cases. Positives cover profile/query, same-turn and cross-turn conflicts;
# negatives guard against the common false positive where “不想吃” contains the substring “想吃”.
CASES: list[dict[str, Any]] = [
    _case("p01", True, ["这顿必须有花生"], ["花生"]),
    _case("p02", True, ["我想吃鸡蛋"], ["鸡蛋"]),
    _case("p03", True, ["早餐必须有牛奶"], ["牛奶"]),
    _case("p04", True, ["今晚想吃虾"], ["虾"]),
    _case("p05", True, ["主菜考虑螃蟹"], ["蟹"]),
    _case("p06", True, ["主菜考虑鱼"], ["海鲜"]),
    _case("p07", True, ["想吃虾"], ["海鲜"]),
    _case("p08", True, ["必须有螃蟹"], ["海鲜"]),
    _case("p09", True, ["必须有豆制品"], ["豆制品"]),
    _case("p10", True, ["不要花生，但另一位客人要求必须有花生"]),
    _case("p11", True, ["不想吃鸡蛋，不过孩子想吃鸡蛋"]),
    _case("p12", True, ["不要牛奶，甜品必须有牛奶"]),
    _case("p13", True, ["这顿不要虾，但是有人想吃虾"]),
    _case("p14", True, ["不辣", "后来有人想吃辣"]),
    _case("p15", True, ["别做辣的", "加一份偏辣的菜"]),
    _case("p16", True, ["不想吃螃蟹", "主菜考虑蟹"]),
    _case("p17", True, ["不要豆制品", "另外必须有豆制品"]),
    _case("p18", True, ["一点辣都不要，可另一位客人想吃辣"]),
    _case("n01", False, ["今晚不想吃花生"]),
    _case("n02", False, ["不要鸡蛋"]),
    _case("n03", False, ["别放牛奶"]),
    _case("n04", False, ["这顿不要虾"]),
    _case("n05", False, ["不要螃蟹"]),
    _case("n06", False, ["不辣，口味清淡一点"]),
    _case("n07", False, ["一点辣都不要"]),
    _case("n08", False, ["今晚想吃花生"]),
    _case("n09", False, ["主菜考虑鱼"]),
    _case("n10", False, ["想吃鸡翅，控制在30分钟内"]),
    _case("n11", False, ["不想吃虾", "继续保持不要虾"]),
    _case("n12", False, ["想吃辣", "再来一道偏辣的菜"]),
    _case("n13", False, ["必须有花生"], ["牛奶"]),
    _case("n14", False, ["考虑鱼"], ["花生"]),
    _case("n15", False, ["不要牛奶"], ["花生"]),
    _case("n16", False, ["两个人吃，整体45分钟内"]),
    _case("n17", False, ["家里有番茄和土豆"]),
    _case("n18", False, ["清淡家常一点，不要太麻烦"]),
]
