"""Run the same two dinner requests against every official profile, without an LLM."""
from __future__ import annotations

import argparse
import json
import os
import statistics
import tempfile
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.constraint import ConstraintCompiler, ConstraintValidator
from app.core import AllergenValidator, RecipeRepository, load_profiles
from app.evaluation_api.router import create_evaluation_router
from app.llm import LLMParseResult, LLMProvider
from app.nutrition import NutritionCalculator
from app.nutrition.ingredients import batch, catalog
from app.recommendation import HouseholdMenuRecommender, SingleMealRecommendationService


def measure(service, profile, query):
    result = service.recommend(profile, query, dish_count=3)
    menu = result["menu"]
    person = result["nutrition"]["participants"][0]
    return {"profile_id": profile["id"], "menu": [d["recipe_id"] for d in menu],
            "dish_names": [d["name"] for d in menu],
            "authentic": bool(menu) and all(service.repository.get(d["recipe_id"]) for d in menu),
            "allergen_violations": sum(len(AllergenValidator.validate(service.repository.get(d["recipe_id"]),
                                                                       profile["过敏食材"])) for d in menu),
            "hard_constraints": result["validation"]["hard_constraints_passed"],
            "structure_balanced": result["qualitative_nutrition"]["balanced"],
            "nutrition": person, "ms": round(result["timing"]["total_ms"], 2)}


def summarize(records):
    intakes = [r["nutrition"] for r in records]
    evaluated = [p["deviation_pct"] for p in intakes if p["deviation_pct"] is not None]
    return {"menus": len(records), "authentic": sum(r["authentic"] for r in records),
            "allergen_violations": sum(r["allergen_violations"] for r in records),
            "hard_constraint_pass": sum(r["hard_constraints"] for r in records),
            "structurally_balanced": sum(r["structure_balanced"] for r in records),
            "intake_status": dict(Counter(p["status"] for p in intakes)),
            "evaluable_targets": len(evaluated), "within_all_assessed_ranges": sum(not any(x.values()) for x in evaluated),
            "mean_abs_energy_deviation_pct": round(statistics.mean(abs(x["kcal"]) for x in evaluated), 2) if evaluated else None,
            "local_p95_ms": round(statistics.quantiles([r["ms"] for r in records], n=20, method="inclusive")[-1], 2)}


class DinnerIntentFixture(LLMProvider):
    """Hold the interpreted intent constant when comparing downstream planners."""
    def structured_parse(self, message):
        return LLMParseResult(intent="INITIAL_PLAN", constraints=[
            {"type": "MEAL_TYPE", "operator": "SET", "value": "晚餐"}]), {}


def protocol_check(service, profiles, query):
    records = []
    errors = []
    family = None
    with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
        "EVALUATION_DATABASE_PATH": str(Path(directory) / "sessions.db"), "EVALUATION_API_KEY": ""
    }):
        app = FastAPI()
        app.include_router(create_evaluation_router(service.repository, {str(p["id"]): p for p in profiles},
                                                   service, DinnerIntentFixture()))
        with TestClient(app) as client:
            for profile in profiles:
                start = time.perf_counter()
                response = client.post("/v1/chat/completions", json={"userid": profile["id"], "query": query})
                ms = round((time.perf_counter() - start) * 1000, 2)
                result = response.json().get("result", {})
                if response.status_code != 200 or result.get("status") != "ok" or not result.get("meals"):
                    errors.append({"profile_id": profile["id"], "http_status": response.status_code, "status": result.get("status")})
                    continue
                meal = result["meals"][0]
                dishes = [service.repository.get(item["id"]) for item in meal["recipes"]]
                authentic = bool(dishes) and all(dishes)
                records.append({"profile_id": profile["id"], "menu": [item["id"] for item in meal["recipes"]],
                                "dish_names": [item["name"] for item in meal["recipes"]], "authentic": authentic,
                                "hard_constraints": authentic and ConstraintValidator().validate(dishes, ConstraintCompiler().compile(profile, query))["passed"],
                                "allergen_violations": sum(len(AllergenValidator.validate(d, profile["过敏食材"])) for d in dishes if d),
                                "structure_balanced": meal["nutrition"]["balanced"], "ms": ms,
                                "nutrition": meal["intake_plan"]["participants"][0]})
            response = client.post("/v1/chat/completions", json={"userid": profiles[0]["id"], "query": "四个人吃一顿营养均衡的晚餐"})
            result = response.json().get("result", {})
            if result.get("meals"):
                family = result["meals"][0]["intake_plan"]["participants"]
    return {"scope": "本机正式 HTTP 接口，固定晚餐语义输入，未调用线上模型",
            "attempts": len(profiles), "errors": errors, "summary": summarize(records) if len(records) >= 2 else None,
            "records": records, "four_diners_one_profile": family}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--baseline-menus", type=Path, help="Optional pre-change plain-dinner menu IDs keyed by profile")
    args = parser.parse_args()
    repository = RecipeRepository.load()
    service = SingleMealRecommendationService(repository)
    profiles = load_profiles()
    plain = "适合我的一顿家常晚餐"
    requested = "一顿营养均衡的家常晚餐"
    before = {}
    if args.baseline_menus:
        before = json.loads(args.baseline_menus.read_text(encoding="utf-8"))
    records = {"ordinary": [], "nutrition_without_refinement": [], "nutrition_requested": []}
    for profile in profiles:
        records["ordinary"].append(measure(service, profile, plain))
        with patch.object(NutritionCalculator, "refine_initial", side_effect=lambda menu, *args: menu):
            records["nutrition_without_refinement"].append(measure(service, profile, requested))
        records["nutrition_requested"].append(measure(service, profile, requested))
    dishes = [batch(r) for r in repository.recipes]
    family_query = "一家四口，一顿营养均衡的家常晚餐"
    family = HouseholdMenuRecommender(service).recommend(profiles[:4], family_query, dish_count=3)
    report = {"generated_at": datetime.now(UTC).isoformat(), "scope": "本地推荐服务；逐条官方档案；不含在线模型或专家评分",
              "queries": [plain, requested], "baseline": "同一候选库和输入，关闭按营养证据选菜，仍计算份量供对比",
              "reference_foods": len({row["fdc_id"] for row in catalog().values()}),
              "recipe_count": len(dishes), "complete_recipes": sum(d["complete"] for d in dishes),
              "partial_recipes": sum(not d["complete"] and bool(d["known_per_batch"]) for d in dishes),
              "summary": {k: summarize(rows) for k, rows in records.items()}, "records": records,
              "family": {"query": family_query, "input_profile_ids": [p["id"] for p in profiles[:4]],
                         "menu": [d["name"] for d in family["menu"]], "validation": family["validation"],
                         "estimate": family["nutrition"]},
              "protocol": protocol_check(service, profiles, requested)}
    if before:
        report["ordinary_prechange_comparison"] = {"compared": len(before), "identical_including_order": sum(
            r["menu"] == before.get(str(r["profile_id"])) for r in records["ordinary"])}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=args.output.parent, encoding="utf-8", delete=False) as temp:
        json.dump(report, temp, ensure_ascii=False, indent=2)
    Path(temp.name).replace(args.output)
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
