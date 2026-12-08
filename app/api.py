import asyncio
import json
import os
import threading
import time
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.conversation import ConversationStore
from app.conversation.service import ConversationAgentService
from app.core import RecipeRepository, load_profiles
from app.evaluation_api.router import create_evaluation_router
from app.household_health import create_household_health_router
from app.household_health.services import HouseholdConversationRecommendationAdapter
from app.knowledge_graph import KnowledgeGraphUnavailable, Neo4jKnowledgeGraph
from app.llm import LLMRequiredError, LocalRuleFallbackProvider, load_local_env, provider_from_env
from app.llm.diet_gateway import DietGateway, GatewayTurnInput
from app.product.router import create_product_router
from app.product.services import RecipePresenter
from app.product.store import ProductStore
from app.recommendation import (
    HouseholdMenuRecommender,
    SingleMealRecommendationService,
)
from app.reporting.router import create_reporting_router

load_local_env()

app = FastAPI(title="方太家庭膳食智能决策 Agent", version="3.0.0")
configured_cors = [value.strip() for value in os.getenv("CORS_ORIGINS", "").split(",") if value.strip()]
allowed_origins = list(dict.fromkeys([
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://127.0.0.1:5173",
    "http://127.0.0.1:5173",
    *configured_cors,
]))
configured_origin_regex = os.getenv("CORS_ORIGIN_REGEX", "").strip()
allowed_origin_regex = configured_origin_regex or (
    r"^https?://(?:localhost|127\.0\.0\.1|10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|"
    r"172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2})(?::\d+)?$"
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_origin_regex=allowed_origin_regex,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Conversation-ID", "X-Session-ID"],
)
repository = RecipeRepository.load()
conversation_store = ConversationStore()
profiles = {str(x["id"]): x for x in load_profiles()}
product_store = ProductStore()
product_store.seed_accounts(profiles)
product_store.seed_user01_pantry()
product_store.seed_planning_trend()
# 菜谱导入/审核功能已下线：库里遗留的 "已通过" 外部菜谱不再注入推荐池，
# 否则运营侧已经没有入口去审核或撤回它们。
single_service = SingleMealRecommendationService(repository)
diet_gateway = DietGateway(single_service)
household_menu = HouseholdMenuRecommender(single_service)
disabled_recipe_ids = {
    recipe_id for recipe_id, extension in product_store.list_recipe_extensions().items()
    if extension.get("active") is False
}
single_service.disabled_recipe_ids.update(disabled_recipe_ids)
recipe_presenter = RecipePresenter(repository, product_store)
llm_provider = provider_from_env()
knowledge_graph = Neo4jKnowledgeGraph(repository, profiles=profiles)
conversation_llm_required = os.getenv("LLM_CONVERSATION_REQUIRED", "true").strip().lower() not in {
    "0", "false", "no", "off",
}
conversation_generate_model_reply = os.getenv("LLM_GENERATE_REPLY", "false").strip().lower() in {
    "1", "true", "yes", "on",
}
conversation_service = ConversationAgentService(
    repository, single_service, conversation_store, llm_provider,
    require_llm=conversation_llm_required, generate_model_reply=conversation_generate_model_reply,
)
household_conversation_store = ConversationStore()
household_conversation_service = ConversationAgentService(
    repository,
    HouseholdConversationRecommendationAdapter(household_menu),
    household_conversation_store,
    llm_provider,
    require_llm=conversation_llm_required,
    generate_model_reply=conversation_generate_model_reply,
)
conversation_locks: dict[str, asyncio.Lock] = {}
sync_conversation_locks: dict[str, threading.Lock] = {}
stream_metrics: list[dict[str, float]] = []


@app.exception_handler(LLMRequiredError)
async def llm_required_error_handler(_request: Request, exc: LLMRequiredError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(exc), "code": "LIVE_LLM_REQUIRED"})


