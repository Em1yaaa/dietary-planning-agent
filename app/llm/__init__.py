from __future__ import annotations

import json
import os
import pathlib
import threading
import time
from abc import ABC, abstractmethod
from functools import lru_cache
from typing import Any, NamedTuple

import httpx
from openai import APIStatusError, OpenAI
from pydantic import BaseModel, Field, ValidationError


class LLMRequiredError(RuntimeError):
    """Raised when a conversation requires a live model but the model is unavailable."""


def load_local_env() -> None:
    root = pathlib.Path(__file__).resolve().parents[2]
    # Machine-specific overrides survive a source-folder update. Existing process
    # environment variables still take precedence over both local files.
    for path in (root / ".env.local", root / ".env"):
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if not line or line.lstrip().startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


class LLMParseResult(BaseModel):
    intent: str
    target_scope: str | None = None
    target_recipe_names: list[str] = Field(default_factory=list)
    constraints: list[dict[str, Any]] = Field(default_factory=list)
    preferences: list[dict[str, Any]] = Field(default_factory=list)
    ambiguity: bool = False
    clarification_needed: bool = False
    clarification_question: str | None = None
    # Evaluation-only planning dimensions. Older product clients remain compatible.
    planning: dict[str, Any] = Field(default_factory=dict)


BAILIAN_MODE_FILE = pathlib.Path(__file__).resolve().parents[2] / ".runtime" / "bailian-text-mode"
OFFICIAL_MODE = "deepseek-official"
TEXT_PRESETS = {
    "deepseek-v4.1-flash-1017": "deepseek-v4.1-flash-1017",
    "deepseek-v4.1-flash": "deepseek-v4.1-flash",
    "qwen4-max": "qwen4-max",
    OFFICIAL_MODE: "deepseek-flash",
}


class TextEndpoint(NamedTuple):
    platform: str
    base_url: str
    key_env: str

    @property
    def api_key(self) -> str:
        return os.getenv(self.key_env, "").strip()

    def thinking_options(self, enabled: bool = False) -> dict[str, Any]:
        if self.platform == "deepseek-official":
            return {"thinking": {"type": "enabled" if enabled else "disabled"}}
        # llama.cpp / vLLM 兼容服务只认 chat_template_kwargs；
        # 顶层 enable_thinking 会被忽略，导致推理模型把内容全写进 reasoning_content，content 为空。
        return {"chat_template_kwargs": {"enable_thinking": bool(enabled)}}


def text_endpoint(mode: str | None = None) -> TextEndpoint:
    load_local_env()
    if (mode or bailian_text_mode()) == OFFICIAL_MODE:
        return TextEndpoint(OFFICIAL_MODE, "https://api.deepseek.com", "DEEPSEEK_API_KEY")
    url = os.getenv("QWEN_BASE_URL") or "https://dashscope.aliyuncs.com/compatible-mode/v1"
    return TextEndpoint("bailian", url.rstrip("/"), "DASHSCOPE_API_KEY")


class BailianModels(NamedTuple):
    primary: str
    intent: str
    reply: str
    fallback: str


@lru_cache(maxsize=1)
def bailian_text_mode() -> str:
    mode = os.getenv("BAILIAN_TEXT_MODE")
    if not mode:
        try:
            mode = BAILIAN_MODE_FILE.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            mode = "demo"
    if mode not in TEXT_PRESETS and mode not in {"test", "demo"}:
        raise ValueError("Unknown text-model preset. Run scripts/switch_model.py to select a model.")
    return mode


def bailian_models(mode: str | None = None) -> BailianModels:
    load_local_env()
    mode = mode or bailian_text_mode()
    if mode != "demo":
        model = TEXT_PRESETS["deepseek-v4.1-flash" if mode == "test" else mode]
        backup = TEXT_PRESETS["deepseek-v4.1-flash-1017"] if model == "deepseek-v4.1-flash" else ""
        return BailianModels(model, model, model, backup)
    primary = os.getenv("QWEN_MODEL") or "qwen3.8-max-0902"
    return BailianModels(primary, os.getenv("QWEN_INTENT_MODEL") or primary,
                         os.getenv("QWEN_REPLY_MODEL") or primary,
                         os.getenv("QWEN_FALLBACK_MODEL", "qwen3.8-flash").strip())


