"""对 compare_baseline.py 的两份快照用同一套尺子打分，输出原版 vs 当前版本对照。

判定口径与 audit_official_quality.py 一致，只依赖菜名/形态/食材，不看接口自评。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("LLM_PROVIDER", "local")
os.environ.setdefault("LLM_CONVERSATION_REQUIRED", "false")

import logging

logging.disable(logging.CRITICAL)

from app.planner.dish_profile import classify  # noqa: E402

STAPLE = {"RICE", "NOODLE", "PORRIDGE", "BUN", "DUMPLING", "FLATBREAD", "BREAD"}
HOT_NIGHT = {"NOODLE", "PORRIDGE", "WONTON", "DUMPLING"}
NON_DISH = {"DESSERT", "BEVERAGE", "PASTRY", "OTHER"}
EGG_DAIRY = ("蛋", "奶", "豆浆", "豆腐", "豆干", "燕麦", "小米", "山药")

# 主料家族：同一家族里两道以上就是凑数（两道鱼、两道虾、两道蛋）
FAMILIES = {
    "鱼": ("鱼", "鲈", "鲳", "鳕", "鲅", "鮰", "鳊", "鲶", "鲮", "鳜", "鲑", "鲷", "鳗", "巴沙", "龙利"),
    "虾": ("虾", "龙虾", "基围虾", "虾仁"),
    "蟹": ("蟹",),
    "蛋": ("蛋", "鸡蛋", "鸭蛋", "鹅蛋", "鹌鹑蛋", "皮蛋"),
    "鸡": ("鸡", "鸡翅", "鸡腿", "鸡胸"),
    "牛": ("牛", "牛肉", "牛腩"),
    "猪": ("猪", "猪肉", "排骨", "五花", "里脊"),
}


def family_of(dish: dict) -> str | None:
    # 只看菜名：食材表里的鱼露、虾皮、蚝油是调味，不是这道菜的主料，
    # 否则"白灼芥蓝"会因为鱼露被算成和清蒸鱼同族。
    name = dish["name"]
    for family, terms in FAMILIES.items():
        if any(term in name for term in terms):
            return family
    return None


def judge(record: dict) -> list[str]:
    problems: list[str] = []
    menu = record.get("menu") or []
    state = record.get("state") or {}
    if not menu:
        return ["没有给出菜单"]

    cs = [dish["course"] for dish in menu]
    meal = state.get("meal_type")
    count = len(menu)

    budget = 1 if (state.get("people_count") or 1) >= 5 else 0
    non_dish = [c for c in cs if c in NON_DISH]
    if len([c for c in non_dish if c != "PASTRY"]) or non_dish.count("PASTRY") > budget:
        bad = [d["name"] for d, c in zip(menu, cs) if c in NON_DISH]
        problems.append("非菜品上桌：" + "、".join(bad))

    if meal == "早餐":
        if not any(c in STAPLE for c in cs):
            problems.append("早餐缺主食")
        protein = [d for d, c in zip(menu, cs) if c == "MEAT_MAIN"]
        if not protein:
            problems.append("早餐缺蛋白")
        elif not all(any(t in d["name"] + "".join(d.get("ingredients") or []) for t in EGG_DAIRY)
                     for d in protein):
            problems.append("早餐蛋白不是蛋奶豆")
        if count >= 3 and sum(1 for c in cs if c in STAPLE) >= count:
            problems.append("早餐全是主食/点心")

    if meal == "夜宵":
        if not any(c in HOT_NIGHT for c in cs):
            problems.append("夜宵没有热乎主食")

    if meal in {"晚餐", "午餐"} and count >= 3:
        staples = sum(1 for c in cs if c in STAPLE)
        if not any(c in STAPLE for c in cs):
            problems.append("正餐缺主食")
        if staples > (1 if count <= 3 else max(1, count // 3)):
            problems.append(f"主食重复（{staples} 道）")
        if count >= 4:
            if "VEG_SIDE" not in cs:
                problems.append("正餐缺素菜")
            if "MEAT_MAIN" not in cs:
                problems.append("正餐缺荤菜")
        elif count == 3 and not any(c in {"MEAT_MAIN", "VEG_SIDE"} for c in cs):
            problems.append("正餐缺一道菜")

    # 主料同族重复（两道鱼 / 两道虾 / 两道蛋）
    seen: dict[str, str] = {}
    for dish in menu:
        family = family_of(dish)
        if not family:
            continue
        if family in seen and dish["course"] not in NON_DISH | {"BREAD"}:
            problems.append(f"主料重复：{seen[family]} / {dish['name']}")
        seen.setdefault(family, dish["name"])

    limit = state.get("max_total_time_minutes")
    if limit:
        times = [dish.get("minutes") or 0 for dish in menu]
        total = max(times or [0]) + max(0, len(times) - 1) * 3
        if total > limit:
            problems.append(f"估时 {total} 分钟 > {limit}")

    return problems


def summarize(path: Path) -> dict:
    records = json.loads(path.read_text(encoding="utf-8"))
    rows = []
    for record in records:
        problems = judge(record)
        rows.append({
            "id": record["id"],
            "meal": (record.get("state") or {}).get("meal_type"),
            "menu": [dish["name"] for dish in record.get("menu") or []],
            "ms": record.get("avg_turn_ms"),
            "problems": problems,
        })
    ok = sum(1 for row in rows if not row["problems"])
    times = sorted(row["ms"] for row in rows if row["ms"])
    return {
        "rows": rows,
        "ok": ok,
        "total": len(rows),
        "dishes": sum(len(row["menu"]) for row in rows),
        "median_ms": times[len(times) // 2] if times else None,
        "mean_ms": round(sum(times) / len(times), 1) if times else None,
        "problem_counts": sum(len(row["problems"]) for row in rows),
    }


def main() -> None:
    base_path = Path(sys.argv[1])
    curr_path = Path(sys.argv[2])
    base = summarize(base_path)
    curr = summarize(curr_path)

    print(f"{'#':>3} {'餐次':<4} {'原版':<38} 当前")
    print("=" * 108)
    for old, new in zip(base["rows"], curr["rows"]):
        old_mark = "✓" if not old["problems"] else "✗"
        new_mark = "✓" if not new["problems"] else "✗"
        print(f"{old['id']:>3} {old['meal'] or '-':<4} {old_mark} " + "、".join(old["menu"])[:44])
        print(f"    {'':<4} {new_mark} " + "、".join(new["menu"])[:44])
        if old["problems"]:
            print("    原版问题：" + "；".join(old["problems"]))
        if new["problems"]:
            print("    当前问题：" + "；".join(new["problems"]))

    print("=" * 108)
    print(f"{'':<10}{'原版':>10}{'当前':>10}")
    print(f"{'合格组数':<10}{base['ok']:>8}/{base['total']}{curr['ok']:>8}/{curr['total']}")
    print(f"{'问题总数':<10}{base['problem_counts']:>9}{curr['problem_counts']:>10}")
    print(f"{'菜品总数':<10}{base['dishes']:>9}{curr['dishes']:>10}")
    print(f"{'中位耗时ms':<9}{base['median_ms']:>9}{curr['median_ms']:>10}")
    print(f"{'平均耗时ms':<9}{base['mean_ms']:>9}{curr['mean_ms']:>10}")

    out = ROOT / "evaluation" / "reports" / "baseline_vs_current.json"
    out.write_text(json.dumps({"baseline": base, "current": curr}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"\nreport -> {out}")


if __name__ == "__main__":
    main()
