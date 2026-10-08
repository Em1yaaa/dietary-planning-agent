from __future__ import annotations

from datetime import date

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core import RecipeRepository
from app.core import AllergenValidator
from app.household_health.store import HouseholdHealthStore
from app.product.store import ProductStore
from app.reporting.analytics import DietaryStructureAnalyzer
from app.reporting.router import create_reporting_router


def _client(tmp_path):
    product = ProductStore(tmp_path / "reporting.db")
    product.seed_accounts(["1", "2"])
    repository = RecipeRepository.load()
    app = FastAPI()
    app.include_router(create_reporting_router(product, repository, {"1": {"健康需求": ["减脂"]}}))
    first = product.authenticate("user01", "demo-user-password")
    second = product.authenticate("user02", "demo-user-password")
    assert first and second
    headers = {"Authorization": f"Bearer {first['access_token']}"}
    other = {"Authorization": f"Bearer {second['access_token']}"}
    return TestClient(app), product, repository, first["user"]["id"], headers, other


def test_overview_requires_user_and_contains_no_estimated_energy(tmp_path) -> None:
    client, _, _, _, headers, _ = _client(tmp_path)
    assert client.get("/api/v1/analytics/overview").status_code == 401
    response = client.get("/api/v1/analytics/overview", headers=headers)
    assert response.status_code == 200
    data = response.json()
    assert data["structure"]["meal_count"] == 0
    assert data["structure"]["radar"] == []
    assert "不计算能量" in data["data_note"]
    assert data["profile"]["goals"] == ["减脂"]


def test_group_meal_snapshots_are_versioned_and_owner_scoped(tmp_path) -> None:
    client, _, repository, _, headers, other = _client(tmp_path)
    created = client.post("/api/v1/groups", headers=headers, json={
        "name": "测试学校", "group_type": "学校", "people_count": 30,
        "meal_types": ["早餐", "午餐", "晚餐"],
    })
    assert created.status_code == 201
    group_id = created.json()["id"]
    assert client.get(f"/api/v1/groups/{group_id}", headers=other).status_code == 404
    assert client.post("/api/v1/nutrition-reports", headers=headers, json={
        "report_type": "GROUP", "subject_id": group_id,
    }).status_code == 409
    recipe = repository.recipes[0]
    meal = client.put(f"/api/v1/groups/{group_id}/meals", headers=headers, json={
        "date": "2026-09-30", "meal_type": "午餐", "recipe_ids": [recipe.recipe_id],
    })
    assert meal.status_code == 200
    assert client.get(f"/api/v1/groups/{group_id}", headers=headers).json()["structure"]["meal_count"] == 1
    first = client.post("/api/v1/nutrition-reports", headers=headers, json={
        "report_type": "GROUP", "subject_id": group_id,
    })
    assert first.status_code == 201
    first_report = first.json()
    assert first_report["version"] == 1
    assert first_report["snapshot_data"]["structure"]["meal_count"] == 1
    meal_id = meal.json()["id"]
    replacement = repository.recipes[1]
    updated = client.put(f"/api/v1/groups/{group_id}/meals", headers=headers, json={
        "date": "2026-09-30", "meal_type": "午餐", "recipe_ids": [replacement.recipe_id],
    })
    assert updated.status_code == 200
    assert updated.json()["id"] == meal_id
    second = client.post(f"/api/v1/nutrition-reports/{first_report['report_id']}/regenerate", headers=headers)
    assert second.status_code == 201
    assert second.json()["version"] == 2
    assert second.json()["snapshot_data"]["meals"][0]["recipe_ids"] == [replacement.recipe_id]
    assert client.get(f"/api/v1/nutrition-reports/{first_report['report_id']}", headers=headers).json()[
        "snapshot_data"]["meals"][0]["recipe_ids"] == [recipe.recipe_id]
    assert client.get(f"/api/v1/nutrition-reports/{first_report['report_id']}", headers=other).status_code == 404
    assert client.delete(f"/api/v1/groups/{group_id}/meals/{meal_id}", headers=headers).status_code == 204
    assert client.post(f"/api/v1/nutrition-reports/{second.json()['report_id']}/regenerate",
                       headers=headers).status_code == 409


