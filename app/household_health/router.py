from __future__ import annotations

import base64
import binascii
import threading
import uuid
from datetime import date
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, field_validator

from app.conversation.service import ConversationAgentService
from app.llm.diet_gateway import DietGateway
from app.core import RecipeRepository
from app.household_health.alerts import HouseholdAlertService
from app.household_health.health_scores import health_history
from app.household_health.services import (
    GOAL_DEFINITIONS,
    MEDICAL_NOTICE,
    ApplianceMatcher,
    GenericHealthReportAdapter,
    HealthDietRuleEngine,
    HealthDocumentExtractor,
    HouseholdMealPlanner,
    household_conversation_key,
)
from app.household_health.store import HouseholdHealthStore
from app.product.models import UserAccount
from app.product.services import IngredientReadinessService
from app.product.store import ProductStore
from app.recommendation import SingleMealRecommendationService


class HouseholdCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class FamilyRankEntry(BaseModel):
    rank: int | None
    username: str
    score: int | None
    member_count: int
    average_score: float | None
    rank_change: int | None


class FamilyRankings(BaseModel):
    as_of: date
    items: list[FamilyRankEntry]


class MemberCreate(BaseModel):
    profile_id: str | None = None
    display_name: str = Field(min_length=1, max_length=80)
    relationship: str = Field(default="其他", max_length=24)
    member_type: str = Field(default="ADULT", max_length=32)
    birth_date: date | None = None
    age: int | None = Field(default=None, ge=0, le=120)
    sex: str | None = Field(default=None, max_length=16)
    height_cm: float | None = Field(default=None, ge=30, le=250)
    weight_kg: float | None = Field(default=None, ge=1, le=400)
    activity_level: str | None = Field(default=None, max_length=32)
    diagnosed_conditions: list[str] = Field(default_factory=list, max_length=20)
    allergies: list[str] = Field(default_factory=list, max_length=30)
    dislikes: list[str] = Field(default_factory=list, max_length=30)
    preferences: list[str] = Field(default_factory=list, max_length=30)
    goals: list[str] = Field(default_factory=lambda: ["GENERAL_HEALTH"], max_length=10)

    @field_validator("goals")
    @classmethod
    def validate_goals(cls, value: list[str]) -> list[str]:
        unknown = set(value) - set(GOAL_DEFINITIONS)
        if unknown:
            raise ValueError(f"不支持的健康目标：{', '.join(sorted(unknown))}")
        return list(dict.fromkeys(value))


class GoalUpdate(BaseModel):
    goals: list[str] = Field(max_length=10)

    @field_validator("goals")
    @classmethod
    def validate_goals(cls, value: list[str]) -> list[str]:
        unknown = set(value) - set(GOAL_DEFINITIONS)
        if unknown: raise ValueError(f"不支持的健康目标：{', '.join(sorted(unknown))}")
        return list(dict.fromkeys(value))


class ReportUpload(BaseModel):
    household_id: str
    member_id: str
    filename: str = Field(min_length=1, max_length=180)
    content_type: str
    content_base64: str = Field(min_length=8)
    report_date: date | None = None
    source_name: str | None = Field(default=None, max_length=160)


class MetricDecision(BaseModel):
    metric_id: str
    action: str = "CONFIRM"
    value_numeric: float | None = None
    unit: str | None = None
    reference_low: float | None = None
    reference_high: float | None = None


class ReportConfirm(BaseModel):
    decisions: list[MetricDecision] = Field(min_length=1, max_length=100)


class ApplianceCreate(BaseModel):
    brand: str = Field(default="方太", max_length=80)
    category: str
    model: str | None = Field(default=None, max_length=120)
    display_name: str = Field(min_length=1, max_length=120)
    capabilities: dict[str, Any] = Field(default_factory=dict)
    status: str = "AVAILABLE"
    source: str = "USER_CONFIRMED"

    @field_validator("category")
    @classmethod
    def validate_category(cls, value: str) -> str:
        value = value.upper()
        if value not in {"FRIDGE", "OVEN", "STEAMER", "STEAM_OVEN", "STOVE", "OTHER"}:
            raise ValueError("不支持的厨电类别")
        return value


