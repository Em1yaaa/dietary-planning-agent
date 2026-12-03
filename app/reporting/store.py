from __future__ import annotations

import uuid
from datetime import UTC, date
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.product.models import (
    Household,
    HouseholdMealPlan,
    HouseholdMember,
    MealPlan,
    NutritionReportSnapshot,
    PlanExecutionRecord,
    PlanMeal,
    UserAccount,
    utcnow,
)
from app.product.store import ProductStore


REPORT_TYPES = ("PERSONAL", "HOUSEHOLD", "MEMBER")


def _id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


class ReportingStore:
    def __init__(self, product_store: ProductStore) -> None:
        self.product_store = product_store
        self.engine = product_store.engine

    @staticmethod
    def _execution(row: PlanExecutionRecord) -> dict[str, Any]:
        return {"id": row.id, "plan_id": row.plan_id, "meal_id": row.meal_id,
                "date": row.meal_date.isoformat(), "status": row.status,
                "feedback": row.feedback, "updated_at": row.updated_at.isoformat()}

    def executions(self, user_id: str, plan_id: str | None = None) -> list[dict[str, Any]]:
        with Session(self.engine) as session:
            query = select(PlanExecutionRecord).where(PlanExecutionRecord.user_id == user_id)
            if plan_id:
                query = query.where(PlanExecutionRecord.plan_id == plan_id)
            rows = session.scalars(query.order_by(PlanExecutionRecord.updated_at.desc())).all()
            return [self._execution(row) for row in rows]

    def save_execution(self, user_id: str, plan_id: str, meal_id: str,
                       status: str, feedback: str | None) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            meal = session.scalar(select(PlanMeal).join(MealPlan).where(
                MealPlan.user_id == user_id, MealPlan.id == plan_id,
                PlanMeal.id == meal_id, PlanMeal.plan_id == plan_id,
            ))
            if meal is None:
                return None
            row = session.scalar(select(PlanExecutionRecord).where(
                PlanExecutionRecord.user_id == user_id, PlanExecutionRecord.meal_id == meal_id,
            ))
            if row is None:
                row = PlanExecutionRecord(id=_id("execution"), user_id=user_id, plan_id=plan_id,
                                          meal_id=meal_id, meal_date=meal.meal_date)
                session.add(row)
            row.status, row.feedback, row.updated_at = status, feedback, utcnow()
            session.commit()
            return self._execution(row)

    def linked_member_ids(self, user_id: str, profile_id: str | None) -> list[str]:
        if not profile_id:
            return []
        with Session(self.engine) as session:
            return list(session.scalars(select(HouseholdMember.id).join(Household).where(
                Household.owner_user_id == user_id, HouseholdMember.profile_id == profile_id,
                HouseholdMember.relationship == "本人", HouseholdMember.is_active.is_(True),
            ).order_by(HouseholdMember.created_at, HouseholdMember.id)))

    def household_meals(self, user_id: str, household_id: str, member_id: str | None = None) -> list[dict[str, Any]]:
        with Session(self.engine) as session:
            rows = session.scalars(select(HouseholdMealPlan).join(Household).where(
                Household.owner_user_id == user_id, Household.id == household_id,
            ).order_by(HouseholdMealPlan.created_at, HouseholdMealPlan.id))
            return [{"id": row.id, "created_at": row.created_at,
                     "recipe_ids": [str(value) for value in row.shared_recipe_ids or []],
                     "participant_ids": row.participant_ids or []}
                    for row in rows if row.shared_recipe_ids and
                    (member_id is None or member_id in (row.participant_ids or []))]

    @staticmethod
    def _scope(report_type: str):
        report = NutritionReportSnapshot
        if report_type == "MEMBER":
            return or_(report.report_type == "MEMBER", and_(report.report_type == "PERSONAL", report.subject_id != "self"))
        if report_type == "PERSONAL":
            return and_(report.report_type == "PERSONAL", report.subject_id == "self")
        return report.report_type == report_type

    @staticmethod
    def _summary(row, subject_name: str | None) -> dict[str, Any]:
        # Early reports used PERSONAL for both the account and an individual member.
        scope = "MEMBER" if row.report_type == "PERSONAL" and row.subject_id != "self" else row.report_type
        generated = row.generated_at
        if generated.tzinfo is None:
            generated = generated.replace(tzinfo=UTC)
        return {"report_id": row.id, "report_type": scope, "subject_id": row.subject_id,
                "subject_name": subject_name or row.subject_id,
                "generated_at": generated.isoformat(), "source_version": row.source_version,
                "version": row.version}

    @classmethod
    def _snapshot(cls, row: NutritionReportSnapshot) -> dict[str, Any]:
        data = row.snapshot_data
        name = (data.get("household") or {}).get("name") or (data.get("profile") or {}).get("display_name")
        return {**cls._summary(row, name), "snapshot_data": data}

    def create_snapshot(self, user_id: str, report_type: str, subject_id: str,
                        source_version: str, snapshot_data: dict[str, Any]) -> dict[str, Any]:
        if report_type not in REPORT_TYPES:
            raise ValueError("不支持的报告范围")
        with Session(self.engine) as session:
            # Serialize version allocation, including the first report for a subject.
            if self.engine.dialect.name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            else:
                session.execute(select(UserAccount.id).where(UserAccount.id == user_id).with_for_update())
            previous = session.scalar(select(func.max(NutritionReportSnapshot.version)).where(
                NutritionReportSnapshot.user_id == user_id, self._scope(report_type),
                NutritionReportSnapshot.subject_id == subject_id,
            ))
            row = NutritionReportSnapshot(id=_id("nutrition-report"), user_id=user_id,
                report_type=report_type, subject_id=subject_id, source_version=source_version,
                version=(previous or 0) + 1, snapshot_data=snapshot_data)
            session.add(row)
            session.commit()
            return self._snapshot(row)

    def snapshots(self, user_id: str, report_type: str | None = None,
                  subject_id: str | None = None) -> list[dict[str, Any]]:
        report = NutritionReportSnapshot
        with Session(self.engine) as session:
            name = func.coalesce(report.snapshot_data["household"]["name"].as_string(),
                                 report.snapshot_data["profile"]["display_name"].as_string()).label("subject_name")
            query = select(report.id, report.report_type, report.subject_id, report.generated_at,
                           report.source_version, report.version, name).where(
                report.user_id == user_id, report.report_type.in_(REPORT_TYPES))
            if report_type:
                query = query.where(self._scope(report_type))
            if subject_id:
                query = query.where(report.subject_id == subject_id)
            return [self._summary(row, row.subject_name) for row in session.execute(
                query.order_by(report.generated_at.desc(), report.id.desc()))]

    def snapshot(self, user_id: str, report_id: str) -> dict[str, Any] | None:
        report = NutritionReportSnapshot
        with Session(self.engine) as session:
            row = session.scalar(select(report).where(report.id == report_id, report.user_id == user_id,
                report.report_type.in_(REPORT_TYPES)))
            return self._snapshot(row) if row else None
