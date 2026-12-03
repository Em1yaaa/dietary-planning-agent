from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app import api
from app.llm import diet_gateway as module
from app.product.store import ProductStore


@pytest.fixture
def gateway(monkeypatch):
    calls = []
    replies = []

    def request(method, path, payload=None):
        if method == "GET":
            return {"ok": True, "llm_up": True}
        calls.append(payload)
        return {"ok": True, "meta": {"llm_up": True}, **replies.pop(0)}

    monkeypatch.setattr(module, "gateway_request", request)
    return module.DietGateway(api.single_service), calls, replies


def menu(name):
    return {"type": "menu", "reply": "菜单已更新", "menu": [{"name": name}]}


def test_account_override_default_and_pinned_conversation(gateway, tmp_path):
    adapter, _, _ = gateway
    store = ProductStore(tmp_path / "sources.db")
    user = SimpleNamespace(id="user-a", role="USER")
    other = SimpleNamespace(id="user-b", role="USER")
    admin = SimpleNamespace(id="admin", role="ADMIN")
    assert not adapter.use_local("started", store, user)
    module.save_preference(store, admin, module.SourceChoice(source="local"))
    assert module.preference(store, user)["effective"] == "local"
    assert not adapter.use_local("started", store, user)
    assert adapter.use_local("new", store, other)
    module.save_preference(store, user, module.SourceChoice(source="cloud"))
    assert not adapter.use_local("override", store, user)
    assert module.preference(store, other)["effective"] == "local"
    module.save_preference(store, user, module.SourceChoice(source="default"))
    assert module.preference(store, user)["effective"] == "local"


def test_gateway_protocol_isolated_retries_and_clarification(gateway):
    adapter, calls, replies = gateway
    replies.extend([menu("辣烤花菜"), {"type": "needs_decision", "reply": "选哪个？", "options": ["换菜", "保留"]},
                    menu("椒盐土豆")])
    def turn(key, message, request_id):
        return adapter.turn(key, api.conversation_service, {}, "1", message, 3, request_id)
    first = turn("a", "安排晚饭", "1")
    assert first["current_menu"][0]["recipe_id"]
    assert turn("a", "安排晚饭", "1") == first
    second = turn("a", "修改", "2")
    assert second["needs_clarification"] and second["current_menu"] == first["current_menu"]
    assert "1. 换菜" in second["assistant_message"]
    turn("b", "安排晚饭", "1")
    assert len(calls) == 3 and calls[0]["session_id"] == calls[1]["session_id"] != calls[2]["session_id"]
    assert "constraints" not in calls[0] and calls[0]["profile_id"] == 1


def test_structured_boundary_and_atomic_failure(gateway):
    adapter, calls, replies = gateway
    profile = {"过敏食材": ["海鲜"]}
    constraints = module.GatewayConstraints(avoid=["香菜"], n_dishes=3)
    replies.extend([menu("椒盐土豆"), menu("库内不存在这道菜"), menu("清蒸鲈鱼")])
    def turn(request_id):
        return adapter.turn("key", api.conversation_service, profile, "1", "", None, request_id, constraints)
    first = turn("1")
    assert "text" not in calls[0] and calls[0]["constraints"]["avoid"] == ["香菜"]
    assert calls[0]["constraints"]["allergens"] == ["海鲜"]
    for request_id in ("2", "3"):
        with pytest.raises(HTTPException, match="校验"):
            turn(request_id)
        assert adapter.chats["key"].menu == first["current_menu"]
        assert adapter.chats["key"].state.turn_sequence == 1
    assert calls[1]["session_id"] != calls[2]["session_id"]


def test_unavailable_gateway_does_not_use_cloud(gateway):
    adapter, calls, replies = gateway
    replies.append({**menu("椒盐土豆"), "meta": {"llm_up": False}})
    with pytest.raises(HTTPException) as exc:
        adapter.turn("offline", api.conversation_service, {}, "1", "晚饭", 2, "1")
    assert exc.value.status_code == 503 and len(calls) == 1
    assert not adapter.chats["offline"].menu


@pytest.mark.parametrize("payload", [{}, {"text": "晚饭", "constraints": {"people": 2}},
                                    {"constraints": {}}, {"constraints": {"spicy_mode": "unknown"}}])
def test_gateway_requires_one_supported_input(payload):
    with pytest.raises(ValidationError):
        module.GatewayTurnInput.model_validate(payload)