def test_plan_execution_is_persistent_and_cannot_cross_accounts(tmp_path) -> None:
    client, product, repository, user_id, headers, other = _client(tmp_path)
    recipe = repository.recipes[0]
    plan = product.save_plan(user_id, date(2026, 9, 30), 1, "测试计划", {}, [{
        "date": "2026-09-30", "meal_type": "早餐", "recipe_ids": [recipe.recipe_id],
        "menu": [{"name": recipe.name}], "nutrition": {},
    }])
    meal_id = plan["meals"][0]["id"]
    saved = client.post("/api/v1/plan-executions", headers=headers, json={
        "plan_id": plan["id"], "meal_id": meal_id, "status": "DONE", "feedback": "已按计划完成",
    })
    assert saved.status_code == 200
    assert saved.json()["status"] == "DONE"
    assert len(client.get("/api/v1/plan-executions", headers=headers).json()) == 1
    assert client.post("/api/v1/plan-executions", headers=other, json={
        "plan_id": plan["id"], "meal_id": meal_id, "status": "SKIPPED",
    }).status_code == 404
    personal = client.get("/api/v1/analytics/personal/self", headers=headers).json()
    assert personal["execution_summary"]["completed"] == 1
    assert personal["structure"]["meal_count"] == 1
    assert "kcal" not in str(personal["structure"])


def test_group_csv_import_rejects_unknown_recipe_and_bad_columns(tmp_path) -> None:
    client, _, repository, _, headers, _ = _client(tmp_path)
    group_id = client.post("/api/v1/groups", headers=headers, json={
        "name": "测试幼儿园", "group_type": "幼儿园", "people_count": 18,
    }).json()["id"]
    bad = client.post(f"/api/v1/groups/{group_id}/import-csv", headers=headers, json={"csv_text": "x,y\n1,2"})
    assert bad.status_code == 400
    unknown = client.post(f"/api/v1/groups/{group_id}/import-csv", headers=headers, json={
        "csv_text": "date,meal_type,recipes\n2026-09-30,午餐,不存在的菜",
    })
    assert unknown.status_code == 400
    valid = client.post(f"/api/v1/groups/{group_id}/import-csv", headers=headers, json={
        "csv_text": f"date,meal_type,recipes\n2026-09-30,午餐,{repository.recipes[0].recipe_id}",
    })
    assert valid.status_code == 200
    assert valid.json()["imported_meals"] == 1


def test_primary_food_groups_do_not_count_minor_ingredients_as_main_dish() -> None:
    repository = RecipeRepository.load()
    analyzer = DietaryStructureAnalyzer(repository)
    examples = {recipe.name: recipe for recipe in repository.recipes
                if recipe.name in {"清炒菜心", "咸肉蒸蛋", "五彩素粥"}}
    assert len(examples) == 3
    values = list(examples.values())
    structure = analyzer.summarize([{
        "date": "2026-09-30", "recipe_ids": [recipe.recipe_id for recipe in values],
    }])
    counts = {item["name"]: item["count"] for item in structure["role_counts"]}
    assert counts["主食"] == 1
    assert counts["蛋白类"] == 1
    assert counts["蔬菜"] == 1
    assert structure["meal_count"] == 1


def test_family_member_report_does_not_inherit_account_plan(tmp_path) -> None:
    client, product, repository, user_id, headers, other = _client(tmp_path)
    family = HouseholdHealthStore(product)
    household = family.create_household(user_id, "测试家庭")
    member = family.add_member(user_id, household["id"], {
        "display_name": "孩子", "relationship": "子女", "member_type": "CHILD",
        "diagnosed_conditions": [], "allergies": ["花生"], "dislikes": [],
        "preferences": [], "goals": ["GENERAL_HEALTH"],
    })
    assert member
    report = family.create_report(user_id, household["id"], member["id"], "体检.pdf", "test.pdf",
                                  "application/pdf", 128, None, None)
    assert report
    parsed = family.save_parsed_metrics(report["id"], [{
        "metric_code": "FPG", "metric_name": "空腹血糖", "raw_name": "FPG",
        "value_numeric": 6.2, "unit": "mmol/L", "reference_source": "REPORT",
        "abnormal_flag": "HIGH", "confidence": 0.9,
    }], "NEEDS_CONFIRMATION", "待确认")
    assert parsed["metrics"]
    family.confirm_metrics(user_id, report["id"], [{"metric_id": parsed["metrics"][0]["id"], "action": "CONFIRM"}])
    recipe = repository.recipes[0]
    product.save_plan(user_id, date(2026, 9, 30), 1, "本人早餐", {}, [{
        "date": "2026-09-30", "meal_type": "早餐", "recipe_ids": [recipe.recipe_id],
        "menu": [{"name": recipe.name}], "nutrition": {},
    }])
    self_data = client.get("/api/v1/analytics/personal/self", headers=headers).json()
    child = client.get(f"/api/v1/analytics/personal/{member['id']}", headers=headers)
    assert child.status_code == 200
    assert self_data["structure"]["meal_count"] == 1
    assert child.json()["structure"]["meal_count"] == 0
    assert child.json()["current_plan"] is None
    assert child.json()["profile"]["allergies"] == ["花生"]
    assert child.json()["metrics"][0]["value_numeric"] == 6.2
    assert child.json()["metrics"][0]["confirmed_by_user"] is True
    snapshot = client.post("/api/v1/nutrition-reports", headers=headers, json={
        "report_type": "PERSONAL", "subject_id": member["id"],
    })
    assert snapshot.status_code == 201
    assert snapshot.json()["snapshot_data"]["metrics"][0]["value_numeric"] == 6.2
    assert client.get(f"/api/v1/analytics/personal/{member['id']}", headers=other).status_code == 404


