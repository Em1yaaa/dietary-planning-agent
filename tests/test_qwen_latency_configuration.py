import json

import pytest

from app.llm import QwenProvider, _normalize_llm_payload


def test_deepseek_quota_error_never_retries_a_qwen_model(monkeypatch) -> None:
    import httpx
    from app import llm

    monkeypatch.setattr(llm, "bailian_text_mode", lambda: "test")
    monkeypatch.setenv("LLM_PROVIDER", "qwen")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "unit-test")
    monkeypatch.setenv("QWEN_FALLBACK_MODEL", "qwen-demo-backup")
    provider = llm.provider_from_env()
    assert isinstance(provider, llm.DeepSeekProvider)
    requested = []

    def exhausted(request):
        requested.append(json.loads(request.content)["model"])
        return httpx.Response(429, json={"error": {"code": "quota"}})

    provider.http.close()
    with httpx.Client(base_url="https://model.test/v1", transport=httpx.MockTransport(exhausted)) as client:
        provider.http = client
        with pytest.raises(RuntimeError, match="HTTP 429"):
            provider.parse_turn("安排晚饭", {})
    assert requested == ["deepseek-v4.1-flash", "deepseek-v4.1-flash-1017"]


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize(("status","code","switch"), [
    (403, "AllocationQuota.FreeTierOnly", True), (429, "insufficient_quota", True),
    (429, "RateLimitExceeded", False), (401, "InvalidApiKey", False),
])
def test_deepseek_switches_only_for_quota(monkeypatch, stream, status, code, switch):
    import httpx
    from app import llm

    monkeypatch.setenv("DASHSCOPE_API_KEY", "unit-test")
    provider = llm.DeepSeekProvider("deepseek-v4.1-flash")
    requested = []
    def upstream(request):
        model = json.loads(request.content)["model"]
        requested.append(model)
        if model == provider.model:
            return httpx.Response(status, json={"error": {"code": code}})
        content = '{"intent":"INITIAL_PLAN"}'
        if stream:
            event = json.dumps({"choices": [{"delta": {"content": content}}]})
            return httpx.Response(200, text="data: " + event + "\n\ndata: [DONE]\n\n")
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    provider.http.close()
    with httpx.Client(base_url="https://model.test/v1", transport=httpx.MockTransport(upstream)) as provider.http:
        context = {"evaluation_contract": stream}
        if switch:
            for _ in range(2):
                _, metrics = provider.parse_turn("安排晚饭", context)
                assert metrics["llm_failover"] and metrics["llm_model"] == provider.fallback_model
            assert requested == [provider.model, provider.fallback_model, provider.fallback_model]
        else:
            with pytest.raises(RuntimeError):
                provider.parse_turn("安排晚饭", context)
            assert set(requested) == {provider.model}


@pytest.mark.parametrize(("code", "switch"), [("AllocationQuota.FreeTierOnly", True), ("RateLimitExceeded", False)])
def test_langchain_model_uses_the_same_quota_boundary(code, switch):
    import httpx
    from openai import RateLimitError
    from langchain_core.runnables import RunnableLambda
    from app.chain.llm import model_with_backup
    calls = []
    def primary(prompt):
        calls.append("primary")
        response = httpx.Response(429, request=httpx.Request("POST", "https://model.test/v1"),
                                  json={"error": {"code": code}})
        raise RateLimitError("upstream error", response=response, body=response.json())
    def backup(prompt):
        calls.append("backup")
        return prompt
    chain = model_with_backup(RunnableLambda(primary), "deepseek-v4.1-flash",
                              RunnableLambda(backup), "deepseek-v4.1-flash-1017")
    if switch:
        assert chain.invoke("a") == "a" and chain.invoke("b") == "b"
        assert calls == ["primary", "backup", "backup"]
    else:
        with pytest.raises(RateLimitError):
            chain.invoke("a")
        assert calls == ["primary"]


class _FakeResponse:
    status_code = 200

    def __init__(self, content: str) -> None:
        self._content = content

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return {"choices": [{"message": {"content": self._content}}]}


class _RecordingHttp:
    def __init__(self) -> None:
        self.bodies: list[dict] = []

    def post(self, _path: str, content: bytes) -> _FakeResponse:
        body = json.loads(content)
        self.bodies.append(body)
        # 结构化请求不再带 response_format：DashScope 兼容模式下 qwen4-max 收到
        # {"type": "json_object"} 会改回裸数组，所以改用系统提示词区分请求类型。
        system = body["messages"][0]["content"]
        if "语义理解模块" in system:
            return _FakeResponse('{"intent":"INITIAL_PLAN"}')
        return _FakeResponse("已根据当前约束更新菜单。")


