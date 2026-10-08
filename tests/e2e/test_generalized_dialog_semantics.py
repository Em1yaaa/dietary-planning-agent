from fastapi.testclient import TestClient

from app.api import app, repository
from app.recommendation import RecommendationEligibilityPolicy


def _turn(client: TestClient, conversation_id: str, query: str, dish_count: int = 3) -> dict:
    response = client.post(
        f"/v1/conversations/{conversation_id}/turns",
        json={"user_id": "13", "query": query, "dish_count": dish_count},
    )
    assert response.status_code == 200
    return response.json()


def test_inventory_shortage_is_grounded_instead_of_silently_violated() -> None:
    result = _turn(TestClient(app), "variant-inventory-shortage", "冰箱就剩西红柿、鸡蛋和马铃薯，只能用这些做正餐")
    assert result["state_after"]["ingredient_policy"] == "ONLY_AVAILABLE"
    assert result["needs_clarification"] is True
    assert "真实菜谱库" in result["assistant_message"]
    assert all(not item["violations"] for item in result["constraint_validation"]["dish_results"])


def test_alternative_main_dish_member_tastes_and_total_time_are_jointly_satisfied() -> None:
    client = TestClient(app)
    conversation_id = "variant-joint-group-constraints"
    _turn(client, conversation_id, "给两个人安排家常晚餐", 4)
    _turn(client, conversation_id, "一位爱吃辣，另一位完全不能吃辣", 4)
    result = _turn(client, conversation_id, "鱼和鸡翅二选一，食材尽量共用，整桌40分钟内完成", 4)
    validation = result["constraint_validation"]
    assert validation["all_passed"]
    assert validation["choice_groups"][0]["passed"]
    assert validation["member_constraints"]["passed"]
    assert validation["total_time_passed"]
    assert result["group_analysis"]["ingredient_reuse"]["coverage"] >= .60


def test_noodle_plus_mild_side_dish_is_not_confused_with_fish_vermicelli() -> None:
    result = _turn(
        TestClient(app), "variant-noodle-side",
        "今晚来一份面条，再配一道清淡小菜，味道别太重", 3,
    )
    assert result["state_after"]["menu_blueprint"] == {"NOODLE": 1, "SIDE_DISH": 1}
    assert result["constraint_validation"]["menu_blueprint"]["passed"]
    recipes = [repository.get(item["recipe_id"]) for item in result["current_menu"]]
    assert sum(RecommendationEligibilityPolicy.is_noodle(recipe) for recipe in recipes) == 1
    assert sum(RecommendationEligibilityPolicy.is_side_dish(recipe) for recipe in recipes) == 1
    assert all("粉丝龙利鱼" not in recipe.name and "粉丝巴沙鱼" not in recipe.name for recipe in recipes)


def test_rephrased_four_dishes_one_soup_keeps_child_and_elder_options() -> None:
    result = _turn(
        TestClient(app), "variant-blueprint-members",
        "准备四道菜再加一碗汤，孩子完全不能吃辣，长辈牙口不好", 3,
    )
    assert result["state_after"]["dish_count"] == 5
    assert {"MEMBER_NO_SPICY", "MEMBER_SOFT"} <= set(result["state_after"]["member_constraints"])
    assert result["constraint_validation"]["menu_blueprint"]["passed"]
    assert result["constraint_validation"]["member_constraints"]["passed"]
    assert result["constraint_validation"]["nutrition_structure_passed"]


def test_excluding_an_ingredient_replaces_every_matching_dish_only() -> None:
    client = TestClient(app)
    first = _turn(client, "variant-replace-all-shrimp", "晚饭想吃虾，安排三道菜")
    assert any("虾" in "".join(item["ingredients"]) for item in first["current_menu"])
    second = _turn(client, "variant-replace-all-shrimp", "改主意了，把所有含虾的菜都换掉，其他保留")
    assert all("虾" not in "".join(item["ingredients"]) for item in second["current_menu"])
    assert second["constraint_validation"]["all_passed"]
    assert second["plan_diff"]["kept_count"] >= 1