class LLMProvider(ABC):
    @abstractmethod
    def structured_parse(self, message: str) -> tuple[LLMParseResult, dict[str, float | None]]: ...

    def parse_turn(self, message: str, context: dict[str, Any]) -> tuple[LLMParseResult, dict[str, float | None]]:
        return self.structured_parse(message)

    def generate_reply(self, context: dict[str, Any]) -> tuple[str | None, dict[str, float | None]]:
        return None, {"llm_ttft_ms": None, "llm_total_ms": 0.0}


class OpenAICompatibleProvider(LLMProvider):
    def __init__(self, base_url: str, api_key: str, model: str) -> None:
        self.client = OpenAI(base_url=base_url, api_key=api_key, timeout=15, max_retries=1)
        self.model = model

    def structured_parse(self, message: str) -> tuple[LLMParseResult, dict[str, float | None]]:
        return self.parse_turn(message, {})

    def parse_turn(self, message: str, context: dict[str, Any]) -> tuple[LLMParseResult, dict[str, float | None]]:
        prompt = _semantic_prompt(message, context)
        started = time.perf_counter()
        for attempt in range(2):
            try:
                response = self.client.chat.completions.create(
                    model=self.model,
                    messages=[{"role": "system", "content": _SEMANTIC_SYSTEM_PROMPT + (
                        _EVALUATION_SYSTEM_PROMPT if context.get("evaluation_contract") else "") + _STRUCTURED_RESPONSE_HINT},
                              {"role": "user", "content": prompt}],
                    temperature=0,
                )
                elapsed = (time.perf_counter()-started)*1000
                content = response.choices[0].message.content or "{}"
                result = LLMParseResult.model_validate(_normalize_llm_payload(_extract_json_object(content)))
                return result, {"llm_ttft_ms": None, "llm_total_ms": elapsed}
            except (ValidationError, json.JSONDecodeError):
                if attempt == 1: raise
            except Exception:
                raise
        raise RuntimeError("LLM structured output failed")

    def generate_reply(self, context: dict[str, Any]) -> tuple[str | None, dict[str, float | None]]:
        started = time.perf_counter()
        response = self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": "system", "content": _REPLY_SYSTEM_PROMPT},
                      {"role": "user", "content": json.dumps(context, ensure_ascii=False)}],
            temperature=.3,
        )
        elapsed = (time.perf_counter()-started)*1000
        content = (response.choices[0].message.content or "").strip()
        if not content: raise RuntimeError("LLM reply was empty")
        return content, {"llm_ttft_ms": None, "llm_total_ms": elapsed}