@pytest.mark.parametrize(("mode", "model", "base", "token"), [
    ("deepseek-v4.1-flash-1017", "deepseek-v4.1-flash-1017", "https://bailian.test/v1", "bailian-test"),
    ("deepseek-v4.1-flash", "deepseek-v4.1-flash", "https://bailian.test/v1", "bailian-test"),
    ("qwen4-max", "qwen4-max", "https://bailian.test/v1", "bailian-test"),
    ("deepseek-official", "deepseek-flash", "https://api.deepseek.com", "official-test"),
])
def test_fixed_text_presets_route_intent_and_reply(monkeypatch, mode, model, base, token):
    from app import llm

    monkeypatch.setattr(llm, "load_local_env", lambda: None)
    monkeypatch.setattr(llm, "bailian_text_mode", lambda: mode)
    monkeypatch.setenv("LLM_PROVIDER", "qwen")
    monkeypatch.setenv("QWEN_BASE_URL", "https://bailian.test/v1")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "bailian-test")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "official-test")
    monkeypatch.setenv("QWEN_FALLBACK_MODEL", "legacy-backup")
    provider = llm.provider_from_env()
    try:
        assert str(provider.http.base_url).rstrip("/") == base
        assert provider.http.headers["Authorization"] == "Bearer " + token
        assert provider.fallback_model == ("deepseek-v4.1-flash-1017" if mode == "deepseek-v4.1-flash" else "")
    finally:
        provider.http.close()
    recorder = _RecordingHttp()
    provider.http = recorder
    provider.parse_turn("给我安排晚餐", {})
    provider.generate_reply({"current_menu": []})
    assert [p["model"] for p in recorder.bodies] == [model, model]
    for body in recorder.bodies:
        if mode == "deepseek-official":
            assert body["thinking"] == {"type": "disabled"} and "enable_thinking" not in body
        else:
            assert body["enable_thinking"] is False and "thinking" not in body


def test_missing_official_key_preserves_saved_bailian_preset(monkeypatch, tmp_path, capsys):
    import sys
    from app import llm
    from scripts import switch_model

    marker = tmp_path / "model"
    marker.write_text("qwen4-max\n", encoding="ascii")
    monkeypatch.setattr(switch_model, "BAILIAN_MODE_FILE", marker)
    monkeypatch.setattr(llm, "load_local_env", lambda: None)
    monkeypatch.setenv("DASHSCOPE_API_KEY", "bailian-test")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr(sys, "argv", ["switch_model.py", "deepseek-official", "--apply"])
    with pytest.raises(SystemExit) as error:
        switch_model.main()
    assert error.value.code == 1
    assert "DEEPSEEK_API_KEY" in capsys.readouterr().err
    assert marker.read_text(encoding="ascii").strip() == "qwen4-max"


def test_qwen_simple_planning_calls_disable_deep_thinking_and_limit_output(monkeypatch) -> None:
    monkeypatch.setenv("QWEN_INTENT_MODEL", "fast-intent-model")
    monkeypatch.setenv("QWEN_REPLY_MODEL", "grounded-reply-model")
    monkeypatch.setenv("QWEN_ENABLE_THINKING", "false")
    provider = QwenProvider()
    recorder = _RecordingHttp()
    provider.http = recorder  # type: ignore[assignment]

    provider.parse_turn("给我推荐早餐", {})
    provider.generate_reply({"current_menu": []})

    parse_body, reply_body = recorder.bodies
    assert parse_body["model"] == "fast-intent-model"
    assert reply_body["model"] == "grounded-reply-model"
    assert parse_body["enable_thinking"] is False
    assert reply_body["enable_thinking"] is False
    assert parse_body["max_tokens"] == 450
    assert reply_body["max_tokens"] == 220


def test_qwen_schema_drift_is_normalized_without_second_request() -> None:
    normalized = _normalize_llm_payload({
        "intent": "INITIAL_PLAN",
        "target_scope": {"meal_type": "BREAKFAST"},
        "constraints": {},
        "preferences": {},
    })
    assert normalized["target_scope"] == "MENU"
    assert {"type": "MEAL_TYPE", "operator": "SET", "value": "早餐"} in normalized["constraints"]
    assert normalized["preferences"] == [{}]


def test_taste_enum_drift_retains_member_scope():
    normalized = _normalize_llm_payload({"intent": "ADD_CONSTRAINT", "constraints": [
        {"type": "TASTE", "operator": "EXCLUDE", "value": "SPICY"},
        {"type": "PARTICIPANT_CONSTRAINT", "value": {"label": "小孩", "exclude_tastes": ["SPICY"]}},
    ]})
    assert normalized["constraints"][0]["value"] == "辣"
    assert normalized["constraints"][1]["value"]["exclude_tastes"] == ["辣"]
    normalized = _normalize_llm_payload({"intent": "ADD_CONSTRAINT", "constraints": [
        {"type": "TASTE", "operator": "EXCLUDE", "value": ["炸", "辣椒"]}]})
    assert normalized["constraints"][0]["type"] == "COOKING_METHOD"
    assert normalized["constraints"][1]["value"] == ["辣"]


