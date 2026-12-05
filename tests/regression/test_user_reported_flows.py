from fastapi.testclient import TestClient

from app.api import app
from app.core import RecipeRepository, load_profiles
from app.recommendation import RecommendationEligibilityPolicy, SingleMealRecommendationService


def test_requested_shrimp_is_in_menu_for_safe_user():
    service = SingleMealRecommendationService(RecipeRepository.load())
    profile = next(x for x in load_profiles() if not x["过敏食材"] and "高尿酸" not in x["特殊人群"])
    result = service.recommend(profile, "想吃虾", dish_count=3)
    assert result["validation"]["requested_ingredients_satisfied"] is True
    assert any(any("虾" in ingredient for ingredient in dish["ingredients"]) for dish in result["menu"])


def test_shrimp_request_never_overrides_seafood_allergy():
    service = SingleMealRecommendationService(RecipeRepository.load())
    profile = next(x for x in load_profiles() if "海鲜" in x["过敏食材"])
    result = service.recommend(profile, "想吃虾", dish_count=3)
    assert result["validation"]["allergen_passed"] is True
    assert not any(any("虾" in ingredient for ingredient in dish["ingredients"]) for dish in result["menu"])


def test_breakfast_request_does_not_return_lunch_or_afternoon_tea_dishes():
    service = SingleMealRecommendationService(RecipeRepository.load())
    profile = next(x for x in load_profiles() if "海鲜" in x["过敏食材"])
    result = service.recommend(profile, "给我推荐个早餐吧", dish_count=4)
    assert len(result["menu"]) == 4
    assert all("早餐" in dish["tags"]["MEAL"] for dish in result["menu"])
    assert {"伤心凉粉", "牛筋彩椒串", "山楂苹果消食饮"}.isdisjoint(
        {dish["name"] for dish in result["menu"]}
    )
    assert all(not dish["name"].endswith(("酱", "蘸料", "调味汁", "辣椒油"))
               for dish in result["menu"])


def test_breakfast_composition_contains_staple_and_protein_sources():
    service = SingleMealRecommendationService(RecipeRepository.load())
    result = service.recommend({"id": "balanced", "过敏食材": [], "特殊人群": [],
                                "健康需求": [], "口味偏好": ""},
                               "简单家常早餐", dish_count=4)
    document = " ".join(" ".join(dish["ingredients"]) for dish in result["menu"])
    assert any(term in document for term in ("米", "面", "粉", "粥", "饼", "馒头", "薯"))
    assert any(term in document for term in ("蛋", "奶", "豆", "鸡", "肉", "牛"))


def test_seafood_allergy_covers_shellfish_common_names():
    service = SingleMealRecommendationService(RecipeRepository.load())
    profile = {"id": "seafood", "过敏食材": ["海鲜"], "特殊人群": [],
               "健康需求": [], "口味偏好": ""}
    result = service.recommend(profile, "十分钟内早餐", dish_count=8)
    text = " ".join(" ".join(dish["ingredients"]) for dish in result["menu"])
    assert all(term not in text for term in ("花甲", "蛤蜊", "生蚝", "牡蛎", "扇贝", "鲍鱼"))


def test_recommendations_filter_device_programs_and_duplicate_names_without_mutating_library():
    repository = RecipeRepository.load()
    service = SingleMealRecommendationService(repository)
    profile = {"id": "recommendation-quality", "过敏食材": [], "特殊人群": [],
               "健康需求": [], "口味偏好": ""}
    excluded = [recipe for recipe in repository.recipes
                if not RecommendationEligibilityPolicy.is_recommendable(recipe)]

    result = service.recommend(
        profile,
        "设计一顿晚饭", dish_count=30,
    )
    duplicate_query_result = service.recommend(profile, "澳洲红酒香梨", dish_count=8)
    names = [dish["name"] for dish in result["menu"]]

    assert len(repository.recipes) == 2000
    excluded_names = {recipe.name for recipe in excluded}
    assert {
        "高温快煮", "酸奶发酵", "乳化", "68℃慢煮", "颠勺", "59℃慢煮", "停刀烧煮",
    }.issubset(excluded_names)
    assert all(
        not RecommendationEligibilityPolicy.is_recommendable(recipe)
        for recipe in repository.recipes
        if any(term in recipe.name for term in ("面团", "派皮", "蔬菜碎", "套餐", "合辑"))
    )
    assert len(names) == len(set(names))
    assert {recipe.recipe_id for recipe in excluded}.isdisjoint(
        {dish["recipe_id"] for dish in result["menu"]}
    )
    assert sum(
        dish["name"] == "澳洲红酒香梨"
        for dish in duplicate_query_result["menu"]
    ) <= 1


def test_conversation_menu_never_returns_duplicate_names_or_device_programs():
    client = TestClient(app)
    response = client.post(
        "/v1/conversations/recommendation-quality-conversation/turns",
        json={"user_id": "13", "query": "设计一顿晚饭", "dish_count": 12},
    )

    assert response.status_code == 200
    names = [dish["name"] for dish in response.json()["menu"]]
    assert len(names) == len(set(names))
    assert {"高温快煮", "酸奶发酵", "乳化", "68℃慢煮", "颠勺", "59℃慢煮", "停刀烧煮"}.isdisjoint(names)