class BailianProvider(OpenAICompatibleProvider):
    mode: str

    def __init__(self, mode: str | None = None) -> None:
        self.mode = mode or self.mode
        models = bailian_models(self.mode)
        self.endpoint = text_endpoint(self.mode)
        self.base_url = self.endpoint.base_url
        self.api_key = self.endpoint.api_key
        self.model, self.intent_model, self.reply_model, self.fallback_model = models
        self.failover_cooldown = max(0, int(os.getenv("QWEN_FAILOVER_COOLDOWN_SECONDS", "600")))
        self._model_cooldowns: dict[str, float] = {}
        self._model_lock = threading.Lock()
        self.enable_thinking = self.mode == "demo" and os.getenv("QWEN_ENABLE_THINKING", "false").strip().lower() in {
            "1", "true", "yes", "on",
        }
        self.http = httpx.Client(base_url=self.base_url,
                                 timeout=httpx.Timeout(connect=5, read=90, write=10, pool=5),
                                 limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
                                 headers={"Authorization": "Bearer " + self.api_key, "Content-Type": "application/json"})

    def structured_parse(self, message: str) -> tuple[LLMParseResult, dict[str, float | None]]:
        return self.parse_turn(message, {})

    def parse_turn(self, message: str, context: dict[str, Any]) -> tuple[LLMParseResult, dict[str, float | None]]:
        prompt = _semantic_prompt(message, context)
        request_payload = {"model": self.intent_model,
                           "messages": [{"role": "system", "content": _SEMANTIC_SYSTEM_PROMPT + (
                               _EVALUATION_SYSTEM_PROMPT if context.get("evaluation_contract") else "") + _STRUCTURED_RESPONSE_HINT},
                                        {"role": "user", "content": prompt}],
                           "temperature": 0, **self.endpoint.thinking_options(self.enable_thinking),
                           "max_tokens": 800 if context.get("evaluation_contract") else 450}
        return self._request_with_failover(request_payload, "structured", bool(context.get("evaluation_contract")))

    def generate_reply(self, context: dict[str, Any], brief: bool = False) -> tuple[str | None, dict[str, float | None]]:
        system = _REPLY_SYSTEM_PROMPT + (_BRIEF_HINT if brief else "")
        payload = {"model": self.reply_model,
                           "messages": [{"role": "system", "content": system},
                                        {"role": "user", "content": json.dumps(context, ensure_ascii=False)}],
                           "temperature": .2, **self.endpoint.thinking_options(self.enable_thinking),
                           "max_tokens": 110 if brief else 220}
        return self._request_with_failover(payload, "reply", False)

    def generate_reply_stream(self, context: dict[str, Any], brief: bool = True):
        """真·流式：逐 token 产出。失败时抛异常，由调用方降级成一次性返回。"""
        system = _REPLY_SYSTEM_PROMPT + (_BRIEF_HINT if brief else "")
        payload = {"model": self.reply_model,
                   "messages": [{"role": "system", "content": system},
                                {"role": "user", "content": json.dumps(context, ensure_ascii=False)}],
                   "temperature": .2, "stream": True,
                   **self.endpoint.thinking_options(self.enable_thinking),
                   "max_tokens": 110 if brief else 220}
        body = json.dumps(payload).encode()
        with self.http.stream("POST", "/chat/completions", content=body,
                              headers={"Content-Type": "application/json"}) as response:
            if response.is_error:
                response.read()
            response.raise_for_status()
            for line in response.iter_lines():
                if not line or not line.startswith("data: "):
                    continue
                chunk = line[6:]
                if chunk.strip() == "[DONE]":
                    break
                try:
                    event = json.loads(chunk)
                except Exception:
                    continue
                for choice in event.get("choices", []):
                    delta = (choice.get("delta") or {}).get("content")
                    if delta:
                        yield delta

    def _request_with_failover(self, payload, stage, stream):
        """Bounded, real-model failover, shared by semantic parsing and replies."""
        started = time.perf_counter()
        preferred = payload["model"]
        quota_only = preferred == "deepseek-v4.1-flash" and self.fallback_model == "deepseek-v4.1-flash-1017"
        models = [preferred]
        if self.fallback_model and self.fallback_model != preferred:
            with self._model_lock:
                cooling_down = self._model_cooldowns.get(preferred, 0) > time.monotonic()
            models = [self.fallback_model] if cooling_down else [preferred, self.fallback_model]
        last_error: Exception | None = None
        attempts = 0
        for model in models:
            model_error = None
            bad_output = ""
            for attempt in range(2):
                attempts += 1
                current = {**payload, "model": model}
                if attempt and isinstance(model_error, httpx.HTTPStatusError) and model_error.response.status_code == 400:
                    current.pop("response_format", None)
                repairing = (attempt and stage == "structured"
                             and isinstance(model_error, (json.JSONDecodeError, ValidationError)))
                if repairing:
                    # 把模型自己的错误输出回灌给它并要求按骨架重排；原样重发必然同样失败。
                    current["messages"] = list(current["messages"]) + [
                        {"role": "assistant", "content": bad_output[:1500] or "（空回复）"},
                        {"role": "user", "content": _STRUCTURED_REPAIR_INSTRUCTION},
                    ]
                    current["max_tokens"] = max(int(current.get("max_tokens") or 450), 700)
                    current.pop("stream", None)
                if stream and not repairing:
                    current["stream"] = True
                body = json.dumps(current, ensure_ascii=False).encode()
                ttft = None
                content = ""
                try:
                    if stream:
                        parts = []
                        with self.http.stream("POST", "/chat/completions", content=body) as response:
                            if response.is_error:
                                response.read()
                            response.raise_for_status()
                            for line in response.iter_lines():
                                if not line.startswith("data: ") or line == "data: [DONE]":
                                    continue
                                event = json.loads(line[6:])
                                for choice in event.get("choices", []):
                                    delta = choice.get("delta", {}).get("content")
                                    if delta:
                                        if ttft is None:
                                            ttft = (time.perf_counter() - started) * 1000
                                        parts.append(delta)
                                    if choice.get("finish_reason") == "length":
                                        raise ValueError("Model JSON exceeded the token limit")
                        content = "".join(parts)
                    else:
                        response = self.http.post("/chat/completions", content=body)
                        response.raise_for_status()
                        content = _message_content_as_text(response.json()["choices"][0]["message"].get("content"))
                    if stage == "structured":
                        value = LLMParseResult.model_validate(_normalize_llm_payload(_extract_json_object(content)))
                    else:
                        if not content:
                            raise ValueError("Model reply was empty")
                        value = content
                    return value, {"llm_ttft_ms": ttft, "llm_total_ms": (time.perf_counter() - started) * 1000,
                                   "llm_model": model, "llm_failover": model != preferred,
                                   "llm_upstream_attempts": attempts}
                except (httpx.HTTPError, TimeoutError, ValidationError, json.JSONDecodeError,
                        KeyError, TypeError, ValueError, AttributeError) as exc:
                    last_error = model_error = exc
                    bad_output = content
                    unavailable = quota_exhausted(exc) if quota_only else self._model_unavailable(exc)
                    if quota_only and model == preferred and not unavailable:
                        if not attempt and _qwen_error_is_retryable(exc):
                            time.sleep(.15)
                            continue
                        raise RuntimeError(_bailian_failure_message(stage, exc, preferred)) from exc
                    if unavailable and model == preferred and self.fallback_model != preferred:
                        # Model quota/unavailability: do not hit an exhausted model
                        # on every later turn. No credentials or response bodies logged.
                        with self._model_lock:
                            self._model_cooldowns[preferred] = time.monotonic() + self.failover_cooldown
                    if attempt or not _qwen_error_is_retryable(exc) or unavailable:
                        break
                    # Format errors get one repair attempt; transport/quota errors
                    # switch directly when a second real model is configured.
                    if len(models) > 1 and isinstance(exc, (httpx.HTTPError, TimeoutError)) and not (
                        isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 400):
                        break
                    time.sleep(.15)
        assert last_error is not None
        raise RuntimeError(_bailian_failure_message(stage, last_error, preferred)) from last_error

    @staticmethod
    def _model_unavailable(exc):
        if not isinstance(exc, httpx.HTTPStatusError):
            return False
        return exc.response.status_code in {403, 404, 429} or quota_exhausted(exc)


