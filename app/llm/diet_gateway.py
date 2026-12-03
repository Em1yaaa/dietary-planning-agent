"""Adapter for the deployed diet service's /v1/recommend protocol."""
from __future__ import annotations

import copy
import os
import re
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy.orm import Session

from app.conversation import ConversationState
from app.product.models import ModelSourcePreference


class SourceChoice(BaseModel):
    source: Literal["cloud", "local", "default"]


def preference(store, account) -> dict:
    with Session(store.engine) as db:
        default = db.get(ModelSourcePreference, "system")
        default_source = default.source if default else "cloud"
        override = db.get(ModelSourcePreference, "user/" + account.id) if account.role == "USER" else None
        selected = (override.source if override else "default") if account.role == "USER" else default_source
        return {"selected": selected, "effective": default_source if selected == "default" else selected,
                "default": default_source}


def save_preference(store, account, choice: SourceChoice) -> dict:
    if account.role == "ADMIN" and choice.source == "default":
        raise HTTPException(422, "请选择云端 API 或本地模型作为系统默认。")
    if choice.source == "local":
        health = gateway_request("GET", "health")
        if health.get("ok") is not True or health.get("llm_up") is not True:
            raise HTTPException(503, "膳食网关的模型暂未就绪，请稍后再切换。")
    scope = "system" if account.role == "ADMIN" else "user/" + account.id
    with Session(store.engine) as db:
        db.merge(ModelSourcePreference(scope=scope, source=choice.source))
        db.commit()
    return preference(store, account)


def gateway_request(method: str, path: str, payload: dict | None = None) -> dict:
    key = os.getenv("DIET_GATEWAY_API_KEY", "").strip()
    base = os.getenv("DIET_GATEWAY_BASE_URL", "http://127.0.0.1:8090").rstrip("/")
    if not key:
        raise HTTPException(503, "膳食网关尚未配置，请在后端 .env.local 中填写 DIET_GATEWAY_API_KEY。")
    try:
        response = httpx.request(method, f"{base}/v1/{path}", headers={"X-API-Key": key},
                                 json=payload, timeout=httpx.Timeout(120 if method == "POST" else 8, connect=5))
        if response.status_code == 429:
            raise HTTPException(429, "膳食网关请求较多，请稍后重试。")
        if response.status_code in (401, 403):
            raise HTTPException(503, "膳食网关鉴权失败，请检查后端网关密钥。")
        response.raise_for_status()
        result = response.json()
        if isinstance(result, dict) and result.get("ok") is True:
            return result
    except httpx.TimeoutException:
        raise HTTPException(504, "膳食网关响应超时，当前菜单已保留。") from None
    except (httpx.HTTPError, ValueError):
        pass
    raise HTTPException(502, "膳食网关暂时无法返回有效结果，当前菜单已保留。")


class GatewayDish(BaseModel):
    name: str = Field(min_length=1)
    reason: str | None = None
    why: str | None = None
    ingredients: list[str] | None = None
    steps: list[str] | None = None


class GatewayConstraints(BaseModel):
    model_config = ConfigDict(extra="forbid")
    people: int | None = Field(None, ge=1)
    n_dishes: int | None = Field(None, ge=1, le=12)
    need_soup: bool | None = None
    time_cap: int | None = Field(None, gt=0)
    spicy_mode: Literal["none", "at_least_one_spicy", "split"] | None = None
    light: bool | None = None
    rich: bool | None = None
    avoid: list[str] | None = None
    allergens: list[str] | None = None
    health: list[str] | None = None
    crowd: list[str] | None = None
    diet: list[Literal["vegetarian", "vegan", "halal"]] | None = None
    want_cat: list[str] | None = None
    method: list[str] | None = None
    exclude_cat: list[str] | None = None
    only_ingredients: list[str] | None = None
    quality_need: str | None = None
    slot: str | None = None


class GatewayTurnInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str | None = Field(None, min_length=1, max_length=2000)
    constraints: GatewayConstraints | None = None
    client_message_id: str | None = Field(None, max_length=128)

    @model_validator(mode="after")
    def one_input(self):
        if (self.text is None) == (self.constraints is None):
            raise ValueError("text 与 constraints 请选择一种")
        if self.constraints is not None and not self.constraints.model_dump(exclude_none=True):
            raise ValueError("constraints 至少需要一个有效字段")
        return self


