from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core import RecipeRepository, load_profiles
from app.product.router import create_product_router
from app.product.store import ProductStore
from app.recommendation import SingleMealRecommendationService


def _auth(client: TestClient, username: str, password: str) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_complete_user_and_admin_product_flow(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("APP_DATABASE_PATH", str(tmp_path / "product.db"))
    monkeypatch.setenv("RAG_INDEX_DIR", str(tmp_path / "indexes"))
    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", "AcceptanceAdmin2026!")
    monkeypatch.setenv("USER_INITIAL_PASSWORD", "AcceptanceUser2026!")
    repository = RecipeRepository.load()
    profiles = {str(item["id"]): item for item in load_profiles()}
    store = ProductStore(tmp_path / "product.db")
    store.seed_accounts(profiles)
    single = SingleMealRecommendationService(repository)
    product_app = FastAPI()
    product_app.include_router(
        create_product_router(store, repository, single, profiles)
    )
    client = TestClient(product_app)
    user = _auth(client, "user01", "AcceptanceUser2026!")
    admin = _auth(client, "admin", "AcceptanceAdmin2026!")

    # Re-running a benchmark consumes external model calls; exercise its authorization
    # without issuing any calls or replacing the machine's actual report.
    with monkeypatch.context() as isolated:
        isolated.setattr("app.product.router.REPORTS", tmp_path)
        isolated.setattr("evaluation.harness.run.main", lambda: {"status": "completed"})
        for method, endpoint in (("GET", "/api/v1/evaluation/latest"), ("POST", "/api/v1/evaluation/run")):
            assert client.request(method, endpoint).status_code == 401
            assert client.request(method, endpoint, headers=user).status_code == 403
        assert client.get("/api/v1/evaluation/latest", headers=admin).json() == {"status": "not_run"}
        assert client.post("/api/v1/evaluation/run", headers=admin).json() == {"status": "completed"}
        (tmp_path / "latest.json").write_text("{}", encoding="utf-8")
        public = {"generated_at": "2026-11-30", "summary": {"ordinary": {"menus": 50}},
                  "recipe_count": 2000, "complete_recipes": 53}
        (tmp_path / "nutrition_acceptance.json").write_text(json.dumps({
            **public, "records": [{"profile_id": "private-profile"}], "family": {"estimate": "private-intake"}
        }), encoding="utf-8")
        assert client.get("/api/v1/evaluation/latest", headers=admin).json()["nutrition_acceptance"] == public

    assert client.get("/api/v1/me/home", headers=user).status_code == 200
    assert client.get("/api/v1/me/profile", headers=user).json()["id"] == 1
    fridge = client.post(
        "/api/v1/fridge", headers=user,
        json={"ingredient_name": "番茄", "quantity": 2, "unit": "个"},
    )
    assert fridge.status_code == 201
    item_id = fridge.json()["id"]
    assert client.patch(
        f"/api/v1/fridge/{item_id}", headers=user, json={"quantity": 3}
    ).json()["quantity"] == 3

    recipe_id = repository.recipes[0].recipe_id
    detail = client.get(f"/api/v1/recipes/{recipe_id}/detail", headers=user)
    assert detail.status_code == 200
    assert "ingredient_readiness" in detail.json()
    assert client.post(f"/api/v1/recipes/{recipe_id}/favorite", headers=user).json()["favorite"]
    assert client.get("/api/v1/me/favorites", headers=user).json()[0]["recipe_id"] == recipe_id

    plan = client.post(
        "/api/v1/plans", headers=user,
        json={"days": 3, "start_date": "2026-09-16", "query": "家常清淡，营养均衡"},
    )
    assert plan.status_code == 201
    plan_data = plan.json()
    assert len(plan_data["meals"]) == 9
    assert plan_data["strategy"]["duplicate_recipe_count"] == 0
    assert client.post(f"/api/v1/plans/{plan_data['id']}/copy", headers=user).status_code == 201
    assert client.post(f"/api/v1/plans/{plan_data['id']}/regenerate", headers=user).status_code == 201

    shopping = client.post(
        "/api/v1/shopping-list", headers=user,
        json={"plan_id": plan_data["id"], "title": "三日采购清单"},
    )
    assert shopping.status_code == 201
    shopping_data = shopping.json()
    assert shopping_data["items"]
    shopping_item = shopping_data["items"][0]
    assert client.patch(
        f"/api/v1/shopping-list/{shopping_data['id']}/items/{shopping_item['id']}",
        headers=user, json={"checked": True},
    ).status_code == 200
    assert client.delete(f"/api/v1/plans/{plan_data['id']}", headers=user).status_code == 200
    assert client.get(f"/api/v1/plans/{plan_data['id']}", headers=user).status_code == 404
    retained_shopping = client.get(
        f"/api/v1/shopping-list/{shopping_data['id']}", headers=user
    )
    assert retained_shopping.status_code == 200
    assert retained_shopping.json()["plan_id"] is None
    assert client.delete(
        f"/api/v1/shopping-list/{shopping_data['id']}", headers=user
    ).status_code == 200
    assert client.get(
        f"/api/v1/shopping-list/{shopping_data['id']}", headers=user
    ).status_code == 404
    assert client.get("/api/v1/admin/dashboard", headers=user).status_code == 403

    dashboard = client.get("/api/v1/admin/dashboard", headers=admin)
    assert dashboard.status_code == 200
    assert dashboard.json()["users_total"] == 51
    accounts = client.get("/api/v1/admin/users", params={"q": "user01"}, headers=admin).json()["items"]
    assert len(accounts) == 1 and "profile_id" not in accounts[0]
    account_url = f"/api/v1/admin/users/{accounts[0]['id']}"
    assert client.patch(account_url, headers=admin, json={"profile_id": "2"}).status_code == 422
    assert client.patch(account_url, headers=admin, json={"role": "ADMIN"}).status_code == 422
    assert client.post("/api/v1/admin/users", headers=admin, json={
        "username": "extra-test", "password": "long-password", "profile_id": "1",
    }).status_code == 422
    assert client.post(f"{account_url}/reset-password", headers=admin, json={
        "new_password": "long-password",
    }).status_code == 403
    assert client.get("/api/v1/me/home", headers=admin).status_code == 403
    assert client.get("/api/v1/me/profile", headers=admin).status_code == 403
    recipe_info = client.get(f"/api/v1/recipes/{recipe_id}/detail", headers=admin)
    assert recipe_info.status_code == 200 and recipe_info.json()["name"]
    assert not {"ingredient_readiness", "recommendation_reason", "favorite"} & recipe_info.json().keys()
    for path in ("profiles", "appliances", "conversations/test/trace"):
        assert client.get(f"/api/v1/admin/{path}", headers=admin).status_code == 404
    assert client.patch(
        f"/api/v1/admin/recipes/{recipe_id}", headers=admin, json={"active": False}
    ).status_code == 200
    assert recipe_id in single.disabled_recipe_ids
    assert client.patch(
        f"/api/v1/admin/recipes/{recipe_id}", headers=admin, json={"active": True}
    ).status_code == 200

    refreshed = client.post("/api/v1/admin/vector-index/refresh", headers=admin)
    assert refreshed.status_code == 200
    assert refreshed.json()["documents"] > 0
    assert client.post("/api/v1/admin/knowledge-graph/sync", headers=admin).status_code == 404
    store.log_admin_action("admin-1", "UPDATE_PROFILE", "profile", "private-id", {"private": "record"})
    logs = client.get("/api/v1/admin/logs", headers=admin)
    assert logs.status_code == 200
    entries = logs.json()["items"]
    assert any(entry["action"] == "REFRESH_VECTOR_INDEX" for entry in entries)
    assert all("detail" not in entry for entry in entries)
    assert next(entry for entry in entries if entry["action"] == "UPDATE_PROFILE")["target_id"] is None

    assert client.delete(f"/api/v1/fridge/{item_id}", headers=user).status_code == 200