class RecommendationRequest(BaseModel):
    use_account_model: bool = False
    user_id: str
    query: str = Field(min_length=1)
    dish_count: int = Field(default=3, ge=1, le=12)
    profile: dict[str, Any] | None = None
    client_message_id: str | None = Field(default=None, max_length=128)
    remove_constraint_id: str | None = Field(default=None, max_length=128)
    brief: bool = True          # 话术：简洁(默认) / 详细
    stream: bool = False        # 是否走流式端点


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "recipes": len(repository.recipes), "users": len(profiles),
            "api_release": "competition-2026-10-08", "feature_family_health": True,
            "neo4j_configured": knowledge_graph.configured,
            "llm": type(llm_provider).__name__, "llm_configured": not isinstance(llm_provider, LocalRuleFallbackProvider),
            "llm_conversation_required": conversation_llm_required,
            "llm_intent_model": getattr(llm_provider, "intent_model", getattr(llm_provider, "model", None)),
            "llm_reply_model": getattr(llm_provider, "reply_model", getattr(llm_provider, "model", None)),
            "llm_fallback_model": getattr(llm_provider, "fallback_model", None),
            "llm_platform": getattr(getattr(llm_provider, "endpoint", None), "platform", None),
            "llm_thinking_enabled": getattr(llm_provider, "enable_thinking", None),
            "llm_generate_reply": conversation_generate_model_reply,
            "product_database": "ready",
            "auth_mode": "session",
            "llm_calls_per_turn": 2 if conversation_generate_model_reply else 1}


def _decorate_menu(result: dict[str, Any], profile: dict[str, Any], account_id: str | None) -> dict[str, Any]:
    fridge = product_store.list_fridge(account_id) if account_id else []
    key = "current_menu" if "current_menu" in result else "menu"
    menu = []
    for base in result.get(key, []):
        recipe_item = repository.get(str(base.get("recipe_id", "")))
        menu.append(recipe_presenter.present(recipe_item, profile, fridge, base) if recipe_item else base)
        if result.get("model_source") == "local" and base.get("gateway_reason"):
            menu[-1]["recommendation_reason"] = base["gateway_reason"]
    result[key] = menu
    if key == "current_menu":
        result["menu"] = menu
    return result


def _with_fridge_context(query: str, account: Any | None) -> str:
    """Expose owned inventory to the planner only when the user asks to use it."""
    if account is None or not any(term in query for term in ("冰箱", "现有食材", "家里有", "手头")):
        return query
    names = [str(item.get("ingredient_name", "")).strip()
             for item in product_store.list_fridge(account.id)]
    names = [name for name in names if name][:20]
    return f"{query}；现有{'、'.join(names)}，优先使用这些食材" if names else query


def _optional_account(http_request: Request) -> Any | None:
    authorization = http_request.headers.get("authorization", "")
    if not authorization.lower().startswith("bearer "):
        return None
    account = product_store.account_for_token(authorization.split(" ", 1)[1])
    if account is None:
        raise HTTPException(401, "登录状态已失效，请重新登录")
    return account


def _enforce_profile_scope(http_request: Request, requested_profile_id: str) -> Any | None:
    account = _optional_account(http_request)
    if account is not None and (account.role != "USER" or account.profile_id != requested_profile_id):
        raise HTTPException(403, "健康档案仅限所属用户访问")
    return account


def _planning_profile(request: RecommendationRequest, account: Any | None) -> dict[str, Any]:
    profile = request.profile or profiles.get(request.user_id)
    if profile is None:
        raise HTTPException(404, "用户不存在且未提供 profile")
    if account is not None:
        return {**profile, **product_store.profile_override(request.user_id)}
    return profile


@app.post("/v1/recommendations/single")
def recommend(request: RecommendationRequest, http_request: Request) -> dict[str, Any]:
    account = _enforce_profile_scope(http_request, request.user_id)
    profile = _planning_profile(request, account)
    started = time.perf_counter()
    result = single_service.recommend(
        profile, _with_fridge_context(request.query, account), dish_count=request.dish_count
    )
    _decorate_menu(result, profile, account.id if account else None)
    if account:
        product_store.log_recommendation(
            account.id, "单餐", request.query, [str(item["recipe_id"]) for item in result["menu"]],
            (time.perf_counter() - started) * 1000,
        )
    return result


@app.post("/v1/conversations/{conversation_id}/turns")
def conversation(conversation_id: str, request: RecommendationRequest, http_request: Request) -> dict[str, Any]:
    from app.conversation.service import REPLY_MODE as _RM
    _RM.brief = bool(getattr(request, "brief", True))
    # 流式端点已经要求 defer，就不要被"详细模式"改回同步生成
    _RM.mode = "defer" if (getattr(_RM, "force_defer", False) or getattr(request, "brief", True)) else "model"
    try:
        result = _conversation_inner(conversation_id, request, http_request)
    finally:
        _RM.mode = "model"
    if getattr(request, "brief", True) and result.get("menu"):
        result["assistant_message"] = _brief_summary(result)
    return result


