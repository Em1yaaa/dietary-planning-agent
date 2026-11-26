from __future__ import annotations

import os
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from app.api import app, profiles, repository, single_service
from app.product.services import MultiDayPlanner, RecipePresenter
from app.product.store import ProductStore
from app.rag import RAGDocument

client = TestClient(app)

# 这两个用例直接打真实产品库（TestClient(app) 在 import 时就绑定了 data/fotile_product.db），
# 所以口令必须跟随部署配置，不能写死；否则一改 .env 的初始口令，测试就会失败，
# 而失败后最常见的“修复”就是把库里的口令改回写死值。
USER_PASSWORD = os.getenv("USER_INITIAL_PASSWORD", "demo-user-password")
ADMIN_PASSWORD = os.getenv("ADMIN_INITIAL_PASSWORD", "demo-admin-password")


def _login(username: str, password: str) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_backend_enforces_user_and_admin_roles() -> None:
    user_headers = _login("user01", USER_PASSWORD)
    admin_headers = _login("admin", ADMIN_PASSWORD)
    assert client.get("/api/v1/me/profile", headers=user_headers).status_code == 200
    assert client.get("/api/v1/admin/dashboard", headers=user_headers).status_code == 403
    assert client.get("/api/v1/admin/dashboard", headers=admin_headers).status_code == 200
    assert client.get("/api/v1/users/2", headers=user_headers).status_code == 403
    assert client.post(
        "/v1/recommendations/single",
        headers=user_headers,
        json={"user_id": "2", "query": "清淡晚餐", "dish_count": 3},
    ).status_code == 403


def test_fridge_items_are_scoped_to_the_authenticated_account(tmp_path: Path) -> None:
    store = ProductStore(tmp_path / "product.db")
    store.seed_accounts(["1", "2"])
    first = store.add_fridge_item("user-1", {"ingredient_name": "番茄", "quantity": 2, "unit": "个"})
    assert [item["ingredient_name"] for item in store.list_fridge("user-1")] == ["番茄"]
    assert store.list_fridge("user-2") == []
    assert store.update_fridge_item("user-2", first["id"], {"quantity": 8}) is None
    assert not store.delete_fridge_item("user-2", first["id"])


def test_shopping_custom_item_stays_in_owners_list(tmp_path: Path) -> None:
    store = ProductStore(tmp_path / "product.db")
    store.seed_accounts(["1", "2"])
    shopping = store.create_shopping_list("user-1", "采购清单", [], None)
    updated = store.add_shopping_item(
        "user-1", shopping["id"], {"ingredient_name": "西兰花", "quantity_text": "1 颗"}
    )
    assert updated is not None
    assert updated["items"][0]["custom"] is True
    assert store.add_shopping_item("user-2", shopping["id"], {"ingredient_name": "牛奶"}) is None


def test_conversation_response_contains_contextual_next_turns() -> None:
    response = client.post(
        "/v1/conversations/product-suggestion-test/turns",
        json={"user_id": "1", "query": "给我安排一顿清淡晚饭", "dish_count": 3},
    )
    assert response.status_code == 200
    payload = response.json()
    assert 1 <= len(payload["suggestions"]) <= 4
    assert all(isinstance(value, str) and value for value in payload["suggestions"])
    assert all("kept" not in value.lower() for value in payload["suggestions"])


def test_three_day_plan_is_cross_meal_balanced_and_non_repeating(tmp_path: Path) -> None:
    store = ProductStore(tmp_path / "product-plan.db")
    planner = MultiDayPlanner(repository, single_service, RecipePresenter(repository, store))
    payload = planner.generate(profiles["1"], [], "家常清淡，营养均衡", 3, date(2026, 9, 16))
    assert len(payload["meals"]) == 9
    assert payload["strategy"]["batched_candidate_pools"] == 3
    assert payload["strategy"]["duplicate_recipe_count"] == 0
    assert all(meal["nutrition"]["balanced"] for meal in payload["meals"])
    assert all(meal["nutrition"]["numeric_nutrition"] is None for meal in payload["meals"])


def test_saved_plan_meals_are_always_returned_breakfast_lunch_dinner(tmp_path: Path) -> None:
    store = ProductStore(tmp_path / "ordered-plan.db")
    store.seed_accounts(["1"])
    meals = [
        {"date": "2026-09-17", "meal_type": "晚餐", "recipe_ids": [], "menu": [], "nutrition": {}},
        {"date": "2026-09-16", "meal_type": "午餐", "recipe_ids": [], "menu": [], "nutrition": {}},
        {"date": "2026-09-16", "meal_type": "晚餐", "recipe_ids": [], "menu": [], "nutrition": {}},
        {"date": "2026-09-17", "meal_type": "早餐", "recipe_ids": [], "menu": [], "nutrition": {}},
        {"date": "2026-09-16", "meal_type": "早餐", "recipe_ids": [], "menu": [], "nutrition": {}},
        {"date": "2026-09-17", "meal_type": "午餐", "recipe_ids": [], "menu": [], "nutrition": {}},
    ]

    plan = store.save_plan("user-1", date(2026, 9, 16), 2, "顺序测试", {}, meals)

    assert [(meal["date"], meal["meal_type"]) for meal in plan["meals"]] == [
        ("2026-09-16", "早餐"),
        ("2026-09-16", "午餐"),
        ("2026-09-16", "晚餐"),
        ("2026-09-17", "早餐"),
        ("2026-09-17", "午餐"),
        ("2026-09-17", "晚餐"),
    ]


def test_conversation_history_is_private_and_summarized(tmp_path: Path) -> None:
    store = ProductStore(tmp_path / "product-history.db")
    store.seed_accounts(["1", "2"])
    store.log_conversation("thread-a", "user-1", "安排今晚晚饭", "已经安排好了", "NEW_PLAN")
    store.log_conversation("thread-b", "user-2", "规划早餐", "已经安排好了", "NEW_PLAN")
    history = store.list_conversation_history("user-1")
    assert len(history) == 1
    assert history[0]["conversation_id"] == "thread-a"
    assert history[0]["title"] == "安排今晚晚饭"
    assert history[0]["turn_count"] == 1


def test_disabled_recipe_is_excluded_from_recommendation() -> None:
    result = single_service.recommend(profiles["1"], "家常晚餐", dish_count=3)
    disabled_id = result["menu"][0]["recipe_id"]
    single_service.disabled_recipe_ids.add(disabled_id)
    try:
        next_result = single_service.recommend(profiles["1"], "家常晚餐", dish_count=8)
        assert disabled_id not in {item["recipe_id"] for item in next_result["menu"]}
    finally:
        single_service.disabled_recipe_ids.discard(disabled_id)


def test_rag_document_contains_structured_semantic_fields() -> None:
    recipe = repository.recipes[0]
    document = RAGDocument.from_recipe(recipe)
    assert "餐次：" in document
    assert "口味：" in document
    assert "健康：" in document
    assert "适用人群：" in document