def quota_exhausted(exc):
    if not isinstance(exc, (httpx.HTTPStatusError, APIStatusError)):
        return False
    try:
        body = exc.response.json()
        error = body.get("error", body)
        code = str(error.get("code", "")).casefold()
        message = str(error.get("message", "")).casefold()
    except (ValueError, AttributeError):
        return False
    if any(term in code for term in ("allocationquota", "insufficient_quota", "insufficientquota",
                                     "freetier", "insufficientbalance", "arrearage")) or code == "quota":
        return True
    return any(term in message for term in ("free quota exhausted", "exhausted your free tier",
                                            "free tier quota", "免费额度已用完", "免费额度已耗尽"))


class LocalRuleFallbackProvider(LLMProvider):
    def structured_parse(self, message: str) -> tuple[LLMParseResult, dict[str, float | None]]:
        return LLMParseResult(intent="UNKNOWN", preferences=[{"raw": message}], ambiguity=False), {"llm_ttft_ms": None, "llm_total_ms": 0.0}


_SEMANTIC_SYSTEM_PROMPT = """你是方太膳食规划系统的语义理解模块。你必须结合当前菜单、结构化状态和最近对话理解本轮需求。
只返回“本轮用户新增、修改或撤销的约束”，不要把 profile 或 effective_state 里的既有健康需求重复输出。
只返回一个 JSON 对象，不生成菜谱、不虚构营养数值，也不覆盖过敏、忌口等程序安全结论。
intent 必须优先使用：INITIAL_PLAN、ADD_CONSTRAINT、UPDATE_CONSTRAINT、REMOVE_CONSTRAINT、INCLUDE_INGREDIENT、EXCLUDE_INGREDIENT、INCLUDE_TASTE、EXCLUDE_TASTE、REPLACE_ONE、REPLACE_SPECIFIC_DISH、REPLACE_MATCHING_DISHES、ADD_DISH、REMOVE_DISH、REJECT_DISH、REJECT_PLAN、REPLAN_ALL、UNDO、ROLLBACK、QUERY_PLAN、ASK_ABOUT_DISH、ASK_ABOUT_MENU、CONFIRM、GENERAL_CHAT、CLARIFY。用户只是在询问菜品、菜单理由、确认方案或闲聊时，禁止误判为新增约束或重做菜单。
返回字段：intent、target_scope、target_recipe_names、constraints、preferences、ambiguity、clarification_needed、clarification_question。
constraints 每项使用 {\"type\":\"INGREDIENT|TASTE|COOKING_METHOD|MAX_DISH_TIME|MAX_TOTAL_TIME|MEAL_TYPE|HEALTH_GOAL|DISH_COUNT|DISH_GROUP_COUNT|PEOPLE_COUNT|SWEETNESS|AVAILABLE_INGREDIENTS|INGREDIENT_POLICY|CHOICE_GROUP|MENU_BLUEPRINT|PARTICIPANT_CONSTRAINT\",\"operator\":\"INCLUDE|EXCLUDE|LTE|SET|REMOVE|ONLY|PREFER|ANY_OF|ALL_OF\",\"value\":...}。
不要油炸使用 COOKING_METHOD EXCLUDE 炸，烹饪方式不是口味；不辣使用 TASTE EXCLUDE 辣。
preferences 每项使用 {\"type\":\"STYLE|DISH_TYPE|AVAILABLE_INGREDIENT\",\"value\":...}。
STYLE 只能使用 LOW_COMPLEXITY、HOME_STYLE、LIGHT、LIGHT_FRESH、SUMMER_FRIENDLY、WARM_STOMACH、MILD_SIDE_DISH、PRESENTABLE、HOSTING、WESTERN_STYLE、CHINESE_STYLE、NO_WESTERN、NO_CHINESE、HOT_SERVING、FAT_LOSS、BALANCED、SOFT_TEXTURE、BLOOD_QI_SUPPORT、PACKABLE、SHARED_INGREDIENTS、SMALL_PORTION。
居家仪式感用 PRESENTABLE。只有明确招待来客才加 HOSTING，明确指定中餐或西餐才加 CHINESE_STYLE 或 WESTERN_STYLE。明确排除西式或中式时可用 NO_WESTERN 或 NO_CHINESE。“在家吃”描述地点，自身不要求家常菜。
只记录用户表达的偏好，分别判断上桌温度、口感、口味和健康目标。“热乎、热腾腾”只指定 HOT_SERVING；“好嚼、软烂”指定 SOFT_TEXTURE；“清淡”不自动附加减脂目标。餐次本身也不产生健康需求。
DISH_TYPE 只能使用 SOUP、NOODLE、SIDE_DISH、STAPLE、PROTEIN、VEGETABLE。餐次只能使用 早餐、午餐、晚餐、夜宵；甜度“别太甜”统一为 LOW_OR_MODERATE。
“半小时搞定整顿饭、十分钟弄好、从备菜到上桌”使用 MAX_TOTAL_TIME；只有明确说“每道菜”才使用 MAX_DISH_TIME。
“只有/只剩/只能用这些食材”使用 AVAILABLE_INGREDIENTS + operator ONLY；“鱼或鸡翅/任选一个”使用 CHOICE_GROUP，value 为 {\"operator\":\"ANY_OF\",\"values\":[...]}，不得拆成两个必须食材。
“四菜一汤/四个菜外加一汤”使用 DISH_COUNT=5 和 MENU_BLUEPRINT={\"SOUP\":1,\"NON_SOUP\":4}。
必须区分整桌总数与同类菜数量：“四道菜/一共四道”才是 DISH_COUNT；已有菜单里说“一个包子就够了/汤留一道/主食只要一个”是 DISH_GROUP_COUNT，value 使用 {\"group\":\"包子\",\"count\":1}，不得把整桌改成一道菜。
多人中一人吃辣、另一人不吃辣是可协调偏好，不是逻辑冲突；输出对应 PARTICIPANT_CONSTRAINT，不要要求用户二选一。"""

