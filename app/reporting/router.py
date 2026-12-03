from __future__ import annotations

import hashlib
import json
from datetime import UTC
from zoneinfo import ZoneInfo
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from app.core import RecipeRepository
from app.household_health.health_scores import health_history
from app.household_health.services import GOAL_DEFINITIONS
from app.household_health.store import HouseholdHealthStore
from app.product.models import UserAccount
from app.product.store import ProductStore
from app.reporting.analytics import DietaryStructureAnalyzer
from app.reporting.store import ReportingStore


class ExecutionInput(BaseModel):
    plan_id: str
    meal_id: str
    status: Literal["PENDING", "DONE", "SKIPPED", "ADJUSTED"]
    feedback: str | None = Field(default=None, max_length=1000)


ReportType = Literal["PERSONAL", "HOUSEHOLD", "MEMBER"]


class ReportInput(BaseModel):
    report_type: ReportType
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
                           "relationship": member["relationship"], "kind": "MEMBER",
                           "household_id": household["id"], "household_name": household["name"]}
                          for member in detail.get("members", []) if member.get("is_active", True))
        return result

    def focus_items(goals: list[str], metrics: list[dict[str, Any]], rules: list[dict[str, Any]]) -> list[dict[str, str]]:
        matched: list[dict[str, str]] = []
        abnormal = {str(item["metric_code"]) for item in metrics
                    if item.get("confirmed_by_user") and item.get("abnormal_flag") in {"HIGH", "LOW"}}
        for rule in rules:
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

    def member_record(member: dict[str, Any], rules: list[dict[str, Any]]) -> dict[str, Any]:
        height, weight = member.get("height_cm"), member.get("weight_kg")
        codes = member.get("goals") or []
        profile = {"display_name": member["display_name"], "relationship": member["relationship"],
                   "member_type": member["member_type"], "age": member.get("age"), "sex": member.get("sex"),
                   "height_cm": height, "weight_kg": weight,
                   "bmi": round(weight / (height / 100) ** 2, 1) if height and weight else None,
                   "goals": [GOAL_DEFINITIONS.get(code, {}).get("label", code) for code in codes],
                   "goal_codes": codes, "allergies": member.get("allergies") or [],
                   "dislikes": member.get("dislikes") or [], "health_status": member.get("diagnosed_conditions") or [],
                   "activity_level": member.get("activity_level"), "preferences": member.get("preferences") or []}
        metrics = member.get("confirmed_metrics") or []
        return {"id": member["id"], "profile": profile, "metrics": metrics,
                "score_history": health_history(member["id"]), "focus": focus_items(codes, metrics, rules)}

    def shared_meals(user: UserAccount, household_id: str, member_id: str | None = None) -> list[dict[str, Any]]:
        records = store.household_meals(user.id, household_id, member_id)
        result = []
        for record in records:
            timestamp = record["created_at"]
            if timestamp.tzinfo is None:
                timestamp = timestamp.replace(tzinfo=UTC)
            structure = analyzer.meal(record["recipe_ids"])
            result.append({"id": record["id"], "date": timestamp.astimezone(ZoneInfo("Asia/Shanghai")).date().isoformat(),
                           "meal_type": "家庭共餐", "source": "HOUSEHOLD_PLAN", "recipe_ids": record["recipe_ids"],
                           "participant_ids": record["participant_ids"], "structure": structure,
                           "menu": [{"recipe_id": dish["id"], "name": dish["name"]} for dish in structure["recipes"]]})
        return result

    def household_data(user: UserAccount, household_id: str) -> dict[str, Any]:
        household = family.household_summary(user.id, household_id)
        if household is None:
            raise HTTPException(404, "家庭不存在")
        rules = family.rules()
        members = []
        for summary in household["members"]:
            if summary["is_active"]:
                member = family.member(user.id, summary["id"])
                if member:
                    members.append(member_record(member, rules))
        meals = shared_meals(user, household_id)
        scores = [{"date": day[0]["date"], "score": int(sum(entry["score"] for entry in day) / len(day) + .5)}
                  for day in zip(*(member["score_history"] for member in members))]
        return {"subject_id": household_id, "household": {"id": household_id, "name": household["name"]},
                "members": members, "score_history": scores, "meals": meals, "structure": analyzer.summarize(meals),
                "goals": list(dict.fromkeys(goal for member in members for goal in member["profile"]["goals"])),
                "allergies": list(dict.fromkeys(item for member in members for item in member["profile"]["allergies"])),
                "attention_count": sum(metric["abnormal_flag"] in {"HIGH", "LOW"}
                                       for member in members for metric in member["metrics"]),
                "data_note": "家庭健康分取在册成员当日看板分数的平均值。体检指标来自成员已确认的记录。"
                             "膳食结构汇总本家庭已保存的共餐方案，日期为方案创建日。实际摄入量需另行记录。"}

    def personal_data(user: UserAccount, subject_id: str) -> dict[str, Any]:
        rules = family.rules()
        score_history = []
        if subject_id == "self":
            raw = own_profile(user)
            reported = raw.get("体检指标")
            profile = {"display_name": user.username, "relationship": "本人",
                       "age": raw.get("年龄"), "sex": raw.get("性别"),
                       "height_cm": raw.get("身高_cm"), "weight_kg": raw.get("体重_kg"),
                       "bmi": raw.get("BMI"), "goals": string_list(raw.get("健康需求")),
                       "allergies": string_list(raw.get("过敏食材")), "dislikes": string_list(raw.get("忌口")),
                       "health_status": string_list(raw.get("特殊人群")), "activity_level": raw.get("劳动强度"),
                       "preferences": string_list(raw.get("口味偏好")),
                       "reported_metrics": {str(key): str(value) for key, value in reported.items()} if isinstance(reported, dict) else {}}
            profile["goal_codes"] = [code for code, detail in GOAL_DEFINITIONS.items()
                                     if code in profile["goals"] or detail["label"] in profile["goals"]]
            metrics = []
            # Only explicitly linked records of the account holder belong in their individual report.
            for linked_id in store.linked_member_ids(user.id, user.profile_id):
                member = family.member(user.id, linked_id)
                if member:
                    metrics.extend(member["confirmed_metrics"])
                    profile["health_status"] = list(dict.fromkeys(profile["health_status"] + member["diagnosed_conditions"]))
                    profile["allergies"] = list(dict.fromkeys(profile["allergies"] + member["allergies"]))
                    profile["goal_codes"] = list(dict.fromkeys(profile["goal_codes"] + member["goals"]))
                    profile["goals"] = list(dict.fromkeys(profile["goals"] + [
                        GOAL_DEFINITIONS.get(code, {}).get("label", code) for code in member["goals"]]))
                    if not score_history:
                        score_history = health_history(linked_id)
            focus = focus_items(profile["goal_codes"], metrics, rules)
            plans = product_store.list_plans(user.id)
            latest = product_store.get_plan(user.id, plans[0]["id"]) if plans else None
            meals = latest["meals"] if latest else []
            execution = store.executions(user.id)
            note = ("身体资料来自本人档案与已关联的本人记录。膳食结构采用最近保存的个人方案，执行统计汇总本人历次记录。"
                    "菜谱缺少标准份量，不计算能量或营养素摄入。")
        else:
            member = family.member(user.id, subject_id)
            if member is None or not member["is_active"]:
                raise HTTPException(404, "家庭成员不存在")
            record = member_record(member, rules)
            profile, metrics, focus = record["profile"], record["metrics"], record["focus"]
            score_history = record["score_history"]
            plans, latest, execution = [], None, []
            meals = shared_meals(user, member["household_id"], subject_id)
            note = ("身体资料来自该成员档案及本人已确认的体检指标。膳食结构仅汇总该成员参与的家庭共餐方案，"
                    "日期为方案创建日。实际摄入量需另行记录。")
        return {"subject_id": subject_id, "profile": profile, "metrics": metrics, "focus": focus,
                "score_history": score_history, "meals": meals,
                "plans": [{"id": plan["id"], "title": plan["title"], "days": plan["days"],
                           "start_date": plan["start_date"]} for plan in plans],
                "current_plan": latest, "today_meals": analyzer.today_meals(meals) if latest else [],
                "structure": analyzer.summarize(meals), "execution": execution,
                "execution_summary": {"completed": sum(item["status"] == "DONE" for item in execution),
                                      "adjusted": sum(item["status"] == "ADJUSTED" for item in execution),
                                      "skipped": sum(item["status"] == "SKIPPED" for item in execution),
                                      "recorded": len(execution)}, "data_note": note}

    @router.get("/analytics/households/{household_id}")
    def get_household(household_id: str, user: UserAccount = account_dependency) -> dict[str, Any]:
        return household_data(user, household_id)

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

    @router.get("/nutrition-reports")
    def list_reports(user: UserAccount = account_dependency, report_type: ReportType | None = None,
                     subject_id: str | None = None) -> list[dict[str, Any]]:
        return store.snapshots(user.id, report_type, subject_id)

    @router.post("/nutrition-reports", status_code=201)
    def create_report(payload: ReportInput, user: UserAccount = account_dependency) -> dict[str, Any]:
        if payload.report_type == "HOUSEHOLD":
            data = household_data(user, payload.subject_id)
        else:
            if (payload.report_type == "PERSONAL") != (payload.subject_id == "self"):
                raise HTTPException(422, "报告范围与报告对象不匹配")
            data = personal_data(user, payload.subject_id)
        encoded = json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
        source_version = "nutrition-report-v2:" + hashlib.sha256(encoded).hexdigest()[:12]
        return store.create_snapshot(user.id, payload.report_type, payload.subject_id, source_version, data)

    @router.get("/nutrition-reports/{report_id}")
    def get_report(report_id: str, user: UserAccount = account_dependency) -> dict[str, Any]:
        result = store.snapshot(user.id, report_id)
        if result is None:
            raise HTTPException(404, "营养报告不存在")
        return result

    @router.get("/nutrition-reports/{report_id}/pdf", response_class=Response,
                responses={200: {"content": {"application/pdf": {}}}})
    def download_report(report_id: str, user: UserAccount = account_dependency) -> Response:
        report = get_report(report_id, user)
        from app.reporting.pdf import render_report_pdf

        return Response(render_report_pdf(report), media_type="application/pdf", headers={
            "Content-Disposition": 'attachment; filename="nutrition-report.pdf"', "Cache-Control": "private, no-store",
        })

    @router.post("/nutrition-reports/{report_id}/regenerate", status_code=201)
    def regenerate_report(report_id: str, user: UserAccount = account_dependency) -> dict[str, Any]:
        existing = store.snapshot(user.id, report_id)
        if existing is None:
            raise HTTPException(404, "营养报告不存在")
        return create_report(ReportInput(report_type=existing["report_type"],
                                         subject_id=existing["subject_id"]), user)

    return router
