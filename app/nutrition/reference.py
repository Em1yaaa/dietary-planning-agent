"""Meal planning benchmarks derived from WS/T 578.1—2017, table 1 and §5.1."""
from __future__ import annotations

from typing import Any

SOURCE = "WS/T 578.1—2017 表1、5.1"
MEAL_SHARES = {"早餐": .30, "午餐": .40, "晚餐": .30}
# Age floor, then light / medium / heavy activity for males followed by females.
ENERGY = {
    2: (None, 1100, None, None, 1000, None), 3: (None, 1250, None, None, 1200, None),
    4: (None, 1300, None, None, 1250, None), 5: (None, 1400, None, None, 1300, None),
    6: (1400, 1600, 1800, 1250, 1450, 1650), 7: (1500, 1700, 1900, 1350, 1550, 1750),
    8: (1650, 1850, 2100, 1550, 1700, 1900), 9: (1750, 2000, 2250, 1650, 1800, 2000),
    10: (1800, 2050, 2300, 1650, 1900, 2150), 11: (2050, 2350, 2600, 1800, 2050, 2300),
    14: (2500, 2850, 3200, 2000, 2300, 2550), 18: (2250, 2600, 3000, 1800, 2100, 2400),
    50: (2100, 2450, 2800, 1750, 2050, 2350), 65: (2050, 2350, None, 1700, 1950, None),
    80: (1900, 2200, None, 1500, 1750, None),
}
ACTIVITY = {name: index for index, names in enumerate((
    ("低", "轻", "轻度", "轻体力", "LOW"), ("中", "中等", "中度", "中体力", "MODERATE"),
    ("高", "重", "高强度", "重体力", "HIGH"))) for name in names}


def reference(profile: dict[str, Any], meal: str | None) -> tuple[dict | None, str]:
    share = MEAL_SHARES.get(meal)
    if share is None:
        return None, "该餐次未设置全天能量占比"
    age = profile.get("年龄", profile.get("age"))
    sex = profile.get("性别") or profile.get("sex")
    if not str(age).isdigit() or int(age) < 2 or sex not in ("男", "女", "MALE", "FEMALE"):
        return None, "年龄或性别缺少可用的参考分组"
    age = int(age)
    conditions = str(profile.get("特殊人群") or profile.get("diagnosed_conditions") or [])
    if any(key in conditions for key in ("孕妇", "孕期", "妊娠", "哺乳", "乳母", "肾病", "肾衰", "透析")):
        return None, "该生理或健康状况需要单独确定营养目标"
    activity = 1 if age < 6 else ACTIVITY.get(str(profile.get("劳动强度") or profile.get("activity_level")))
    if activity is None:
        return None, "缺少活动强度，无法选取个人参考值"
    daily = ENERGY[max(k for k in ENERGY if k <= age)][activity + (3 if sex in ("女", "FEMALE") else 0)]
    if daily is None:
        return None, "参考表未列出该人群与活动强度组合"
    energy = daily * share
    intervals = {"kcal": [round(energy * .9, 2), round(energy * 1.1, 2)]}
    if age >= 18:
        for key, low, high, factor in (("protein_g", .10, .15, 4), ("fat_g", .20, .30, 9),
                                       ("carb_g", .50, .65, 4)):
            intervals[key] = [round(energy * low / factor, 2), round(energy * high / factor, 2)]
    return {"daily_kcal": daily, "meal_share": share, "target_kcal": energy,
            "ranges": intervals, "source": SOURCE, "energy_planning_tolerance": .10}, ""
