from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, ValidationError

from app.evaluation_api.agent import EvaluationAgent
from app.evaluation_api.store import EvaluationSessionError, EvaluationSessionStore
from app.llm import LLMRequiredError

logger = logging.getLogger(__name__)


class EvaluationRequest(BaseModel):
    model: str = "fotile-diet-agent"
    userid: str | int | None = None
    user_id: str | int | None = None
    user: str | None = None
    query: str | None = Field(default=None, min_length=1, max_length=6000)
    messages: list[dict[str, Any]] = Field(default_factory=list, max_length=64)
    stream: bool = False
    session_id: str | None = Field(default=None, max_length=128)
    conversation_id: str | None = Field(default=None, max_length=128)
    metadata: dict[str, Any] = Field(default_factory=dict)
    request_id: str | None = Field(default=None, max_length=128)
    response_format: dict[str, Any] | None = None


def error_body(message: str, code: str, param: str | None = None) -> dict[str, Any]:
    return {"error": {"message": message, "type": "invalid_request_error" if code not in
                     {"model_unavailable", "server_error"} else "server_error", "param": param, "code": code}}


def normalize_user_id(value: Any, profiles: dict[str, Any]) -> str:
    text = str(value or "").strip().lower()
    match = re.fullmatch(r"(?:user)?0*([1-9]\d*)", text)
    normalized = str(int(match.group(1))) if match else text
    if normalized not in profiles:
        raise EvaluationSessionError("userid 必须是指定档案1到50（也支持user01到user50），不使用默认用户。",
                                     "unknown_user", 400)
    return normalized


