import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core import AllergenValidator, RecipeRepository, load_profiles
from app.evaluation_api.router import create_evaluation_router
from app.llm import LLMParseResult, LLMProvider
from app.recommendation import SingleMealRecommendationService


class SemanticStub(LLMProvider):
    def __init__(self):
        self.parsed = LLMParseResult(intent="INITIAL_PLAN", constraints=[
            {"type": "MEAL_TYPE", "operator": "SET", "value": "晚餐"}])
        self.calls = 0

    def structured_parse(self, message):
        self.calls += 1
        return self.parsed, {"llm_ttft_ms": 10.0, "llm_total_ms": 20.0}


@pytest.fixture(scope="module")
def source():
    repository = RecipeRepository.load()
    profiles = {str(profile["id"]): profile for profile in load_profiles()}
    return repository, profiles, SingleMealRecommendationService(repository)


@pytest.fixture
def harness(source, tmp_path, monkeypatch):
    monkeypatch.setenv("EVALUATION_DATABASE_PATH", str(tmp_path / "sessions.db"))
    monkeypatch.delenv("EVALUATION_API_KEY", raising=False)
    provider = SemanticStub()
    router = create_evaluation_router(*source, provider)
    app = FastAPI()
    app.include_router(router)
    return TestClient(app), provider, router.evaluation_agent


def send(harness, query="今晚家常晚餐", **kwargs):
    return harness[0].post("/v1/chat/completions", json={"userid": "user01", "query": query, **kwargs})


def test_taste_clarification_and_verified_change_over_api(harness, source):
    from app.conversation.taste import evidence

    def turn(query, **options):
        response = send(harness, query, **options)
        assert response.status_code == 200
        return json.loads(response.json()["choices"][0]["message"]["content"])

    first = turn("今晚想吃清淡一点的家常饭")
    session = first["session_id"]
    harness[1].parsed = LLMParseResult(intent="ADD_CONSTRAINT")
    question = turn("口味重一点", session_id=session)
    assert question["status"] == "needs_clarification" and question["recipes"] == first["recipes"]
    harness[1].parsed = LLMParseResult(intent="REPLACE_ONE", target_recipe_names=[first["recipes"][-1]["name"]],
                                       planning={"people_count": 5}, ambiguity=True, clarification_question="换哪道？")
    result = turn("辣一点", session_id=session)
    assert result["status"] == "ok" and result["participant_count"] == first["participant_count"]
    changed = [(old["id"], new["id"]) for old, new in zip(first["recipes"], result["recipes"]) if old != new]
    assert len(result["recipes"]) == len(first["recipes"]) and len(changed) == 1
    old, new = (source[0].get(rid) for rid in changed[0])
    assert evidence(new, "辣")[0] > evidence(old, "辣")[0]
    assert evidence(new, "辣")[1] in result["message"]


