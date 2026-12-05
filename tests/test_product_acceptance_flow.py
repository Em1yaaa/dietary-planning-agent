from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core import Recipe, RecipeRepository, load_profiles
from app.product.router import create_product_router
from app.product.store import ProductStore
from app.recommendation import GroupMealRecommendationService, SingleMealRecommendationService


class FakeKnowledgeGraph:
    configured = True

    def __init__(self) -> None:
        self.recipe_ids: list[str] = []
        self.profile_ids: list[str] = []

    def status(self) -> dict[str, Any]:
        return {"connected": True, "nodes": len(self.recipe_ids) + len(self.profile_ids)}

    def sync(self) -> dict[str, Any]:
        return {"status": "synced", "recipes": len(self.recipe_ids)}

    def sync_recipe(self, recipe: Recipe) -> dict[str, Any]:
        self.recipe_ids.append(recipe.recipe_id)
        return {"status": "synced", "recipe_id": recipe.recipe_id}

    def sync_profile(self, profile: dict[str, Any]) -> dict[str, Any]:
        self.profile_ids.append(str(profile["id"]))
        return {"status": "synced", "profile_id": str(profile["id"])}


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
    group = GroupMealRecommendationService(repository)
    graph = FakeKnowledgeGraph()
    product_app = FastAPI()
    product_app.include_router(
        create_product_router(store, repository, single, profiles, graph, group)  # type: ignore[arg-type]
    )
    client = TestClient(product_app)
    user = _auth(client, "user01", "AcceptanceUser2026!")
    admin = _auth(client, "admin", "AcceptanceAdmin2026!")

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
    assert client.get("/api/v1/admin/users", headers=admin).status_code == 200
    assert client.patch(
        f"/api/v1/admin/recipes/{recipe_id}", headers=admin, json={"active": False}
    ).status_code == 200
    assert recipe_id in single.disabled_recipe_ids
    assert client.patch(
        f"/api/v1/admin/recipes/{recipe_id}", headers=admin, json={"active": True}
    ).status_code == 200

    imported_name = "验收时蔬豆腐饭"
    imported = client.post(
        "/api/v1/admin/imports", headers=admin,
        json={
            "filename": "acceptance.json",
            "content": json.dumps({
                "名称": imported_name,
                "食材清单": "豆腐、青菜、米饭",
                "烹饪步骤": "1. 青菜炒熟；2. 豆腐蒸熟；3. 配米饭食用",
                "标签": "晚餐、家常、清淡",
            }, ensure_ascii=False),
        },
    )
    assert imported.status_code == 201
    batch = client.get(f"/api/v1/admin/imports/{imported.json()['id']}", headers=admin).json()
    review = client.post(
        f"/api/v1/admin/import-items/{batch['items'][0]['id']}/review",
        headers=admin, json={"status": "APPROVED"},
    )
    assert review.status_code == 200
    search = client.get(
        f"/api/v1/admin/recipes?q={imported_name}", headers=admin
    ).json()
    assert search["total"] == 1
    assert graph.recipe_ids
    assert client.post("/api/v1/admin/vector-index/refresh", headers=admin).status_code == 200
    assert client.post("/api/v1/admin/knowledge-graph/sync", headers=admin).status_code == 200
    assert client.get("/api/v1/admin/logs", headers=admin).status_code == 200

    assert client.delete(f"/api/v1/fridge/{item_id}", headers=user).status_code == 200
