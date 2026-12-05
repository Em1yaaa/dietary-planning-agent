import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.api import app, repository
from app.recommendation import RecommendationEligibilityPolicy

CASES = json.loads((Path(__file__).parents[2] / "参考资料" / "对话用例.json").read_text(encoding="utf-8"))


def test_all_official_dialog_cases_are_stateful_api_flows() -> None:
    client = TestClient(app)
    turns = 0
    results: dict[int, dict] = {}
    for case in CASES:
        path = f"/v1/conversations/official-file-case-{case['id']}/turns"
        previous_version = 0
        for message in case["user_messages"]:
            response = client.post(path, json={"user_id": "13", "query": message, "dish_count": 3})
            assert response.status_code == 200
            result = response.json()
            assert result["conversation_id"] == f"official-file-case-{case['id']}"
            assert result["current_menu"]
            assert result["intent"]["action"]
            assert "constraint_validation" in result
            assert result["menu_version"] >= previous_version
            previous_version = result["menu_version"]
            turns += 1
        results[case["id"]] = result
    assert len(results) == 20
    assert turns == 29

    for case_id, result in results.items():
        names = [dish["name"] for dish in result["current_menu"]]
        assert len(names) == len(set(names)), case_id
        recipes = [repository.get(dish["recipe_id"]) for dish in result["current_menu"]]
        assert all(recipe is not None for recipe in recipes), case_id
        assert all(RecommendationEligibilityPolicy.is_recommendable(recipe) for recipe in recipes), case_id
        assert all(not RecommendationEligibilityPolicy.is_beverage(recipe) for recipe in recipes), case_id
        assert all(not RecommendationEligibilityPolicy.is_dessert(recipe) for recipe in recipes), case_id
        if case_id != 7:  # The source library has no tomato-only finished dish; the service must report that shortage honestly.
            assert result["constraint_validation"]["all_passed"], (case_id, result["constraint_validation"])

    assert results[1]["state_after"]["meal_type"] == "晚餐"
    assert results[2]["state_after"]["meal_type"] == "早餐"
    assert "LOW_COMPLEXITY" in results[2]["state_after"]["style_preferences"]
    assert {"LIGHT_FRESH", "SUMMER_FRIENDLY"}.issubset(results[3]["state_after"]["style_preferences"])
    assert "PACKABLE" in results[5]["state_after"]["style_preferences"]
    assert results[5]["constraint_validation"]["all_passed"]
    assert results[6]["state_after"]["max_total_time_minutes"] == 30
    assert results[6]["constraint_validation"]["total_time_passed"]

    case7 = results[7]
    assert case7["state_after"]["ingredient_policy"] == "ONLY_AVAILABLE"
    assert set(case7["state_after"]["available_ingredients"]) == {"番茄", "鸡蛋", "土豆"}
    assert all(not dish["violations"] for dish in case7["constraint_validation"]["dish_results"])
    assert "现有食材覆盖" in case7["constraint_validation"]["failure_reasons"]

    assert results[8]["state_after"]["menu_blueprint"] == {"NOODLE": 1, "SIDE_DISH": 1}
    assert "MILD_SIDE_DISH" in results[8]["state_after"]["style_preferences"]
    assert results[8]["constraint_validation"]["menu_blueprint"]["passed"]
    assert {"LOW_COMPLEXITY", "PRESENTABLE"}.issubset(results[9]["state_after"]["style_preferences"])
    assert results[10]["state_after"]["meal_type"] == "夜宵"
    assert results[10]["state_after"]["dish_count"] == 2
    assert results[11]["state_after"]["people_count"] == 4
    assert results[11]["group_analysis"]["dish_balance"]["meat_dish_count"] >= 1
    assert results[11]["group_analysis"]["dish_balance"]["vegetarian_dish_count"] >= 1
    assert results[11]["constraint_validation"]["nutrition_structure_passed"]
    assert results[12]["state_after"]["dish_count"] == 5
    assert sum(
        RecommendationEligibilityPolicy.is_soup(recipe)
        for recipe in repository.recipes
        if recipe.recipe_id in {dish["recipe_id"] for dish in results[12]["current_menu"]}
    ) == 1
    assert results[12]["constraint_validation"]["nutrition_structure_passed"]
    assert {"MEMBER_NO_SPICY", "MEMBER_SOFT"}.issubset(results[14]["state_after"]["member_constraints"])
    assert results[14]["constraint_validation"]["member_constraints"]["passed"]

    case15 = results[15]
    assert case15["state_after"]["meal_type"] == "晚餐"
    assert "辣" in case15["state_after"]["excluded_tastes"]
    assert "LIGHT" in case15["state_after"]["style_preferences"]
    assert all(not dish["evidence"]["spicy"] for dish in case15["constraint_validation"]["dish_results"])

    case17 = results[17]
    assert case17["state_after"]["meal_type"] == "早餐"
    assert case17["state_after"]["sweetness_level"] == "LOW_OR_MODERATE"
    assert case17["state_after"]["max_total_time_minutes"] == 10
    assert all(dish["evidence"]["sweetness_passed"] for dish in case17["constraint_validation"]["dish_results"])
    assert case17["constraint_validation"]["total_time_passed"]

    assert results[18]["state_after"]["people_count"] == 6
    assert results[18]["state_after"]["dish_count"] == 7
    banquet_balance = results[18]["group_analysis"]["dish_balance"]
    assert banquet_balance["meat_dish_count"] >= 2
    assert banquet_balance["vegetarian_dish_count"] >= 2
    assert banquet_balance["cooking_method_diversity"] >= 2

    assert {"BLOOD_QI_SUPPORT", "HOME_STYLE"}.issubset(results[19]["state_after"]["style_preferences"])
    case20 = results[20]["state_after"]
    assert case20["people_count"] == 2
    assert set(case20["member_constraints"]) == {"MEMBER_SPICY", "MEMBER_NO_SPICY"}
    assert case20["max_total_time_minutes"] == 45
    assert "SHARED_INGREDIENTS" in case20["style_preferences"]
    assert results[20]["constraint_validation"]["all_passed"]
    assert results[20]["constraint_validation"]["choice_groups"][0]["passed"]
    assert results[20]["constraint_validation"]["member_constraints"]["passed"]
    assert results[20]["group_analysis"]["ingredient_reuse"]["coverage"] >= 0.60
