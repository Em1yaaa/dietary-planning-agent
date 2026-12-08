# -*- coding: utf-8 -*-
"""v4_health.py —— 成分级健康规则（嘌呤/钠/糖）

V2 已经做过食材级本体（460 条，含 purine 0~2 分级），这里把它接到 V3：
不按"菜名标签"判断，而是按**食材成分**判断，解决"尿酸高却上鱿鱼卷"的问题。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable

_DATA = Path(__file__).resolve().parent.parent / "data" / "v2_ontology.json"
_PURINE: dict[str, int] = {}
try:
    if _DATA.exists():
        _raw = json.loads(_DATA.read_text(encoding="utf-8"))
        _PURINE = {str(k): int(v.get("purine") or 0) for k, v in _raw.items()}
except Exception:
    _PURINE = {}

# 关键词级兜底：本体没覆盖到的食材，按类别给一个保守等级（宁可多挡）
_PURINE_KEYWORDS: tuple[tuple[tuple[str, ...], int], ...] = (
    (("沙丁", "凤尾鱼", "小鱼干", "鱼干", "虾皮", "浓汤", "高汤", "肉汤", "鸡汤", "骨头汤",
      "火锅底", "酵母", "啤酒", "肝", "腰花", "猪腰", "鸡肝", "鸭肝", "胰", "肉汁"), 3),
    (("虾", "蟹", "贝", "蛤", "蚝", "牡蛎", "扇贝", "蛏", "蚬", "螺", "鱿", "墨鱼", "章鱼",
      "海参", "鲍", "鱼", "鲈", "鳕", "带鱼", "黄花鱼", "三文鱼", "金枪鱼", "花胶", "干贝",
      "瑶柱", "干香菇", "紫菜", "芦笋", "黄豆", "黄豆芽", "豆苗", "腐竹", "豆皮", "纳豆",
      "腊肠", "火腿", "培根", "午餐肉", "鸭", "鹅", "鸽子"), 2),
    (("豆腐", "豆干", "豆浆", "油豆腐", "豆泡", "花菜", "西兰花", "菠菜", "蘑菇", "香菇",
      "豌豆", "扁豆"), 1),
    # 肉类统一按"中等嘌呤"处理（临床上是限量而非禁用），再靠内脏/海鲜/浓汤规则往上提
    (("猪", "牛", "羊", "鸡", "鸭", "鹅", "肉", "排骨", "蹄", "爪", "翅", "肚", "舌"), 1),
)

GOUT_HINTS = ("痛风", "尿酸", "嘌呤", "高尿酸血症")


def purine_tier(name: str) -> int:
    """单个食材的嘌呤等级：0 低 / 1 中低 / 2 中高 / 3 高"""
    if not name:
        return 0
    key = name.strip()
    if key in _PURINE:
        return _PURINE[key]
    best = 0
    for k, v in _PURINE.items():
        if len(k) >= 2 and (k in key or key in k):
            best = max(best, v)
    # 本体给的是"基础等级"，关键词规则是"临床更保守的等级"，两者取高，宁可多挡
    for words, tier in _PURINE_KEYWORDS:
        if any(w in key for w in words):
            best = max(best, tier)
    return best


def dish_purine(recipe: Any) -> int:
    """整道菜的嘌呤等级 = 食材里最高的那一档（保守口径）

    汤/煲/火锅这类"把嘌呤煮进汤里"的形态，再提一级。
    """
    tier = 0
    for ing in getattr(recipe, "ingredients", []) or []:
        for name in (getattr(ing, "raw_name", None), getattr(ing, "canonical_name", None)):
            if name:
                tier = max(tier, purine_tier(str(name)))
    dish_name = str(getattr(recipe, "name", "") or "")
    if tier >= 1 and re.search(r"汤|煲|火锅|高汤|浓汤|卤", dish_name):
        tier = min(3, tier + 1)
    return tier


def wants_gout_protection(profile: dict | None, query: str) -> bool:
    texts = [str(query or "")]
    for key in ("健康需求", "特殊人群", "已诊断"):
        val = (profile or {}).get(key)
        if isinstance(val, (list, tuple)):
            texts += [str(x) for x in val]
        elif val:
            texts.append(str(val))
    blob = " ".join(texts)
    return any(h in blob for h in GOUT_HINTS)


def filter_menu(menu: list[dict], repository: Any, *, max_tier: int = 1) -> tuple[list[dict], list[str]]:
    """把嘌呤等级 > max_tier 的菜摘掉，返回 (新菜单, 被摘说明)"""
    by_id = {r.recipe_id: r for r in repository.recipes}
    kept, removed = [], []
    for item in menu:
        recipe = by_id.get(str(item.get("recipe_id") or ""))
        tier = dish_purine(recipe) if recipe is not None else 0
        if tier > max_tier:
            removed.append("%s(嘌呤%s级)" % (item.get("name"), tier))
            continue
        kept.append(item)
    return kept, removed
