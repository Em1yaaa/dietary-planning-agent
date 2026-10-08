from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core import RecipeRepository
from app.household_health.router import create_household_health_router
from app.household_health.services import GenericHealthReportAdapter, HouseholdHealthAggregator
from app.household_health.store import HouseholdHealthStore
from app.product.store import ProductStore
from app.recommendation import SingleMealRecommendationService


def test_generic_report_parser_keeps_report_reference_and_never_diagnoses() -> None:
    metrics = GenericHealthReportAdapter().parse(
        "空腹血糖 FPG 6.3 mmol/L 参考范围 3.9-6.1 ↑\n"
        "尿酸 UA 420 umol/L 208-428\n"
        "本报告建议结合临床"
    )
    assert [item["metric_code"] for item in metrics] == ["FPG", "UA"]
    glucose = metrics[0]
    assert glucose["value_numeric"] == 6.3
    assert glucose["reference_low"] == 3.9
    assert glucose["reference_high"] == 6.1
    assert glucose["reference_source"] == "REPORT"
    assert glucose["abnormal_flag"] == "HIGH"
    assert "diagnosis" not in glucose
    assert all(not item["confirmed_by_user"] for item in metrics)


def test_household_aggregator_preserves_allergen_and_resolves_taste_conflict() -> None:
    result = HouseholdHealthAggregator().aggregate([
        {"id": "father", "display_name": "爸爸", "allergies": ["花生"], "preferences": ["喜欢辣"],
         "dislikes": [], "goals": ["GLUCOSE_CONTROL"]},
        {"id": "child", "display_name": "孩子", "allergies": [], "preferences": [],
         "dislikes": ["不吃辣"], "goals": ["CHILD_GROWTH"]},
    ])
    assert result["common_constraints"]["excluded_ingredients"] == ["花生"]
    assert result["conflicts"][0]["type"] == "TASTE_CONFLICT"
    assert "共享菜保持不辣" in result["conflicts"][0]["resolution"]


def test_household_api_enforces_ownership(tmp_path) -> None:
    product_store = ProductStore(tmp_path / "product.db")
    product_store.seed_accounts(["1", "2"])
    repository = RecipeRepository.load()
    app = FastAPI()
    app.include_router(create_household_health_router(
        product_store, repository, SingleMealRecommendationService(repository),
    ))
    client = TestClient(app)

    login_1 = client.post("/api/v1/auth/login", json={"username": "user01", "password": "demo-user-password"})
    # The isolated app only mounts the household router, so authenticate directly through the store.
    session_1 = product_store.authenticate("user01", "demo-user-password")
    session_2 = product_store.authenticate("user02", "demo-user-password")
    assert login_1.status_code == 404
    assert session_1 and session_2
    headers_1 = {"Authorization": f"Bearer {session_1['access_token']}"}
    headers_2 = {"Authorization": f"Bearer {session_2['access_token']}"}

    created = client.post("/api/v1/households", headers=headers_1, json={"name": "测试家庭"})
    assert created.status_code == 201
    household_id = created.json()["id"]
    member = client.post(
        f"/api/v1/households/{household_id}/members", headers=headers_1,
        json={"display_name": "妈妈", "relationship": "母亲", "age": 58, "goals": ["SALT_CONTROL"]},
    )
    assert member.status_code == 201
    assert member.json()["diagnosed_conditions"] == []
    assert client.get(f"/api/v1/households/{household_id}", headers=headers_1).status_code == 200
    assert client.get(f"/api/v1/households/{household_id}", headers=headers_2).status_code == 404


def test_kitchen_is_advice_only(tmp_path) -> None:
    product_store = ProductStore(tmp_path / "product.db")
    product_store.seed_accounts(["1"])
    repository = RecipeRepository.load()
    app = FastAPI()
    app.include_router(create_household_health_router(
        product_store, repository, SingleMealRecommendationService(repository),
    ))
    client = TestClient(app)
    session = product_store.authenticate("user01", "demo-user-password")
    assert session
    headers = {"Authorization": f"Bearer {session['access_token']}"}
    household = client.post("/api/v1/households", headers=headers, json={"name": "厨房家庭"}).json()
    appliance = client.post(
        f"/api/v1/households/{household['id']}/appliances", headers=headers,
        json={"brand": "方太", "category": "STEAMER", "display_name": "方太蒸箱"},
    )
    assert appliance.status_code == 201
    assert appliance.json()["control_mode"] == "ADVICE_ONLY"


def test_report_delete_removes_derived_data_and_enforces_owner(tmp_path) -> None:
    product_store = ProductStore(tmp_path / "product.db")
    product_store.seed_accounts(["1", "2"])
    session_1 = product_store.authenticate("user01", "demo-user-password")
    session_2 = product_store.authenticate("user02", "demo-user-password")
    assert session_1 and session_2
    user_1 = session_1["user"]["id"]
    user_2 = session_2["user"]["id"]
    store = HouseholdHealthStore(product_store)
    household = store.create_household(user_1, "隐私测试家庭")
    member = store.add_member(user_1, household["id"], {
        "display_name": "本人", "relationship": "本人", "member_type": "ADULT",
        "diagnosed_conditions": [], "allergies": [], "dislikes": [], "preferences": [],
        "goals": ["GENERAL_HEALTH"],
    })
    assert member
    report = store.create_report(
        user_1, household["id"], member["id"], "体检.pdf", "private.pdf",
        "application/pdf", 128, None, None,
    )
    assert report
    store.save_parsed_metrics(report["id"], [{
        "metric_code": "FPG", "metric_name": "空腹血糖", "raw_name": "FPG",
        "value_numeric": 6.2, "unit": "mmol/L", "reference_source": "REPORT",
        "abnormal_flag": "HIGH", "confidence": 0.9,
    }], "NEEDS_CONFIRMATION", "待确认")
    assert store.delete_report(user_2, report["id"]) is None
    assert store.report_for_owner(household["id"], report["id"]) is not None
    assert store.delete_report(user_1, report["id"]) == "private.pdf"
    assert store.report_for_owner(household["id"], report["id"]) is None