_STRUCTURED_RESPONSE_HINT = """
输出格式硬约束：只返回一个 JSON 对象（以 { 开头、以 } 结尾）。不要返回 JSON 数组，不要使用 Markdown 代码块，不要在对象之外写任何解释。
对象骨架（字段名照抄，值按本轮实际情况填写）：
{"intent":"INITIAL_PLAN","target_scope":{},"target_recipe_names":[],"constraints":[],"preferences":[],"ambiguity":false,"clarification_needed":false,"clarification_question":null}
没有内容的字段返回空数组、空对象、false 或 null，不要省略字段，也不要把 constraints 单独作为一个数组返回。"""

_STRUCTURED_REPAIR_INSTRUCTION = """上一条回复不是合法的单个 JSON 对象，程序无法解析。
请重新输出本轮结果：只返回一个 JSON 对象（以 { 开头、以 } 结尾），字段与对象骨架一致；不要数组、不要代码块、不要任何额外说明。"""

_BRIEF_HINT = """

【简洁模式】最多两句话、60 字以内：先说结论（这桌配了什么），再一句关键理由。
不要罗列每道菜、不要重复菜单、不要复述约束、不要问问题。"""

_REPLY_SYSTEM_PROMPT = """你是方太膳食规划助手。请用自然、简洁的纯文本中文回答用户，不使用 Markdown、星号或编号长列表。
只能依据输入 JSON 中已经由程序校验完成的 current_menu、plan_diff、effective_constraints 和 validation 作答。
不得新增、删除或改名任何菜品，不得编造营养数值、功效或医学结论，不得声称违反安全校验的内容可食用。
不得仅凭菜名声称“高蛋白、补气血、增肌”等营养或健康功效；只有输入证据明确提供时才能提及。
初次生成只需概括菜单与关键约束，避免逐道复述原料。若 needs_clarification 为 true，只提出一个清晰追问。发生替换时说明保留了什么、替换了什么以及原因。"""