def test_three_day_personal_plan_produces_real_chart_and_stable_snapshot(tmp_path) -> None:
    client, product, repository, user_id, headers, _ = _client(tmp_path)
    examples = {recipe.name: recipe for recipe in repository.recipes
                if recipe.name in {"清炒菜心", "咸肉蒸蛋", "五彩素粥"}}
    assert len(examples) == 3
    recipe_ids = [recipe.recipe_id for recipe in examples.values()]
    plan = product.save_plan(user_id, date(2026, 9, 30), 3, "三日计划", {}, [
        {"date": f"2026-10-0{day}", "meal_type": "午餐", "recipe_ids": recipe_ids,
         "menu": [{"name": recipe.name} for recipe in examples.values()], "nutrition": {}}
        for day in range(1, 4)
    ])
    assert plan["days"] == 3
    personal = client.get("/api/v1/analytics/personal/self", headers=headers).json()
    assert personal["structure"]["meal_count"] == 3
    assert len(personal["structure"]["radar"]) == 3
    assert len(personal["structure"]["daily_trend"]) == 3
    created = client.post("/api/v1/nutrition-reports", headers=headers, json={
        "report_type": "PERSONAL", "subject_id": "self",
    })
    assert created.status_code == 201
    snapshot = created.json()
    assert snapshot["snapshot_data"]["structure"]["meal_count"] == 3
    product.save_plan(user_id, date(2026, 10, 4), 1, "新方案", {}, [{
        "date": "2026-10-04", "meal_type": "午餐", "recipe_ids": recipe_ids[:1],
        "menu": [{"name": next(iter(examples.values())).name}], "nutrition": {},
    }])
    persisted = client.get(f"/api/v1/nutrition-reports/{snapshot['report_id']}", headers=headers).json()
    assert persisted["snapshot_data"]["structure"]["meal_count"] == 3


def test_group_week_statistics_are_based_on_entered_recipes(tmp_path) -> None:
    client, _, repository, _, headers, _ = _client(tmp_path)
    group = client.post("/api/v1/groups", headers=headers, json={
        "name": "阳光幼儿园", "group_type": "幼儿园", "people_count": 120,
        "age_group": "3—6 岁", "meal_types": ["早餐", "早点", "午餐", "午点", "晚餐"],
    }).json()
    examples = {recipe.name: recipe for recipe in repository.recipes
                if recipe.name in {"清炒菜心", "咸肉蒸蛋", "五彩素粥"}}
    assert len(examples) == 3
    recipe_ids = [recipe.recipe_id for recipe in examples.values()]
    for day in range(1, 6):
        response = client.put(f"/api/v1/groups/{group['id']}/meals", headers=headers, json={
            "date": f"2026-10-0{day}", "meal_type": "午餐",
            "recipe_ids": recipe_ids if day == 1 else [recipe_ids[0]],
        })
        assert response.status_code == 200
    structure = client.get(f"/api/v1/groups/{group['id']}", headers=headers).json()["structure"]
    assert structure["meal_count"] == 5
    assert structure["dish_count"] == 7
    assert structure["repeat_rate"] == round(4 / 7, 4)
    assert structure["method_counts"]
    assert structure["ingredient_categories"]
    assert structure["protein_sources"]
    assert structure["daily_trend"] and len(structure["daily_trend"]) == 5
    assert structure["issues"]


