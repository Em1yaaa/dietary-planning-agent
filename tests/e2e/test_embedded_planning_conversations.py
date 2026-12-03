import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import household_conversation_service, repository, single_service
from app.conversation import ConversationState
from app.household_health.router import create_household_health_router
from app.llm import LLMParseResult, LLMProvider, LocalRuleFallbackProvider
from app.product.store import ProductStore


@pytest.fixture
def family_session(tmp_path, monkeypatch):
    monkeypatch.setenv("USER_INITIAL_PASSWORD", "test-family-planning")
    monkeypatch.setattr(household_conversation_service, "semantic_provider", LocalRuleFallbackProvider())
    monkeypatch.setattr(household_conversation_service, "require_llm", False)
    store = ProductStore(tmp_path / "family.db")
    store.seed_accounts(["1", "2"])
    app = FastAPI()
    app.include_router(create_household_health_router(store, repository, single_service, household_conversation_service))
    client = TestClient(app)
    session = store.authenticate("user01", "test-family-planning")
    client.headers["Authorization"] = "Bearer " + session["access_token"]
    household = client.get("/api/v1/households").json()[0]
    members = client.get("/api/v1/households/" + household["id"]).json()["members"]
    payload = {"household_id": household["id"], "participant_ids": [m["id"] for m in members[:2]], "dish_count": 4}
    return client, payload, store


def test_family_dialogue_saves_one_meal_across_updates_and_retries(family_session):
    from app.product.models import HouseholdMealPlan
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    client, payload, store = family_session
    path = "/api/v1/household-conversations/family-dinner/turns"
    message = {**payload, "message": "今晚给我们俩安排四道清淡家常菜", "client_message_id": "first"}
    first = client.post(path, json=message)
    assert first.status_code == 200, first.text
    result = first.json()
    assert result["current_menu"] and result["plan_id"]
    assert result["planning_mode"] == "HOUSEHOLD_SHARED_MEAL"
    assert {p["id"] for p in result["participants"]} == set(payload["participant_ids"])
    second = client.post(path, json={**payload, "message": "换掉第一道菜，剩下的保留", "client_message_id": "second"})
    assert second.status_code == 200 and second.json()["current_menu"]
    assert client.post(path, json=message).status_code == 200
    with Session(store.engine) as db:
        rows = db.scalars(select(HouseholdMealPlan)).all()
        assert len(rows) == 1
        assert rows[0].id == result["plan_id"]
        assert rows[0].shared_recipe_ids == [r["recipe_id"] for r in second.json()["current_menu"]]
    other = store.authenticate("user02", "test-family-planning")
    client.headers["Authorization"] = "Bearer " + other["access_token"]
    assert client.post(path, json=message).status_code == 404


def test_family_balance_classifies_each_dish_once_with_auditable_evidence() -> None:
    source_rows = {948, 1179, 1438, 956, 629, 995, 832}
    menu = [recipe for recipe in repository.recipes if recipe.source_row in source_rows]

    balance = household_conversation_service._meal_analysis(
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
    assert household_conversation_service._animal_ingredient_evidence(beef_roll)
    assert household_conversation_service._animal_ingredient_evidence(shredded_salad) == []


def test_family_planning_calls_model_each_turn(family_session, monkeypatch):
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
            return "已经结合前文要求检查并更新当前家庭菜单。", {
                "llm_ttft_ms": 8.0, "llm_total_ms": 15.0,
            }

    client, payload, _ = family_session
    provider = TrackingProvider()
    monkeypatch.setattr(household_conversation_service, "semantic_provider", provider)
    monkeypatch.setattr(household_conversation_service, "generate_model_reply", True)
    for message in ("安排两个人的家庭晚饭", "清淡一点"):
        response = client.post("/api/v1/household-conversations/family-model/turns", json={**payload, "message": message})
        assert response.status_code == 200 and response.json()["llm_used"]
        assert response.json()["semantic_parser_provider"] == "TRACKING"
        assert response.json()["response_generator_provider"] == "TRACKING"
    assert provider.parse_calls == provider.reply_calls == 2