_EVALUATION_SYSTEM_PROMPT = """
这是正式评测语义协议，优先遵循以下扩展：输出必须含 planning 对象。
必须遵循 user JSON 中的 evaluation_instructions，不能将它当成普通待忽略的描述。
本轮明确指定早餐/午餐/晚餐/夜宵时，新计划 planning.meals 必須返回该餐次数组；
一天三餐 planning={days:1,meals:[早餐,午餐,晚餐]}；三日或七日同理。
已有多餐计划仅修改某餐，返回 target_meals，不覆盖整个 meals。
未明确要求多套方案时 alternatives 不返回。未指定人数沿用当前方案，首次默认按档案本人，省略 people_count，不追问。
分别提到具体用餐人时按已知成员规划；明确请客但人数未定、或人数和已知成员矛盾时才追问人数。
普通单人请求未说明餐次时默认晚餐，不需要为可用时长、库存或可选口味追问；沿用健康档案偏好即可。
初次“吃什么/吃啥比较好”是 INITIAL_PLAN；QUERY_PLAN 只用于查看已有菜单。
偏好 STYLE 必须放 preferences，不放 constraints。补气血只作为食材多样性偏好，
可输出 STYLE=BLOOD_QI_SUPPORT，不承诺治疗效果。“有没有更家常/补气血的”是修改偏好，不是只问菜单说明。
PARTICIPANT_CONSTRAINT.value 使用 {label:人物,exclude_ingredients:[],allergens:[],
exclude_tastes:[],include_tastes:[],styles:[],health_goals:[]}，根据明确需求填对应数组。
健康禁忌和过敏不允许靠另加一盘菜来忽略，整桌必须安全；辣度可提供辣/不辣菜分别选择。
信息确定时不要无故追问。不得输出猜测的家庭成员ID。
CHOICE_GROUP只能表达食材备选，不得把健康档案的降压、补肾、改善睡眠等健康目标放到食材组里。
如果 pending_request 非空，该请求尚未提交；本轮补全信息时，需合并待确认请求，
返回完整可执行的需求，不只返回补充的人数或食材。若用户明确改换任务则忽略待确认请求。
"""


def _semantic_prompt(message: str, context: dict[str, Any]) -> str:
    value = {"user_message": message, "context": context}
    if context.get("evaluation_contract"):
        value["evaluation_instructions"] = (
            "这是正式评测：仅输入当前用户档案，其他用餐人从 query 解析。必须保留档案过敏约束。"
            "在原 JSON 中增加 planning 对象，仅输出本轮明确修改的维度："
            "days(1到7)、meals(早餐/午餐/晚餐/夜宵数组)、people_count(整数)、"
            "alternatives(1到3)、target_meals(只修改的餐次数组)、target_day(第几天整数)。"
            "规划一天必须 days=1, meals=[早餐,午餐,晚餐]；一顿饭仅一个餐次。"
            "已有全天计划只说晚餐换一道时，只改晚餐，禁止缩成单餐。"
            "选择备选方案时 planning.select_alternative=方案编号(从1开始)。"
            "低脂/减脂归一为 HEALTH_GOAL=低脂，低GI/控糖归一为 HEALTH_GOAL=低GI，"
            "高蛋白/增肌归一为 HEALTH_GOAL=高蛋白，低盐归一为 HEALTH_GOAL=低盐。"
            "这些是定性要求，不输出营养克数、热量、医疗治疗效果。"
            "取消某需求用 operator REMOVE；同类数量用 DISH_GROUP_COUNT，"
            "类别排除可用 INGREDIENT(值如包子、海鲜)、整套否定用 REPLAN_ALL。"
            "多人不同忌口采用所有人安全的共享菜单，辣度差异用 PARTICIPANT_CONSTRAINT。"
            "整餐限时用 MAX_TOTAL_TIME，每道菜限时才用 MAX_DISH_TIME，按估算值校验。"
            "首次省略人数按本人、省略餐次按晚餐，后续沿用已有维度。仅对未定的宴请规模、无法确定的菜品代词、矛盾要求追问。"
        )
    return json.dumps(value, ensure_ascii=False)


