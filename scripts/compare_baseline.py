"""在原版快照与当前版本上跑同一批官方对话，导出可比对的菜单快照。

用法：
    python scripts/compare_baseline.py --root /tmp/baseline --out baseline.json
    python scripts/compare_baseline.py --root . --out current.json

两边都用同一份 `data/recipe_profiles.json` 做菜品角色判定，
保证差异来自推荐逻辑本身，而不是分类口径。
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--cases", default="参考资料/对话用例.json")
    parser.add_argument("--warmup", action="store_true")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    os.chdir(root)
    sys.path.insert(0, str(root))
    os.environ.setdefault("LLM_PROVIDER", "local")
    os.environ.setdefault("LLM_CONVERSATION_REQUIRED", "false")
    logging.disable(logging.CRITICAL)
    sys.stdout.reconfigure(encoding="utf-8")

    from fastapi.testclient import TestClient
    from app.api import app, repository
    from app.planner.dish_profile import classify

    cases = json.loads((root / args.cases).read_text(encoding="utf-8"))
    client = TestClient(app)

    # 预热：首次请求要加载画像 sidecar、建检索索引，这一次的开销属于冷启动，
    # 不能算进"这个版本有多慢"。预热后再正式计时。
    if args.warmup:
        warmup_messages = cases[0]["user_messages"]
        for message in warmup_messages:
            client.post("/v1/conversations/cmp-warmup/turns",
                        json={"user_id": "13", "query": message, "dish_count": 3})
        client.post("/v1/conversations/cmp-warmup/turns",
                    json={"user_id": "13", "query": "再来一道汤", "dish_count": 3})

    records = []

    for case in cases:
        conversation_id = f"cmp-{case['id']}"
        started = time.perf_counter()
        last = None
        for turn_index, message in enumerate(case["user_messages"]):
            response = client.post(
                f"/v1/conversations/{conversation_id}/turns",
                json={"user_id": "13", "query": message, "dish_count": 3},
            )
            last = response.json() if response.status_code == 200 else {"error": response.text}
        elapsed_ms = (time.perf_counter() - started) * 1000 / max(1, len(case["user_messages"]))

        menu = []
        if last and "current_menu" in last:
            for item in last["current_menu"]:
                recipe = repository.get(item["recipe_id"])
                if recipe is None:
                    continue
                profile = classify(recipe)
                menu.append({
                    "name": recipe.name,
                    "course": profile.course,
                    "minutes": recipe.estimated_cooking_time,
                    "fit": profile.meal_fit,
                    "ingredients": [x.canonical_name for x in recipe.ingredients if x.canonical_name],
                })
        state = (last or {}).get("state_after") or {}
        records.append({
            "id": case["id"],
            "messages": case["user_messages"],
            "menu": menu,
            "avg_turn_ms": round(elapsed_ms, 1),
            "state": {key: state.get(key) for key in
                      ("meal_type", "people_count", "dish_count",
                       "max_total_time_minutes", "max_dish_time_minutes")},
            "validation": (last or {}).get("constraint_validation", {}),
            "error": (last or {}).get("error"),
        })
        print(f"#{case['id']:>2} {round(elapsed_ms):>5}ms  "
              + " / ".join(f"{x['name']}[{x['course']}]" for x in menu))

    Path(args.out).write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nwritten -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
