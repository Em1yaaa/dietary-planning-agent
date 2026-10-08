from fastapi.testclient import TestClient

from app.api import app

client = TestClient(app)


def test_health_ready_and_catalog():
    assert client.get("/health").status_code == 200
    assert client.get("/ready").json()["ready"] is True
    assert client.get("/api/v1/users").status_code == 200
    assert client.get("/api/v1/recipes?limit=2").json()["total"] == 2000


def test_single_and_chat_e2e():
    payload = {"user_id": "1", "query": "清淡晚餐，30分钟内", "dish_count": 3}
    response = client.post("/api/v1/recommend/single", json=payload)
    assert response.status_code == 200 and response.json()["validation"]["allergen_passed"]
    first = client.post("/api/v1/chat", json=payload).json()
    second = client.post("/api/v1/chat", json={**payload, "query": "别做辣的"}).json()
    assert first["conversation_id"] == second["conversation_id"] == "1"
    assert second["state_before"]["current_menu"]
