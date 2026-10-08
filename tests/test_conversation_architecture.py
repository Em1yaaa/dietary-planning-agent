from fastapi.testclient import TestClient

from app.api import app
from app.conversation.intent import ConversationIntentParser, IntentAction, TargetScope


def test_golden_intents() -> None:
    cases = json.loads((Path(__file__).parent / "golden" / "conversation_intents.json").read_text(encoding="utf-8"))
    parser = ConversationIntentParser()
    for case in cases:
        intent = parser.parse(case["message"], [], True)
        assert intent.action.value == case["expected_action"], case["message"]
        assert intent.target_scope and intent.target_scope.value == case["expected_scope"], case["message"]
        if "replace_count" in case:
            assert intent.replace_count == case["replace_count"]


def test_intent_scope_and_latest_semantics() -> None:
    parser = ConversationIntentParser()
    intent = parser.parse("换一道辣的菜", [], True)
    assert intent.action == IntentAction.REPLACE_ONE
    assert intent.target_scope == TargetScope.ONE_DISH
    assert intent.replace_count == 1
    assert parser.parse("全部换辣的", [], True).action == IntentAction.REPLAN_ALL
    assert parser.parse("不想吃虾", [], True).action == IntentAction.EXCLUDE_INGREDIENT


def test_shrimp_exclusion_and_one_spicy_replacement_api() -> None:
    client = TestClient(app)
    payload = {"user_id": "13", "dish_count": 3}
    path = "/v1/conversations/architecture-shrimp/turns"
    first = client.post(path, json={**payload, "query": "想吃虾"}).json()
    second = client.post(path, json={**payload, "query": "不想吃虾"}).json()
    assert "虾" not in second["state_after"]["desired_ingredients"]
    assert "虾" in second["state_after"]["excluded_ingredients"]
    assert all(all("虾" not in x for x in dish["ingredients"]) for dish in second["current_menu"])
    shrimp_old = sum(any("虾" in x for x in dish["ingredients"]) for dish in first["current_menu"])
    assert second["plan_diff"]["changed_count"] == shrimp_old

    spicy_path = "/v1/conversations/architecture-spicy/turns"
    old = client.post(spicy_path, json={**payload, "query": "帮我推荐晚餐"}).json()
    new = client.post(spicy_path, json={**payload, "query": "换一道辣的菜"}).json()
    assert len(new["current_menu"]) == 3
    assert new["plan_diff"]["changed_count"] == 1
    assert len({x["recipe_id"] for x in old["current_menu"]} & {x["recipe_id"] for x in new["current_menu"]}) == 2
    added = set(new["plan_diff"]["added"])
    assert any(x["recipe_id"] in added and "辣" in str(x["tags"]) for x in new["current_menu"])


def test_official_case_19_and_20_state_retention() -> None:
    client = TestClient(app)
    payload = {"user_id": "13", "dish_count": 3}
    case19 = "/v1/conversations/official-case-19/turns"
    for message in ("帮我安排一顿晚饭。", "最近没什么精神，有没有补气血的", "家常一点。"):
        result19 = client.post(case19, json={**payload, "query": message}).json()
    state19 = result19["state_after"]
    assert state19["meal_type"] == "晚餐"
    assert "补气血" in state19["health_goals"]
    assert "HOME_STYLE" in state19["style_preferences"]

    case20 = "/v1/conversations/official-case-20/turns"
    messages = ("给我想一顿两个人的晚饭。", "一个人想吃辣，一个人一点辣都不想碰。",
                "最好大部分食材能共用，我不想分开做两套，主菜可以考虑鱼或者鸡翅。",
                "然后整体别超过45分钟，太麻烦的不行。")
    for message in messages:
        result20 = client.post(case20, json={**payload, "query": message}).json()
    state20 = result20["state_after"]
    assert state20["people_count"] == 2
    assert set(state20["member_constraints"]) == {"MEMBER_SPICY", "MEMBER_NO_SPICY"}
    assert "SHARED_INGREDIENTS" in state20["style_preferences"]
    assert state20["desired_ingredients"] == []
    assert {
        "type": "INGREDIENT",
        "operator": "ANY_OF",
        "values": ["鱼", "鸡翅"],
    } in state20["choice_groups"]
    assert state20["time_limit"] == 45
    assert "LOW_COMPLEXITY" in state20["style_preferences"]
import json
from pathlib import Path
