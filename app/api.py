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
from app.product.router import create_product_router
from app.product.services import RecipePresenter
from app.product.store import ProductStore
from app.recommendation import (
    GroupConversationRecommendationAdapter,
    GroupMealRecommendationService,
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
# 菜谱导入/审核功能已下线：库里遗留的 "已通过" 外部菜谱不再注入推荐池，
# 否则运营侧已经没有入口去审核或撤回它们。
single_service = SingleMealRecommendationService(repository)
group_service = GroupMealRecommendationService(repository)
disabled_recipe_ids = {
    recipe_id for recipe_id, extension in product_store.list_recipe_extensions().items()
    if extension.get("active") is False
}
single_service.disabled_recipe_ids.update(disabled_recipe_ids)
group_service.single.disabled_recipe_ids.update(disabled_recipe_ids)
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
group_conversation_store = ConversationStore()
group_conversation_service = ConversationAgentService(
    repository,
    GroupConversationRecommendationAdapter(group_service),
    group_conversation_store,
    llm_provider,
    require_llm=conversation_llm_required,
    generate_model_reply=conversation_generate_model_reply,
)
household_conversation_store = ConversationStore()
household_conversation_service = ConversationAgentService(
    repository,
    HouseholdConversationRecommendationAdapter(group_service),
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
    user_id: str
    query: str = Field(min_length=1)
    dish_count: int = Field(default=3, ge=1, le=12)
    profile: dict[str, Any] | None = None
    client_message_id: str | None = Field(default=None, max_length=128)
    remove_constraint_id: str | None = Field(default=None, max_length=128)


class GroupRecommendationRequest(BaseModel):
    participant_count: int | None = Field(default=None, ge=1, le=30)
    query: str = Field(min_length=1)
    dish_count: int = Field(default=6, ge=1, le=12)
    # Kept only for compatibility with existing evaluation clients. Profile data is not loaded.
    user_ids: list[str] = Field(default_factory=list)
    client_message_id: str | None = Field(default=None, max_length=128)
    remove_constraint_id: str | None = Field(default=None, max_length=128)


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "recipes": len(repository.recipes), "users": len(profiles),
            "api_release": "competition-2026-10-08", "feature_family_health": True,
            "neo4j_configured": knowledge_graph.configured,
            "llm": type(llm_provider).__name__, "llm_configured": not isinstance(llm_provider, LocalRuleFallbackProvider),
            "llm_conversation_required": conversation_llm_required,
            "llm_intent_model": getattr(llm_provider, "intent_model", getattr(llm_provider, "model", None)),
            "llm_reply_model": getattr(llm_provider, "reply_model", getattr(llm_provider, "model", None)),
            "llm_thinking_enabled": getattr(llm_provider, "enable_thinking", None),
            "llm_generate_reply": conversation_generate_model_reply,
            "product_database": "ready",
            "auth_mode": "session",
            "llm_calls_per_turn": 2 if conversation_generate_model_reply else 1}


def _decorate_menu(result: dict[str, Any], profile: dict[str, Any], user_id: str | None,
                   account_id: str | None = None) -> dict[str, Any]:
    owner_id = account_id or (f"user-{user_id}" if user_id else None)
    fridge = product_store.list_fridge(owner_id) if owner_id else []
    key = "current_menu" if "current_menu" in result else "menu"
    menu = []
    for base in result.get(key, []):
        recipe_item = repository.get(str(base.get("recipe_id", "")))
        menu.append(recipe_presenter.present(recipe_item, profile, fridge, base) if recipe_item else base)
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
    if account is not None and account.role == "USER" and str(account.profile_id) != str(requested_profile_id):
        raise HTTPException(403, "普通用户只能使用自己的健康档案")
    return account


@app.post("/v1/recommendations/single")
def recommend(request: RecommendationRequest, http_request: Request) -> dict[str, Any]:
    account = _enforce_profile_scope(http_request, request.user_id)
    profile = request.profile or profiles.get(request.user_id)
    if profile is None:
        raise HTTPException(404, "用户不存在且未提供 profile")
    started = time.perf_counter()
    result = single_service.recommend(
        profile, _with_fridge_context(request.query, account), dish_count=request.dish_count
    )
    _decorate_menu(result, profile, request.user_id, account.id if account else None)
    product_store.log_recommendation(
        account.id if account else f"user-{request.user_id}", "单餐", request.query,
        [str(item["recipe_id"]) for item in result["menu"]],
        (time.perf_counter() - started) * 1000,
    )
    return result


@app.post("/v1/recommendations/group")
def group(payload: GroupRecommendationRequest) -> dict[str, Any]:
    participant_count = payload.participant_count or len(payload.user_ids)
    if participant_count < 1:
        raise HTTPException(400, "请提供有效的用餐人数")
    legacy_labels = payload.user_ids if payload.participant_count is None else None
    started = time.perf_counter()
    result = group_service.recommend_for_count(
        participant_count,
        payload.query,
        payload.dish_count,
        participant_labels=legacy_labels,
    )
    product_store.log_recommendation(
        None, "多人宴请", payload.query,
        [str(item["recipe_id"]) for item in result["menu"]],
        (time.perf_counter() - started) * 1000,
    )
    return result


@app.post("/v1/conversations/{conversation_id}/turns")
def conversation(conversation_id: str, request: RecommendationRequest, http_request: Request) -> dict[str, Any]:
    account = _enforce_profile_scope(http_request, request.user_id)
    profile = request.profile or profiles.get(request.user_id)
    if profile is None: raise HTTPException(404, "用户不存在且未提供 profile")
    lock = sync_conversation_locks.setdefault(f"single:{conversation_id}", threading.Lock())
    # 只有调用方真的传了 dish_count 才按它来；没传就交给"按人数定菜数"的规则。
    explicit_count = request.dish_count if "dish_count" in request.model_fields_set else None
    with lock:
        if chain_engine_enabled():
            result = _get_diet_chain().turn(
                conversation_id, profile, _with_fridge_context(request.query, account), explicit_count,
                client_message_id=request.client_message_id,
                remove_constraint_id=request.remove_constraint_id,
            )
        else:
            result = conversation_service.turn(
                conversation_id, profile, _with_fridge_context(request.query, account), explicit_count,
                client_message_id=request.client_message_id,
                remove_constraint_id=request.remove_constraint_id,
            )
    _decorate_menu(result, profile, request.user_id, account.id if account else None)
    product_store.log_conversation(
        conversation_id, account.id if account else f"user-{request.user_id}", request.query,
        str(result.get("assistant_message", "")), str(result.get("intent", {}).get("action", "")),
    )
    product_store.log_recommendation(
        account.id if account else f"user-{request.user_id}", "智能对话", request.query,
        [str(item["recipe_id"]) for item in result.get("current_menu", [])],
        float(result.get("performance_ms", {}).get("end_to_end_ms") or 0),
    )
    return result


@app.post("/v1/group-conversations/{conversation_id}/turns")
def group_conversation(conversation_id: str, request: GroupRecommendationRequest) -> dict[str, Any]:
    participant_count = request.participant_count or len(request.user_ids)
    if participant_count < 1:
        raise HTTPException(400, "请提供有效的用餐人数")
    profile = {
        "id": f"anonymous-group-{participant_count}",
        "participant_count": participant_count,
        "_planning_mode": "GROUP_QUERY_ONLY",
        "过敏食材": [], "特殊人群": [], "健康需求": [], "体检指标": {}, "口味偏好": "",
    }
    lock = sync_conversation_locks.setdefault(f"group:{conversation_id}", threading.Lock())
    with lock:
        result = group_conversation_service.turn(
            conversation_id, profile, request.query,
            request.dish_count if "dish_count" in request.model_fields_set else None,
            client_message_id=request.client_message_id,
            remove_constraint_id=request.remove_constraint_id,
        )
    product_store.log_conversation(
        conversation_id, None, request.query, str(result.get("assistant_message", "")),
        str(result.get("intent", {}).get("action", "")),
    )
    product_store.log_recommendation(
        None, "多人宴请对话", request.query,
        [str(item["recipe_id"]) for item in result.get("current_menu", [])],
        float(result.get("performance_ms", {}).get("end_to_end_ms") or 0),
    )
    return result


@app.get("/ready")
def ready() -> dict[str, Any]: return {"ready": bool(repository.recipes), "index": single_service.retriever.dense.vectors.shape[0] == len(repository.recipes)}


@app.get("/readyz")
def readyz() -> dict[str, Any]:
    if not repository.recipes or single_service.retriever.dense.vectors.shape[0] != len(repository.recipes):
        raise HTTPException(503, "NOT READY")
    return {"ready": True, "recipes_loaded": len(repository.recipes), "profiles_loaded": len(profiles), "index": "ready"}




@app.get("/metrics")
def metrics() -> dict[str, Any]:
    return {"recipes": len(repository.recipes), "users": len(profiles),
            "conversations": len(conversation_store.states) + len(group_conversation_store.states),
            "single_conversations": len(conversation_store.states),
            "group_conversations": len(group_conversation_store.states)}


@app.get("/api/v1/admin/conversations/{conversation_id}/trace")
def conversation_trace(conversation_id: str, request: Request, group: bool = False) -> dict[str, Any]:
    account = _optional_account(request)
    if account is None:
        raise HTTPException(401, "请先登录管理员账号")
    if account.role != "ADMIN":
        raise HTTPException(403, "对话追踪仅管理员可查看")
    service = group_conversation_service if group else conversation_service
    return {"conversation_id": conversation_id, "items": service.trace_store.list(conversation_id)}


@app.get("/api/v1/users")
def users(request: Request) -> list[dict[str, Any]]:
    account = _optional_account(request)
    if account is not None and account.role == "USER":
        profile = profiles.get(str(account.profile_id))
        return [profile] if profile else []
    return list(profiles.values())


@app.get("/api/v1/users/{user_id}")
def user(user_id: str, request: Request) -> dict[str, Any]:
    _enforce_profile_scope(request, user_id)
    if user_id not in profiles: raise HTTPException(404, "用户不存在")
    return profiles[user_id]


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
    return knowledge_graph.status({"recipes": len(repository.recipes), "users": len(profiles)})


@app.post("/api/v1/knowledge-graph/sync")
def knowledge_graph_sync(request: Request) -> dict[str, Any]:
    account = _optional_account(request)
    if account is not None and account.role != "ADMIN":
        raise HTTPException(403, "知识图谱同步仅管理员可执行")
    try:
        return knowledge_graph.sync()
    except KnowledgeGraphUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(503, f"Neo4j 同步失败：{exc}") from exc


@app.get("/api/v1/knowledge-graph/profiles")
def profile_knowledge_graph_view(
    request: Request,
    query: str = "",
    profile_limit: int = Query(default=12, ge=1, le=24),
    edge_limit: int = Query(default=96, ge=1, le=180),
) -> dict[str, Any]:
    account = _optional_account(request)
    if account is not None and account.role != "ADMIN":
        raise HTTPException(403, "用户健康图谱仅管理员可查看")
    try:
        return knowledge_graph.profile_graph(query, profile_limit, edge_limit)
    except KnowledgeGraphUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(503, f"Neo4j 用户档案图谱查询失败：{exc}") from exc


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
        raise HTTPException(503, f"Neo4j 图谱查询失败：{exc}") from exc


app.add_api_route("/api/v1/recommend/single", recommend, methods=["POST"])
app.add_api_route("/api/v1/recommend/group", group, methods=["POST"])


@app.post("/api/v1/chat")
def chat(payload: RecommendationRequest, request: Request) -> dict[str, Any]:
    return conversation(payload.user_id, payload, request)


@app.post("/api/v1/index/build")
def build_index() -> dict[str, Any]:
    single_service.retriever.dense.build_or_load(force=True)
    return {"status": "built", "documents": len(repository.recipes)}


@app.get("/api/v1/index/status")
def index_status() -> dict[str, Any]: return {"ready": single_service.retriever.dense.vectors.shape[0] == len(repository.recipes), "documents": len(repository.recipes)}


@app.get("/api/v1/evaluation/latest")
def evaluation_latest() -> dict[str, Any]:
    import json

    from app.core import REPORTS
    path = REPORTS / "latest.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"status": "not_run"}


@app.post("/api/v1/evaluation/run")
def evaluation_run() -> dict[str, Any]:
    from evaluation.harness.run import main
    return main()


app.include_router(create_product_router(
    product_store, repository, single_service, profiles, knowledge_graph, group_service,
))
app.include_router(create_household_health_router(
    product_store, repository, single_service, household_conversation_service, profiles,
))
app.include_router(create_reporting_router(product_store, repository, profiles))
evaluation_router = create_evaluation_router(repository, profiles, single_service, llm_provider)
app.include_router(evaluation_router)