def test_qwen_nullable_flags_and_malformed_optional_collections_are_normalized() -> None:
    normalized = _normalize_llm_payload({
        "intent": "INITIAL_PLAN",
        "ambiguity": None,
        "clarification_needed": None,
        "clarification_question": {},
        "target_recipe_names": ["芙蓉蒸蛋", None, {"name": "无效"}],
        "constraints": [None, {"type": "MEAL_TYPE", "operator": "SET", "value": "早餐"}],
        "preferences": ["LIGHT", {"type": "STYLE", "value": "LIGHT"}],
    })

    assert normalized["ambiguity"] is False
    assert normalized["clarification_needed"] is False
    assert normalized["clarification_question"] is None
    assert normalized["target_recipe_names"] == ["芙蓉蒸蛋"]
    assert normalized["constraints"] == [{"type": "MEAL_TYPE", "operator": "SET", "value": "早餐"}]
    assert normalized["preferences"] == [{"type": "STYLE", "value": "LIGHT"}]


def test_qwen_nullable_flags_validate_on_the_first_model_response(monkeypatch) -> None:
    monkeypatch.setenv("QWEN_ENABLE_THINKING", "false")
    provider = QwenProvider()
    recorder = _RecordingHttp()
    recorder.post = lambda _path, content: _FakeResponse(
        '{"intent":"INITIAL_PLAN","ambiguity":null,"clarification_needed":null}'
    )
    provider.http = recorder  # type: ignore[assignment]

    parsed, _metrics = provider.parse_turn("给我推荐早餐", {})

    assert parsed.intent == "INITIAL_PLAN"
    assert parsed.ambiguity is False
    assert parsed.clarification_needed is False


def test_qwen_failures_do_not_open_a_global_circuit_for_later_turns(monkeypatch) -> None:
    monkeypatch.setenv("QWEN_ENABLE_THINKING", "false")
    monkeypatch.setenv("QWEN_FALLBACK_MODEL", "")
    provider = QwenProvider()

    class _SequencedHttp:
        calls = 0

        def post(self, _path: str, content: bytes) -> _FakeResponse:
            self.calls += 1
            if self.calls <= 6:
                return _FakeResponse("not-json")
            return _FakeResponse('{"intent":"INITIAL_PLAN"}')

    provider.http = _SequencedHttp()  # type: ignore[assignment]

    for _ in range(3):
        with pytest.raises(RuntimeError, match="invalid response"):
            provider.parse_turn("测试失败轮次", {})

    parsed, _metrics = provider.parse_turn("后续正常轮次", {})
    assert parsed.intent == "INITIAL_PLAN"
    assert provider.http.calls == 7  # type: ignore[attr-defined]


@pytest.mark.parametrize("stream,status", [(False, 429), (True, 429), (False, 400)])
def test_quota_failover_uses_real_alternate_and_cooldown(monkeypatch, stream, status):
    import httpx
    monkeypatch.setenv("QWEN_INTENT_MODEL", "primary")
    monkeypatch.setenv("QWEN_FALLBACK_MODEL", "qwen3.7-flash-2026-07-15")
    provider = QwenProvider()
    requests = []
    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        if body["model"] == "primary":
            return httpx.Response(status, json={"error": {"code": "AllocationQuota.FreeTierOnly"}})
        content = '{"intent":"INITIAL_PLAN"}'
        if stream:
            event = {"choices": [{"delta": {"content": content}, "finish_reason": "stop"}]}
            return httpx.Response(200, text="data: " + json.dumps(event) + "\n\ndata: [DONE]\n\n")
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})
    provider.http = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://model.test/v1")
    context = {"evaluation_contract": True} if stream else {}
    parsed, metrics = provider.parse_turn("规划晚饭", context)
    assert parsed.intent == "INITIAL_PLAN"
    assert metrics["llm_model"] == "qwen3.7-flash-2026-07-15"
    assert metrics["llm_failover"] and metrics["llm_upstream_attempts"] == 2
    assert [body["model"] for body in requests] == ["primary", "qwen3.7-flash-2026-07-15"]
    _, metrics = provider.parse_turn("下一轮", context)
    assert metrics["llm_upstream_attempts"] == 1
    assert requests[-1]["model"] == "qwen3.7-flash-2026-07-15"
    provider._model_cooldowns["primary"] = 0
    provider.parse_turn("冷却后探测", context)
    assert requests[-2]["model"] == "primary"


def test_reply_timeout_also_switches_model_and_both_fail_safely(monkeypatch):
    import httpx
    monkeypatch.setenv("QWEN_REPLY_MODEL", "primary")
    monkeypatch.setenv("QWEN_FALLBACK_MODEL", "backup")
    provider = QwenProvider()
    models = []
    def handler(request):
        model = json.loads(request.content)["model"]
        models.append(model)
        if model == "primary":
            raise httpx.ReadTimeout("private upstream data", request=request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "已更新菜单。"}}]})
    provider.http = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://model.test/v1")
    reply, metrics = provider.generate_reply({"current_menu": []})
    assert reply == "已更新菜单。" and metrics["llm_failover"]
    assert models == ["primary", "backup"]
    def failed(request):
        return httpx.Response(401, json={"error": "private credential detail"})
    provider.http = httpx.Client(transport=httpx.MockTransport(failed), base_url="https://model.test/v1")
    with pytest.raises(RuntimeError, match="HTTP 401") as error:
        provider.generate_reply({})
    assert "private credential" not in str(error.value)