def create_evaluation_router(repository, profiles, recommender, provider) -> APIRouter:
    router = APIRouter(tags=["正式评测 OpenAI 兼容接口"])
    root = Path(__file__).resolve().parents[2]
    path = Path(os.getenv("EVALUATION_DATABASE_PATH", "data/evaluation_sessions.db"))
    if not path.is_absolute():
        path = root / path
    sessions = EvaluationSessionStore(path, int(os.getenv("EVALUATION_SESSION_TTL_SECONDS", "86400")))
    agent = EvaluationAgent(repository, recommender, provider, sessions)
    # Expose for deterministic test injection, NOT via HTTP.
    router.evaluation_agent = agent
    locks: dict[str, threading.Lock] = {}
    lock_guard = threading.Lock()
    concurrency = threading.BoundedSemaphore(int(os.getenv("EVALUATION_MAX_CONCURRENCY", "8")))

    def check_auth(request: Request) -> None:
        key = os.getenv("EVALUATION_API_KEY", "")
        if key and not hmac.compare_digest(request.headers.get("authorization", ""), "Bearer " + key):
            raise EvaluationSessionError("评测访问令牌无效。", "invalid_api_key", 401)

    @router.get("/v1/models")
    async def models(request: Request):
        try:
            check_auth(request)
        except EvaluationSessionError as exc:
            return JSONResponse(error_body(str(exc), exc.code), status_code=exc.status)
        return {"object": "list", "data": [{"id": "fotile-diet-agent", "object": "model", "created": 0,
                                             "owned_by": "fotile-dietary-team"}]}

    @router.get("/v1/evaluation/health")
    async def health():
        return {"status": "ok", "api_release": "competition-2026-10-08", "recipes": len(repository.recipes),
                "users": len(profiles), "session_storage": "sqlite", "nutrition_mode": "INGREDIENT_PORTION_ESTIMATE",
                "authentication_required": bool(os.getenv("EVALUATION_API_KEY"))}

    @router.get("/v1/recipes")
    async def catalog(request: Request, offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=200)):
        try:
            check_auth(request)
        except EvaluationSessionError as exc:
            return JSONResponse(error_body(str(exc), exc.code), status_code=exc.status)
        original = [recipe for recipe in repository.recipes if not recipe.source_file.startswith("external:")]
        return {"object": "list", "total": len(original), "offset": offset,
                "data": [{"id": recipe.recipe_id, "name": recipe.name, "source_row": recipe.source_row}
                         for recipe in original[offset:offset + limit]]}

    @router.post("/v1/chat/completions", summary="正式评测：用户档案绑定的多轮膳食规划",
                 openapi_extra={"requestBody": {"required": True, "content": {
                     "application/json": {"schema": EvaluationRequest.model_json_schema(), "example": {
                         "model": "fotile-diet-agent", "userid": "user01",
                         "query": "高蛋白低脂的一天三餐", "stream": True}}}},
                     "description": "首次不传session_id；后续传回服务器生成的session_id。userid必填。"})
    @router.post("/api/v1/chat/completions", include_in_schema=False)
    async def completions(request: Request):
        try:
            check_auth(request)
            payload = EvaluationRequest.model_validate(await request.json())
            if payload.model != "fotile-diet-agent":
                raise EvaluationSessionError("请选择fotile-diet-agent模型。", "model_not_found", 404)
            raw_user = (payload.userid or payload.user_id or payload.user or request.headers.get("x-user-id")
                        or payload.metadata.get("userid") or payload.metadata.get("user_id"))
            user_id = normalize_user_id(raw_user, profiles)
            session_id = (payload.session_id or payload.conversation_id or request.headers.get("x-conversation-id")
                          or payload.metadata.get("session_id") or payload.metadata.get("conversation_id"))
            user_messages = [item.get("content") for item in payload.messages if item.get("role") == "user"]
            query = payload.query or (user_messages[-1] if user_messages else None)
            if not isinstance(query, str) or not query.strip() or len(query) > 6000:
                raise EvaluationSessionError("提供非空query或messages中的user文本，最长6000字符。", "invalid_query")
            if not session_id and len(user_messages) > 1:
                raise EvaluationSessionError("多轮请求需传回服务器生成的session_id；首次只发送当前一条消息。",
                                             "session_required")
            if payload.response_format and payload.response_format.get("type") not in {"text", "json_object"}:
                raise EvaluationSessionError("支持response_format.type=text或json_object。", "unsupported_response_format")
            session_id = sessions.resolve(user_id, session_id)
        except EvaluationSessionError as exc:
            return JSONResponse(error_body(str(exc), exc.code), status_code=exc.status)
        except (ValidationError, json.JSONDecodeError, ValueError, TypeError):
            return JSONResponse(error_body("请求字段格式错误，请参考接口文档。", "invalid_request"), status_code=400)

        completion_id, created = "chatcmpl-" + uuid.uuid4().hex, int(time.time())
        headers = {"X-Conversation-ID": session_id, "X-Session-ID": session_id,
                   "Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}

        async def run():
            with lock_guard:
                session_lock = locks.setdefault(session_id, threading.Lock())
            def work():
                with concurrency, session_lock:
                    return agent.turn(session_id, user_id, profiles[user_id], query.strip(), payload.request_id)
            return await asyncio.to_thread(work)

        def chunk(content: str | None = None, *, final: bool = False, result=None):
            delta = {} if final else ({"role": "assistant"} if content is None else {"content": content})
            value = {"id": completion_id, "object": "chat.completion.chunk", "created": created,
                     "model": payload.model, "session_id": session_id, "conversation_id": session_id,
                     "choices": [{"index": 0, "delta": delta, "finish_reason": "stop" if final else None}]}
            if result is not None:
                value["result"] = result
            return "data: " + json.dumps(value, ensure_ascii=False) + "\n\n"

        if not payload.stream:
            try:
                result = await run()
            except LLMRequiredError as exc:
                return JSONResponse(error_body(str(exc), "model_unavailable"), status_code=503, headers=headers)
            except ValueError as exc:
                return JSONResponse(error_body(str(exc), "invalid_request"), status_code=400, headers=headers)
            except Exception:
                logger.exception("Evaluation planning failed; session=%s", session_id)
                return JSONResponse(error_body("规划服务异常，本轮未生成成功结果。", "server_error"),
                                    status_code=500, headers=headers)
            return JSONResponse({"id": completion_id, "object": "chat.completion", "created": created,
                "model": payload.model, "choices": [{"index": 0, "message": {"role": "assistant",
                "content": json.dumps(result, ensure_ascii=False)}, "finish_reason": "stop"}],
                "session_id": session_id, "conversation_id": session_id, "result": result}, headers=headers)

        async def generate():
            yield chunk()  # Role event is NOT a content token, never counted as model TTFT.
            task = asyncio.create_task(run())
            try:
                while not task.done():
                    done, _ = await asyncio.wait({task}, timeout=4)
                    if not done:
                        yield ": keep-alive\n\n"  # SSE comment, not simulated model output.
                result = await task
                content = json.dumps(result, ensure_ascii=False)
                for offset in range(0, len(content), 256):
                    yield chunk(content[offset:offset + 256])
                yield chunk(final=True, result=result)
            except LLMRequiredError as exc:
                yield "data: " + json.dumps(error_body(str(exc), "model_unavailable"), ensure_ascii=False) + "\n\n"
            except ValueError as exc:
                yield "data: " + json.dumps(error_body(str(exc), "invalid_request"), ensure_ascii=False) + "\n\n"
            except Exception:
                logger.exception("Evaluation streaming failed; session=%s", session_id)
                yield "data: " + json.dumps(error_body("规划服务异常，本轮未生成成功结果。", "server_error"),
                                           ensure_ascii=False) + "\n\n"
            finally:
                # A disconnected client cannot safely cancel a running synchronous model request.
                # Await the task so its session lock is held until the transaction finishes.
                if not task.done():
                    await asyncio.shield(task)
            yield "data: [DONE]\n\n"

        return StreamingResponse(generate(), media_type="text/event-stream", headers=headers)

    return router
