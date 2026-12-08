from __future__ import annotations

import json
import math
import os
import statistics
import tempfile
import time
from datetime import UTC, datetime
from typing import Any

from app.constraint import ConstraintCompiler, ConstraintConflictDetector
from app.conversation import (
    ConversationStore,
)
from app.conversation.intent import ConversationIntentParser
from app.conversation.service import ConversationAgentService
from app.core import (
    REFERENCE,
    REPORTS,
    RecipeRepository,
    data_quality,
    load_profiles,
)
from app.llm import BailianProvider, bailian_models, load_local_env, provider_from_env
from app.optimization import SharedIngredientOptimizer
from app.recommendation import HouseholdMenuRecommender, SingleMealRecommendationService
from evaluation.conflict_cases import CASES as CONFLICT_CASES
from evaluation.extended_dialogs import CASES as EXTENDED_CASES


def summary(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)
    return {"avg": round(statistics.mean(values), 3), "p50": round(statistics.median(values), 3),
            "p95": round(ordered[max(0, math.ceil(len(ordered)*.95)-1)], 3),
            "max": round(max(values), 3)} if values else {}


def latency_score(value_ms: float | None, excellent_ms: float, qualified_ms: float) -> float | None:
    """Normalize a measured latency against the competition thresholds."""
    if value_ms is None:
        return None
    if value_ms <= excellent_ms:
        return 1.0
    if value_ms <= qualified_ms:
        return 0.6 + 0.4 * (qualified_ms - value_ms) / (qualified_ms - excellent_ms)
    return 0.0


def benchmark_external_llm(repository: RecipeRepository, profile: dict[str, Any]) -> dict[str, Any]:
    """Measure streaming and conversation latency on the selected text endpoint."""
    if os.getenv("RUN_EXTERNAL_LLM_BENCHMARK", "true").strip().lower() in {"0", "false", "no", "off"}:
        return {"measured": False, "reason": "external benchmark disabled by environment"}
    provider = provider_from_env()
    if not isinstance(provider, BailianProvider):
        return {"measured": False, "reason": "text model not configured"}
    samples = max(1, min(3, int(os.getenv("LLM_BENCHMARK_SAMPLES", "2"))))
    ttft_values: list[float] = []
    raw_total_values: list[float] = []
    conversation_values: list[float] = []
    semantic_values: list[float] = []
    try:
        for index in range(samples):
            body = {
                "model": provider.reply_model,
                "messages": [
                    {"role": "system", "content": "你是性能测试助手，只需简短回答。"},
                    {"role": "user", "content": f"第{index + 1}次测试：请只回复测试完成。"},
                ],
                "temperature": 0,
                **provider.endpoint.thinking_options(),
                "max_tokens": 16,
                "stream": True,
            }
            started = time.perf_counter()
            first_token_ms: float | None = None
            with provider.http.stream("POST", "/chat/completions", json=body) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload_text = line[5:].strip()
                    if not payload_text or payload_text == "[DONE]":
                        continue
                    payload = json.loads(payload_text)
                    choices = payload.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta", {})
                    if first_token_ms is None and (delta.get("content") or delta.get("reasoning_content")):
                        first_token_ms = (time.perf_counter() - started) * 1000
            total_ms = (time.perf_counter() - started) * 1000
            if first_token_ms is None:
                return {"measured": False, "reason": "stream returned no text tokens"}
            ttft_values.append(first_token_ms)
            raw_total_values.append(total_ms)

        conversation = ConversationAgentService(
            repository, SingleMealRecommendationService(repository), ConversationStore(), provider,
            require_llm=True, generate_model_reply=False,
        )
        messages = ["帮我安排一顿清淡家常晚饭。", "不要辣，保留其他符合要求的菜。", "加入一道蔬菜。"]
        for index in range(samples):
            result = conversation.turn(
                "performance-benchmark", profile, messages[index % len(messages)], 3
            )
            conversation_values.append(float(result["performance_ms"]["end_to_end_ms"]))
            semantic_values.append(float(result["performance_ms"]["semantic_parse_ms"] or 0.0))
    except Exception as exc:  # noqa: BLE001 - benchmark must report external-provider failures
        return {"measured": False, "reason": f"benchmark failed: {type(exc).__name__}"}
    finally:
        provider.http.close()
    ttft = summary(ttft_values)
    raw_end_to_end = summary(raw_total_values)
    end_to_end = summary(conversation_values)
    semantic_parse = summary(semantic_values)
    ttft_score = latency_score(ttft.get("p95"), 2000.0, 5000.0)
    end_to_end_score = latency_score(end_to_end.get("p95"), 8000.0, 15000.0)
    multi_turn_score = latency_score(end_to_end.get("avg"), 6000.0, 12000.0)
    scores = [score for score in (ttft_score, end_to_end_score, multi_turn_score) if score is not None]
    return {
        "measured": True, "provider": type(provider).__name__.removesuffix("Provider").upper(), "model": provider.intent_model,
        "platform": provider.endpoint.platform,
        "streaming_probe_model": provider.reply_model,
        "sample_count": samples, "ttft_ms": ttft, "end_to_end_ms": end_to_end,
        "raw_generation_end_to_end_ms": raw_end_to_end, "semantic_parse_ms": semantic_parse,
        "ttft_score": ttft_score, "end_to_end_score": end_to_end_score,
        "multi_turn_score": multi_turn_score,
        "performance_score": statistics.mean(scores) if scores else None,
    }