def test_group_multi_select_chat_memory_and_recipe_last_page():
    client = TestClient(app)
    group = client.post("/api/v1/recommend/group", json={"user_ids": ["1", "2", "3"], "query": "家常宴请", "dish_count": 4})
    assert group.status_code == 200 and group.json()["participants"] == ["1", "2", "3"]
    first = client.post("/v1/conversations/regression-multi/turns", json={"user_id": "13", "query": "帮我安排一顿晚饭。", "dish_count": 3}).json()
    second = client.post("/v1/conversations/regression-multi/turns", json={"user_id": "13", "query": "家常一点。", "dish_count": 3}).json()
    assert len(second["state_after"]["events"]) == 2
    assert second["state_before"]["current_menu"] == [x["recipe_id"] for x in first["menu"]]
    last = client.get("/api/v1/recipes?offset=1980&limit=20").json()
    assert last["total"] == 2000 and len(last["items"]) == 20


def test_group_query_only_mode_needs_count_not_profiles():
    client = TestClient(app)
    response = client.post(
        "/api/v1/recommend/group",
        json={"participant_count": 6, "query": "六人家常宴请，45分钟内，不吃辣，主菜想吃鱼", "dish_count": 6},
    )
    assert response.status_code == 200
    result = response.json()
    assert result["participant_count"] == 6
    assert result["planning_mode"] == "QUERY_ONLY"
    assert result["participants"] == [f"guest-{index}" for index in range(1, 7)]
    assert len(result["menu"]) == 6


def test_chat_constraint_append_local_replace_reject_remove_and_rollback():
    client = TestClient(app)
    path = "/v1/conversations/advanced-chat-regression/turns"
    payload = {"user_id": "13", "dish_count": 3}
    client.post(path, json={**payload, "query": "帮我安排一顿晚饭。"}).json()
    second = client.post(path, json={**payload, "query": "最近没什么精神，有没有补气血的"}).json()
    third = client.post(path, json={**payload, "query": "家常一点。"}).json()
    assert len(second["active_requirements"]) == 2
    assert len(third["active_requirements"]) == 3
    assert third["plan_diff"]["change_count"] >= 0
    assert third["plan_diff"]["kept"]
    rejected = client.post(path, json={**payload, "query": "这个方案不要，重新来。"}).json()
    assert rejected["intent"]["action"] == "REPLAN_ALL"
    no_spicy = client.post(path, json={**payload, "query": "别做辣的。"}).json()
    assert any("别做辣" in x for x in no_spicy["active_requirements"])
    removed = client.post(path, json={**payload, "query": "取消不辣。"}).json()
    assert removed["intent"]["action"] == "REMOVE_CONSTRAINT"
    assert not any("别做辣" in x for x in removed["active_requirements"])
    rolled = client.post(path, json={**payload, "query": "回到上一版。"}).json()
    assert rolled["intent"]["action"] == "ROLLBACK"


def test_reject_named_dish_replaces_right_side_menu_and_answer():
    client = TestClient(app)
    path = "/v1/conversations/reject-named-dish/turns"
    payload = {"user_id": "3", "dish_count": 3}
    first = client.post(path, json={**payload, "query": "想吃虾"}).json()
    target = first["menu"][1]
    old_ids = [x["recipe_id"] for x in first["menu"]]
    second = client.post(path, json={**payload, "query": f"不想吃这个{target['name']}"}).json()
    new_ids = [x["recipe_id"] for x in second["menu"]]
    assert second["intent"]["action"] == "REPLACE_SPECIFIC_DISH"
    assert target["recipe_id"] not in new_ids
    assert len(new_ids) == 3 and new_ids != old_ids
    assert len(set(old_ids) & set(new_ids)) == 2
    assert second["plan_diff"]["removed"] == [target["recipe_id"]]
    assert second["plan_diff"]["added"]
    assert target["name"] in second["assistant_message"]
    assert "替换" in second["assistant_message"]


def test_exclude_ingredient_replaces_every_shrimp_dish():
    client = TestClient(app)
    path = "/v1/conversations/exclude-all-shrimp/turns"
    payload = {"user_id": "13", "dish_count": 3}
    first = client.post(path, json={**payload, "query": "想吃虾"}).json()
    assert any(any("虾" in ingredient for ingredient in dish["ingredients"]) for dish in first["menu"])
    second = client.post(path, json={**payload, "query": "不想吃虾"}).json()
    assert second["intent"]["action"] == "EXCLUDE_INGREDIENT"
    assert len(second["menu"]) == 3
    assert all(all("虾" not in ingredient for ingredient in dish["ingredients"]) for dish in second["menu"])
    assert second["validation"]["taboo_ingredients_passed"] is True
    assert second["plan_diff"]["removed"]
    assert second["plan_diff"]["added"]
