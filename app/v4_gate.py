# -*- coding: utf-8 -*-
"""v4_gate.py —— V4 出口终检（V2 单一出口思路）

不管内部候选池/组菜/话术怎么走，菜单在返回前必须再过一遍硬规则：
  过敏 / 忌口 / 饮食方式（清真·素食）/ 辣度(儿童) / 菜数 / 汤 / 总时长 / 品类
违规的菜直接摘掉；摘掉后不足就补同角色安全菜；补不出来如实说明。
"""
from __future__ import annotations

import re
from typing import Any

from app.core import AllergenValidator
from app import v4_health

MEAT = ("猪", "牛", "羊", "鸡", "鸭", "鹅", "肉", "排骨", "火腿", "腊肠", "培根", "鸡翅", "鸡胸",
        "鸡腿", "五花", "里脊", "叉烧", "午餐肉", "牛腩", "羊肉", "牛肉", "猪蹄")
SEAFOOD = ("虾", "蟹", "贝", "蛤", "蚝", "鱿", "墨鱼", "章鱼", "鱼", "海参", "鲍", "螺", "花胶", "海米")
PORK = ("猪", "五花", "排骨", "里脊", "猪蹄", "叉烧", "培根", "火腿", "腊肠", "腊肉", "肉末", "肉馅")
ALCOHOL = ("料酒", "红酒", "白酒", "啤酒", "黄酒", "花雕", "米酒")


def _allergens(profile: dict | None, query: str) -> list[str]:
    out: list[str] = []
    for a in (profile or {}).get("过敏食材", []) or []:
        if a and a not in out:
            out.append(str(a))
    for m in re.finditer(r"(?:我对|对|我吃|吃了)?([\u4e00-\u9fa5]{1,6}?)(?:会)?过敏", query or ""):
        name = re.sub(r"^(?:我|对|吃|了|会|就|一|是)+", "", m.group(1) or "")
        if name and name not in out:
            out.append(name)
    return out


def _avoid_targets(response: dict) -> list[str]:
    out = []
    for c in response.get("effective_constraints") or []:
        if c.get("type") in ("INGREDIENT", "ALLERGEN") and str(c.get("operator")) == "EXCLUDE":
            t = str(c.get("target") or "")
            if t and t not in out:
                out.append(t)
    return out


def _num_constraint(response: dict, kind: str):
    for c in response.get("effective_constraints") or []:
        if c.get("type") == kind:
            try:
                return int(c.get("value"))
            except Exception:
                return None
    return None


def _total_minutes(menu: list[dict]) -> int:
    mins = [int(x.get("estimated_minutes") or 0) for x in menu]
    return (max(mins) + (len(mins) - 1) * 3) if mins else 0


SPICY_WORDS = ("辣椒", "干辣椒", "剁椒", "泡椒", "小米椒", "豆瓣酱", "辣酱", "辣椒油",
               "花椒", "麻辣", "香辣", "酸辣", "水煮", "红油", "朝天椒", "老干妈")


def _is_spicy(item: dict) -> bool:
    if int(item.get("spiciness") or 0) > 0:
        return True
    if "辣" in (item.get("taste_tags") or []):
        return True
    text = str(item.get("name") or "") + " " + " ".join(str(i) for i in (item.get("ingredients") or []))
    return any(w in text for w in SPICY_WORDS)


def _diet_rules(query: str) -> dict:
    q = query or ""
    halal = bool(re.search(r"清真|穆斯林", q))
    vegan = bool(re.search(r"纯素|全素|不要蛋奶", q))
    vegetarian = vegan or bool(re.search(r"吃素|素食|蛋奶素|不要荤|不吃肉|全素", q))
    no_pork = halal or bool(re.search(r"不吃猪", q))
    kid_no_spicy = bool(re.search(r"(?:孩子|小孩|儿童|宝宝).{0,6}(?:不吃辣|不能吃辣|怕辣)", q))
    return {"halal": halal, "vegan": vegan, "vegetarian": vegetarian,
            "no_pork": no_pork, "kid_no_spicy": kid_no_spicy}


def _hit(item: dict, words: tuple[str, ...]) -> str | None:
    text = str(item.get("name") or "") + " " + " ".join(str(i) for i in (item.get("ingredients") or []))
    for w in words:
        if w and w in text:
            return w
    return None