def diversity(menu: list[dict[str, Any]]) -> dict[str, float]:
    methods = {x for dish in menu for x in (dish.get("tags", {}).get("OTHER", []) + [s.get("method") for s in dish.get("steps", []) if s.get("method")])}
    tastes = {x for dish in menu for x in dish.get("tags", {}).get("TASTE", [])}
    ingredients = {x for dish in menu for x in dish.get("ingredients", [])}
    return {"cooking_method_diversity": len(methods)/max(1, len(menu)), "taste_diversity": len(tastes)/max(1, len(menu)),
            "ingredient_diversity": len(ingredients)/max(1, len(menu))}


def extended_dialog_pass_count() -> int:
    parser = ConversationIntentParser()
    passed = 0
    for case in EXTENDED_CASES:
        intent = parser.parse(case["message"], [], False)
        expected = case["expected"]
        checks = []
        if "exclude_taste" in expected:
            checks.append(expected["exclude_taste"] in intent.exclude_tastes)
        if "exclude_ingredient" in expected:
            checks.append(expected["exclude_ingredient"] in intent.exclude_ingredients)
        if "style" in expected:
            checks.append(expected["style"] in intent.style_preferences)
        if "sweetness" in expected:
            checks.append(intent.sweetness_level == expected["sweetness"])
        if "dish_time" in expected:
            checks.append(intent.max_dish_time_minutes == expected["dish_time"])
        if "meal_type" in expected:
            checks.append(intent.meal_type == expected["meal_type"])
        if "available_ingredients" in expected:
            checks.append(set(expected["available_ingredients"]) <= set(intent.available_ingredients))
        if "ingredient_policy" in expected:
            checks.append(intent.ingredient_policy == expected["ingredient_policy"])
        if "choice_ingredients" in expected:
            checks.append(any(set(group.get("values", [])) == set(expected["choice_ingredients"])
                              for group in intent.choice_groups))
        if "menu_blueprint" in expected:
            checks.append(intent.menu_blueprint == expected["menu_blueprint"])
        if "dish_count" in expected:
            checks.append(intent.dish_count == expected["dish_count"])
        if "member_constraints" in expected:
            checks.append(set(expected["member_constraints"]) <= set(intent.member_constraints))
        if "total_time" in expected:
            checks.append(intent.max_total_time_minutes == expected["total_time"])
        if "dish_types" in expected:
            checks.append(set(expected["dish_types"]) <= set(intent.desired_dish_types))
        passed += int(bool(checks) and all(checks))
    return passed


def constraint_ids(snapshot: dict[str, Any]) -> set[str]:
    groups = ("hard_constraints", "soft_constraints", "preferences", "cautions")
    return {str(item["constraint_id"]) for group in groups for item in snapshot.get(group, [])
            if isinstance(item, dict) and item.get("constraint_id")}