class GatewayReply(BaseModel):
    type: Literal["menu", "clarify", "needs_decision"]
    reply: str = Field(min_length=1)
    menu: list[GatewayDish] = Field(default_factory=list)
    options: list[Any] = Field(default_factory=list)
    note: str | None = None
    meta: dict


@dataclass
class GatewayChat:
    state: ConversationState
    remote_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    menu: list[dict] = field(default_factory=list)
    allergens: set[str] = field(default_factory=set)
    previous_requests: dict[str, dict] = field(default_factory=dict)
    restore_context: bool = False


class DietGateway:
    def __init__(self, recommender):
        self.recommender = recommender
        self.by_name = defaultdict(list)
        for recipe in recommender.repository.recipes:
            self.by_name[recipe.name.strip()].append(recipe)
        self.chats: dict[str, GatewayChat] = {}
        self.sources: dict[str, str] = {}

    def use_local(self, key, store, account):
        # Both product routes already hold their conversation lock here.
        if key not in self.sources:
            self.sources[key] = preference(store, account)["effective"]
        return self.sources[key] == "local"

    def turn(self, key, service, profile, profile_id, message, dish_count, client_message_id,
             constraints: GatewayConstraints | None = None):
        chat = self.chats.setdefault(key, GatewayChat(ConversationState(key)))
        if client_message_id and client_message_id in chat.previous_requests:
            return copy.deepcopy(chat.previous_requests[client_message_id])
        if not str(profile_id).isdigit():
            raise HTTPException(422, "此账号尚未关联膳食网关支持的健康档案。")
        state = copy.deepcopy(chat.state)
        old = [self.recommender.repository.get(rid) for rid in state.current_menu]
        intent = service.parser.parse(message, old, bool(old))
        if intent.action.value == "REMOVE_CONSTRAINT":
            state.excluded_ingredients.difference_update(intent.include_ingredients)
            state.excluded_tastes.difference_update(intent.include_tastes)
        state.excluded_ingredients.update(intent.exclude_ingredients)
        state.excluded_categories.update(intent.exclude_categories)
        state.excluded_categories.difference_update(intent.allow_categories)
        if intent.exclude_tastes and not intent.member_constraints:
            state.excluded_tastes.update(intent.exclude_tastes)
        allergens = set(chat.allergens)
        if constraints:
            allergens.update(constraints.allergens or [])
            state.excluded_ingredients.update((constraints.avoid or []) + (constraints.allergens or []))
            if constraints.spicy_mode:
                if constraints.spicy_mode == "none":
                    state.excluded_tastes.add("辣")
                else:
                    state.excluded_tastes.discard("辣")
            if {"vegetarian", "vegan"}.intersection(constraints.diet or []):
                state.excluded_categories.update(("MEAT_DISH", "SEAFOOD_DISH"))
            if "vegan" in (constraints.diet or []):
                state.excluded_categories.update(("EGG_DISH", "DAIRY_DISH"))
            if constraints.only_ingredients:
                state.ingredient_policy = "ONLY_AVAILABLE"
                state.available_ingredients = constraints.only_ingredients
        member_dislikes = {x for p in profile.get("_participant_profiles", []) for x in p.get("dislikes", [])}
        profile_allergens = set(profile.get("过敏食材") or []) | allergens
        boundary = profile_allergens | set(profile.get("忌口") or []) | member_dislikes
        context = []
        avoid = boundary | state.excluded_ingredients
        if avoid:
            context.append("本餐始终避开" + "、".join(sorted(avoid)))
        if profile.get("participant_count"):
            context.append(f"本餐共{profile['participant_count']}人")
        if not state.turn_sequence and dish_count and not intent.dish_count:
            context.append(f"未指定菜数时安排{dish_count}道菜")
        if chat.restore_context:
            context.extend("之前的要求：" + t["content"] for t in state.conversation_history[-8:])
            if old:
                context.append("已确认菜单：" + "、".join(r.name for r in old))
        text = message if not context else message + "\n（" + "；".join(context) + "）"
        payload = {"profile_id": int(profile_id), "session_id": chat.remote_id, "detail": True}
        if constraints is None:
            payload["text"] = text
        else:
            values = constraints.model_dump(exclude_none=True)
            values["allergens"] = sorted(profile_allergens)
            values["avoid"] = sorted(set(values.get("avoid", [])) | member_dislikes | state.excluded_ingredients)
            payload["constraints"] = values
        started = time.perf_counter()
        try:
            raw = gateway_request("POST", "recommend", payload)
            reply = GatewayReply.model_validate(raw)
            if reply.meta.get("llm_up") is not True:
                raise HTTPException(503, "膳食网关的模型暂不可用，当前菜单已保留。")
            menu = chat.menu
            if reply.type == "menu":
                menu = self._validated_menu(reply.menu, service, profile, state, boundary, message)
                state.save_version([item["recipe_id"] for item in menu])
            else:
                # A change of diners or allergies also applies to an earlier menu.
                if old and not self._safe(old, service, profile, state, boundary):
                    menu = []
                    state.save_version([])
        except (HTTPException, ValidationError) as exc:
            # A failed POST may already have advanced the upstream session. Resume
            # with the last accepted menu and constraints under a fresh opaque ID.
            chat.remote_id = uuid.uuid4().hex
            chat.restore_context = True
            if isinstance(exc, HTTPException):
                raise
            raise HTTPException(502, "膳食网关返回的数据格式异常，当前菜单已保留。") from None
        state.turn_sequence += 1
        state.conversation_history.append({"role": "user", "content": message})
        state.conversation_history = state.conversation_history[-8:]
        options = [v.strip() if isinstance(v, str) else str(v.get("label") or v.get("text") or "")
                   for v in reply.options if isinstance(v, (str, dict))]
        options = [v for v in options if v]
        parts = [reply.reply]
        if reply.note and reply.note not in reply.reply:
            parts.append(reply.note)
        for idx, option in enumerate(options, 1):
            if option not in reply.reply:
                parts.append(f"{idx}. {option}")
        result = {"model_source": "local", "assistant_message": "\n".join(parts), "current_menu": menu,
                  "menu_version": state.menu_version, "turn_id": state.turn_sequence,
                  "needs_clarification": reply.type != "menu", "suggestions": options,
                  "intent": {"action": reply.type}, "commit_status": "COMMITTED" if reply.type == "menu" else "PENDING",
                  "performance_ms": {"end_to_end_ms": round((time.perf_counter() - started) * 1000)}}
        chat.state, chat.menu, chat.restore_context = state, menu, False
        chat.allergens = allergens
        if client_message_id:
            chat.previous_requests[client_message_id] = copy.deepcopy(result)
        return result

    def _safe(self, recipes, service, profile, state, boundary):
        safe_profile = {**profile, "过敏食材": sorted(boundary)}
        return (all(self.recommender._is_recommendable(r) for r in recipes)
                and service.current_validator.validate(recipes, safe_profile, state).passed)

    def _validated_menu(self, dishes, service, profile, state, boundary, message):
        menu = []
        for dish in dishes:
            matches = self.by_name.get(dish.name.strip(), [])
            if len(matches) > 1 and dish.ingredients and dish.steps:
                def normalize(value):
                    return re.sub(r"[\s;；]+", "", value)
                ingredients, steps = normalize("".join(dish.ingredients)), normalize("".join(dish.steps))
                matches = [r for r in matches if normalize(r.ingredients_raw) == ingredients
                           and normalize(r.steps_raw) == steps]
                # Some CSV rows repeat the exact same recipe.
                if matches and all(r.content_hash == matches[0].content_hash for r in matches):
                    matches = matches[:1]
            if len(matches) != 1 or not self._safe(matches, service, profile, state, boundary):
                raise HTTPException(422, "本轮推荐未通过项目菜谱库或饮食约束校验，当前菜单已保留。")
            item = self.recommender._menu_item(matches[0], profile, message, list(boundary), [])
            item["matched_requirements"] = [dish.reason] if dish.reason else []
            item["gateway_reason"] = dish.why
            menu.append(item)
        if not menu or len({d["recipe_id"] for d in menu}) != len(menu):
            raise HTTPException(502, "膳食网关未返回完整有效的菜单。")
        return menu