# ---------- 逐菜理由 ----------
_COURSE_CN = {"MEAT_MAIN": "荤主菜", "VEG_SIDE": "素菜", "SOUP": "汤羹", "STAPLE": "主食",
              "COLD": "凉菜", "NOODLE": "面食", "RICE": "米饭", "DUMPLING": "饺子",
              "BUN": "面点", "PORRIDGE": "粥", "DESSERT": "甜点"}


def _dish_reason(item: dict, query: str) -> str:
    """给每道菜一条具体理由，而不是所有菜同一句套话。"""
    parts: list[str] = []
    course = _COURSE_CN.get(str(item.get("course")), "")
    if course:
        parts.append(course)
    mins = item.get("estimated_minutes")
    if mins:
        parts.append("%s分钟" % mins)
    tags = [t for t in (item.get("taste_tags") or []) if t]
    if tags:
        parts.append("、".join(tags[:2]))
    matched = [str(x) for x in (item.get("matched_requirements") or []) if x]
    if matched:
        parts.append("满足" + "、".join(matched[:2]))
    q = query or ""
    if re.search(r"清淡|少油|不腻", q) and not any("辣" in t for t in tags):
        parts.append("不辣清爽")
    if re.search(r"汤", q) and str(item.get("course")) == "SOUP":
        parts.append("正好补上你要的汤")
    if re.search(r"快|分钟|来不及", q) and isinstance(mins, int) and mins <= 20:
        parts.append("快手")
    return " · ".join([p for p in parts if p])[:40]


def _annotate(menu: list[dict], query: str) -> None:
    for item in menu:
        reason = _dish_reason(item, query)
        if reason:
            item["recommendation_reason"] = reason
            item["why"] = reason