def _message_content_as_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text") or item.get("content")
                if text is not None:
                    parts.append(str(text))
        return "".join(parts).strip()
    return str(content).strip()


def _extract_json_object(content: Any) -> dict[str, Any]:
    """从模型回复里取出单个 JSON 对象，容忍代码块、单元素数组与前后散文。"""
    if isinstance(content, dict):
        return content
    text = _message_content_as_text(content).strip()
    if text.startswith("```"):
        text = "\n".join(line for line in text.splitlines() if not line.strip().startswith("```")).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, dict):
        return parsed
    if isinstance(parsed, list):
        # 模型偶尔把对象包成 [{...}]；裸约束数组属于语义缺失，交给重试，绝不猜。
        objects = [item for item in parsed if isinstance(item, dict)]
        if len(parsed) == 1 and len(objects) == 1:
            return objects[0]
        raise json.JSONDecodeError("JSON object expected", text, 0)
    decoder = json.JSONDecoder()
    position = text.find("{")
    while position >= 0:
        try:
            candidate, _ = decoder.raw_decode(text, position)
        except json.JSONDecodeError:
            position = text.find("{", position + 1)
            continue
        if isinstance(candidate, dict):
            return candidate
        position = text.find("{", position + 1)
    raise json.JSONDecodeError("JSON object not found", text, 0)


