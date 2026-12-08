import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from fastapi.testclient import TestClient

from app.api import app, conversation_service, evaluation_router
from app.llm import LLMParseResult, LLMProvider


@pytest.fixture(autouse=True)
def evaluation_model(monkeypatch):
    class Provider(LLMProvider):
        def structured_parse(self, message):
            return LLMParseResult(intent="INITIAL_PLAN"), {"llm_ttft_ms": 1.0, "llm_total_ms": 2.0}
    monkeypatch.setattr(evaluation_router.evaluation_agent, "provider", Provider())


def _payload(message: str, stream: bool = False, conversation_id: str | None = None) -> dict:
    return {"model": "fotile-diet-agent", "messages": [{"role": "user", "content": message}],
            "stream": stream, "temperature": 0.2, "conversation_id": conversation_id,
            "metadata": {"user_id": "13"}}


def test_openai_non_stream_and_stateful_extension() -> None:
    client = TestClient(app)
    first = client.post("/v1/chat/completions", json=_payload("给我推荐早餐")).json()
    second = client.post("/v1/chat/completions", json=_payload("别太甜，十分钟左右", conversation_id=first["session_id"])).json()
    assert first["object"] == "chat.completion"
    assert json.loads(second["choices"][0]["message"]["content"])["recipes"]
    assert second["conversation_id"] == first["session_id"]


def test_openai_real_sse_chunks() -> None:
    client = TestClient(app)
    with client.stream("POST", "/v1/chat/completions", json=_payload("安排简单晚餐", True)) as response:
        lines = [line for line in response.iter_lines() if line]
    assert response.status_code == 200
    assert lines[-1] == "data: [DONE]"
    chunks = [json.loads(x[6:]) for x in lines[:-1]]
    content_chunks = [x["choices"][0]["delta"].get("content", "") for x in chunks]
    assert len([x for x in content_chunks if x]) >= 4
    assert json.loads("".join(content_chunks))["recipes"]


def test_20_concurrent_conversations_are_isolated() -> None:
    def call(index: int) -> tuple[int, str]:
        response = TestClient(app).post("/v1/chat/completions", json=_payload(
            f"给第{index}个会话安排家常晚餐"))
        return response.status_code, response.json()["conversation_id"]
    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(call, range(20)))
    assert all(status == 200 for status, _ in results)
    assert len({conversation_id for _, conversation_id in results}) == 20


def test_qwen_failure_returns_explicit_503(monkeypatch) -> None:
    class FailingProvider(LLMProvider):
        def structured_parse(self, message: str):
            raise RuntimeError("simulated network failure")
    monkeypatch.setattr(evaluation_router.evaluation_agent, "provider", FailingProvider())
    response = TestClient(app).post("/v1/chat/completions", json=_payload("随意搭配一顿"))
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "model_unavailable"


def test_every_turn_uses_model_semantics_and_generated_reply(monkeypatch) -> None:
    class TrackingProvider(LLMProvider):
        def __init__(self) -> None:
            self.parse_calls: list[tuple[str, dict]] = []
            self.reply_calls: list[dict] = []

        def structured_parse(self, message: str):
            return self.parse_turn(message, {})

        def parse_turn(self, message: str, context: dict):
            self.parse_calls.append((message, context))
            return LLMParseResult(
                intent="EXCLUDE_INGREDIENT",
                target_scope="MENU",
                constraints=[{"type": "INGREDIENT", "operator": "EXCLUDE", "value": "虾"}],
            ), {"llm_ttft_ms": 12.0, "llm_total_ms": 18.0}

        def generate_reply(self, context: dict):
            self.reply_calls.append(context)
            return "已经避开虾，并按你的健康情况完成安全校验。", {
                "llm_ttft_ms": 10.0, "llm_total_ms": 16.0,
            }

    provider = TrackingProvider()
    monkeypatch.setattr(conversation_service, "semantic_provider", provider)
    response = TestClient(app).post("/v1/conversations/model-live/turns", json={
        "user_id": "13", "query": "晚餐请避开虾", "dish_count": 3,
    })
    assert response.status_code == 200
    data = response.json()
    assert len(provider.parse_calls) == 1
    assert len(provider.reply_calls) == 1
    assert provider.parse_calls[0][1]["profile"]
    assert data["intent"]["action"] == "EXCLUDE_INGREDIENT"
    assert any(item["type"] == "EXCLUDE_INGREDIENT" and item["value"] == "虾"
               for item in data["effective_constraints"])
    assert data["assistant_message"] == "已经避开虾，并按你的健康情况完成安全校验。"
    assert data["semantic_parser_provider"] == "TRACKING"
    assert data["response_generator_provider"] == "TRACKING"
    assert data["llm_used"] is True
    assert data["llm_metrics"]["semantic_parse"]["llm_total_ms"] == 18.0