def _conversation_inner(conversation_id: str, request: RecommendationRequest, http_request: Request) -> dict[str, Any]:
    account = _enforce_profile_scope(http_request, request.user_id)
    profile = _planning_profile(request, account)
    # Competition fixtures and each signed-in family have independent conversation histories.
    scoped_id = json.dumps(["account" if account else "fixture", account.id if account else request.user_id,
                            conversation_id], ensure_ascii=False)
    lock = sync_conversation_locks.setdefault(scoped_id, threading.Lock())
    # 只有调用方真的传了 dish_count 才按它来；没传就交给"按人数定菜数"的规则。
    explicit_count = request.dish_count if "dish_count" in request.model_fields_set else None
    with lock:
        if request.use_account_model and account is None:
            raise HTTPException(401, "请先登录再使用账号的模型设置。")
        recent_counts: dict[str, int] = {}
        if account is not None:
            existing_state = conversation_store.get(scoped_id)
            session_ids = set(existing_state.current_menu) | {
                rid for snap in existing_state.menu_history for rid in snap
            }
            recent_counts = product_store.recent_recommended_recipe_counts(
                account.id, exclude_recipe_ids=session_ids,
            )
        if request.use_account_model and diet_gateway.use_local(scoped_id, product_store, account):
            if account.profile_id not in profiles:
                raise HTTPException(422, "此账号尚未关联膳食网关支持的健康档案。")
            profile = {**profiles[account.profile_id], **product_store.profile_override(account.profile_id)}
            if recent_counts:
                profile["_recent_recipe_counts"] = recent_counts
            result = diet_gateway.turn(scoped_id, conversation_service, profile, account.profile_id,
                                       _with_fridge_context(request.query, account), explicit_count,
                                       request.client_message_id)
        elif chain_engine_enabled():
            if recent_counts:
                profile = {**profile, "_recent_recipe_counts": recent_counts}
            result = _get_diet_chain().turn(
                scoped_id, profile, _with_fridge_context(request.query, account), explicit_count,
                client_message_id=request.client_message_id,
                remove_constraint_id=request.remove_constraint_id,
            )
        else:
            result = conversation_service.turn(
                scoped_id, profile, _with_fridge_context(request.query, account), explicit_count,
                client_message_id=request.client_message_id,
                remove_constraint_id=request.remove_constraint_id,
                recent_recipe_counts=recent_counts or None,
            )
    result["conversation_id"] = conversation_id
    for key in ("state_before", "state_after"):
        if isinstance(result.get(key), dict) and "conversation_id" in result[key]:
            result[key] = {**result[key], "conversation_id": conversation_id}
    _decorate_menu(result, profile, account.id if account else None)
    if account:
        product_store.log_conversation(
            conversation_id, account.id, request.query, str(result.get("assistant_message", "")),
            str(result.get("intent", {}).get("action", "")),
        )
        product_store.log_recommendation(
            account.id, "智能对话", request.query,
            [str(item["recipe_id"]) for item in result.get("current_menu", [])],
            float(result.get("performance_ms", {}).get("end_to_end_ms") or 0),
        )
    return result


@app.get("/ready")
def ready() -> dict[str, Any]: return {"ready": bool(repository.recipes), "index": single_service.retriever.dense.vectors.shape[0] == len(repository.recipes)}


@app.post("/api/v1/local-model/conversations/{conversation_id}/turns")
def local_model_turn(conversation_id: str, payload: GatewayTurnInput, http_request: Request) -> dict[str, Any]:
    account = _optional_account(http_request)
    if account is None:
        raise HTTPException(401, "请先登录")
    if account.role != "USER" or account.profile_id not in profiles:
        raise HTTPException(403, "此入口仅供已关联个人档案的用户使用")
    profile = {**profiles[account.profile_id], **product_store.profile_override(account.profile_id)}
    key = json.dumps(["gateway", account.id, conversation_id])
    with sync_conversation_locks.setdefault(key, threading.Lock()):
        existing_state = conversation_store.get(key)
        session_ids = set(existing_state.current_menu) | {
            rid for snap in existing_state.menu_history for rid in snap
        }
        recent_counts = product_store.recent_recommended_recipe_counts(
            account.id, exclude_recipe_ids=session_ids,
        )
        if recent_counts:
            profile["_recent_recipe_counts"] = recent_counts
        result = diet_gateway.turn(key, conversation_service, profile, account.profile_id,
                                   _with_fridge_context(payload.text or "", account), None,
                                   payload.client_message_id, payload.constraints)
    result["conversation_id"] = conversation_id
    return _decorate_menu(result, profile, account.id)