def apply_gate(profile: dict | None, query: str, response: dict[str, Any],
               repository: Any) -> dict[str, Any]:
    menu = list(response.get("menu") or [])
    notes: list[str] = []
    if not menu:
        return response

    allergens = _allergens(profile, query)
    avoid = _avoid_targets(response)
    diet = _diet_rules(query)
    by_id = {r.recipe_id: r for r in repository.recipes}

    def violates(item: dict) -> str | None:
        rid = str(item.get("recipe_id") or "")
        recipe = by_id.get(rid)
        if recipe is not None:
            hit = AllergenValidator.validate(recipe, allergens)
            if hit:
                return "过敏(" + "/".join(hit) + ")"
        text = str(item.get("name") or "") + " " + " ".join(str(i) for i in (item.get("ingredients") or []))
        for term in allergens + avoid:
            if term and term in text:
                return "命中(" + term + ")"
        if diet["no_pork"]:
            w = _hit(item, PORK)
            if w:
                return "清真/不吃猪肉(" + w + ")"
        if diet["halal"]:
            w = _hit(item, ALCOHOL)
            if w:
                return "清真(含酒:" + w + ")"
        if diet["vegetarian"]:
            w = _hit(item, MEAT) or _hit(item, SEAFOOD)
            if w:
                return "素食(" + w + ")"
        if diet["vegan"]:
            w = _hit(item, ("蛋", "奶", "芝士", "黄油", "奶酪"))
            if w:
                return "纯素(" + w + ")"
        if diet["kid_no_spicy"] and _is_spicy(item):
            return "孩子不吃辣"
        return None

    kept: list[dict] = []
    removed: list[str] = []
    _menu_replaced = False
    for item in menu:
        why = violates(item)
        if why:
            removed.append(str(item.get("name")) + why)
        else:
            kept.append(item)
    if removed:
        notes.append("已按安全规则撤下：" + "、".join(removed[:3]) + ("等" if len(removed) > 3 else ""))
    menu = kept

    # 成分级：痛风/高尿酸按嘌呤等级过滤（标签级规则挡不住"尿酸高上鱿鱼"）
    if menu and v4_health.wants_gout_protection(profile, query):
        menu, _purine_removed = v4_health.filter_menu(menu, repository, max_tier=1)
        if _purine_removed:
            notes.append("按嘌呤含量撤下：" + "、".join(_purine_removed[:3])
                         + ("等" if len(_purine_removed) > 3 else ""))

    # "全换成辣的/整桌都要辣"：辣必须是每道菜的属性，不能只换一两道糊弄
    if menu and re.search(r"(?:全|都|整桌|全部).{0,8}辣|全都?要辣|整桌.{0,6}辣", query or ""):
        want_n = len(menu)
        spicy_kept = [x for x in menu if _is_spicy(x)]
        dropped = [str(x.get("name")) for x in menu if x not in spicy_kept]
        if dropped:
            used_ids = {str(x.get("recipe_id")) for x in spicy_kept}
            for recipe in repository.recipes:
                if len(spicy_kept) >= want_n:
                    break
                if recipe.recipe_id in used_ids:
                    continue
                if allergens and AllergenValidator.validate(recipe, allergens):
                    continue
                item = {"recipe_id": recipe.recipe_id, "name": recipe.name,
                        "estimated_minutes": recipe.estimated_cooking_time,
                        "ingredients": [i.raw_name for i in recipe.ingredients][:12],
                        "course": None}
                if not _is_spicy(item):
                    continue
                if violates(item):
                    continue
                spicy_kept.append(item)
                used_ids.add(recipe.recipe_id)
            if spicy_kept:
                menu = spicy_kept
                _menu_replaced = True
                notes.append("按你的要求整桌都换成了辣口")

    cap = _num_constraint(response, "MAX_TOTAL_TIME")
    if cap and menu:
        guard = 0
        while _total_minutes(menu) > cap and len(menu) > 1 and guard < 4:
            guard += 1
            pool = [x for x in menu if str(x.get("course")) not in ("STAPLE", "RICE", "NOODLE", "DUMPLING")] or menu
            worst = max(pool, key=lambda x: int(x.get("estimated_minutes") or 0))
            menu = [x for x in menu if x is not worst]
            notes.append("为压住总时长，撤下最费时的「%s」" % worst.get("name"))

    if re.search(r"(?:不要|不用|不喝|别做|别上|去掉|不加|免了?)(?:个|碗|道)?(?:汤|汤羹)", query or ""):
        before = len(menu)
        menu = [x for x in menu if str(x.get("course")) != "SOUP"]
        if len(menu) != before:
            notes.append("按你的要求这次没上汤")

    want = _num_constraint(response, "DISH_COUNT")
    if want and len(menu) < want:
        used_ids = {str(x.get("recipe_id")) for x in menu}
        for recipe in repository.recipes:
            if len(menu) >= want:
                break
            if recipe.recipe_id in used_ids:
                continue
            if allergens and AllergenValidator.validate(recipe, allergens):
                continue
            item = {"recipe_id": recipe.recipe_id, "name": recipe.name,
                    "estimated_minutes": recipe.estimated_cooking_time, "course": None,
                    "ingredients": [i.raw_name for i in recipe.ingredients][:12],
                    "patched_by": "v4_gate"}
            if violates(item):
                continue
            menu.append(item)
            used_ids.add(recipe.recipe_id)
        if len(menu) < want:
            notes.append("只凑到 %d 道（目标 %d 道），再多就要放宽条件了" % (len(menu), want))

    _annotate(menu, query)
    response["menu"] = menu
    response["v4_gate"] = {"removed": removed, "notes": notes,
                           "total_minutes": _total_minutes(menu),
                           "has_soup": any(str(x.get("course")) == "SOUP" for x in menu)}
    if notes and (removed or _menu_replaced):
        # 摘过菜：原话术里提到的菜可能已经不在了，改为按最终菜单重述，避免自相矛盾
        present = "、".join(str(x.get("name")) for x in menu) or "（暂无）"
        response["assistant_message"] = ("这轮按安全规则调整后，菜单是：%s。%s"
                                         % (present, "；".join(notes)))
    elif notes:
        msg = str(response.get("assistant_message") or "")
        response["assistant_message"] = (msg + "\n" + "；".join(notes)).strip()
    if not menu:
        response["assistant_message"] = ("按当前这些条件，菜谱库里没有能同时满足的菜。"
                                         "要不要放宽其中一条？比如时间、忌口范围、或者饮食方式。")
    return response
