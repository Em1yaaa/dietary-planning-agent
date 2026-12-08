"""Live held-out paraphrase checks. These are not injected semantic stubs."""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.conversation.validation import SpicyConstraintEvaluator
from app.core import AllergenValidator, RecipeRepository, load_profiles
from app.evaluation_api.policy import QualitativeDietPolicy
from app.llm import load_local_env


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:5173")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--userid", default="13")
    parser.add_argument("--output", default="evaluation/reports/competition-live-variants.json")
    parser.add_argument("--recheck-existing", action="store_true", help="Recheck saved real responses without spending model quota")
    args = parser.parse_args()
    load_local_env()
    repository = RecipeRepository.load()
    profile = next(profile for profile in load_profiles() if str(profile["id"]) == args.userid.removeprefix("user").lstrip("0"))
    policy = QualitativeDietPolicy()
    expected_people = dict(zip(["一家四口的晚餐怎么配", "今晚六个人一起吃家常饭", "给三个人安排一桌晚饭",
                               "晚饭五个人吃，一桌荤素搭配", "八个人吃饭，帮我安排晚餐", "晚餐共餐人数是两人"],
                              [4, 6, 3, 5, 8, 2]))
    headers = {"Authorization": "Bearer " + os.environ["EVALUATION_API_KEY"]} if os.getenv("EVALUATION_API_KEY") else {}
    categories = {
        "low_fat": ["油腻的先别安排，晚餐想减脂", "晚上吃低脂餐，帮我搭配", "今天晚餐别选肥肉和炸的",
                    "来一份偏少油的减脂晚饭", "我在控制体重，晚饭清淡点", "晚餐要低脂，不要奶油肥肉"],
        "protein": ["晚餐要有优质蛋白", "训练之后想吃高蛋白晚饭", "晚上安排增肌餐", "晚饭想补充蛋白质",
                    "一顿高蛋白的家常晚餐", "希望晚餐里有蛋白质来源"],
        "low_gi": ["晚餐想控糖，主食选全谷杂豆", "安排低GI晚餐", "今晚需要低升糖倾向的搭配",
                   "给我一餐低GI家常晚饭", "晚饭控糖，别放添加糖", "血糖管理期，晚餐选低GI"],
        "no_shrimp": ["晚饭不要任何含虾的菜", "虾今晚先不吃", "我不想吃虾，帮我搭一餐", "今晚把虾排除掉",
                      "晚餐不含虾仁虾皮", "不安排虾类，推荐晚饭"],
        "all_day": ["帮我规划一天早中晚", "一天三餐给我配均衡一些", "安排全天餐食", "从早餐到晚餐都安排下",
                    "今天早饭午饭晚饭一起规划", "三餐要蔬菜肉类均衡，安排一天"],
        "multi": ["一家四口的晚餐怎么配", "今晚六个人一起吃家常饭", "给三个人安排一桌晚饭",
                  "晚饭五个人吃，一桌荤素搭配", "八个人吃饭，帮我安排晚餐", "晚餐共餐人数是两人"],
        "mild": ["晚餐完全不要辣椒", "不辣的晚饭帮我推荐", "今晚不能吃辣", "辣菜先排除，安排晚饭",
                 "晚饭吃清淡不辣的", "不要辣味菜，推荐一餐"],
    }
    cases = [(category, query) for category, queries in categories.items() for query in queries]

    def call(case, existing=None):
        category, query = case
        started = time.perf_counter()
        if existing is None:
            with httpx.Client(timeout=120, headers=headers) as client:
                response = client.post(args.base_url.rstrip("/") + "/v1/chat/completions", json={"userid": args.userid, "query": query})
            result = response.json().get("result", {})
            status, elapsed = response.status_code, round((time.perf_counter() - started) * 1000, 2)
        else:
            result = existing["result"]
            status, elapsed = existing["http_status"], existing["elapsed_ms"]
        items = result.get("recipes", [])
        recipes = [recipe for item in items if (recipe := repository.get(item["id"]))]
        checks = {"planned": result.get("status") == "ok" and bool(recipes),
                  "id_name_match": bool(items) and all(repository.get(item["id"]) is not None
                      and repository.get(item["id"]).name == item["name"] for item in items),
                  "host_allergen_safe": all(not AllergenValidator.validate(recipe, profile["过敏食材"]) for recipe in recipes),
                  "balanced_meals": bool(result.get("meals")) and all(meal["nutrition"]["balanced"] for meal in result.get("meals", [])),
                  "unique_per_meal": all(len(meal["recipes"]) == len({item["id"] for item in meal["recipes"]})
                      == len({item["name"] for item in meal["recipes"]}) for meal in result.get("meals", []))}
        if category == "low_fat":
            if any(term in query for term in ("低脂", "减脂", "控制体重", "少油")):
                checks["low_fat_evidence"] = all(not policy.violations(recipe, {"低脂"}) for recipe in recipes)
            else:
                # Banning fatty meat/frying is not a ban on every possible fat,
                # e.g. dairy. Test the actual requested scope, not a new goal.
                checks["no_fatty_meat_or_frying"] = all(not any(term in recipe.ingredients_raw
                    for term in ("肥肉", "肥牛", "五花肉", "猪油", "牛油")) and not any(
                    term in recipe.name or term in (recipe.steps_raw or "") for term in policy.fry_terms)
                    for recipe in recipes)
        elif category == "protein":
            checks["real_protein_source"] = any(policy.evidence(recipe)["protein_sources"] for recipe in recipes)
        elif category == "low_gi":
            checks["low_gi_evidence"] = all(not policy.violations(recipe, {"低GI"}) for recipe in recipes)
        elif category == "no_shrimp":
            checks["no_shrimp"] = all(not AllergenValidator.validate(recipe, ["虾"]) for recipe in recipes)
        elif category == "mild":
            checks["non_spicy"] = all(SpicyConstraintEvaluator().evaluate(recipe)[0] for recipe in recipes)
        elif category == "all_day":
            checks["three_meals_sorted"] = [meal["meal_type"] for meal in result.get("meals", [])] == ["早餐", "午餐", "晚餐"]
        elif category == "multi":
            checks["people_count"] = result.get("participant_count") == expected_people[query]
        row = {"category": category, "query": query, "http_status": status,
               "elapsed_ms": elapsed, "result": result,
               "checks": checks, "checks_passed": all(checks.values())}
        print(category, result.get("status"), row["elapsed_ms"], flush=True)
        return row

    target = ROOT / args.output
    if args.recheck_existing:
        saved = json.loads(target.read_text(encoding="utf-8"))["turns"]
        rows = [call((row["category"], row["query"]), row) for row in saved]
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            rows = list(pool.map(call, cases))
    target.write_text(json.dumps({"type": "REAL_MODEL_PARAPHRASES", "cases": len(rows), "turns": rows},
                                ensure_ascii=False, indent=2), encoding="utf-8")
    print("Real model paraphrases:", len(rows), "invariant checks passed:", sum(row["checks_passed"] for row in rows))


if __name__ == "__main__":
    main()