def test_standard_json_and_sse(harness):
    schema = harness[0].get("/openapi.json").json()
    assert "userid" in schema["paths"]["/v1/chat/completions"]["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]
    response = send(harness)
    assert response.status_code == 200, response.text
    data = response.json()
    result = json.loads(data["choices"][0]["message"]["content"])
    assert result["status"] == "ok", result
    assert result["recipes"] and all(set(item) == {"id", "name"} for item in result["recipes"])
    meal = result["meals"][0]
    intake = meal["intake_plan"]
    assert [d["recipe_id"] for d in intake["dishes"]] == [r["id"] for r in meal["recipes"]]
    assert len(intake["participants"]) == result["participant_count"]
    assert meal["structure"]["hot_count"] + meal["structure"]["cold_count"] + meal["structure"]["unknown_temperature_count"] == len(meal["recipes"])
    assert response.headers["x-session-id"] == result["session_id"]
    streamed = send(harness, stream=True)
    chunks = [json.loads(line[6:]) for line in streamed.text.splitlines()
              if line.startswith("data: ") and line != "data: [DONE]"]
    assert chunks[-1]["choices"][0]["finish_reason"] == "stop"
    assert json.loads("".join(item["choices"][0]["delta"].get("content", "") for item in chunks))["recipes"]
    assert streamed.text.rstrip().endswith("data: [DONE]")


def test_ids_sessions_and_auth(harness, monkeypatch):
    for user_id in ("user01", 1, "01", "50", "user50"):
        assert harness[0].post("/v1/chat/completions", json={"userid": user_id, "query": "晚饭"}).status_code == 200
    for user_id in (None, "user51", "admin", "0"):
        assert harness[0].post("/v1/chat/completions", json={"userid": user_id, "query": "晚饭"}).status_code == 400
    session = send(harness).json()["session_id"]
    assert harness[0].post("/v1/chat/completions", json={"userid": 2, "query": "换一道", "session_id": session}).status_code == 403
    assert send(harness, session_id="nonexistent").status_code == 404
    monkeypatch.setenv("EVALUATION_API_KEY", "test-secret")
    assert send(harness).status_code == 401
    assert harness[0].get("/v1/models", headers={"Authorization": "Bearer test-secret"}).status_code == 200


def test_model_failure_does_not_return_success(harness):
    class Failed(LLMProvider):
        def structured_parse(self, message):
            raise RuntimeError("private upstream response")
    harness[2].provider = Failed()
    response = send(harness)
    assert response.status_code == 503
    assert "private upstream response" not in response.text
    assert response.json()["error"]["code"] == "model_unavailable"
    response = send(harness, stream=True)
    assert '"code": "model_unavailable"' in response.text
    assert '"result"' not in response.text


def test_day_plan_meal_order_and_one_model_call(harness):
    harness[1].parsed.planning = {"days": 1, "meals": ["晚餐", "早餐", "午餐"]}
    data = send(harness, "帮我安排一天三餐").json()["result"]
    assert data["status"] == "ok", data
    assert [meal["meal_type"] for meal in data["meals"]] == ["早餐", "午餐", "晚餐"]
    assert all(meal["nutrition"]["balanced"] for meal in data["meals"])
    assert harness[1].calls == 1
    before = data["meals"]
    harness[1].parsed = LLMParseResult(intent="REPLACE_ONE", planning={"target_meals": ["晚餐"]})
    after = send(harness, "晚餐换一道", session_id=data["session_id"]).json()["result"]
    assert after["meals"][:2] == before[:2]
    assert len(after["meals"]) == 3


def test_replay_and_rollback(harness):
    data = send(harness, request_id="one").json()["result"]
    assert send(harness, request_id="one", session_id=data["session_id"]).json()["result"] == data
    assert harness[1].calls == 1
    harness[1].parsed = LLMParseResult(intent="EXCLUDE_INGREDIENT", constraints=[
        {"type": "INGREDIENT", "operator": "EXCLUDE", "value": "猪肉"}])
    send(harness, "猪肉先不要", session_id=data["session_id"])
    harness[1].parsed = LLMParseResult(intent="ROLLBACK")
    result = send(harness, "回到上一版", session_id=data["session_id"]).json()["result"]
    assert result["recipes"] == data["recipes"]


def test_multi_people_host_allergens_and_boundary(harness, source):
    harness[1].parsed.planning = {"people_count": 6}
    data = send(harness, "六个人吃晚餐").json()["result"]
    assert data["participant_count"] == 6
    for item in data["recipes"]:
        assert not AllergenValidator.validate(source[0].get(item["id"]), source[1]["1"]["过敏食材"])
    harness[1].parsed.planning = {"people_count": 11}
    result = send(harness, "十一人", session_id=data["session_id"]).json()["result"]
    assert result["status"] == "needs_clarification"
    assert result["recipes"] == data["recipes"]


@pytest.mark.parametrize("index", range(150))
def test_150_profile_and_qualitative_policy_combinations(harness, source, index):
    goal = ("低脂", "高蛋白", "低GI")[index % 3]
    # Inject semantic meanings, not sentence-specific business rules. This exercises
    # planner/filter invariants independently from real-provider interpretation tests.
    harness[1].parsed = LLMParseResult(intent="INITIAL_PLAN", constraints=[
        {"type": "HEALTH_GOAL", "operator": "INCLUDE", "value": goal},
        {"type": "MEAL_TYPE", "operator": "SET", "value": "晚餐"}])
    user_id = str(index // 3 + 1)
    data = harness[0].post("/v1/chat/completions", json={"userid": user_id,
        "query": f"饮食偏好{index}：{goal}，一顿晚餐"}).json()["result"]
    assert data["status"] in {"ok", "needs_clarification"}, data
    if data["status"] == "needs_clarification":
        assert not data["recipes"]  # An infeasible new task must not emit unsafe success.
        return
    from app.evaluation_api.policy import QualitativeDietPolicy
    policy = QualitativeDietPolicy()
    recipes = [source[0].get(item["id"]) for item in data["recipes"]]
    assert all(not policy.violations(recipe, {goal}) for recipe in recipes)
    assert all(not AllergenValidator.validate(recipe, source[1][user_id]["过敏食材"]) for recipe in recipes)
    assert any(policy.evidence(recipe)["protein_sources"] for recipe in recipes)
    assert len({recipe.recipe_id for recipe in recipes}) == len(recipes)


def test_single_meal_update_never_expands_from_model_defaults(harness):
    harness[1].parsed.planning = {"meals": ["午餐"]}
    first = send(harness, "中午安排一顿饭").json()["result"]
    harness[1].parsed.planning = {"days": 7, "meals": ["早餐", "午餐", "晚餐"], "alternatives": 3}
    second = send(harness, "清淡一点", session_id=first["session_id"]).json()["result"]
    assert len(second["meals"]) == len(second["alternatives"]) == 1
    assert second["meals"][0]["meal_type"] == "午餐"


def test_explicit_people_count_is_not_lost(harness):
    result = send(harness, "一家四口的晚饭").json()["result"]
    assert result["participant_count"] == 4
    unclear = send(harness, "邀请几个人来家里吃饭").json()["result"]
    assert unclear["status"] == "needs_clarification" and not unclear["recipes"]
    harness[1].parsed.constraints = [{"type": "PEOPLE_COUNT", "value": None}]
    assert send(harness, "请几个人来吃饭").json()["result"]["status"] == "needs_clarification"


def test_polite_question_is_still_a_planning_request(harness):
    result = send(harness, "帮我安排一顿晚餐可以吗？").json()["result"]
    assert result["status"] == "ok" and result["recipes"]


def test_default_people_and_member_portions_do_not_follow_incidental_model_counts(harness):
    harness[1].parsed = LLMParseResult(intent="CLARIFY", clarification_needed=True,
                                        clarification_question="这顿饭是几个人吃？")
    first = send(harness, "帮我安排晚饭").json()["result"]
    assert first["status"] == "ok" and first["participant_count"] == 1
    harness[1].parsed = LLMParseResult(intent="INITIAL_PLAN", planning={"people_count": 1})
    family = send(harness, "小孩不吃辣，老人牙口不好，安排一顿晚餐").json()["result"]
    assert family["status"] == "ok" and family["participant_count"] == 2
    rows = family["meals"][0]["intake_plan"]["participants"]
    assert {p["name"] for p in rows} == {"小孩", "老人"}
    assert all(any(p["portions"].values()) and p["reference"] is None for p in rows)
    harness[1].parsed = LLMParseResult(intent="ADD_CONSTRAINT", planning={"people_count": 1})
    follow = send(harness, "再清淡一点", session_id=family["session_id"]).json()["result"]
    assert follow["participant_count"] == 2


def test_evaluation_total_time_survives_followup_and_distinguishes_per_dish(harness):
    first = send(harness, "帮我安排半小时内能搞定的晚饭").json()["result"]
    assert first["status"] == "ok"
    time = first["meals"][0]["cooking_time"]
    assert time["estimated_total_minutes"] <= time["max_total_time_minutes"] == 30
    harness[1].parsed = LLMParseResult(intent="QUERY_PLAN")
    second = send(harness, "现在的菜单是什么？", session_id=first["session_id"]).json()["result"]
    assert second["meals"][0]["cooking_time"] == time
    harness[1].parsed = LLMParseResult(intent="INITIAL_PLAN")
    single = send(harness, "每道菜最多二十分钟，给我一份晚餐").json()["result"]
    assert single["status"] == "ok"
    meal = single["meals"][0]
    assert meal["cooking_time"]["max_dish_time_minutes"] == 20
    assert meal["cooking_time"]["max_total_time_minutes"] is None
    assert all(r["estimated_minutes"] <= 20 for r in meal["recipes"])


def test_duplicate_member_descriptions_do_not_give_both_people_the_same_restriction():
    from app.nutrition import diners
    contexts = [{"participant": "participant_1", "prefer_tastes": ["辣"]},
                {"participant": "participant_2", "exclude_tastes": ["辣"]},
                {"label": "不吃辣的家人", "exclude_tastes": ["辣"]}]
    first, second = diners({}, 2, contexts)
    assert "辣" not in first.get("exclude_tastes", [])
    assert second["exclude_tastes"] == ["辣"]


def test_common_salt_does_not_count_as_shared_meal_prep():
    from types import SimpleNamespace
    from app.optimization import SharedIngredientOptimizer
    def recipe(name, ingredients):
        return SimpleNamespace(name=name, ingredients=[SimpleNamespace(canonical_name=i) for i in ingredients])
    a = recipe("蒸鱼", ["鲈鱼", "食盐"])
    b = recipe("烤口蘑", ["口蘑", "食盐"])
    assert SharedIngredientOptimizer.overlap_score([a, b]) == 0
    assert not SharedIngredientOptimizer.reuse_coverage([a,b])["reused_core_ingredients"]


def test_food_group_is_an_alternative_group_not_a_literal_ingredient(harness):
    harness[1].parsed.constraints = [
        {"type": "HEALTH_GOAL", "operator": "INCLUDE", "value": "低GI"},
        {"type": "INGREDIENT", "operator": "INCLUDE", "value": "全谷杂豆"},
    ]
    result = send(harness, "晚餐控糖，主食选全谷杂豆").json()["result"]
    assert result["status"] == "ok" and result["recipes"], result


def test_member_scopes_do_not_exclude_unrelated_soup(harness):
    from app.conversation import ConversationStore
    from app.evaluation_api.agent import EvaluationConversationService, ParsedTurnProvider
    from app.conversation.ontology import FoodCategoryOntology
    query = "四菜一汤，孩子不吃辣，老人牙口不好"
    parsed = LLMParseResult(intent="INITIAL_PLAN", constraints=[
        {"type": "MENU_BLUEPRINT", "operator": "SET", "value": {"SOUP": 1, "NON_SOUP": 4}},
        {"type": "PARTICIPANT_CONSTRAINT", "value": {"label": "孩子", "exclude_tastes": ["辣"]}},
    ])
    service = EvaluationConversationService(harness[2].repository, harness[2].recommender,
                                           ConversationStore(), ParsedTurnProvider(parsed, {}))
    merged = service._merge_semantic_intent(service.parser.parse(query, [], False), parsed, [], False, query)
    assert "SOUP" not in merged.exclude_categories
    assert merged.menu_blueprint["SOUP"] == 1


def test_main_food_roles_not_garnish(source):
    from app.evaluation_api.policy import EvaluationNutritionEvaluator
    nutrition = EvaluationNutritionEvaluator()
    chicken = next(recipe for recipe in source[0].recipes if recipe.name == "天麻炖乳鸽")
    assert "STAPLE" not in nutrition.categories(chicken)
    noodles = next(recipe for recipe in source[0].recipes if recipe.name == "蒸肠粉")
    assert "STAPLE" in nutrition.categories(noodles)
    for name in ("黑芝麻麻薯包", "石锅拌饭", "荷香糯米鸡"):
        recipe = next(recipe for recipe in source[0].recipes if recipe.name == name)
        assert "STAPLE" in nutrition.categories(recipe)
    cake = next(recipe for recipe in source[0].recipes if recipe.name == "老婆饼")
    assert "PROTEIN" not in nutrition.categories(cake)
    meatball = next(recipe for recipe in source[0].recipes if recipe.name == "虾仁珍珠小丸子")
    assert "VEGETABLE" not in nutrition.categories(meatball)


@pytest.mark.parametrize("query", ["帮我规划一天早中晚", "一天三餐给我配均衡一些", "安排全天餐食",
                                  "从早餐到晚餐都安排下", "今天早饭午饭晚饭一起规划", "三餐均衡，安排一天"])
def test_explicit_horizon_survives_missing_model_dimension(harness, query):
    result = send(harness, query).json()["result"]
    assert result["status"] == "ok", result
    assert [meal["meal_type"] for meal in result["meals"]] == ["早餐", "午餐", "晚餐"]


def test_ordinal_day_is_not_horizon_and_out_of_range_not_truncated():
    from app.evaluation_api.dimensions import explicit_dimensions
    assert explicit_dimensions("第三天晚餐换一道")["days"] is None
    assert explicit_dimensions("规划12天")["days"] == 12
    assert explicit_dimensions("十天的晚饭")["days"] == 10


def test_explicit_fat_meat_and_frying_exclusion_survives_type_drift(harness, source):
    harness[1].parsed = LLMParseResult(intent="INITIAL_PLAN", constraints=[
        {"type": "INGREDIENT", "operator": "EXCLUDE", "value": "肥肉"},
        {"type": "COOKING_METHOD", "operator": "EXCLUDE", "value": "炸"},
    ])
    result = send(harness, "晚饭不要肥肉和油炸的").json()["result"]
    assert result["status"] == "ok", result
    for item in result["recipes"]:
        recipe = source[0].get(item["id"])
        assert not any(term in recipe.ingredients_raw for term in ("肥肉", "肥牛", "五花肉", "猪油", "牛油"))
        assert not harness[2].diet.evidence(recipe)["high_fat_evidence"]


def test_typed_side_dish_count_is_food_category_not_unknown_string(harness):
    harness[1].parsed = LLMParseResult(intent="ADD_CONSTRAINT", constraints=[
        {"type": "DISH_GROUP_COUNT", "operator": "SET", "value": {"group": "SIDE_DISH", "count": 1}},
    ], preferences=[{"type": "DISH_TYPE", "value": "NOODLE"}])
    result = harness[0].post("/v1/chat/completions", json={"userid": 13,
        "query": "我今晚有点想吃面，再帮我配个别太抢味的小菜。"}).json()["result"]
    assert result["status"] == "ok", result


def test_family_blueprint_has_real_vegetable_and_no_processed_ham(harness, source):
    from app.evaluation_api.policy import QualitativeDietPolicy
    from app.recommendation import RecommendationEligibilityPolicy
    harness[1].parsed = LLMParseResult(intent="INITIAL_PLAN", constraints=[
        {"type": "DISH_COUNT", "operator": "SET", "value": 5},
        {"type": "MENU_BLUEPRINT", "operator": "SET", "value": {"SOUP": 1, "NON_SOUP": 4}},
        {"type": "HEALTH_GOAL", "operator": "SET", "value": "BALANCED"},
        {"type": "CHOICE_GROUP", "operator": "ANY_OF", "value": ["降压", "补肾", "改善睡眠"]},
        {"type": "PARTICIPANT_CONSTRAINT", "value": {"label": "孩子", "exclude_tastes": ["辣"]}},
        {"type": "PARTICIPANT_CONSTRAINT", "value": {"label": "老人", "styles": ["SOFT_TEXTURE"]}},
    ], preferences=[{"type": "STYLE", "value": "HOME_STYLE"}, {"type": "STYLE", "value": "BALANCED"}])
    result = harness[0].post("/v1/chat/completions", json={"userid": 13,
        "query": "今晚做四菜一汤，孩子不吃辣，老人牙口不好"}).json()["result"]
    assert result["status"] == "ok", result
    recipes = [source[0].get(item["id"]) for item in result["recipes"]]
    policy = QualitativeDietPolicy()
    assert len(recipes) == 5
    assert sum(RecommendationEligibilityPolicy.is_soup(recipe) for recipe in recipes) == 1
    assert any("VEGETABLE" in policy.evidence(recipe)["categories"] for recipe in recipes)
    assert all(not policy.evidence(recipe)["salty_processed_evidence"] for recipe in recipes)


def test_mixed_member_tastes_can_replace_one_protected_dish(harness, source):
    from app.conversation.validation import SpicyConstraintEvaluator
    harness[1].parsed.planning = {"people_count": 2}
    first = send(harness, "两个人的晚餐").json()["result"]
    harness[1].parsed = LLMParseResult(intent="ADD_CONSTRAINT", constraints=[
        {"type": "PARTICIPANT_CONSTRAINT", "value": {"label": "甲", "include_tastes": ["辣"]}},
        {"type": "PARTICIPANT_CONSTRAINT", "value": {"label": "乙", "exclude_tastes": ["辣"]}},
    ])
    second = send(harness, "一个人想吃辣，一个人一点辣都不想碰", session_id=first["session_id"]).json()["result"]
    assert second["status"] == "ok", second
    flags = [SpicyConstraintEvaluator().evaluate(source[0].get(item["id"]))[0] for item in second["recipes"]]
    assert any(flags) and not all(flags)