def test_group_profile_can_be_edited_and_deleted_without_cross_account_access(tmp_path) -> None:
    client, _, repository, _, headers, other = _client(tmp_path)
    group = client.post("/api/v1/groups", headers=headers, json={
        "name": "原团体", "group_type": "学校", "people_count": 20,
        "meal_types": ["早餐", "午餐"],
    }).json()
    group_id = group["id"]
    update = {"name": "新团体", "group_type": "幼儿园", "people_count": 24,
              "age_group": "3—6 岁", "special_requirements": ["少盐", "无坚果"],
              "meal_types": ["早餐", "午餐", "午点"]}
    assert client.put(f"/api/v1/groups/{group_id}", headers=other, json=update).status_code == 404
    changed = client.put(f"/api/v1/groups/{group_id}", headers=headers, json=update)
    assert changed.status_code == 200
    assert changed.json()["name"] == "新团体"
    assert changed.json()["meal_types"] == ["早餐", "午餐", "午点"]
    recipe = repository.recipes[0]
    client.put(f"/api/v1/groups/{group_id}/meals", headers=headers, json={
        "date": "2026-10-01", "meal_type": "午点", "recipe_ids": [recipe.recipe_id],
    })
    assert client.put(f"/api/v1/groups/{group_id}", headers=headers,
                      json={**update, "meal_types": ["早餐", "午餐"]}).status_code == 409
    snapshot = client.post("/api/v1/nutrition-reports", headers=headers, json={
        "report_type": "GROUP", "subject_id": group_id,
    }).json()
    assert client.delete(f"/api/v1/groups/{group_id}", headers=other).status_code == 404
    assert client.delete(f"/api/v1/groups/{group_id}", headers=headers).status_code == 204
    assert client.get(f"/api/v1/groups/{group_id}", headers=headers).status_code == 404
    assert client.get(f"/api/v1/nutrition-reports/{snapshot['report_id']}", headers=headers).status_code == 200


def test_generated_group_meals_are_safe_editable_and_preserve_existing(tmp_path) -> None:
    client, _, repository, _, headers, other = _client(tmp_path)
    group_id = client.post("/api/v1/groups", headers=headers, json={
        "name": "测试机构", "group_type": "学校", "people_count": 60,
        "special_requirements": ["无坚果"], "meal_types": ["早餐", "午餐"],
    }).json()["id"]
    endpoint = f"/api/v1/groups/{group_id}/generate-meals"
    payload = {"start_date": "2026-10-01", "days": 3, "query": "清淡家常"}
    assert client.post(endpoint, headers=other, json=payload).status_code == 404
    generated = client.post(endpoint, headers=headers, json=payload)
    assert generated.status_code == 200, generated.text
    assert generated.json()["saved_meals"] == 6
    meals = generated.json()["group"]["meals"]
    assert len(meals) == 6
    for meal in meals:
        assert meal["source"] == "GENERATED"
        assert len(set(meal["recipe_ids"])) == len(meal["recipe_ids"])
        assert all(not AllergenValidator.validate(repository.get(recipe_id), ["坚果"])
                   for recipe_id in meal["recipe_ids"])
    original = meals[0]
    replacement = next(recipe for recipe in repository.recipes
                       if recipe.recipe_id not in original["recipe_ids"])
    edited = client.put(f"/api/v1/groups/{group_id}/meals/{original['id']}", headers=headers,
                        json={"date": original["date"], "meal_type": original["meal_type"],
                              "recipe_ids": [replacement.recipe_id]})
    assert edited.status_code == 200
    assert edited.json()["source"] == "MANUAL"
    assert edited.json()["recipe_ids"] == [replacement.recipe_id]
    assert client.put(f"/api/v1/groups/{group_id}/meals/{original['id']}", headers=other,
                      json={"date": original["date"], "meal_type": original["meal_type"],
                            "recipe_ids": [replacement.recipe_id]}).status_code == 404
    rerun = client.post(endpoint, headers=headers, json=payload)
    assert rerun.status_code == 200
    assert rerun.json()["saved_meals"] == 0
    assert rerun.json()["skipped_existing"] == 6
    assert client.get(f"/api/v1/groups/{group_id}", headers=headers).json()["meals"][0]["recipe_ids"] == [replacement.recipe_id]