def test_model_failure_is_reported_as_explicit_rule_fallback(monkeypatch) -> None:
    class FailingProvider(LLMProvider):
        def structured_parse(self, message: str):
            raise RuntimeError("simulated disabled API")

    monkeypatch.setattr(conversation_service, "semantic_provider", FailingProvider())
    response = TestClient(app).post("/v1/conversations/model-fallback/turns", json={
        "user_id": "13", "query": "安排一顿家常晚餐", "dish_count": 3,
    })
    assert response.status_code == 200
    data = response.json()
    assert data["semantic_parser_provider"] == "RULE_FALLBACK"
    assert data["response_generator_provider"] == "TEMPLATE"
    assert data["llm_used"] is False
    assert data["llm_fallback_reason"] == "RuntimeError"


def test_production_strict_mode_rejects_fake_conversation_reply(monkeypatch) -> None:
    class FailingProvider(LLMProvider):
        def structured_parse(self, message: str):
            raise RuntimeError("HTTP 401 invalid_api_key")

    monkeypatch.setattr(conversation_service, "semantic_provider", FailingProvider())
    monkeypatch.setattr(conversation_service, "require_llm", True)
    response = TestClient(app).post("/v1/conversations/model-required/turns", json={
        "user_id": "13", "query": "帮我安排一顿晚饭", "dish_count": 3,
    })
    assert response.status_code == 503
    assert response.json()["code"] == "LIVE_LLM_REQUIRED"
    assert "未使用本地模板替代" in response.json()["detail"]


def test_strict_mode_rolls_back_when_model_reply_generation_fails(monkeypatch) -> None:
    class ParseOnlyProvider(LLMProvider):
        def structured_parse(self, message: str):
            return LLMParseResult(intent="INITIAL_PLAN"), {"llm_ttft_ms": 1.0, "llm_total_ms": 2.0}

    conversation_id = "model-reply-required"
    monkeypatch.setattr(conversation_service, "semantic_provider", ParseOnlyProvider())
    monkeypatch.setattr(conversation_service, "require_llm", True)
    response = TestClient(app).post(f"/v1/conversations/{conversation_id}/turns", json={
        "user_id": "13", "query": "帮我安排一顿晚饭", "dish_count": 3,
    })
    assert response.status_code == 503
    assert "状态已回滚" in response.json()["detail"]
    restored = conversation_service.store.get(json.dumps(["fixture", "13", conversation_id]))
    assert restored.current_menu == []
    assert restored.events == []
    assert restored.conversation_history == []


def test_production_grounded_mode_calls_model_once_and_never_generates_markdown(monkeypatch) -> None:
    class ParseOnlyTrackingProvider(LLMProvider):
        def __init__(self) -> None:
            self.parse_calls = 0
            self.reply_calls = 0

        def structured_parse(self, message: str):
            return self.parse_turn(message, {})

        def parse_turn(self, message: str, context: dict):
            self.parse_calls += 1
            return LLMParseResult(intent="INITIAL_PLAN", target_scope="MENU",
                                  constraints=[{"type": "MEAL_TYPE", "operator": "SET", "value": "晚餐"}]), {
                "llm_ttft_ms": 20.0, "llm_total_ms": 25.0,
            }

        def generate_reply(self, context: dict):
            self.reply_calls += 1
            raise AssertionError("grounded mode must not call reply generation")

    provider = ParseOnlyTrackingProvider()
    monkeypatch.setattr(conversation_service, "semantic_provider", provider)
    monkeypatch.setattr(conversation_service, "require_llm", True)
    monkeypatch.setattr(conversation_service, "generate_model_reply", False)
    response = TestClient(app).post("/v1/conversations/one-model-call/turns", json={
        "user_id": "1", "query": "今晚想吃清淡一点的家常饭", "dish_count": 4,
    })
    assert response.status_code == 200
    data = response.json()
    assert provider.parse_calls == 1
    assert provider.reply_calls == 0
    assert data["model_call_count"] == 1
    assert data["semantic_parser_provider"] == "PARSEONLYTRACKING"
    assert data["response_generator_provider"] == "GROUNDED"
    assert "**" not in data["assistant_message"]
    assert all(item["name"] in data["assistant_message"] for item in data["current_menu"])
