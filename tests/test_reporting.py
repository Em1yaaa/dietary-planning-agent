from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core import RecipeRepository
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
        "report_type": "MEMBER", "subject_id": member["id"],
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


def test_family_reports_scope_and_member_participation(tmp_path) -> None:
    client, product, repository, user_id, headers, other = _client(tmp_path)
    family = HouseholdHealthStore(product)
    home = family.create_household(user_id, "梧桐之家")
    elsewhere = family.create_household(user_id, "另一户家庭")
    people = [family.add_member(user_id, home["id"], {
        "display_name": name, "relationship": role, "member_type": "ADULT",
        "age": 45, "height_cm": 170, "weight_kg": 65, "allergies": [allergen], "goals": ["GENERAL_HEALTH"],
    }) for name, role, allergen in [("妈妈", "母亲", "花生"), ("爸爸", "父亲", "虾")]]
    ids = [person["id"] for person in people]
    recipe = repository.recipes[0]
    for participants in [ids, ids[:1]]:
        family.save_household_plan(user_id, home["id"], participants, "家庭餐", {"shared_dishes": [{"recipe_id": recipe.recipe_id}]})
    family.save_household_plan(user_id, elsewhere["id"], [], "另一份餐", {"shared_dishes": [{"recipe_id": recipe.recipe_id}]})
    payload = {"report_type": "HOUSEHOLD", "subject_id": home["id"]}
    created = client.post("/api/v1/nutrition-reports", headers=headers, json=payload)
    assert created.status_code == 201, created.text
    report = created.json()
    assert report["subject_name"] == home["name"]
    data = report["snapshot_data"]
    assert {m["profile"]["display_name"] for m in data["members"]} == {"妈妈", "爸爸"}
    assert len(data["score_history"]) == 30
    assert set(data["allergies"]) == {"花生", "虾"}
    assert data["structure"]["meal_count"] == 2
    assert data["meals"][0]["menu"][0]["name"] == recipe.name
    member = client.get(f"/api/v1/analytics/personal/{ids[1]}", headers=headers).json()
    assert member["structure"]["meal_count"] == 1
    assert member["score_history"] == next(m["score_history"] for m in data["members"] if m["id"] == ids[1])
    assert member["profile"]["bmi"] == 22.5
    assert client.post("/api/v1/nutrition-reports", headers=other, json=payload).status_code == 404
    assert client.get(f"/api/v1/analytics/households/{home['id']}", headers=other).status_code == 404
    assert client.get(f"/api/v1/nutrition-reports/{report['report_id']}", headers=other).status_code == 404
    assert client.post(f"/api/v1/nutrition-reports/{report['report_id']}/regenerate", headers=other).status_code == 404
    assert client.get("/api/v1/nutrition-reports", headers=other).json() == []
    for kind, subject in [("PERSONAL", ids[0]), ("MEMBER", "self")]:
        assert client.post("/api/v1/nutrition-reports", headers=headers,
                           json={"report_type": kind, "subject_id": subject}).status_code == 422
    family.add_member(user_id, home["id"], {"display_name":"新成员", "relationship":"其他", "age": 12})
    fresh = client.post(f"/api/v1/nutrition-reports/{report['report_id']}/regenerate", headers=headers).json()
    assert fresh["version"] == 2 and len(fresh["snapshot_data"]["members"]) == 3
    assert len(client.get(f"/api/v1/nutrition-reports/{report['report_id']}", headers=headers).json()["snapshot_data"]["members"]) == 2


def test_legacy_person_and_retired_report_history(tmp_path) -> None:
    from sqlalchemy.orm import Session
    from app.product.models import NutritionReportSnapshot

    client, product, _, user_id, headers, _ = _client(tmp_path)
    families = HouseholdHealthStore(product)
    home = families.create_household(user_id, "归档测试")
    person = families.add_member(user_id, home["id"], {"display_name":"长辈", "relationship":"祖父母"})
    with Session(product.engine) as session:
        session.add_all([
            NutritionReportSnapshot(id="old-person", user_id=user_id, report_type="PERSONAL", subject_id=person["id"],
                                    version=3, snapshot_data={"profile":{"display_name":"长辈"}}),
            NutritionReportSnapshot(id="retired", user_id=user_id, report_type="GROUP", subject_id="old-org",
                                    version=1, snapshot_data={"meals":[]}),
        ])
        session.commit()
    assert client.get("/api/v1/nutrition-reports", headers=headers, params={"report_type":"PERSONAL"}).json() == []
    history = client.get("/api/v1/nutrition-reports", headers=headers, params={"report_type":"MEMBER"}).json()
    assert len(history) == 1 and history[0]["report_type"] == "MEMBER" and history[0]["subject_name"] == "长辈"
    assert client.get("/api/v1/nutrition-reports/retired", headers=headers).status_code == 404
    assert client.get("/api/v1/nutrition-reports/retired/pdf", headers=headers).status_code == 404
    assert client.post("/api/v1/nutrition-reports/retired/regenerate", headers=headers).status_code == 404
    assert client.get("/api/v1/groups", headers=headers).status_code == 404
    regenerated = client.post("/api/v1/nutrition-reports/old-person/regenerate", headers=headers).json()
    assert regenerated["report_type"] == "MEMBER" and regenerated["version"] == 4


def test_parallel_versions_are_unique(tmp_path) -> None:
    _, product, _, user_id, _, _ = _client(tmp_path)
    from app.reporting.store import ReportingStore

    reports = ReportingStore(product)
    with ThreadPoolExecutor(max_workers=3) as pool:
        records = list(pool.map(lambda _: reports.create_snapshot(user_id, "PERSONAL", "self", "v2", {"profile": {}}), range(3)))
    assert {r["version"] for r in records} == {1, 2, 3}


def test_member_score_matches_existing_family_cards() -> None:
    from app.household_health.health_scores import health_history

    values = health_history("member-user01-grandpa", date(2026, 11, 28))
    assert len(values) == 30 and values[0]["date"] == "2026-10-30"
    assert values[-1] == {"date": "2026-11-28", "score": 78, "nutrition": 80, "exercise": 71,
                          "sleep": 73, "body": 80, "habits": 72, "coordination": 80, "chronic": 75, "growth": 75}


def test_report_pdf_download_uses_the_owned_snapshot(tmp_path) -> None:
    import pymupdf

    client, product, _, user_id, headers, other = _client(tmp_path)
    family = HouseholdHealthStore(product)
    home = family.create_household(user_id, "紫竹之家")
    member = family.add_member(user_id, home["id"], {"display_name": "悦悦", "relationship": "女儿", "age": 9})
    for kind, subject, name in [("PERSONAL", "self", "user01"), ("HOUSEHOLD", home["id"], "紫竹之家"),
                                ("MEMBER", member["id"], "悦悦")]:
        report = client.post("/api/v1/nutrition-reports", headers=headers,
                             json={"report_type": kind, "subject_id": subject}).json()
        path = f"/api/v1/nutrition-reports/{report['report_id']}/pdf"
        assert client.get(path, headers=other).status_code == 404
        response = client.get(path, headers=headers)
        assert response.status_code == 200 and response.headers["content-type"] == "application/pdf"
        assert response.headers["cache-control"] == "private, no-store"
        assert "attachment" in response.headers["content-disposition"]
        with pymupdf.open(stream=response.content, filetype="pdf") as doc:
            assert doc.page_count >= 1
            assert name in "".join(page.get_text() for page in doc)
