from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from app.core import RecipeRepository
from app.household_health.services import GOAL_DEFINITIONS
from app.household_health.store import HouseholdHealthStore
from app.product.models import UserAccount
from app.product.store import ProductStore
from app.reporting.analytics import DietaryStructureAnalyzer
from app.reporting.generation import GroupRecipeGenerator
from app.reporting.store import ReportingStore


class ExecutionInput(BaseModel):
    plan_id: str
    meal_id: str
    status: Literal["PENDING", "DONE", "SKIPPED", "ADJUSTED"]
    feedback: str | None = Field(default=None, max_length=1000)


class GroupInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    group_type: str = Field(min_length=1, max_length=40)
    people_count: int = Field(ge=1, le=100_000)
    age_group: str | None = Field(default=None, max_length=80)
    special_requirements: list[str] = Field(default_factory=list, max_length=20)
    meal_types: list[str] = Field(default_factory=lambda: ["早餐", "午餐", "晚餐"], min_length=1, max_length=6)


class GroupMealInput(BaseModel):
    date: date
    meal_type: str = Field(min_length=1, max_length=24)
    recipe_ids: list[str] = Field(min_length=1, max_length=16)


class GroupCsvInput(BaseModel):
    csv_text: str = Field(min_length=1, max_length=100_000)


class GroupPlanInput(BaseModel):
    plan_id: str


class GroupGenerateInput(BaseModel):
    start_date: date
    days: int = Field(default=1, ge=1, le=7)
    query: str = Field(default="家常营养均衡", max_length=500)
    replace_existing: bool = False


class ReportInput(BaseModel):
    report_type: Literal["PERSONAL", "GROUP"]
    subject_id: str