def _normalize_llm_payload(value: dict[str, Any]) -> dict[str, Any]:
    """Repair harmless schema drift without inventing dietary decisions."""
    result = dict(value)
    constraints = result.get("constraints")
    if isinstance(constraints, dict):
        constraints = [constraints]
    elif isinstance(constraints, list):
        constraints = [item for item in constraints if isinstance(item, dict)]
    else:
        constraints = []

    scope = result.get("target_scope")
    if isinstance(scope, dict):
        aliases = {"BREAKFAST": "早餐", "LUNCH": "午餐", "DINNER": "晚餐",
                   "AFTERNOON_TEA": "下午茶", "LATE_NIGHT": "夜宵"}
        meal = scope.get("meal_type") or scope.get("meal")
        if meal:
            meal_value = aliases.get(str(meal).upper(), str(meal))
            constraints.append({"type": "MEAL_TYPE", "operator": "SET", "value": meal_value})
        result["target_scope"] = "MENU"
    elif scope is not None and not isinstance(scope, str):
        result["target_scope"] = "MENU"

    intent = result.get("intent")
    if isinstance(intent, dict):
        result["intent"] = str(intent.get("action") or intent.get("type") or "ADD_CONSTRAINT")
    elif not isinstance(intent, str) or not intent.strip():
        result["intent"] = "ADD_CONSTRAINT"

    target_names = result.get("target_recipe_names")
    if isinstance(target_names, str):
        result["target_recipe_names"] = [target_names]
    elif isinstance(target_names, list):
        result["target_recipe_names"] = [str(item) for item in target_names
                                          if isinstance(item, (str, int, float)) and str(item).strip()]
    else:
        result["target_recipe_names"] = []
    preferences = result.get("preferences")
    if isinstance(preferences, dict):
        result["preferences"] = [preferences]
    elif isinstance(preferences, list):
        result["preferences"] = [item for item in preferences if isinstance(item, dict)]
    else:
        result["preferences"] = []
    for key in ("ambiguity", "clarification_needed"):
        raw_boolean = result.get(key)
        if raw_boolean is None:
            result[key] = False
        elif isinstance(raw_boolean, str):
            result[key] = raw_boolean.strip().lower() in {"1", "true", "yes", "on", "是", "需要"}
        elif not isinstance(raw_boolean, bool):
            result[key] = bool(raw_boolean) if isinstance(raw_boolean, (int, float)) else False
    clarification_question = result.get("clarification_question")
    if clarification_question is None or isinstance(clarification_question, (dict, list)):
        result["clarification_question"] = None
    elif not isinstance(clarification_question, str):
        result["clarification_question"] = str(clarification_question)
    # Align known semantic vocabulary with the schema even when a compatible
    # model places a style/dish-type under constraints rather than preferences.
    from app.conversation.intent import normalize_dish_type, normalize_style
    repaired_constraints = []
    taste_aliases = {"SPICY": "辣", "辣椒": "辣", "SWEET": "甜", "SOUR": "酸", "SALTY": "咸", "MILD": "清淡"}
    def normalize_tastes(raw):
        if isinstance(raw, list):
            return [taste_aliases.get(str(value).upper(), value) for value in raw]
        return taste_aliases.get(str(raw).upper(), raw)
    for item in constraints:
        item = dict(item)
        kind = str(item.get("type", "")).upper()
        raw = item.get("value")
        if kind in {"TASTE", "INCLUDE_TASTE", "EXCLUDE_TASTE"}:
            raw = item["value"] = normalize_tastes(raw)
        if kind in {"TASTE", "INCLUDE_TASTE", "EXCLUDE_TASTE", "INGREDIENT", "COOKING_METHOD"}:
            if isinstance(raw, list):
                methods = [value for value in raw if value in {"炸", "油炸", "FRIED", "DEEP_FRY"}]
                if methods:
                    repaired_constraints.append({**item, "type": "COOKING_METHOD", "value": "炸"})
                    raw = item["value"] = [value for value in raw if value not in methods]
                    if not raw:
                        continue
            if isinstance(raw, str) and raw in {"炸", "油炸", "FRIED", "DEEP_FRY"}:
                item["type"], item["value"] = "COOKING_METHOD", "炸"
        if kind in {"PARTICIPANT_CONSTRAINT", "MEMBER_CONSTRAINT"} and isinstance(raw, dict):
            context = dict(raw)
            for field in ("include_tastes", "exclude_tastes", "prefer_tastes"):
                if field in context:
                    context[field] = normalize_tastes(context[field])
                    if isinstance(context[field], str):
                        context[field] = [context[field]]
            item["value"] = context
        style = normalize_style(str(raw)) if isinstance(raw, str) else None
        dish_type = normalize_dish_type(str(raw)) if isinstance(raw, str) else None
        if kind == "STYLE" or kind == "TASTE" and style:
            result["preferences"].append({"type": "STYLE", "value": style or raw})
        elif kind == "DISH_TYPE" and dish_type:
            result["preferences"].append({"type": "DISH_TYPE", "value": dish_type})
        else:
            repaired_constraints.append(item)
    result["constraints"] = repaired_constraints
    if not isinstance(result.get("planning", {}), dict):
        result["planning"] = {}
    return result


def _qwen_error_is_retryable(exc: Exception) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in {400, 408, 409, 425, 429, 500, 502, 503, 504}
    return isinstance(exc, (httpx.TimeoutException, httpx.NetworkError, TimeoutError,
                            ValidationError, json.JSONDecodeError, KeyError, TypeError,
                            ValueError, AttributeError))


def _bailian_failure_message(stage: str, exc: Exception, model: str) -> str:
    label = "structured request" if stage == "structured" else "reply request"
    if isinstance(exc, httpx.HTTPStatusError):
        return f"{model} {label} failed (HTTP {exc.response.status_code})"
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return f"{model} {label} timed out"
    if isinstance(exc, (ValidationError, json.JSONDecodeError, KeyError, TypeError, ValueError, AttributeError)):
        return f"{model} {label} returned an invalid response"
    return f"{model} {label} failed due to a network error"


class QwenProvider(BailianProvider):
    mode = "demo"


class DeepSeekProvider(BailianProvider):
    mode = "test"


def provider_from_env() -> LLMProvider:
    load_local_env()
    provider = os.getenv("LLM_PROVIDER", "qwen")
    if provider == "openai_compatible":
        return OpenAICompatibleProvider(os.getenv("LLM_BASE_URL", "http://localhost:8001/v1"),
                                        os.getenv("LLM_API_KEY", "dummy"), os.getenv("LLM_MODEL", "local-model"))
    if provider == "qwen" and text_endpoint().api_key:
        mode = bailian_text_mode()
        if mode in {"demo", "qwen4-max"}:
            return QwenProvider(mode)
        return DeepSeekProvider(mode)
    return LocalRuleFallbackProvider()
