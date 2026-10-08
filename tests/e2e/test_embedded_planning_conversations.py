from fastapi.testclient import TestClient

from app.api import app, conversation_service, group_conversation_service, repository
from app.conversation import ConversationState
from app.llm import LLMParseResult, LLMProvider, LocalRuleFallbackProvider


def test_single_and_group_planning_use_isolated_conversation_stores(monkeypatch) -> None:
    monkeypatch.setattr(conversation_service, "semantic_provider", LocalRuleFallbackProvider())
    monkeypatch.setattr(group_conversation_service, "semantic_provider", LocalRuleFallbackProvider())
    client = TestClient(app)
    shared_id = "embedded-isolation"

    single = client.post(f"/v1/conversations/{shared_id}/turns", json={
        "user_id": "13", "query": "安排一顿家常晚饭", "dish_count": 3,
    })
    group = client.post(f"/v1/group-conversations/{shared_id}/turns", json={
        "participant_count": 6, "query": "六人家常宴请，主菜考虑鱼", "dish_count": 6,
    })

    assert single.status_code == 200
    assert group.status_code == 200
    assert conversation_service.store.get(shared_id).people_count is None
    assert group_conversation_service.store.get(shared_id).people_count == 6
    assert group.json()["planning_mode"] == "GROUP_QUERY_ONLY_CONVERSATION"
    assert group.json()["participant_count"] == 6


def test_group_conversation_keeps_context_and_reports_table_balance(monkeypatch) -> None:
    monkeypatch.setattr(group_conversation_service, "semantic_provider", LocalRuleFallbackProvider())
    client = TestClient(app)
    path = "/v1/group-conversations/embedded-group-multiturn/turns"
    messages = [
        "给我想一顿两个人的晚饭。",
        "一个人想吃辣，一个人一点辣都不想碰。",
        "最好大部分食材能共用，主菜可以考虑鱼或者鸡翅。",
        "然后整体别超过45分钟，太麻烦的不行。",
    ]
    previous_menu: list[str] = []
    for message in messages:
        response = client.post(path, json={
            "participant_count": 2, "query": message, "dish_count": 4,
        })
        assert response.status_code == 200
        data = response.json()
        assert data["current_menu"]
        assert data["menu_version"] >= 1
        if previous_menu:
            kept = data["plan_diff"]["kept"]
            assert len(kept) + len(data["plan_diff"]["removed"]) == len(previous_menu)
        previous_menu = [item["recipe_id"] for item in data["current_menu"]]

    state = data["state_after"]
    assert state["people_count"] == 2
    assert set(state["member_constraints"]) == {"MEMBER_SPICY", "MEMBER_NO_SPICY"}
    assert "SHARED_INGREDIENTS" in state["style_preferences"]
    assert state["max_total_time_minutes"] == 45
    assert data["group_analysis"]["dish_balance"]["cooking_method_diversity"] >= 1
    balance = data["group_analysis"]["dish_balance"]
    assert balance["meat_dish_count"] + balance["vegetarian_dish_count"] == len(data["current_menu"])
    assert balance["vegetarian_dish_count"] >= 1
    reuse = data["group_analysis"]["ingredient_reuse"]
    assert reuse["requested"] is True
    assert reuse["coverage"] >= 0.60
    assert len(data["group_analysis"]["nutrition_by_participant"]) == 2
    assert data["group_analysis"]["nutrition_confidence"] == 0.0


def test_group_balance_classifies_each_dish_once_with_auditable_evidence() -> None:
    source_rows = {948, 1179, 1438, 956, 629, 995, 832}
    menu = [recipe for recipe in repository.recipes if recipe.source_row in source_rows]

    balance = group_conversation_service._group_analysis(
        menu, 7, ConversationState("balance-regression")
    )["dish_balance"]

    assert len(menu) == 7
    assert balance["meat_vegetable_ratio"] == "7:0"
    assert balance["meat_dish_count"] + balance["vegetarian_dish_count"] == len(menu)
    assert balance["hot_cold_ratio"] == "7:0"
    assert balance["hot_dish_count"] + balance["cold_dish_count"] + balance["temperature_unknown_count"] == len(menu)
    assert set(balance["cooking_methods"]) == {"炒", "烤", "焖", "煎", "煮", "蒸"}
    assert balance["cooking_method_diversity"] == 6
    assert all(item["category"] == "MEAT" and item["evidence"] for item in balance["dish_classification"])

    beef_roll = next(recipe for recipe in repository.recipes if recipe.name == "酱爆牛肉卷")
    shredded_salad = next(recipe for recipe in repository.recipes if recipe.name == "凉拌三丝")
    assert group_conversation_service._animal_ingredient_evidence(beef_roll)
    assert group_conversation_service._animal_ingredient_evidence(shredded_salad) == []


def test_group_planning_calls_model_semantics_and_reply_on_every_turn(monkeypatch) -> None:
    class TrackingProvider(LLMProvider):
        def __init__(self) -> None:
            self.parse_calls = 0
            self.reply_calls = 0

        def structured_parse(self, message: str):
            return self.parse_turn(message, {})

        def parse_turn(self, message: str, context: dict):
            self.parse_calls += 1
            return LLMParseResult(intent="ADD_CONSTRAINT", target_scope="MENU"), {
                "llm_ttft_ms": 10.0, "llm_total_ms": 20.0,
            }

        def generate_reply(self, context: dict):
            self.reply_calls += 1
            return "已经结合前文要求检查并更新当前宴请菜单。", {
                "llm_ttft_ms": 8.0, "llm_total_ms": 15.0,
            }

    provider = TrackingProvider()
    monkeypatch.setattr(group_conversation_service, "semantic_provider", provider)
    client = TestClient(app)
    path = "/v1/group-conversations/embedded-group-live/turns"
    for query in ("安排六人晚饭", "家常一点"):
        response = client.post(path, json={
            "participant_count": 6, "query": query, "dish_count": 6,
        })
        assert response.status_code == 200
        assert response.json()["llm_used"] is True
        assert response.json()["semantic_parser_provider"] == "TRACKING"
        assert response.json()["response_generator_provider"] == "TRACKING"

    assert provider.parse_calls == 2
    assert provider.reply_calls == 2