def create_reporting_router(product_store: ProductStore, repository: RecipeRepository,
                            profiles: dict[str, dict[str, Any]]) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["nutrition-reports"])
    store = ReportingStore(product_store)
    family = HouseholdHealthStore(product_store)
    analyzer = DietaryStructureAnalyzer(repository)
    bearer = HTTPBearer(auto_error=False)

    bearer_dependency = Depends(bearer)

    def account(credentials: HTTPAuthorizationCredentials | None = bearer_dependency) -> UserAccount:
        if credentials is None:
            raise HTTPException(401, "请先登录")
        user = product_store.account_for_token(credentials.credentials)
        if user is None:
            raise HTTPException(401, "登录状态已失效，请重新登录")
        if user.role != "USER":
            raise HTTPException(403, "健康营养报告仅由用户账号管理")
        return user

    account_dependency = Depends(account)

    def string_list(value: Any) -> list[str]:
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        return [value.strip()] if isinstance(value, str) and value.strip() else []

    def own_profile(user: UserAccount) -> dict[str, Any]:
        source = profiles.get(str(user.profile_id)) or {}
        return {**source, **product_store.profile_override(str(user.profile_id))} if user.profile_id else {}

    def subjects(user: UserAccount) -> list[dict[str, Any]]:
        result = [{"id": "self", "display_name": user.username, "relationship": "本人", "kind": "SELF"}]
        for household in family.list_households(user.id):
            detail = family.household_summary(user.id, household["id"]) or {}
            result.extend({"id": member["id"], "display_name": member["display_name"],
                           "relationship": member["relationship"], "kind": "MEMBER"}
                          for member in detail.get("members", []) if member.get("is_active", True))
        return result

    def focus_items(goals: list[str], metrics: list[dict[str, Any]]) -> list[dict[str, str]]:
        matched: list[dict[str, str]] = []
        abnormal = {str(item["metric_code"]) for item in metrics
                    if item.get("confirmed_by_user") and item.get("abnormal_flag") in {"HIGH", "LOW"}}
        for rule in family.rules():
            if rule.get("review_status") != "APPROVED":
                continue
            by_goal = bool(rule.get("goal_code") and rule["goal_code"] in goals)
            by_metric = bool(rule.get("metric_code") and rule["metric_code"] in abnormal)
            if not (by_goal or by_metric):
                continue
            strategy = rule.get("dietary_strategy") or {}
            matched.append({"title": str(rule["title"]),
                            "suggestion": "、".join(strategy.get("prefer", [])[:3]),
                            "basis": str(rule.get("source_document") or rule.get("source_organization") or "已审核膳食规则")})
        return matched[:6]

    def personal_data(user: UserAccount, subject_id: str) -> dict[str, Any]:
        if subject_id == "self":
            raw = own_profile(user)
            raw_metrics = raw.get("体检指标")
            reported_metrics = raw_metrics if isinstance(raw_metrics, dict) else {}
            profile = {"display_name": user.username, "relationship": "本人",
                       "age": raw.get("年龄"), "sex": raw.get("性别"),
                       "height_cm": raw.get("身高_cm"), "weight_kg": raw.get("体重_kg"),
                       "bmi": raw.get("BMI"), "goals": string_list(raw.get("健康需求")),
                       "allergies": string_list(raw.get("过敏食材")),
                       "dislikes": string_list(raw.get("忌口")),
                       "health_status": string_list(raw.get("特殊人群")),
                       "reported_metrics": {str(key): str(value) for key, value in reported_metrics.items()}}
            goal_names = string_list(profile["goals"])
            profile["goal_codes"] = [code for code, detail in GOAL_DEFINITIONS.items()
                                     if code in goal_names or detail["label"] in goal_names]
            metrics: list[dict[str, Any]] = []
            plans = product_store.list_plans(user.id)
            latest = product_store.get_plan(user.id, plans[0]["id"]) if plans else None
            execution = store.executions(user.id)
        else:
            member = family.member(user.id, subject_id)
            if member is None:
                raise HTTPException(404, "报告对象不存在")
            profile = {"display_name": member["display_name"], "relationship": member["relationship"],
                       "age": member.get("age"), "sex": member.get("sex"),
                       "height_cm": member.get("height_cm"), "weight_kg": member.get("weight_kg"),
                       "bmi": (round(member["weight_kg"] / (member["height_cm"] / 100) ** 2, 1)
                               if member.get("height_cm") and member.get("weight_kg") else None),
                       "goals": [GOAL_DEFINITIONS.get(goal, {}).get("label", goal)
                                 for goal in member.get("goals", [])],
                       "goal_codes": member.get("goals", []),
                       "allergies": member.get("allergies", []),
                       "dislikes": member.get("dislikes", []),
                       "health_status": member.get("diagnosed_conditions", [])}
            metrics = member.get("confirmed_metrics", [])
            plans = []
            latest = None  # The account's own plan is not automatically attributed to another member.
            execution = []
        meals = latest["meals"] if latest else []
        structure = analyzer.summarize(meals)
        return {"subject_id": subject_id, "profile": profile, "metrics": metrics,
                "focus": focus_items(string_list(profile.get("goal_codes") or profile.get("goals")), metrics),
                "plans": [{"id": plan["id"], "title": plan["title"], "days": plan["days"],
                           "start_date": plan["start_date"]} for plan in plans],
                "current_plan": latest,
                "today_meals": analyzer.today_meals(latest["meals"]) if latest else [],
                "structure": structure, "execution": execution,
                "execution_summary": {
                    "completed": sum(item["status"] == "DONE" for item in execution),
                    "adjusted": sum(item["status"] == "ADJUSTED" for item in execution),
                    "skipped": sum(item["status"] == "SKIPPED" for item in execution),
                    "recorded": len(execution),
                },
                "data_note": "结构分析基于最近保存的一份计划。菜谱缺少标准份量和可核验营养素数据，不计算能量或营养素摄入。"}

    def group_data(user: UserAccount, group_id: str) -> dict[str, Any]:
        group = store.group(user.id, group_id)
        if group is None:
            raise HTTPException(404, "团体档案不存在")
        meals = [{**meal, "structure": analyzer.meal(meal["recipe_ids"])} for meal in group["meals"]]
        structure = analyzer.summarize(meals)
        return {"group": {key: value for key, value in group.items() if key != "meals"},
                "meals": meals, "structure": structure,
                "period": {"start": meals[0]["date"], "end": meals[-1]["date"]} if meals else None,
                "data_note": "团体人数仅用于供餐规模说明；缺少定量份量数据时，不计算人均营养摄入。"}

    @router.get("/analytics/subjects")
    def get_subjects(user: UserAccount = account_dependency) -> list[dict[str, Any]]:
        return subjects(user)

    @router.get("/analytics/personal/{subject_id}")
    def get_personal(subject_id: str, user: UserAccount = account_dependency) -> dict[str, Any]:
        return personal_data(user, subject_id)

    @router.get("/analytics/overview")
    def get_overview(user: UserAccount = account_dependency) -> dict[str, Any]:
        personal = personal_data(user, "self")
        members = []
        for subject in subjects(user)[1:]:
            member = family.member(user.id, subject["id"]) or {}
            confirmed = member.get("confirmed_metrics", [])
            members.append({**subject,
                            "goals": [GOAL_DEFINITIONS.get(code, {}).get("label", code)
                                      for code in member.get("goals", [])],
                            "allergies": member.get("allergies", []),
                            "attention_count": sum(metric.get("abnormal_flag") in {"HIGH", "LOW"}
                                                   for metric in confirmed)})
        reports = store.snapshots(user.id)
        activity = [{"at": item["updated_at"], "text": "已记录" +
                     {"DONE": "完成", "SKIPPED": "未完成", "ADJUSTED": "调整", "PENDING": "待执行"}[item["status"]] +
                     "一餐", "kind": "execution"} for item in personal["execution"][:5]]
        activity.extend({"at": item["created_at"], "text": f"保存{item['title']}", "kind": "plan"}
                        for item in product_store.list_plans(user.id)[:5])
        activity.extend({"at": item["generated_at"], "text": "生成健康营养报告", "kind": "report"}
                        for item in reports[:5])
        activity.sort(key=lambda row: row["at"], reverse=True)
        return {"profile": personal["profile"], "family_members": members,
                "today_meals": personal["today_meals"], "current_plan": personal["current_plan"],
                "structure": personal["structure"], "execution_summary": personal["execution_summary"],
                "recent_activity": activity[:8], "report_count": len(reports),
                "attention_count": sum(member["attention_count"] for member in members),
                "data_note": personal["data_note"]}

    @router.get("/plan-executions")
    def get_executions(user: UserAccount = account_dependency, plan_id: str | None = None) -> list[dict[str, Any]]:
        if plan_id and product_store.get_plan(user.id, plan_id) is None:
            raise HTTPException(404, "膳食计划不存在")
        return store.executions(user.id, plan_id)

    @router.post("/plan-executions")
    def save_execution(payload: ExecutionInput, user: UserAccount = account_dependency) -> dict[str, Any]:
        result = store.save_execution(user.id, payload.plan_id, payload.meal_id,
                                      payload.status, payload.feedback)
        if result is None:
            raise HTTPException(404, "计划餐次不存在")
        return result

    @router.get("/groups")
    def list_groups(user: UserAccount = account_dependency) -> list[dict[str, Any]]:
        return store.groups(user.id)

    def normalized_group_input(payload: GroupInput) -> dict[str, Any]:
        values = payload.model_dump()
        values["name"] = values["name"].strip()
        values["special_requirements"] = list(dict.fromkeys(
            value.strip() for value in values["special_requirements"] if value.strip()))
        values["meal_types"] = list(dict.fromkeys(value.strip() for value in values["meal_types"] if value.strip()))
        if not values["meal_types"]:
            raise HTTPException(400, "至少选择一个餐次")
        return values

    @router.post("/groups", status_code=201)
    def create_group(payload: GroupInput, user: UserAccount = account_dependency) -> dict[str, Any]:
        return store.create_group(user.id, normalized_group_input(payload))

    @router.put("/groups/{group_id}")
    def update_group(group_id: str, payload: GroupInput,
                     user: UserAccount = account_dependency) -> dict[str, Any]:
        try:
            updated = store.update_group(user.id, group_id, normalized_group_input(payload))
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if updated is None:
            raise HTTPException(404, "团体档案不存在")
        return updated

    @router.delete("/groups/{group_id}", status_code=204)
    def delete_group(group_id: str, user: UserAccount = account_dependency) -> None:
        if not store.delete_group(user.id, group_id):
            raise HTTPException(404, "团体档案不存在")

    @router.get("/groups/{group_id}")
    def get_group(group_id: str, user: UserAccount = account_dependency) -> dict[str, Any]:
        return group_data(user, group_id)

    def check_recipes(recipe_ids: list[str]) -> list[str]:
        unique = list(dict.fromkeys(recipe_ids))
        missing = [value for value in unique if repository.get(value) is None]
        if missing:
            raise HTTPException(400, f"菜谱不存在：{', '.join(missing[:3])}")
        return unique

    @router.put("/groups/{group_id}/meals")
    def save_group_meal(group_id: str, payload: GroupMealInput, user: UserAccount = account_dependency) -> dict[str, Any]:
        group = store.group(user.id, group_id)
        if group is None:
            raise HTTPException(404, "团体档案不存在")
        if payload.meal_type not in group["meal_types"]:
            raise HTTPException(400, "请先在团体档案中配置该餐次")
        value = store.save_group_meal(user.id, group_id, payload.date, payload.meal_type,
                                      check_recipes(payload.recipe_ids))
        if value is None:
            raise HTTPException(404, "团体档案不存在")
        return value

    @router.put("/groups/{group_id}/meals/{meal_id}")
    def update_group_meal(group_id: str, meal_id: str, payload: GroupMealInput,
                          user: UserAccount = account_dependency) -> dict[str, Any]:
        group = store.group(user.id, group_id)
        if group is None:
            raise HTTPException(404, "团体档案不存在")
        if payload.meal_type not in group["meal_types"]:
            raise HTTPException(400, "请先在团体档案中配置该餐次")
        try:
            value = store.update_group_meal(user.id, group_id, meal_id, payload.date,
                                            payload.meal_type, check_recipes(payload.recipe_ids))
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if value is None:
            raise HTTPException(404, "团体餐次不存在")
        return value

    @router.delete("/groups/{group_id}/meals/{meal_id}", status_code=204)
    def delete_group_meal(group_id: str, meal_id: str, user: UserAccount = account_dependency) -> None:
        if not store.delete_group_meal(user.id, group_id, meal_id):
            raise HTTPException(404, "团体餐次不存在")

    @router.post("/groups/{group_id}/generate-meals")
    def generate_group_meals(group_id: str, payload: GroupGenerateInput,
                             user: UserAccount = account_dependency) -> dict[str, Any]:
        group = store.group(user.id, group_id)
        if group is None:
            raise HTTPException(404, "团体档案不存在")
        try:
            generated = GroupRecipeGenerator(repository).generate(
                group, payload.start_date, payload.days, payload.query, group["meals"])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        result = store.save_generated_group_meals(user.id, group_id, generated, payload.replace_existing)
        if result is None:
            raise HTTPException(404, "团体档案不存在")
        return {**result, "group": group_data(user, group_id)}

    @router.post("/groups/{group_id}/import-plan")
    def import_plan(group_id: str, payload: GroupPlanInput, user: UserAccount = account_dependency) -> dict[str, Any]:
        group = store.group(user.id, group_id)
        plan = product_store.get_plan(user.id, payload.plan_id)
        if group is None or plan is None:
            raise HTTPException(404, "团体或计划不存在")
        imported = 0
        for meal in plan["meals"]:
            if meal["meal_type"] in group["meal_types"] and meal["recipe_ids"]:
                store.save_group_meal(user.id, group_id, date.fromisoformat(meal["date"]),
                                      meal["meal_type"], check_recipes(meal["recipe_ids"]), "PLAN_IMPORT")
                imported += 1
        return {"imported_meals": imported, "group": group_data(user, group_id)}

    @router.post("/groups/{group_id}/import-csv")
    def import_csv(group_id: str, payload: GroupCsvInput, user: UserAccount = account_dependency) -> dict[str, Any]:
        group = store.group(user.id, group_id)
        if group is None:
            raise HTTPException(404, "团体档案不存在")
        reader = csv.DictReader(io.StringIO(payload.csv_text.lstrip("\ufeff")))
        if not {"date", "meal_type", "recipes"}.issubset(reader.fieldnames or []):
            raise HTTPException(400, "CSV 列必须包含 date,meal_type,recipes")
        names = {recipe.name: recipe.recipe_id for recipe in repository.recipes}
        parsed = []
        for row in reader:
            try:
                meal_date = date.fromisoformat((row["date"] or "").strip())
            except ValueError as exc:
                raise HTTPException(400, "CSV 日期须为 YYYY-MM-DD") from exc
            meal_type = (row["meal_type"] or "").strip()
            if meal_type not in group["meal_types"]:
                raise HTTPException(400, f"未配置餐次：{meal_type}")
            raw_recipes = [part.strip() for part in (row["recipes"] or "").split("|") if part.strip()]
            recipe_ids = [names.get(value, value) for value in raw_recipes]
            if not recipe_ids:
                raise HTTPException(400, "每餐至少包含一道菜")
            parsed.append((meal_date, meal_type, check_recipes(recipe_ids)))
        if not parsed:
            raise HTTPException(400, "CSV 没有可导入的餐次")
        if len(parsed) > 100:
            raise HTTPException(400, "每次最多导入 100 餐")
        for meal_date, meal_type, recipe_ids in parsed:
            store.save_group_meal(user.id, group_id, meal_date, meal_type, recipe_ids, "CSV_IMPORT")
        return {"imported_meals": len(parsed), "group": group_data(user, group_id)}

    @router.get("/nutrition-reports")
    def list_reports(user: UserAccount = account_dependency, report_type: str | None = None,
                     subject_id: str | None = None) -> list[dict[str, Any]]:
        return store.snapshots(user.id, report_type, subject_id)

    @router.post("/nutrition-reports", status_code=201)
    def create_report(payload: ReportInput, user: UserAccount = account_dependency) -> dict[str, Any]:
        data = (personal_data(user, payload.subject_id) if payload.report_type == "PERSONAL"
                else group_data(user, payload.subject_id))
        if payload.report_type == "GROUP" and not data["meals"]:
            raise HTTPException(409, "请先为团体录入至少一餐食谱，再生成报告")
        encoded = json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
        source_version = "nutrition-report-v1:" + hashlib.sha256(encoded).hexdigest()[:12]
        return store.create_snapshot(user.id, payload.report_type, payload.subject_id, source_version, data)

    @router.get("/nutrition-reports/{report_id}")
    def get_report(report_id: str, user: UserAccount = account_dependency) -> dict[str, Any]:
        result = store.snapshot(user.id, report_id)
        if result is None:
            raise HTTPException(404, "营养报告不存在")
        return result

    @router.post("/nutrition-reports/{report_id}/regenerate", status_code=201)
    def regenerate_report(report_id: str, user: UserAccount = account_dependency) -> dict[str, Any]:
        existing = store.snapshot(user.id, report_id)
        if existing is None:
            raise HTTPException(404, "营养报告不存在")
        return create_report(ReportInput(report_type=existing["report_type"],
                                         subject_id=existing["subject_id"]), user)

    return router