@app.get("/readyz")
def readyz() -> dict[str, Any]:
    if not repository.recipes or single_service.retriever.dense.vectors.shape[0] != len(repository.recipes):
        raise HTTPException(503, "NOT READY")
    return {"ready": True, "recipes_loaded": len(repository.recipes), "profiles_loaded": len(profiles), "index": "ready"}




@app.get("/metrics")
def metrics() -> dict[str, Any]:
    return {"recipes": len(repository.recipes), "users": len(profiles),
            "conversations": len(conversation_store.states) + len(household_conversation_store.states),
            "single_conversations": len(conversation_store.states),
            "household_conversations": len(household_conversation_store.states)}


@app.post("/api/v1/admin/debug/reset-conversation")
def debug_reset_conversation(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    """压力测试用：清掉某个用户的对话状态（管理员或本机调用）。"""
    account = _optional_account(request)
    target = str(payload.get("user_id") or "")
    client = request.client.host if request.client else ""
    allowed = (account is not None and getattr(account, "role", "") == "ADMIN") or client in ("127.0.0.1", "::1")
    if not allowed:
        raise HTTPException(403, "仅管理员或本机可调用")
    cleared = 0
    for key in list(conversation_store.states.keys()):
        try:
            parts = json.loads(key)
            if str(parts[2]) == target:
                conversation_store.states.pop(key, None)
                cleared += 1
        except Exception:
            continue
    return {"cleared": cleared, "user_id": target}


@app.get("/api/v1/users")
def users(request: Request) -> list[dict[str, Any]]:
    account = _optional_account(request)
    if account is None:
        raise HTTPException(401, "请先登录")
    if account.role != "USER":
        raise HTTPException(403, "健康档案仅限所属用户访问")
    profile = profiles.get(str(account.profile_id))
    return [{**profile, **product_store.profile_override(account.profile_id)}] if profile else []


@app.get("/api/v1/users/{user_id}")
def user(user_id: str, request: Request) -> dict[str, Any]:
    if _enforce_profile_scope(request, user_id) is None:
        raise HTTPException(401, "请先登录")
    if user_id not in profiles: raise HTTPException(404, "用户不存在")
    return {**profiles[user_id], **product_store.profile_override(user_id)}


@app.get("/api/v1/recipes")
def recipes(q: str = "", offset: int = 0, limit: int = 20) -> dict[str, Any]:
    items = [x for x in repository.recipes if not q or q in x.document]
    return {"total": len(items), "items": [
        recipe_presenter.present(x, base=single_service._menu_item(x, {}, q, [], []))
        for x in items[offset:offset+min(limit, 100)]
    ]}


@app.get("/api/v1/recipes/{recipe_id}")
def recipe(recipe_id: str) -> dict[str, Any]:
    item = repository.get(recipe_id)
    if not item: raise HTTPException(404, "菜谱不存在")
    product_store.log_recipe_click(None, recipe_id)
    return recipe_presenter.present(item, base=single_service._menu_item(item, {}, "", [], []))


_langchain_retriever: Any | None = None
_langchain_retriever_lock = threading.Lock()


def _get_langchain_retriever():
    """LangChain Retriever 单例：复用推荐链路的 BM25 + FAISS 索引，不重复加载向量。"""
    global _langchain_retriever
    if _langchain_retriever is None:
        with _langchain_retriever_lock:
            if _langchain_retriever is None:
                from app.rag import build_langchain_retriever
                _langchain_retriever = build_langchain_retriever(
                    repository, hybrid=single_service.retriever)
    return _langchain_retriever


@app.get("/api/v1/rag/retrieve")
def rag_retrieve(q: str, top_k: int = Query(8, ge=1, le=30)) -> dict[str, Any]:
    """LangChain Retriever 召回的菜谱（报告 p8「LangChain 编排引擎」/ p11 多链协同）。

    与推荐主链路共用同一个 HybridRetriever（BM25 + FAISS），
    这里只把召回结果包成 LangChain ``Document``，证明框架在运行期真的被调用。
    """
    if not q.strip():
        raise HTTPException(400, "q 不能为空")
    try:
        retriever = _get_langchain_retriever()
        retriever.top_k = top_k
        documents = retriever.invoke(q)
    except ImportError as exc:
        raise HTTPException(503, "未安装 langchain-core，LangChain 检索不可用") from exc
    except Exception as exc:
        raise HTTPException(500, f"LangChain 检索失败: {type(exc).__name__}") from exc
    return {
        "query": q,
        "framework": "langchain_core.retrievers.BaseRetriever",
        "total": len(documents),
        "items": [
            {
                "recipe_id": document.metadata.get("recipe_id"),
                "name": document.metadata.get("name"),
                "taste_tags": document.metadata.get("taste_tags"),
                "meal_tags": document.metadata.get("meal_tags"),
                "content": document.page_content,
            }
            for document in documents
        ],
    }


_diet_chain: Any | None = None
_diet_chain_lock = threading.Lock()


def chain_engine_enabled() -> bool:
    """``CHAIN_ENGINE=langchain`` 时对话入口走 LangChain 编排；``legacy`` 走原路径。"""
    return os.getenv("CHAIN_ENGINE", "langchain").strip().lower() in {
        "1", "true", "yes", "on", "langchain",
    }


def _get_diet_chain():
    """LangChain 编排单例。模型不可用时链退化为纯规则，不报错。"""
    global _diet_chain
    if _diet_chain is None:
        with _diet_chain_lock:
            if _diet_chain is None:
                from app.chain.llm import build_chat_model, build_reply_model
                from app.chain.pipeline import DietChain

                _diet_chain = DietChain(
                    conversation_service,
                    intent_llm=build_chat_model(temperature=0.0, max_tokens=450),
                    reply_llm=build_reply_model(),
                    threshold=float(os.getenv("CHAIN_RULE_THRESHOLD", "0.75")),
                    reply_mode=os.getenv("CHAIN_REPLY_MODE", "service").strip().lower(),
                )
    return _diet_chain


@app.get("/api/v1/chain/status")
def chain_status() -> dict[str, Any]:
    """展示 LangChain 编排的真实结构——答辩现场可直接开这一页。"""
    from app.chain.llm import active_model_names

    chain = _get_diet_chain()
    retriever = chain.retrieve_chain.retriever
    return {
        "engine": "langchain",
        "enabled": chain_engine_enabled(),
        "stages": [type(step).__name__ for step in getattr(chain.runnable, "steps", [])],
        "intent": {
            "framework": "langchain_core.runnables.RunnableBranch",
            "rule_threshold": chain.intent_chain.threshold,
            "llm_fallback": chain.intent_chain.llm_recognizer is not None,
            "escalation_rate": round(chain.intent_chain.escalation_rate, 4),
        },
        "retrieve": {
            "framework": type(retriever).__name__,
            "retrievers": [type(item).__name__ for item in getattr(retriever, "retrievers", [])],
            "weights": list(getattr(retriever, "weights", [])),
        },
        "reply": {
            "framework": "ChatPromptTemplate | ChatOpenAI | StrOutputParser",
            "mode": chain.reply_mode,
            "llm_available": chain.reply_chain.runnable is not None,
        },
        "models": active_model_names(),
    }


@app.get("/api/v1/chain/recognize")
def chain_recognize(message: str, menu: str = "") -> dict[str, Any]:
    """单独调用意图链，返回来源（RULE/LLM）与耗时，用于对比演示。"""
    if not message.strip():
        raise HTTPException(400, "message 不能为空")
    names = [item.strip() for item in menu.split(",") if item.strip()]
    return _get_diet_chain().recognize(message, names)


@app.get("/api/v1/chain/retrieve")
def chain_retrieve(q: str, top_k: int = Query(8, ge=1, le=30)) -> dict[str, Any]:
    """走 LangChain ``EnsembleRetriever``（字面 + 向量加权 RRF）的召回。"""
    if not q.strip():
        raise HTTPException(400, "q 不能为空")
    chain = _get_diet_chain()
    chain.retrieve_chain.top_k = top_k
    return {"query": q, **chain.retrieve_chain.invoke(q)}


@app.get("/api/v1/knowledge-graph/status")
def knowledge_graph_status() -> dict[str, Any]:
    return knowledge_graph.status({"recipes": len(repository.recipes)})


@app.get("/api/v1/knowledge-graph")
def knowledge_graph_view(
    query: str = "",
    recipe_limit: int = Query(default=12, ge=1, le=30),
    edge_limit: int = Query(default=88, ge=1, le=170),
) -> dict[str, Any]:
    try:
        return knowledge_graph.graph(query, recipe_limit, edge_limit)
    except KnowledgeGraphUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(503, "菜谱图谱查询失败，请稍后重试。") from exc


app.add_api_route("/api/v1/recommend/single", recommend, methods=["POST"])


def _brief_summary(result: dict[str, Any]) -> str:
    """简洁模式：不调模型，直接按最终菜单生成一句话（快且不会口是心非）"""
    menu = result.get("menu") or []
    if not menu:
        return str(result.get("assistant_message") or "")
    names = "、".join(str(x.get("name")) for x in menu[:6])
    mins = [int(x.get("estimated_minutes") or 0) for x in menu]
    total = (max(mins) + (len(mins) - 1) * 3) if mins else 0
    text = "配了 %d 道：%s，约 %d 分钟。" % (len(menu), names, total)
    notes = (result.get("v4_gate") or {}).get("notes") or []
    if notes:
        text += " " + "；".join(str(n) for n in notes[:2])
    return text


def _sse(event: str, data: dict[str, Any]) -> str:
    return "event: %s\ndata: %s\n\n" % (event, json.dumps(data, ensure_ascii=False))


@app.post("/v1/conversations/{conversation_id}/turns/stream")
def conversation_stream(conversation_id: str, payload: RecommendationRequest, request: Request):
    """前端单聊用的流式入口（与 /v1/conversations/{id}/turns 同参数）。"""
    return _stream_turn(lambda: conversation(conversation_id, payload, request), payload)


@app.post("/api/v1/chat/stream")
def chat_stream(payload: RecommendationRequest, request: Request):
    """流式版：菜单一次算完，话术逐 token 推送。"""
    return _stream_turn(lambda: conversation(payload.user_id, payload, request), payload)


def _stream_turn(run_turn, payload: RecommendationRequest):
    """流式：先推轻量进度（step），再推菜单（meta），最后逐 token 推正文（delta）。"""
    from fastapi.responses import StreamingResponse

    def event_stream():
        import queue as _queue
        import threading as _threading
        from app.conversation.service import REPLY_MODE, PROGRESS

        steps: _queue.Queue = _queue.Queue()
        box: dict = {}

        def _runner() -> None:
            # 线程局部变量必须在工作线程里设置，否则主线程设的值这里看不到
            REPLY_MODE.mode = "defer"
            REPLY_MODE.force_defer = True
            REPLY_MODE.brief = bool(payload.brief)
            PROGRESS.cb = lambda label: steps.put(label)
            try:
                box["result"] = run_turn()
            except Exception as exc:
                box["error"] = exc
            finally:
                PROGRESS.cb = None
                REPLY_MODE.force_defer = False
                REPLY_MODE.mode = "model"
        worker = _threading.Thread(target=_runner, daemon=True)
        worker.start()
        try:
            while worker.is_alive() or not steps.empty():
                try:
                    label = steps.get(timeout=0.12)
                except _queue.Empty:
                    continue
                yield _sse("step", {"label": label})
            worker.join(timeout=1)
        finally:
            pass

        if "error" in box:
            yield _sse("error", {"message": str(box["error"])})
            return
        result = box.get("result") or {}

        if os.getenv("V4_GATE", "1").strip() != "0":
            try:
                from app.v4_gate import apply_gate
                profile = profiles.get(str(payload.user_id)) or (payload.profile or {})
                if profile:
                    result = apply_gate(profile, payload.query, result, repository)
            except Exception:
                pass
        if payload.brief and result.get("menu"):
            result["assistant_message"] = _brief_summary(result)

        ctx = result.pop("_reply_context", None)
        notes = (result.get("v4_gate") or {}).get("notes") or []
        safe_text = str(result.get("assistant_message") or "")
        menu = result.get("menu") or []
        yield _sse("meta", {"menu": menu, "notes": notes, "turn_id": result.get("turn_id"),
                            "v4_gate": result.get("v4_gate")})

        if payload.brief and menu:
            text = _brief_summary(result)
            for i in range(0, len(text), 8):
                yield _sse("delta", {"t": text[i:i + 8]})
                time.sleep(0.02)
            merged = dict(result)
            merged["assistant_message"] = text
            merged.pop("_reply_context", None)
            yield _sse("done", {"message": text, "response": merged})
            return

        provider = getattr(conversation_service, "semantic_provider", None)
        produced: list[str] = []
        if ctx and provider is not None and hasattr(provider, "generate_reply_stream"):
            try:
                for token in provider.generate_reply_stream(ctx, brief=bool(payload.brief)):
                    produced.append(token)
                    yield _sse("delta", {"t": token})
            except Exception:
                pass
        text = "".join(produced).strip()
        if not text:
            text = safe_text
            if text:
                yield _sse("delta", {"t": text})
        merged = dict(result)
        merged["assistant_message"] = text
        merged.pop("_reply_context", None)
        yield _sse("done", {"message": text, "response": merged})

    return StreamingResponse(event_stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/v1/chat")
def chat(payload: RecommendationRequest, request: Request) -> dict[str, Any]:
    from app.conversation.service import REPLY_MODE
    REPLY_MODE.brief = bool(payload.brief)
    # 简洁模式不调模型写话术：省 1.1s，且保证话术与最终菜单一致
    REPLY_MODE.mode = "defer" if payload.brief else "model"
    try:
        result = conversation(payload.user_id, payload, request)
    finally:
        REPLY_MODE.mode = "model"
    # V4 出口终检：过敏/忌口/菜数/汤/总时长在返回前再硬卡一次（V4_GATE=0 可关闭）
    if os.getenv("V4_GATE", "1").strip() != "0":
        try:
            from app.v4_gate import apply_gate
            profile = profiles.get(str(payload.user_id)) or (payload.profile or {})
            if profile:
                result = apply_gate(profile, payload.query, result, repository)
        except Exception:
            import logging
            logging.getLogger(__name__).warning("v4_gate failed; returning raw response", exc_info=True)
    if payload.brief and result.get("menu"):
        result["assistant_message"] = _brief_summary(result)
    # 冲突结构化 + 落库：以前只写在话术里，系统自己记不住
    try:
        from app import v4_conflicts
        _conflicts = v4_conflicts.detect(payload.query, result)
        if _conflicts:
            result["conflicts"] = _conflicts
            v4_conflicts.record(result.get("conversation_id") or payload.user_id,
                                payload.user_id, result.get("turn_id"), _conflicts)
    except Exception:
        pass
    return result


@app.post("/api/v1/index/build")
def build_index() -> dict[str, Any]:
    single_service.retriever.dense.build_or_load(force=True)
    return {"status": "built", "documents": len(repository.recipes)}


@app.get("/api/v1/index/status")
def index_status() -> dict[str, Any]: return {"ready": single_service.retriever.dense.vectors.shape[0] == len(repository.recipes), "documents": len(repository.recipes)}


app.include_router(create_product_router(
    product_store, repository, single_service, profiles,
))
app.include_router(create_household_health_router(
    product_store, repository, single_service, household_conversation_service, profiles, diet_gateway,
))
app.include_router(create_reporting_router(product_store, repository, profiles))
evaluation_router = create_evaluation_router(repository, profiles, single_service, llm_provider)
app.include_router(evaluation_router)


# ===== V3 部署适配：托管前端构建产物（SPA）=====
from pathlib import Path as _Path
from fastapi.staticfiles import StaticFiles as _StaticFiles
from fastapi.responses import FileResponse as _FileResponse

_FRONTEND_BUILD = _Path(__file__).resolve().parent.parent / "frontend" / "build"
if _FRONTEND_BUILD.is_dir():
    if (_FRONTEND_BUILD / "assets").is_dir():
        app.mount("/assets", _StaticFiles(directory=str(_FRONTEND_BUILD / "assets")), name="assets")

    def _is_reserved(path: str) -> bool:
        return path.startswith(("api/", "v1/", "docs", "openapi.json", "redoc", "health", "readyz"))

    @app.get("/{full_path:path}", include_in_schema=False)
    def _spa_fallback(full_path: str):
        target = _FRONTEND_BUILD / full_path
        if full_path and target.is_file():
            return _FileResponse(str(target))
        if _is_reserved(full_path):
            from fastapi import HTTPException
            raise HTTPException(status_code=404)
        return _FileResponse(str(_FRONTEND_BUILD / "index.html"))