def evaluate_conflict_detection() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    compiler, detector = ConstraintCompiler(), ConstraintConflictDetector()
    records: list[dict[str, Any]] = []
    for case in CONFLICT_CASES:
        memory: list[Any] = []
        conflicts: list[dict[str, Any]] = []
        for message in case["turns"]:
            memory = compiler.compile(case["profile"], message, memory)
            conflicts = detector.detect(memory)
        predicted = bool(conflicts)
        records.append({
            "id": case["id"],
            "expected_conflict": case["expected_conflict"],
            "predicted_conflict": predicted,
            "passed": predicted == case["expected_conflict"],
            "turns": case["turns"],
            "detected_targets": [item["target"] for item in conflicts],
        })
    true_positive = sum(item["expected_conflict"] and item["predicted_conflict"] for item in records)
    true_negative = sum(not item["expected_conflict"] and not item["predicted_conflict"] for item in records)
    false_positive = sum(not item["expected_conflict"] and item["predicted_conflict"] for item in records)
    false_negative = sum(item["expected_conflict"] and not item["predicted_conflict"] for item in records)
    precision = true_positive / max(1, true_positive + false_positive)
    recall = true_positive / max(1, true_positive + false_negative)
    metrics = {
        "cases": len(records),
        "positive_cases": true_positive + false_negative,
        "negative_cases": true_negative + false_positive,
        "accuracy": (true_positive + true_negative) / max(1, len(records)),
        "precision": precision,
        "recall": recall,
        "f1": 2 * precision * recall / max(1e-12, precision + recall),
        "true_positive": true_positive,
        "true_negative": true_negative,
        "false_positive": false_positive,
        "false_negative": false_negative,
    }
    return metrics, records