class HouseholdPlanRequest(BaseModel):
    household_id: str
    participant_ids: list[str] = Field(min_length=1, max_length=20)
    query: str = Field(default="家常、营养结构均衡", min_length=1, max_length=500)
    dish_count: int = Field(default=4, ge=2, le=12)
    scenario_code: str | None = Field(default=None, max_length=48)


class HouseholdTurnRequest(HouseholdPlanRequest):
    use_account_model: bool = False
    message: str = Field(min_length=1, max_length=500)
    client_message_id: str | None = Field(default=None, max_length=128)
    remove_constraint_id: str | None = Field(default=None, max_length=128)


class HealthRulePatch(BaseModel):
    review_status: str | None = None
    active: bool | None = None
    priority: int | None = Field(default=None, ge=0, le=100)
    applicable_population: str | None = Field(default=None, max_length=240)


class ScenarioPatch(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    population: str | None = Field(default=None, max_length=120)
    summary: str | None = Field(default=None, max_length=240)
    focus: list[str] | None = None
    prefer: list[str] | None = None
    reduce: list[str] | None = None
    avoid: list[str] | None = None
    priority: int | None = Field(default=None, ge=0, le=100)
    active: bool | None = None



def create_household_health_router(product_store: ProductStore, repository: RecipeRepository,
                                   recommender: SingleMealRecommendationService,
                                   conversation_service: ConversationAgentService | None = None,
                                   profiles: dict[str, dict[str, Any]] | None = None,
                                   diet_gateway: DietGateway | None = None) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["family-health"])
    bearer = HTTPBearer(auto_error=False)
    store = HouseholdHealthStore(product_store)
    store.seed_rules()
    store.seed_scenarios()
    store.seed_user01_family()
    store.seed_account_families(profiles or {})
    extractor = HealthDocumentExtractor()
    adapter = GenericHealthReportAdapter()
    rules = HealthDietRuleEngine()
    alerts = HouseholdAlertService()
    planner = HouseholdMealPlanner(repository, recommender)
    appliance_matcher = ApplianceMatcher()
    ingredient_readiness = IngredientReadinessService()
    conversation_locks: dict[str, threading.Lock] = {}
    report_dir = product_store.path.parent / "health_reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    bearer_dependency = Depends(bearer)

    def account(credentials: HTTPAuthorizationCredentials | None = bearer_dependency) -> UserAccount:
        if credentials is None: raise HTTPException(401, "请先登录")
        value = product_store.account_for_token(credentials.credentials)
        if value is None: raise HTTPException(401, "登录状态已失效，请重新登录")
        if value.role != "USER": raise HTTPException(403, "家庭健康数据仅由家庭账号管理")
        return value

    def admin_account(credentials: HTTPAuthorizationCredentials | None = bearer_dependency) -> UserAccount:
        if credentials is None: raise HTTPException(401, "请先登录")
        value = product_store.account_for_token(credentials.credentials)
        if value is None: raise HTTPException(401, "登录状态已失效，请重新登录")
        if value.role != "ADMIN": raise HTTPException(403, "此功能仅管理员可用")
        return value

    account_dependency = Depends(account)
    admin_dependency = Depends(admin_account)

    def owned(account_value: UserAccount, household_id: str) -> None:
        if store.owned_household(account_value.id, household_id) is None:
            # 统一返回 404，避免泄露其他用户的家庭标识是否存在。
            raise HTTPException(404, "家庭不存在")

    def decorate_family_menu(items: list[dict[str, Any]], account_value: UserAccount,
                             household_id: str) -> list[dict[str, Any]]:
        fridge_items = product_store.list_fridge(account_value.id)
        appliances_value = store.list_appliances(account_value.id, household_id) or []
        decorated: list[dict[str, Any]] = []
        for item in items:
            result = dict(item)
            recipe = repository.get(str(item.get("recipe_id", "")))
            if recipe is not None:
                result["ingredient_readiness"] = ingredient_readiness.calculate(recipe, fridge_items)
                result["appliance_suggestions"] = appliance_matcher.match(recipe, appliances_value)
            decorated.append(result)
        return decorated

    def add_kitchen_context(message: str, account_value: UserAccount,
                            household_id: str) -> tuple[str, dict[str, Any]]:
        fridge_items = product_store.list_fridge(account_value.id)
        appliances_value = store.list_appliances(account_value.id, household_id) or []
        additions: list[str] = []
        if any(term in message for term in ("冰箱", "现有食材", "家里有", "手头")):
            names = [str(item.get("ingredient_name", "")).strip() for item in fridge_items][:20]
            if names:
                additions.append(f"家庭现有食材为{'、'.join(name for name in names if name)}，优先复用")
        if any(term in message for term in ("蒸箱", "烤箱", "蒸烤", "灶具", "厨电", "设备")):
            names = [str(item.get("display_name", "")).strip() for item in appliances_value]
            additions.append(f"家庭已确认可用厨电为{'、'.join(name for name in names if name) or '未登记'}")
        context = {
            "fridge_count": len(fridge_items),
            "appliances": [{"category": item.get("category"), "display_name": item.get("display_name")}
                           for item in appliances_value],
            "control_mode": "ADVICE_ONLY",
        }
        return "；".join([message, *additions]), context

    @router.get("/health-goals")
    def health_goals(_: UserAccount = account_dependency) -> dict[str, Any]:
        return {"items": [{"code": code, **value} for code, value in GOAL_DEFINITIONS.items()],
                "nutrition_mode": "QUALITATIVE", "medical_notice": MEDICAL_NOTICE}

    @router.get("/households")
    def households(account_value: UserAccount = account_dependency) -> list[dict[str, Any]]:
        return store.list_households(account_value.id)

    @router.post("/households", status_code=201)
    def create_household(payload: HouseholdCreate,
                         account_value: UserAccount = account_dependency) -> dict[str, Any]:
        return store.create_household(account_value.id, payload.name.strip())

    @router.get("/households/{household_id}")
    def household(household_id: str,
                  account_value: UserAccount = account_dependency) -> dict[str, Any]:
        result = store.household_summary(account_value.id, household_id)
        if result is None: raise HTTPException(404, "家庭不存在")
        for member in result["members"]:
            member["score_history"] = health_history(member["id"])
        result["medical_notice"] = MEDICAL_NOTICE
        return result

    @router.post("/households/{household_id}/members", status_code=201)
    def add_member(household_id: str, payload: MemberCreate,
                   account_value: UserAccount = account_dependency) -> dict[str, Any]:
        values = payload.model_dump()
        if payload.profile_id and (payload.relationship != "本人" or payload.profile_id != account_value.profile_id):
            raise HTTPException(403, "只能将本人的档案关联到当前账号")
        if payload.relationship == "本人" and account_value.profile_id and profiles:
            source = profiles.get(str(account_value.profile_id), {})
            values.update({
                "profile_id": str(account_value.profile_id),
                "age": values.get("age") or source.get("年龄"),
                "sex": values.get("sex") or source.get("性别"),
                "height_cm": values.get("height_cm") or source.get("身高_cm"),
                "weight_kg": values.get("weight_kg") or source.get("体重_kg"),
                "activity_level": values.get("activity_level") or source.get("劳动强度"),
                "allergies": list(dict.fromkeys(values.get("allergies", []) + list(source.get("过敏食材", [])))),
                "preferences": list(dict.fromkeys(values.get("preferences", []) + [
                    str(source.get("口味偏好"))
                ] if source.get("口味偏好") else values.get("preferences", []))),
            })
        result = store.add_member(account_value.id, household_id, values)
        if result is None: raise HTTPException(404, "家庭不存在")
        return result

    @router.get("/household-members/{member_id}")
    def member(member_id: str,
               account_value: UserAccount = account_dependency) -> dict[str, Any]:
        result = store.member(account_value.id, member_id)
        if result is None: raise HTTPException(404, "家庭成员不存在")
        guidance = rules.evaluate(result.get("confirmed_metrics", []), result.get("goals", []), store.rules())
        result["dietary_guidance"] = guidance
        result["medical_notice"] = MEDICAL_NOTICE
        return result

    @router.put("/household-members/{member_id}/goals")
    def update_goals(member_id: str, payload: GoalUpdate,
                     account_value: UserAccount = account_dependency) -> dict[str, Any]:
        result = store.set_goals(account_value.id, member_id, payload.goals)
        if result is None: raise HTTPException(404, "家庭成员不存在")
        return result

    @router.post("/health-reports", status_code=201)
    def upload_report(payload: ReportUpload,
                      account_value: UserAccount = account_dependency) -> dict[str, Any]:
        owned(account_value, payload.household_id)
        try:
            content = base64.b64decode(payload.content_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(400, "报告文件编码无效") from exc
        try:
            extractor.validate(payload.filename, payload.content_type, content)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        suffix = Path(payload.filename).suffix.lower()
        stored_filename = f"{uuid.uuid4().hex}{suffix}"
        (report_dir / stored_filename).write_bytes(content)
        created = store.create_report(
            account_value.id, payload.household_id, payload.member_id, payload.filename,
            stored_filename, payload.content_type, len(content), payload.report_date, payload.source_name,
        )
        if created is None:
            (report_dir / stored_filename).unlink(missing_ok=True)
            raise HTTPException(404, "家庭成员不存在")
        try:
            text, extraction_source = extractor.extract(content, payload.content_type)
            metrics = adapter.parse(text, payload.report_date)
            if metrics:
                status = "NEEDS_CONFIRMATION"
                summary = f"识别到 {len(metrics)} 项指标，确认后才会进入健康档案。"
                error = None
            else:
                status = "NEEDS_CONFIRMATION"
                summary = "当前文件未能可靠识别出结构化指标，请更换清晰报告或手动确认。"
                error = "NO_RELIABLE_METRICS"
            result = store.save_parsed_metrics(created["id"], metrics, status, summary, error)
            result["extraction_source"] = extraction_source
            result["medical_notice"] = MEDICAL_NOTICE
            return result
        except Exception:  # noqa: BLE001 - privacy boundary: never log parser/model payloads.
            # 不记录报告正文或模型返回，避免敏感内容进入日志。
            return store.save_parsed_metrics(created["id"], [], "NEEDS_CONFIRMATION",
                                             "报告解析未完成，请更换清晰文件后重试。", "PARSER_FAILED")

    @router.get("/households/{household_id}/health-reports")
    def reports(household_id: str,
                account_value: UserAccount = account_dependency) -> list[dict[str, Any]]:
        result = store.list_reports(account_value.id, household_id)
        if result is None: raise HTTPException(404, "家庭不存在")
        return result

    @router.get("/health-reports/{report_id}")
    def report(report_id: str, account_value: UserAccount = account_dependency) -> dict[str, Any]:
        households = store.list_households(account_value.id)
        for household_item in households:
            result = store.report_for_owner(household_item["id"], report_id)
            if result is not None:
                result["medical_notice"] = MEDICAL_NOTICE
                return result
        raise HTTPException(404, "报告不存在")

    @router.post("/health-reports/{report_id}/confirm")
    def confirm_report(report_id: str, payload: ReportConfirm,
                       account_value: UserAccount = account_dependency) -> dict[str, Any]:
        result = store.confirm_metrics(account_value.id, report_id,
                                       [decision.model_dump(exclude_none=True) for decision in payload.decisions])
        if result is None: raise HTTPException(404, "报告不存在")
        result["medical_notice"] = MEDICAL_NOTICE
        return result

    @router.delete("/health-reports/{report_id}", status_code=204)
    def delete_report(report_id: str, account_value: UserAccount = account_dependency) -> None:
        stored_filename = store.delete_report(account_value.id, report_id)
        if stored_filename is None:
            raise HTTPException(404, "报告不存在")
        # Database authorization is completed before touching the private file path.
        (report_dir / Path(stored_filename).name).unlink(missing_ok=True)

    @router.get("/households/{household_id}/appliances")
    def appliances(household_id: str,
                   account_value: UserAccount = account_dependency) -> list[dict[str, Any]]:
        result = store.list_appliances(account_value.id, household_id)
        if result is None: raise HTTPException(404, "家庭不存在")
        return result

    @router.post("/households/{household_id}/appliances", status_code=201)
    def add_appliance(household_id: str, payload: ApplianceCreate,
                      account_value: UserAccount = account_dependency) -> dict[str, Any]:
        result = store.add_appliance(account_value.id, household_id, payload.model_dump())
        if result is None: raise HTTPException(404, "家庭不存在")
        result["control_mode"] = "ADVICE_ONLY"
        return result

    @router.delete("/households/{household_id}/appliances/{appliance_id}", status_code=204)
    def delete_appliance(household_id: str, appliance_id: str, account_value: UserAccount = account_dependency):
        if not store.delete_appliance(account_value.id, household_id, appliance_id):
            raise HTTPException(404, "厨房设备不存在")

    @router.get("/households/{household_id}/recipes/{recipe_id}/appliance-suggestions")
    def appliance_suggestions(household_id: str, recipe_id: str,
                              account_value: UserAccount = account_dependency) -> dict[str, Any]:
        appliances_value = store.list_appliances(account_value.id, household_id)
        if appliances_value is None: raise HTTPException(404, "家庭不存在")
        recipe = repository.get(recipe_id)
        if recipe is None: raise HTTPException(404, "菜谱不存在")
        return {"recipe_id": recipe_id, "recipe_name": recipe.name,
                "suggestions": appliance_matcher.match(recipe, appliances_value),
                "control_mode": "ADVICE_ONLY",
                "notice": "当前仅提供设备适配建议，不会远程控制厨电。"}

    @router.get("/households/{household_id}/alerts")
    def household_alerts(household_id: str, plan_id: str | None = None,
                         account_value: UserAccount = account_dependency) -> dict[str, Any]:
        """家庭健康预警：指标异常 + 菜单营养结构缺口。

        有 plan_id 就用该方案算营养预警，没有就用最近一次方案；两者都没有时只报指标异常。
        """
        owned(account_value, household_id)
        summary = store.household_summary(account_value.id, household_id)
        if summary is None:
            raise HTTPException(404, "家庭不存在")
        members = [store.member(account_value.id, member["id"]) or member for member in summary["members"]]
        plan = store.household_plan(account_value.id, plan_id) if plan_id \
            else store.latest_household_plan(account_value.id, household_id)
        if plan_id and (not plan or plan["household_id"] != household_id):
            raise HTTPException(404, "家庭方案不存在")
        menu = []
        if plan:
            wanted = set(plan["shared_recipe_ids"])
            menu = [recipe for recipe in repository.recipes if recipe.recipe_id in wanted]
        result = alerts.evaluate(members, menu)
        result.update({
            "household_id": household_id,
            "plan_id": plan["id"] if plan else None,
            "plan_created_at": plan["created_at"] if plan else None,
        })
        return result

    @router.post("/household-plans", status_code=201)
    def household_plan(payload: HouseholdPlanRequest,
                       account_value: UserAccount = account_dependency) -> dict[str, Any]:
        owned(account_value, payload.household_id)
        members = []
        for member_id in payload.participant_ids:
            item = store.member(account_value.id, member_id)
            if item is None or item["household_id"] != payload.household_id:
                raise HTTPException(404, "参与用餐的家庭成员不存在")
            item["dietary_guidance"] = rules.evaluate(
                item.get("confirmed_metrics", []), item.get("goals", []), store.rules(),
            )
            members.append(item)
        scenario = None
        if payload.scenario_code:
            scenario = store.scenario(payload.scenario_code)
            if scenario is None:
                raise HTTPException(404, "膳食场景不存在或已停用")
        result = planner.plan(members, payload.query, payload.dish_count, scenario=scenario)
        result["shared_dishes"] = decorate_family_menu(
            list(result.get("shared_dishes", [])), account_value, payload.household_id,
        )
        result["plan_id"] = store.save_household_plan(
            account_value.id, payload.household_id, payload.participant_ids, payload.query, result,
        )
        return result

    @router.post("/household-conversations/{conversation_id}/turns")
    def household_turn(conversation_id: str, payload: HouseholdTurnRequest,
                       account_value: UserAccount = account_dependency) -> dict[str, Any]:
        if conversation_service is None: raise HTTPException(503, "家庭对话服务尚未初始化")
        owned(account_value, payload.household_id)
        members = []
        participant_profiles = []
        for member_id in payload.participant_ids:
            item = store.member(account_value.id, member_id)
            if item is None or item["household_id"] != payload.household_id:
                raise HTTPException(404, "参与用餐的家庭成员不存在")
            members.append(item)
            guidance = rules.evaluate(item.get("confirmed_metrics", []), item.get("goals", []), store.rules())
            item["dietary_guidance"] = guidance
            participant_profiles.append({
                "id": item["id"], "昵称": item["display_name"],
                "age": item.get("age"), "sex": item.get("sex"), "activity_level": item.get("activity_level"),
                "dislikes": item.get("dislikes", []),
                "过敏食材": item.get("allergies", []),
                "特殊人群": item.get("diagnosed_conditions", []),
                "健康需求": [GOAL_DEFINITIONS[code]["label"] for code in item.get("goals", [])
                              if code in GOAL_DEFINITIONS],
                "口味偏好": "、".join(item.get("preferences", [])),
            })
        profile = {
            "id": payload.household_id, "_planning_mode": "HOUSEHOLD_SHARED_MEAL",
            "participant_count": len(members), "_participant_profiles": participant_profiles,
            "participant_contexts": [{"member_id": item["id"], "name": item["display_name"],
                                      "relationship": item["relationship"], "goals": item.get("goals", []),
                                      "health_attention": item.get("health_attention", []),
                                      "dietary_guidance": item.get("dietary_guidance", [])} for item in members],
            "过敏食材": sorted({value for item in members for value in item.get("allergies", [])}),
            "特殊人群": list(dict.fromkeys(value for item in members for value in item.get("diagnosed_conditions", []))),
            "健康需求": list(dict.fromkeys(
                GOAL_DEFINITIONS[value]["label"] for item in members for value in item.get("goals", [])
                if value in GOAL_DEFINITIONS
            )),
            "体检指标": {}, "口味偏好": "",
        }
        key = household_conversation_key(payload.household_id, conversation_id)
        lock = conversation_locks.setdefault(key, threading.Lock())
        planning_message, kitchen_context = add_kitchen_context(
            payload.message, account_value, payload.household_id,
        )
        with lock:
            existing_state = conversation_service.store.get(key)
            session_ids = set(existing_state.current_menu) | {
                rid for snap in existing_state.menu_history for rid in snap
            }
            recent_counts = store.recent_household_recipe_counts(
                payload.household_id, exclude_conversation_key=key, exclude_recipe_ids=session_ids,
            )
            for rid, cnt in product_store.recent_recommended_recipe_counts(
                account_value.id, exclude_recipe_ids=session_ids,
            ).items():
                recent_counts[rid] = recent_counts.get(rid, 0) + cnt
            if recent_counts:
                profile["_recent_recipe_counts"] = recent_counts
            local = (payload.use_account_model and diet_gateway is not None
                     and diet_gateway.use_local(key, product_store, account_value))
            if local:
                result = diet_gateway.turn(key, conversation_service, profile, account_value.profile_id,
                                           planning_message, payload.dish_count, payload.client_message_id)
            else:
                result = conversation_service.turn(
                    key, profile, planning_message, payload.dish_count,
                    client_message_id=payload.client_message_id,
                    remove_constraint_id=payload.remove_constraint_id,
                    recent_recipe_counts=recent_counts or None,
                )
            result["current_menu"] = decorate_family_menu(
                list(result.get("current_menu", [])), account_value, payload.household_id,
            )
            result["menu"] = result["current_menu"]
            result["household_id"] = payload.household_id
            result["participants"] = [{"id": item["id"], "display_name": item["display_name"]} for item in members]
            result["member_adjustments"] = [planner.goal_planner.member_guidance(item) for item in members]
            if (result["current_menu"] and result.get("commit_status") == "COMMITTED"
                    and not result.get("needs_clarification")
                    and result["turn_id"] == (diet_gateway.chats[key].state.turn_sequence if local
                                              else conversation_service.store.get(key).turn_sequence)):
                result["plan_id"] = store.save_household_plan(
                    account_value.id, payload.household_id, payload.participant_ids, payload.message,
                    {**result, "shared_dishes": result["current_menu"]}, conversation_key=key,
                )
        result["conversation_id"] = conversation_id
        result["kitchen_context"] = kitchen_context
        result["medical_notice"] = MEDICAL_NOTICE
        return result

    @router.get("/admin/health-rules")
    def admin_rules(_: UserAccount = admin_dependency) -> dict[str, Any]:
        return {"items": store.rules(active_only=False), "notice": "仅已审核且启用的规则会进入膳食决策。"}

    @router.patch("/admin/health-rules/{rule_id}")
    def admin_update_rule(rule_id: str, payload: HealthRulePatch,
                          admin: UserAccount = admin_dependency) -> dict[str, Any]:
        if payload.review_status and payload.review_status not in {"PENDING", "APPROVED", "REJECTED"}:
            raise HTTPException(400, "审核状态无效")
        result = store.update_rule(rule_id, payload.model_dump(exclude_none=True))
        if result is None: raise HTTPException(404, "健康规则不存在")
        product_store.log_admin_action(admin.id, "UPDATE_HEALTH_RULE", "health_rule", rule_id,
                                       {"review_status": result.get("review_status"), "active": result.get("active")})
        return result

    @router.get("/scenarios")
    def scenarios(_: UserAccount = account_dependency) -> dict[str, Any]:
        items = store.scenarios(active_only=True)
        return {
            "items": items,
            "total": len(items),
            "nutrition_mode": "QUALITATIVE",
            "notice": "场景只调整营养侧重与忌口提示，过敏与忌口仍由硬约束校验最终把关。",
            "medical_notice": MEDICAL_NOTICE,
        }

    @router.get("/admin/scenarios")
    def admin_scenarios(_: UserAccount = admin_dependency) -> dict[str, Any]:
        return {"items": store.scenarios(active_only=False),
                "notice": "停用的场景不会出现在用户端选择列表。"}

    @router.patch("/admin/scenarios/{scenario_id}")
    def admin_update_scenario(scenario_id: str, payload: ScenarioPatch,
                              admin: UserAccount = admin_dependency) -> dict[str, Any]:
        result = store.update_scenario(scenario_id, payload.model_dump(exclude_none=True))
        if result is None:
            raise HTTPException(404, "膳食场景不存在")
        product_store.log_admin_action(admin.id, "UPDATE_SCENARIO", "dietary_scenario", scenario_id,
                                       {"active": result.get("active"), "priority": result.get("priority")})
        return result

    @router.get("/admin/health-dashboard")
    def admin_health_dashboard(_: UserAccount = admin_dependency) -> dict[str, Any]:
        return store.admin_health_stats()

    @router.get("/admin/family-rankings", response_model=FamilyRankings)
    def admin_family_rankings(_: UserAccount = admin_dependency,
                             sort_by: Literal["total", "average"] = "total") -> dict[str, Any]:
        return store.family_rankings(sort_by=sort_by)

    return router
