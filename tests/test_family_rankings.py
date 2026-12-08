from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core import RecipeRepository
from app.household_health.health_scores import health_history
from app.household_health.router import create_household_health_router
from app.household_health.store import HouseholdHealthStore
from app.product.store import ProductStore
from app.recommendation import SingleMealRecommendationService
from app.reporting.router import create_reporting_router


def test_family_ranking_seeds_consistent_scores_and_has_no_member_fields(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("ADMIN_INITIAL_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", "ranking-test-admin")
    monkeypatch.setenv("USER_INITIAL_PASSWORD", "ranking-test-user")
    profiles = {str(n): {"id": n, "年龄": 26 + n % 38, "口味偏好": "清淡"} for n in range(1, 51)}
    product = ProductStore(tmp_path / "ranking.db")
    product.seed_accounts(profiles)
    product.save_profile_override("2", {"年龄": "36", "身高_cm": "", "过敏食材": ["花生"]}, "admin-1")
    store = HouseholdHealthStore(product)
    repository = RecipeRepository.load()
    server = FastAPI()
    server.include_router(create_household_health_router(
        product, repository, SingleMealRecommendationService(repository), profiles=profiles,
    ))
    server.include_router(create_reporting_router(product, repository, profiles))
    client = TestClient(server)

    def headers(username, password):
        session = product.authenticate(username, password)
        assert session
        return {"Authorization": f"Bearer {session['access_token']}"}

    admin = headers("admin", "ranking-test-admin")
    user = headers("user02", "ranking-test-user")
    route = "/api/v1/admin/family-rankings"
    assert client.get(route).status_code == 401
    assert client.get(route, headers=user).status_code == 403
    response = client.get(route, headers=admin)
    assert response.status_code == 200
    ranking = response.json()
    assert set(ranking) == {"as_of", "items"}
    today = date.fromisoformat(ranking["as_of"])
    rows = ranking["items"]
    assert len(rows) == 50
    assert rows == sorted(rows, key=lambda row: (-row["score"], row["username"]))
    for row in rows:
        assert set(row) == {"rank", "username", "score", "member_count", "average_score", "rank_change"}
        assert row["rank"] == 1 + sum(other["score"] > row["score"] for other in rows)
        number = int(row["username"][4:])
        owner_id = f"user-{number}"
        families = store.list_households(owner_id)
        assert len(families) == 1
        members = store.household_summary(owner_id, families[0]["id"])["members"]
        assert members and (len(members) >= 2) == (number <= 30)
        assert row["score"] == sum(health_history(member["id"], today)[-1]["score"] for member in members)
        assert row["member_count"] == len(members)
        mean = Decimal(row["score"]) / len(members)
        assert row["average_score"] == float(mean.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))

    for sort_by, metric in [("total", "score"), ("average", "average_score")]:
        result = client.get(route, headers=admin, params={"sort_by": sort_by}).json()["items"]
        prior = store.family_rankings(today - timedelta(days=7), sort_by)["items"]
        prior_ranks = {row["username"]: row["rank"] for row in prior}
        assert result == sorted(result, key=lambda row: (-row[metric], row["username"]))
        for row in result:
            assert row["rank"] == 1 + sum(other[metric] > row[metric] for other in result)
            assert row["rank_change"] == prior_ranks[row["username"]] - row["rank"]

    mine = client.get("/api/v1/households", headers=user).json()[0]["id"]
    my_family = client.get(f"/api/v1/households/{mine}", headers=user).json()
    my_member = my_family["members"][0]["id"]
    owner = next(member for member in my_family["members"] if member["relationship"] == "本人")
    assert (owner["age"], owner["height_cm"], owner["allergies"]) == (36, None, ["花生"])
    my_score = sum(member["score_history"][-1]["score"] for member in my_family["members"])
    assert my_score == next(row["score"] for row in rows if row["username"] == "user02")
    for path in [
        "/households", f"/households/{mine}", f"/household-members/{my_member}", f"/households/{mine}/alerts",
        f"/households/{mine}/health-reports", f"/households/{mine}/appliances", "/nutrition-reports",
        f"/analytics/personal/{my_member}", f"/analytics/households/{mine}", "/analytics/subjects",
    ]:
        assert client.get("/api/v1" + path, headers=admin).status_code == 403, path
    other_family = store.list_households("user-3")[0]["id"]
    other_member = store.household_summary("user-3", other_family)["members"][0]["id"]
    assert client.get(f"/api/v1/household-members/{other_member}", headers=user).status_code == 404
    assert client.post(f"/api/v1/households/{mine}/members", headers=user, json={
        "display_name": "本人", "relationship": "本人", "profile_id": "3",
    }).status_code == 403
    other_plan = store.save_household_plan("user-3", other_family, [other_member], "晚餐", {"shared_dishes": []})
    assert client.get(f"/api/v1/households/{mine}/alerts", headers=user,
                      params={"plan_id": other_plan}).status_code == 404

    # Do not overwrite edited goals or include a second household in the primary family's score.
    assert store.set_goals("user-2", my_member, ["SALT_CONTROL"])
    second_family = store.create_household("user-2", "另一处家庭")
    store.add_member("user-2", second_family["id"], {"display_name": "另一位成员", "relationship": "其他"})
    store.seed_account_families(profiles)
    assert len(store.list_households("user-2")) == 2
    assert store.member("user-2", my_member)["goals"] == ["SALT_CONTROL"]
    assert store.family_rankings(today) == ranking
    product.create_account("new-family", "ranking-test-new", "USER", None)
    assert store.family_rankings(today)["items"][-1] == {
        "username": "new-family", "rank": None, "score": None, "member_count": 0, "average_score": None, "rank_change": None,
    }
