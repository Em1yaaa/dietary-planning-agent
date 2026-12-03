from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import app
from app.conversation import ConversationStore
from app.conversation.service import ConversationAgentService
from app.core import RecipeRepository
from app.household_health.store import HouseholdHealthStore
from app.product.models import HouseholdMealPlan, RecommendationLog, utcnow
from app.product.store import ProductStore
from app.recommendation import SingleMealRecommendationService


def _build_service() -> tuple[ConversationAgentService, dict]:
    repo = RecipeRepository.load()
    recommender = SingleMealRecommendationService(repo)
    service = ConversationAgentService(repo, recommender, ConversationStore(), require_llm=False)
    profile = {"id": "test-user", "过敏食材": ["花生"], "特殊人群": [], "健康需求": ["均衡饮食"], "口味偏好": "清淡"}
    return service, profile


def test_recency_penalty_rotates_new_session_but_preserves_determinism_without_history():
    service, profile = _build_service()
    query = "今晚想吃清淡一点的家常晚饭"

    # 无历史记录（评测/回归模式）：相同输入 100% 输出相同菜单
    det_a = service.turn("det-1", profile, query, dish_count=3)
    det_b = service.turn("det-2", profile, query, dish_count=3)
    ids_a = [item["recipe_id"] for item in det_a["current_menu"]]
    ids_b = [item["recipe_id"] for item in det_b["current_menu"]]
    assert ids_a == ids_b and len(ids_a) >= 2

    # 传入上次推荐记录作为近期软降权：新会话自动轮换新菜且仍满足全部硬校验
    fresh = service.turn(
        "fresh-2",
        profile,
        query,
        dish_count=3,
        recent_recipe_counts={rid: 1 for rid in ids_a},
    )
    ids_fresh = [item["recipe_id"] for item in fresh["current_menu"]]
    assert len(ids_fresh) >= 2
    assert set(ids_fresh) != set(ids_a)
    assert fresh["commit_status"] == "COMMITTED"
    assert fresh["validation"]["allergen_passed"] is True

    # 即使把第一批和第二批都标为近期推荐，第三次仍能继续轮换且不会无解
    fresh_3 = service.turn(
        "fresh-3",
        profile,
        query,
        dish_count=3,
        recent_recipe_counts={rid: 2 for rid in ids_a} | {rid: 1 for rid in ids_fresh},
    )
    ids_3 = [item["recipe_id"] for item in fresh_3["current_menu"]]
    assert len(ids_3) >= 2
    assert fresh_3["commit_status"] == "COMMITTED"
    assert fresh_3["validation"]["allergen_passed"] is True
    assert set(ids_3) != set(ids_fresh)


def test_recency_penalty_does_not_penalize_current_session_dishes_on_followup():
    service, profile = _build_service()
    first = service.turn("keep-1", profile, "今晚安排一顿清淡晚餐", dish_count=3)
    first_ids = [item["recipe_id"] for item in first["current_menu"]]

    # 同会话第二轮追问（例如确认时间或补充兼容约束），即使外部误把本会话菜品传进 recent_counts，也不会误伤保留菜
    second = service.turn(
        "keep-1",
        profile,
        "别太辣，清淡一点",
        recent_recipe_counts={rid: 2 for rid in first_ids},
    )
    second_ids = [item["recipe_id"] for item in second["current_menu"]]
    assert len(set(first_ids) & set(second_ids)) >= len(first_ids) - 1


def test_store_recent_recipe_counts_filters_window_and_exclusions(tmp_path: Path):
    store = ProductStore(tmp_path / "recency.db")
    store.log_recommendation("user-a", "智能对话", "清淡晚餐", ["r1", "r2", "r2"], 12.0)
    store.log_recommendation("user-a", "智能对话", "清淡晚餐", ["r2", "r3"], 15.0)
    store.log_recommendation("user-b", "智能对话", "其他账号", ["r9"], 10.0)
    store.log_recommendation("user-a", "智能对话", "失败记录", ["r_fail"], 10.0, success=False)

    # 插入一条 5 天前的过期日志，应超出默认 3 天窗口
    with Session(store.engine) as session:
        session.add(RecommendationLog(
            id="recommend-old",
            user_id="user-a",
            mode="智能对话",
            query="过期",
            recipe_ids=["r_old"],
            response_ms=10.0,
            success=True,
            created_at=utcnow() - timedelta(days=5),
        ))
        session.commit()

    counts = store.recent_recommended_recipe_counts("user-a", days=3, exclude_recipe_ids={"r1"})
    assert counts == {"r2": 2, "r3": 1}

    # 家庭共餐历史查询应排除当前 conversation_key 对应方案
    hh_store = HouseholdHealthStore(store)
    hh = hh_store.households("user-a")[0] if hasattr(hh_store, "households") else None
    hh_id = hh["id"] if hh else "hh-test-1"
    with Session(store.engine) as session:
        session.add_all([
            HouseholdMealPlan(
                id="household-plan-prev",
                household_id=hh_id,
                created_by="user-a",
                query="家庭晚餐",
                participant_ids=["m1"],
                shared_recipe_ids=["h1", "h2"],
                created_at=utcnow(),
            ),
            HouseholdMealPlan(
                id="household-plan-expired",
                household_id=hh_id,
                created_by="user-a",
                query="旧方案",
                participant_ids=["m1"],
                shared_recipe_ids=["h_old"],
                created_at=utcnow() - timedelta(days=6),
            ),
        ])
        session.commit()
    hh_counts = hh_store.recent_household_recipe_counts(hh_id, days=3, exclude_recipe_ids={"h2"})
    assert hh_counts == {"h1": 1}
    store.engine.dispose()


def test_signed_in_conversation_endpoint_rotates_menu_across_new_sessions():
    client = TestClient(app)
    login = client.post("/api/v1/auth/login", json={"username": "user01", "password": "demo-user-password"})
    assert login.status_code == 200
    body = login.json()
    token = body["access_token"]
    profile_id = body["user"]["profile_id"]
    headers = {"Authorization": f"Bearer {token}"}

    r1 = client.post(
        "/v1/conversations/recency-api-s1/turns",
        json={"user_id": profile_id, "query": "今天想吃得清淡一点", "dish_count": 3},
        headers=headers,
    )
    assert r1.status_code == 200
    m1 = [item["recipe_id"] for item in r1.json()["current_menu"]]

    r2 = client.post(
        "/v1/conversations/recency-api-s2/turns",
        json={"user_id": profile_id, "query": "今天想吃得清淡一点", "dish_count": 3},
        headers=headers,
    )
    assert r2.status_code == 200
    m2 = [item["recipe_id"] for item in r2.json()["current_menu"]]

    assert len(m1) >= 2 and len(m2) >= 2
    assert set(m2) != set(m1)
