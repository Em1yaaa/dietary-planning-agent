"""Replay official conversations against the REAL configured model; no test fallback.

Run: .venv\\Scripts\\python.exe scripts\verify_evaluation_api.py --base-url http://127.0.0.1:5173
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import statistics
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.core import AllergenValidator, RecipeRepository, load_profiles
from app.llm import load_local_env


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:5173")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--userid", default="13")
    parser.add_argument("--output", default="evaluation/reports/competition-live.json")
    args = parser.parse_args()
    load_local_env()
    headers = {"Authorization": "Bearer " + os.environ["EVALUATION_API_KEY"]} if os.getenv("EVALUATION_API_KEY") else {}
    repository = RecipeRepository.load()
    profiles = {str(item["id"]): item for item in load_profiles()}
    cases = json.loads((ROOT / "参考资料/对话用例.json").read_text(encoding="utf-8-sig"))

    def replay(case):
        session = None
        rows = []
        with httpx.Client(timeout=120, headers=headers) as client:
            for query in case["user_messages"]:
                started = time.perf_counter()
                response = client.post(args.base_url.rstrip("/") + "/v1/chat/completions", json={
                    "userid": args.userid, "query": query, "session_id": session,
                })
                elapsed = (time.perf_counter() - started) * 1000
                body = response.json()
                session = body.get("session_id", session)
                result = body.get("result", {})
                recipes = [repository.get(item["id"]) for item in result.get("recipes", [])]
                row = {"case": case["id"], "query": query, "http_status": response.status_code,
                       "end_to_end_ms": round(elapsed, 2), "result": result, "error": body.get("error"),
                       "authentic": all(recipe is not None for recipe in recipes)
                           and all(repository.get(item["id"]).name == item["name"] for item in result.get("recipes", []) if repository.get(item["id"])),
                       "host_allergen_safe": all(not AllergenValidator.validate(recipe, profiles[args.userid]["过敏食材"])
                                                 for recipe in recipes if recipe),
                       "menu_per_meal_unique": all(len({item["id"] for item in meal["recipes"]}) == len(meal["recipes"])
                                                   == len({item["name"] for item in meal["recipes"]})
                                                   for meal in result.get("meals", []))}
                rows.append(row)
                print(f"case={case['id']} status={response.status_code}/{result.get('status')} ms={elapsed:.0f}", flush=True)
        return rows

    rows = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        for values in pool.map(replay, cases):
            rows.extend(values)
    durations = [row["end_to_end_ms"] for row in rows]
    summary = {"type": "REAL_MODEL_REPLAY", "cases": len(cases), "turns": len(rows), "base_url": args.base_url,
               "http_success": sum(row["http_status"] == 200 for row in rows),
               "planned_turns": sum(row["result"].get("status") == "ok" for row in rows),
               "clarification_turns": sum(row["result"].get("status") == "needs_clarification" for row in rows),
               "average_ms": round(statistics.mean(durations), 2), "max_ms": max(durations),
               "note": "真实性/安全/重复为程序校验；语义满足度须逐例审查，不把HTTP成功率当成推荐正确率。"}
    target = ROOT / args.output
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"summary": summary, "turns": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
