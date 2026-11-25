"""餐桌结构：按人数和餐次决定上几道菜、每道菜承担什么角色。

设计依据（中餐家庭实际加赛题评分口径）：
- 正餐的米饭/馒头属于"默认主食"，不占菜品位；上桌的"菜"是荤菜、素菜、汤、凉菜。
- 一个人也要有荤有素有汤，三个人以上必须有两道以上的荤菜，否则多人分食不够。
- 早餐相反：主食才是主体，配一份蛋白（蛋/奶/豆浆）和一份蔬菜或小菜。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

MEAL_BREAKFAST = "早餐"
MEAL_LUNCH = "午餐"
MEAL_DINNER = "晚餐"
MEAL_LATE = "夜宵"


@dataclass(frozen=True, slots=True)
class Slot:
    """一个上桌位置：要什么角色、几道。allow 非空时只接受指定形态。"""

    course: str
    count: int
    label: str
    allow: tuple[str, ...] = ()


COURSE_LABEL: ClassVar[dict[str, str]] = {
    "MEAT_MAIN": "荤菜", "VEG_SIDE": "素菜", "SOUP": "汤", "COLD": "凉菜",
    "STAPLE": "主食", "DUMPLING": "饺类", "EGG": "蛋类",
}


def _dinner(people: int) -> list[Slot]:
    """午餐/晚餐：几荤几素一汤，外加一份谷薯主食。人数越多，荤素同步加。

    1 人 4 道（1荤1素1汤1谷薯）到 10 人 12 道（1凉菜5荤4素1汤1谷薯），
    每一档都保证有荤、有素、有汤、有谷薯，整桌才立得住。
    """
    meat, veg = _DINNER_TABLE.get(people, (5, 4))
    slots: list[Slot] = []
    if people >= 6:
        slots.append(Slot("COLD", 1, "一道凉菜开胃"))
    slots += [Slot("MEAT_MAIN", meat, f"{meat}道荤菜"),
              Slot("VEG_SIDE", veg, f"{veg}道素菜"),
              Slot("SOUP", 1, "一道汤"),
              Slot("STAPLE", 1, "一份谷薯主食")]
    return slots


# 人数 → (荤菜数, 素菜数)。汤和谷薯各固定 1 道，6 人以上加一道凉菜。
_DINNER_TABLE: dict[int, tuple[int, int]] = {
    1: (1, 1), 2: (1, 2), 3: (2, 2), 4: (2, 3), 5: (3, 3),
    6: (3, 3), 7: (4, 3), 8: (4, 4), 9: (4, 4), 10: (5, 4),
}


def _breakfast(people: int) -> list[Slot]:
    if people <= 3:
        return [Slot("STAPLE", 1, "一份主食"), Slot("MEAT_MAIN", 1, "一份蛋奶蛋白"), Slot("VEG_SIDE", 1, "一份蔬菜或小菜")]
    return [Slot("STAPLE", 1, "一份主食"), Slot("MEAT_MAIN", 1, "一份蛋奶蛋白"),
            Slot("VEG_SIDE", 1, "一份蔬菜"), Slot("SOUP", 1, "一份汤羹")]


def blueprint_slots(blueprint: dict[str, int] | None) -> list[Slot]:
    """用户自己说了结构（"一碗面配个小菜"）时，就按他的说法摆位。

    这种情况不能套"一荤一素一汤一饭"的默认模板：模板会先占掉荤菜位和素菜位，
    菜数又被他的两点结构限制成 2 道，最后端上来的菜里既没有面、也没有小菜，
    校验自然过不了，用户只会看到一句"请换一种要求"。
    """
    blueprint = blueprint or {}
    noodle = int(blueprint.get("NOODLE") or 0)
    side = int(blueprint.get("SIDE_DISH") or 0)
    if noodle <= 0 and side <= 0:
        # 只有"几菜一汤"这种纯数量蓝图时仍走默认模板（补位由 grow_slots 负责）。
        return []
    slots: list[Slot] = []
    if noodle > 0:
        slots.append(Slot("STAPLE", noodle, "一份面条", ("NOODLE",)))
    if side > 0:
        slots.append(Slot("VEG_SIDE", side, "一道小菜"))
    soup = int(blueprint.get("SOUP") or 0)
    if soup > 0:
        slots.append(Slot("SOUP", soup, "一道汤"))
    return slots


def build_slots(people: int, meal: str | None, *, wants_staple: bool = False,
                wants_soup: bool | None = None,
                requested_forms: set[str] | None = None,
                blueprint: dict[str, int] | None = None) -> list[Slot]:
    """返回该餐次的角色槽位。requested_forms 是用户点名的菜品形态（包子/粥/面包…）。"""
    people = max(1, min(10, int(people or 1)))
    meal = meal or MEAL_DINNER
    forms = requested_forms or set()
    structured = blueprint_slots(blueprint)
    if structured:
        # 点名了"面 + 小菜"这种结构，就以他的结构为准，不再补默认的一荤一素。
        return structured
    if meal == MEAL_BREAKFAST:
        slots = _breakfast(people)
    elif meal == MEAL_LATE:
        # 夜宵要的是"热乎、好消化、不顶胃"：一碗热汤面/馄饨/粥配一道小菜，
        # 不能端龙虾和辣子鸡上来。
        slots = [Slot("STAPLE", 1, "一份热乎主食"), Slot("MEAT_MAIN", 1, "一道小菜")]
    else:
        slots = _dinner(people)
    # 用户点名要包子/粥/面包时，主食位就直接给他要的形态，而不是另配米饭。
    named = [course for course in ("BUN", "PORRIDGE", "BREAD", "PASTRY", "FLATBREAD") if course in forms]
    if named:
        slots = [Slot(slot.course, slot.count, "一份" + COURSE_LABEL.get(slot.course, "主食"),
                      tuple(named)) if slot.course == "STAPLE" else slot for slot in slots]
    if wants_soup is False:
        slots = [slot for slot in slots if slot.course != "SOUP"]
    if wants_staple and not any(slot.course == "STAPLE" for slot in slots):
        # 用户明确要主食时，单独加一位，不挤掉菜。
        slots = slots + [Slot("STAPLE", 1, "一份主食")]
    return slots


def fit_slots(slots: list[Slot], count: int) -> list[Slot]:
    """用户说了具体菜数（如"四菜一汤"）时，把模板裁到他的数量。

    先裁凉菜和素菜，保住主食、汤和荤菜，避免为了凑数把整桌结构弄塌。
    每类降到 1 道就停；如果还是超，再按"凉菜 → 汤 → 多余素菜 → 多余荤菜"整位删掉。
    否则两人三菜的模板裁不干净，组菜器会端出四道，调用方再按 count 硬截断——
    截掉的正好是素菜和汤，桌上只剩两道肉。
    """
    total = sum(slot.count for slot in slots)
    if count <= 0 or total <= count:
        return slots
    result = [Slot(slot.course, slot.count, slot.label, slot.allow) for slot in slots]
    excess = total - count
    for course in ("COLD", "VEG_SIDE", "MEAT_MAIN", "STAPLE", "SOUP"):
        if excess <= 0:
            break
        for index, slot in enumerate(result):
            if excess <= 0:
                break
            if slot.course != course or slot.count <= 1:
                continue
            drop = min(excess, slot.count - 1)
            result[index] = Slot(slot.course, slot.count - drop, slot.label, slot.allow)
            excess -= drop
    if excess > 0:
        for course in ("COLD", "SOUP", "VEG_SIDE", "MEAT_MAIN", "STAPLE"):
            if excess <= 0:
                break
            while excess > 0:
                indexes = [i for i, slot in enumerate(result) if slot.course == course]
                if not indexes:
                    break
                index = indexes[-1]
                slot = result[index]
                if slot.count > 1:
                    result[index] = Slot(slot.course, slot.count - 1, slot.label, slot.allow)
                else:
                    result.pop(index)
                excess -= 1
    return [slot for slot in result if slot.count > 0]


def grow_slots(slots: list[Slot], count: int, *, need_soup: bool = False) -> list[Slot]:
    """用户要的菜数比模板多时，把位子补齐（"四菜一汤"= 4 道非汤菜 + 1 道汤）。

    补位优先加素菜、再加荤菜：先加荤菜容易把一桌菜做成"三道肉一个汤"。
    """
    result = [Slot(slot.course, slot.count, slot.label, slot.allow) for slot in slots]
    if need_soup and not any(slot.course == "SOUP" for slot in result):
        result.append(Slot("SOUP", 1, "一道汤"))
    order = ("VEG_SIDE", "MEAT_MAIN", "COLD", "STAPLE")
    while sum(slot.count for slot in result) < count:
        for course in order:
            index = next((i for i, slot in enumerate(result) if slot.course == course), None)
            if index is None:
                continue
            slot = result[index]
            result[index] = Slot(slot.course, slot.count + 1, slot.label, slot.allow)
            break
        else:
            result.append(Slot("VEG_SIDE", 1, "一道素菜"))
    return result


def dish_target(people: int, meal: str | None, *, wants_staple: bool = False) -> int:
    """该餐次应上的菜品数（含汤，不含默认米饭）。接口上限 12 道。"""
    return min(12, sum(slot.count for slot in build_slots(people, meal, wants_staple=wants_staple)))


def describe(slots: list[Slot]) -> str:
    parts = [f"{COURSE_LABEL.get(slot.course, slot.course)}{slot.count}道" for slot in slots]
    return "、".join(parts)


# 正餐里"默认不该主动上的形态"：这些在午晚餐只有用户点名才出现。
DINNER_FORBIDDEN_COURSES: ClassVar[frozenset[str]] = frozenset({"BUN", "PORRIDGE", "PASTRY", "BREAD", "FLATBREAD", "DESSERT", "BEVERAGE"})
# 正餐里可以当主食、但必须用户点名或需要补谷薯时才用的形态
DINNER_STAPLE_COURSES: ClassVar[frozenset[str]] = frozenset({"RICE", "NOODLE", "DUMPLING"})
BREAKFAST_OK_COURSES: ClassVar[frozenset[str]] = frozenset({"STAPLE", "BUN", "PORRIDGE", "FLATBREAD", "PASTRY", "BREAD", "DUMPLING"})