def main() -> dict[str, Any]:
    load_local_env()
    REPORTS.mkdir(parents=True, exist_ok=True)
    repository = RecipeRepository.load(); profiles = load_profiles()
    dialogs = json.loads((REFERENCE / "对话用例.json").read_text(encoding="utf-8-sig"))
    single = SingleMealRecommendationService(repository)
    household = HouseholdMenuRecommender(single)
    quality = data_quality(repository)
    sweep, all_results, latencies = [], [], []
    allergen_violations = taboo_violations = hard_failures = authenticity_failures = exceptions = 0
    for profile in profiles:
        try:
            result = single.recommend(profile, "适合我的一顿家常晚餐", dish_count=3); all_results.append(result)
            latencies.append(result["timing"]["total_ms"])
            violations = sum(len(item["allergen_violations"]) for item in result["menu"])
            authentic = all(repository.get(item["recipe_id"]) for item in result["menu"])
            allergen_violations += violations; hard_failures += int(not result["validation"]["hard_constraints_passed"])
            taboo_violations += int(not result["validation"].get("taboo_ingredients_passed", True))
            authenticity_failures += int(not authentic)
            sweep.append({"user_id": profile["id"], "allergen_violations": violations, "authentic": authentic,
                          "health_rules_checked": profile.get("特殊人群", []), "exception": None,
                          "menu": [{"recipe_id": x["recipe_id"], "source_row": x["provenance"]["source_row"]} for x in result["menu"]]})
        except (RuntimeError, ValueError, KeyError, TypeError) as exc:
            exceptions += 1; sweep.append({"user_id": profile["id"], "exception": f"{type(exc).__name__}: {exc}"})
    # Profile-free dialogue interaction evaluation: no dialog ID is bound to a user ID.
    dialog_records, dialog_metrics = [], []
    neutral = {"id": "dialogue-eval", "过敏食材": [], "特殊人群": [], "健康需求": [], "口味偏好": ""}
    conversation = ConversationAgentService(
        repository, single, ConversationStore(), require_llm=False, generate_model_reply=False,
    )
    for case in dialogs:
        for turn, message in enumerate(case["user_messages"], 1):
            result = conversation.turn(f"case-{case['id']}", neutral, message, 3)
            record = {
                "case_id": case["id"], "turn": turn, "message": message,
                "intent": result["intent"]["action"],
                "state_before": result["state_before"], "state_after": result["state_after"],
                "effective_constraints": result["effective_constraints"],
                "constraints_added": result["state_after"]["events"][-1].get("constraint_patch", {}).get("added", {}),
                "constraints_removed": result["state_after"]["events"][-1].get("constraint_patch", {}).get("removed", {}),
                "menu_before": [item["recipe_id"] for item in (result.get("previous_menu_validation") or {}).get("dish_results", [])],
                "menu_after": [item["recipe_id"] for item in result["current_menu"]],
                "plan_diff": result["plan_diff"],
                "validation": result["constraint_validation"], "conflicts": result.get("conflicts", []),
                "needs_clarification": result.get("needs_clarification", False),
                "semantic_preferences": result["state_after"].get("style_preferences", []),
                "latency": result["performance_ms"]["end_to_end_ms"],
            }
            dialog_records.append(record)
            dialog_metrics.append(float(result["plan_diff"]["minimal_change_score"]))
    family_result = household.recommend(profiles[:4], "一家四口，45分钟内做好清淡家常晚饭", dish_count=4)
    family_menu = []
    for item in family_result["menu"]:
        recipe = repository.get(item["recipe_id"])
        if recipe is not None:
            family_menu.append(recipe)
    matrix = family_result["compatibility_matrix"]
    user_coverage = sum(any(cell["allowed"] for cell in row.values()) for row in matrix.values()) / max(1, len(matrix))
    final_ids = [item["recipe_id"] for result in all_results for item in result["menu"]] + [x["recipe_id"] for x in family_result["menu"]]
    failed_cases = []
    for case in dialogs:
        failed_turns = []
        for record in (r for r in dialog_records if r["case_id"] == case["id"]):
            validation = record["validation"]
            safe_clarification = record["needs_clarification"] and all(
                not dish.get("violations") for dish in validation.get("dish_results", [])
            )
            reasons = []
            if not (validation.get("all_passed") or safe_clarification):
                reasons.extend(validation.get("failure_reasons") or ["约束校验未通过"])
            if not record["menu_after"] and not safe_clarification:
                reasons.append("没有生成菜单")
            if any(repository.get(recipe_id) is None for recipe_id in record["menu_after"]):
                reasons.append("菜单包含库外菜谱")
            if reasons:
                failed_turns.append({"turn": record["turn"], "reasons": reasons})
        if not case["user_messages"]:
            failed_turns.append({"turn": 0, "reasons": ["没有可评测的轮次"]})
        if failed_turns:
            failed_cases.append({"case_id": case["id"], "turns": failed_turns})
    official_passed = len(dialogs) - len(failed_cases)
    extended_passed = extended_dialog_pass_count()
    retention_expected = retention_kept = 0
    for case in dialogs:
        previous_constraints: set[str] = set()
        for record in (item for item in dialog_records if item["case_id"] == case["id"]):
            current_constraints = {
                json.dumps(item, ensure_ascii=False, sort_keys=True)
                for item in record.get("effective_constraints", [])
                if item.get("active", True)
            }
            retention_expected += len(previous_constraints)
            retention_kept += len(previous_constraints & current_constraints)
            previous_constraints = current_constraints
    context_checks = [
        len(record["state_after"].get("events", [])) == record["turn"]
        and record["state_after"].get("events", [])[-1].get("message") == record["message"]
        for record in dialog_records
    ]
    conflict_metrics, conflict_records = evaluate_conflict_detection()
    nutrition_results = [
        result["qualitative_nutrition"] for result in all_results
        if isinstance(result.get("qualitative_nutrition"), dict)
    ]
    nutrition_results.extend(
        record["validation"]["nutrition_structure"] for record in dialog_records
        if isinstance(record.get("validation", {}).get("nutrition_structure"), dict)
    )
    if isinstance(family_result.get("qualitative_nutrition"), dict):
        nutrition_results.append(family_result["qualitative_nutrition"])
    nutrition_count = len(nutrition_results)
    category_coverage = {
        category.lower(): sum(category in set(item.get("covered_categories", []))
                              for item in nutrition_results) / max(1, nutrition_count)
        for category in ("STAPLE", "PROTEIN", "VEGETABLE")
    }
    average_structure_score = statistics.mean(
        float(item.get("structure_score", 0.0)) for item in nutrition_results
    ) if nutrition_results else None
    balanced_menu_rate = sum(bool(item.get("balanced")) for item in nutrition_results) / max(1, nutrition_count)
    intake_rows = [p for result in [*all_results, family_result] for p in result["nutrition"]["participants"]]
    deviation_rows = [p for p in intake_rows if p["deviation_pct"] is not None]
    application_summary = summary(latencies)
    dialogue_latencies = [float(item["latency"]) for item in dialog_records]
    multi_turn_average = statistics.mean(dialogue_latencies) if dialogue_latencies else None
    single_score = latency_score(application_summary.get("p95"), 8000.0, 15000.0)
    multi_score = latency_score(multi_turn_average, 6000.0, 12000.0)
    measured_performance_scores = [score for score in (single_score, multi_score) if score is not None]
    application_score = statistics.mean(measured_performance_scores) if measured_performance_scores else None
    external_llm = benchmark_external_llm(repository, profiles[0])
    radar_score = (external_llm.get("performance_score")
                   if external_llm.get("measured") else application_score)
    report = {"generated_at": datetime.now(UTC).isoformat(),
              "data_quality": {**quality, "users": len(profiles), "dialog_cases": len(dialogs)},
              "competition": {"recipes_loaded": len(repository.recipes), "profiles_loaded": len(profiles),
                              "official_cases": len(dialogs), "official_turns": len(dialog_records),
                              "extended_cases": len(EXTENDED_CASES), "profile_sweep": len(sweep),
                              "official_dialog_pass_rate": official_passed/len(dialogs) if dialogs else None,
                              "official_passed": official_passed, "official_failed_cases": failed_cases,
                              "official_scope": "本地会话与规划链，按每轮约束校验及菜单真实性判定",
                              "extended_dialog_pass_rate": extended_passed/len(EXTENDED_CASES) if EXTENDED_CASES else None,
                              "extended_passed": extended_passed, "extended_scope": "本地意图解析器的预期字段断言",
                              "concurrency_results": None, "qwen_enabled": bool(os.getenv("DASHSCOPE_API_KEY")) and bailian_models().intent.startswith("qwen"),
                              "qwen_fallback_count": None, "nutrition_mode": "INGREDIENT_PORTION_ESTIMATE"},
              "safety": {"hard_constraint_satisfaction_rate": (len(profiles)-hard_failures-exceptions) / len(profiles) if profiles else None, "allergen_violation_count": allergen_violations,
                         "taboo_violation_count": taboo_violations, "exceptions": exceptions},
              "recipe_authenticity_rate": sum(repository.get(x) is not None for x in final_ids)/max(1,len(final_ids)),
              "household": {"constraint_satisfaction": family_result["validation"]["hard_constraints_passed"], "user_coverage": user_coverage,
                             **diversity(family_result["menu"]), "shared_ingredient_score": SharedIngredientOptimizer.overlap_score(family_menu),
                             "nutrition_balance": family_result["nutrition_evaluation"]},
              "conversation": {"turns": len(dialog_records),
                               "constraint_retention_rate": retention_kept/retention_expected if retention_expected else None,
                               "context_consistency": sum(context_checks)/max(1,len(context_checks)),
                               "minimal_change_score": statistics.mean(dialog_metrics),
                               "conflict_detection_rate": conflict_metrics["accuracy"],
                               "conflict_detection": conflict_metrics,
                               "conflict_cases_observed": sum(bool(x["conflicts"]) for x in dialog_records),
                               "conflict_metric_reason": "独立真值集覆盖档案/查询、同轮、多轮、别名、海鲜上位词与否定句误报。",
                               "plan_consistency": sum(all(repository.get(x) for x in record["menu_after"]) for record in dialog_records)/max(1,len(dialog_records))},
              "nutrition": {
                  "mode": "QUALITATIVE_MEAL_STRUCTURE",
                  "reference": "中国居民平衡膳食餐盘（2022）",
                  "menus_evaluated": nutrition_count,
                  "balanced_menu_rate": balanced_menu_rate,
                  "average_structure_score": average_structure_score,
                  "category_coverage": category_coverage,
                  "required_categories": ["STAPLE", "PROTEIN", "VEGETABLE"],
                  "quantitative_available": any(p["quantitative_available"] for p in intake_rows),
                  "intake_scope": "50份档案的单餐推荐与一桌家庭共餐，按实际返回人数计数",
                  "participant_estimates": len(intake_rows),
                  "complete_intakes": sum(p["status"] == "complete" for p in intake_rows),
                  "partial_intakes": sum(p["status"] == "partial" for p in intake_rows),
                  "deviations_evaluable": len(deviation_rows),
                  "all_reference_ranges_met": sum(not any(p["deviation_pct"].values()) for p in deviation_rows),
                  "quantitative_reason": "逐人按成分映射和原方份量估算；数据不全只报告已知小计。",
                  "fabricated_numeric_values": None,
              },
              "performance_ms": {
                  "measurement_scope": "LOCAL_APPLICATION_AND_EXTERNAL_MODEL",
                  "measured": True,
                  "sample_count": len(latencies) + len(dialogue_latencies),
                  "application": application_summary,
                  "single_turn_e2e": application_summary,
                  "multi_turn_average": round(multi_turn_average, 3) if multi_turn_average is not None else None,
                  "thresholds": {
                      "single_turn_excellent_ms": 8000, "single_turn_qualified_ms": 15000,
                      "multi_turn_excellent_ms": 6000, "multi_turn_qualified_ms": 12000,
                  },
                  "single_turn_score": single_score,
                  "multi_turn_score": multi_score,
                  "application_score": application_score,
                  "radar_score": radar_score,
                  "radar_score_source": f"EXTERNAL_{external_llm['provider']}" if external_llm.get("measured") else "LOCAL_APPLICATION",
                  "llm_ttft": external_llm.get("ttft_ms"),
                  "external_llm": external_llm,
              }}
    (REPORTS/"profile_safety_sweep.json").write_text(json.dumps(sweep,ensure_ascii=False,indent=2),encoding="utf-8")
    (REPORTS/"dialog_cases.json").write_text(json.dumps(dialog_records,ensure_ascii=False,indent=2),encoding="utf-8")
    (REPORTS/"conflict_cases.json").write_text(json.dumps(conflict_records,ensure_ascii=False,indent=2),encoding="utf-8")
    case20 = [x for x in dialog_records if x["case_id"] == 20]
    (REPORTS/"case_20_analysis.md").write_text("# 第20组专家案例\n\n" + "\n".join(
        ["- 对话轮数：4", "- 辣度冲突：不辣约束编译为 HARD；辣偏好不得覆盖安全约束。", "- 共享食材：由 SharedIngredientOptimizer 计算候选菜单重叠度。",
         "- 主菜鱼/鸡翅：作为 MAIN/INGREDIENT 偏好参与召回，不允许生成库外菜谱。", "- 45分钟限制：进入 TIME_LIMIT 并参与候选过滤。",
         f"- 最终菜单 recipe_id：{case20[-1]['menu_after'] if case20 else []}", f"- 最终最小修改分：{case20[-1]['plan_diff']['minimal_change_score'] if case20 else 0}"]),encoding="utf-8")
    (REPORTS/"latest.md").write_text("# Evaluation Harness\n\n```json\n"+json.dumps(report,ensure_ascii=False,indent=2)+"\n```\n",encoding="utf-8")
    # The dashboard can keep serving the previous complete run while this one is published.
    output = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=REPORTS, delete=False)
    try:
        with output:
            json.dump(report, output, ensure_ascii=False, indent=2)
        os.replace(output.name, REPORTS / "latest.json")
    finally:
        if os.path.exists(output.name):
            os.unlink(output.name)
    print(json.dumps(report,ensure_ascii=False,indent=2)); return report


if __name__ == "__main__": main()
