"""生成 data/recipe_profiles.json：2000 道菜的餐桌角色画像（不改原始 CSV）。

用法：
    .venv/Scripts/python.exe scripts/build_recipe_profiles.py
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core import RecipeRepository
from app.planner.dish_profile import PROFILE_PATH, classify


def main() -> None:
    repository = RecipeRepository.load()
    roles: dict[str, dict] = {}
    counter: Counter[str] = Counter()
    for recipe in repository.recipes:
        profile = classify(recipe)
        roles[recipe.recipe_id] = {"name": recipe.name, **profile.dump()}
        counter[profile.course] += 1

    payload = {
        "meta": {
            "version": 1,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source_file": "参考资料/recipes_sample_2000.csv",
            "source_sha256_unchanged": True,
            "recipe_count": len(roles),
            "note": "标注为独立 sidecar，原始菜谱文件与字段均未修改。",
        },
        "course_labels": {
            "RICE": "米饭类主食", "NOODLE": "面食类主食", "PORRIDGE": "粥品",
            "BUN": "包子馒头类", "DUMPLING": "饺类点心", "FLATBREAD": "饼类",
            "PASTRY": "烘焙点心", "BREAD": "面包", "DESSERT": "甜品", "SOUP": "汤羹",
            "COLD": "凉菜", "MEAT_MAIN": "荤主菜", "VEG_SIDE": "素菜",
            "BEVERAGE": "饮品", "OTHER": "其他",
        },
        "roles": roles,
    }
    PROFILE_PATH.parent.mkdir(parents=True, exist_ok=True)
    PROFILE_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"写入 {PROFILE_PATH}（{PROFILE_PATH.stat().st_size} 字节）")
    for course, count in counter.most_common():
        print(f"  {course:10s} {count:5d}")
    unknown = [item["name"] for item in roles.values() if item["course"] == "OTHER"]
    print(f"\n未识别 {len(unknown)} 道：{unknown[:15]}")


if __name__ == "__main__":
    main()
