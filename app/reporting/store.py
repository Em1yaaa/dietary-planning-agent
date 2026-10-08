from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.product.models import (
    GroupMealEntry,
    GroupProfile,
    MealPlan,
    NutritionReportSnapshot,
    PlanExecutionRecord,
    PlanMeal,
    utcnow,
)
from app.product.store import ProductStore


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

    @staticmethod
    def _group(row: GroupProfile) -> dict[str, Any]:
        return {"id": row.id, "name": row.name, "group_type": row.group_type,
                "people_count": row.people_count, "age_group": row.age_group,
                "special_requirements": row.special_requirements or [],
                "meal_types": row.meal_types or [], "created_at": row.created_at.isoformat(),
                "updated_at": row.updated_at.isoformat()}

    @staticmethod
    def _group_meal(row: GroupMealEntry) -> dict[str, Any]:
        return {"id": row.id, "date": row.meal_date.isoformat(), "meal_type": row.meal_type,
                "recipe_ids": row.recipe_ids or [], "source": row.source,
                "updated_at": row.updated_at.isoformat()}

    def groups(self, user_id: str) -> list[dict[str, Any]]:
        with Session(self.engine) as session:
            rows = session.scalars(select(GroupProfile).where(GroupProfile.owner_user_id == user_id)
                                   .order_by(GroupProfile.created_at.desc())).all()
            return [self._group(row) for row in rows]

    def create_group(self, user_id: str, values: dict[str, Any]) -> dict[str, Any]:
        with Session(self.engine) as session:
            row = GroupProfile(id=_id("group"), owner_user_id=user_id, **values)
            session.add(row)
            session.commit()
            return self._group(row)

    def update_group(self, user_id: str, group_id: str, values: dict[str, Any]) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            row = session.scalar(select(GroupProfile).where(GroupProfile.id == group_id,
                                                             GroupProfile.owner_user_id == user_id))
            if row is None:
                return None
            existing_types = set(session.scalars(select(GroupMealEntry.meal_type).where(
                GroupMealEntry.group_id == group_id)).all())
            removed = existing_types - set(values["meal_types"])
            if removed:
                raise ValueError("请先调整或删除已录入的餐次：" + "、".join(sorted(removed)))
            for key, value in values.items():
                setattr(row, key, value)
            row.updated_at = utcnow()
            session.commit()
            return self._group(row)

    def delete_group(self, user_id: str, group_id: str) -> bool:
        with Session(self.engine) as session:
            row = session.scalar(select(GroupProfile).where(GroupProfile.id == group_id,
                                                             GroupProfile.owner_user_id == user_id))
            if row is None:
                return False
            for meal in session.scalars(select(GroupMealEntry).where(GroupMealEntry.group_id == group_id)):
                session.delete(meal)
            session.delete(row)
            session.commit()
            return True

    def group(self, user_id: str, group_id: str) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            row = session.scalar(select(GroupProfile).where(GroupProfile.id == group_id,
                                                            GroupProfile.owner_user_id == user_id))
            if row is None:
                return None
            meals = session.scalars(select(GroupMealEntry).where(GroupMealEntry.group_id == group_id)
                                    .order_by(GroupMealEntry.meal_date, GroupMealEntry.meal_type)).all()
            return {**self._group(row), "meals": [self._group_meal(meal) for meal in meals]}

    def save_group_meal(self, user_id: str, group_id: str, meal_date: date, meal_type: str,
                        recipe_ids: list[str], source: str = "MANUAL") -> dict[str, Any] | None:
        with Session(self.engine) as session:
            group = session.scalar(select(GroupProfile).where(GroupProfile.id == group_id,
                                                              GroupProfile.owner_user_id == user_id))
            if group is None:
                return None
            row = session.scalar(select(GroupMealEntry).where(GroupMealEntry.group_id == group_id,
                GroupMealEntry.meal_date == meal_date, GroupMealEntry.meal_type == meal_type))
            if row is None:
                row = GroupMealEntry(id=_id("group-meal"), group_id=group_id,
                                     meal_date=meal_date, meal_type=meal_type)
                session.add(row)
            row.recipe_ids, row.source, row.updated_at = recipe_ids, source, utcnow()
            group.updated_at = utcnow()
            session.commit()
            return self._group_meal(row)

    def delete_group_meal(self, user_id: str, group_id: str, meal_id: str) -> bool:
        with Session(self.engine) as session:
            group = session.scalar(select(GroupProfile).where(GroupProfile.id == group_id,
                                                              GroupProfile.owner_user_id == user_id))
            if group is None:
                return False
            meal = session.scalar(select(GroupMealEntry).where(GroupMealEntry.id == meal_id,
                                                               GroupMealEntry.group_id == group_id))
            if meal is None:
                return False
            session.delete(meal)
            group.updated_at = utcnow()
            session.commit()
            return True

    def update_group_meal(self, user_id: str, group_id: str, meal_id: str, meal_date: date,
                          meal_type: str, recipe_ids: list[str]) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            group = session.scalar(select(GroupProfile).where(GroupProfile.id == group_id,
                                                              GroupProfile.owner_user_id == user_id))
            if group is None:
                return None
            meal = session.scalar(select(GroupMealEntry).where(GroupMealEntry.id == meal_id,
                                                                GroupMealEntry.group_id == group_id))
            if meal is None:
                return None
            occupied = session.scalar(select(GroupMealEntry.id).where(
                GroupMealEntry.group_id == group_id, GroupMealEntry.meal_date == meal_date,
                GroupMealEntry.meal_type == meal_type, GroupMealEntry.id != meal_id))
            if occupied:
                raise ValueError("目标日期和餐次已有食谱，请先调整该餐或选择其他餐次")
            meal.meal_date, meal.meal_type = meal_date, meal_type
            meal.recipe_ids, meal.source, meal.updated_at = recipe_ids, "MANUAL", utcnow()
            group.updated_at = utcnow()
            session.commit()
            return self._group_meal(meal)

    def save_generated_group_meals(self, user_id: str, group_id: str,
                                   meals: list[dict[str, Any]], replace_existing: bool) -> dict[str, int] | None:
        with Session(self.engine) as session:
            group = session.scalar(select(GroupProfile).where(GroupProfile.id == group_id,
                                                              GroupProfile.owner_user_id == user_id))
            if group is None:
                return None
            existing = {(row.meal_date, row.meal_type): row for row in session.scalars(
                select(GroupMealEntry).where(GroupMealEntry.group_id == group_id)).all()}
            saved = skipped = 0
            for item in meals:
                slot = (item["date"], item["meal_type"])
                row = existing.get(slot)
                if row is not None and not replace_existing:
                    skipped += 1
                    continue
                if row is None:
                    row = GroupMealEntry(id=_id("group-meal"), group_id=group_id,
                                         meal_date=slot[0], meal_type=slot[1])
                    session.add(row)
                    existing[slot] = row
                row.recipe_ids = item["recipe_ids"]
                row.source = "GENERATED"
                row.updated_at = utcnow()
                saved += 1
            if saved:
                group.updated_at = utcnow()
            session.commit()
            return {"saved_meals": saved, "skipped_existing": skipped}

    @staticmethod
    def _snapshot(row: NutritionReportSnapshot, include_data: bool = True) -> dict[str, Any]:
        result = {"report_id": row.id, "report_type": row.report_type, "subject_id": row.subject_id,
                  "generated_at": row.generated_at.isoformat(), "source_version": row.source_version,
                  "version": row.version}
        if include_data:
            result["snapshot_data"] = row.snapshot_data
        return result

    def create_snapshot(self, user_id: str, report_type: str, subject_id: str,
                        source_version: str, snapshot_data: dict[str, Any]) -> dict[str, Any]:
        with Session(self.engine) as session:
            previous = session.scalar(select(NutritionReportSnapshot).where(
                NutritionReportSnapshot.user_id == user_id,
                NutritionReportSnapshot.report_type == report_type,
                NutritionReportSnapshot.subject_id == subject_id,
            ).order_by(NutritionReportSnapshot.version.desc()).limit(1))
            row = NutritionReportSnapshot(id=_id("nutrition-report"), user_id=user_id,
                report_type=report_type, subject_id=subject_id, source_version=source_version,
                version=(previous.version + 1 if previous else 1), snapshot_data=snapshot_data)
            session.add(row)
            session.commit()
            return self._snapshot(row)

    def snapshots(self, user_id: str, report_type: str | None = None,
                  subject_id: str | None = None) -> list[dict[str, Any]]:
        with Session(self.engine) as session:
            query = select(NutritionReportSnapshot).where(NutritionReportSnapshot.user_id == user_id)
            if report_type:
                query = query.where(NutritionReportSnapshot.report_type == report_type)
            if subject_id:
                query = query.where(NutritionReportSnapshot.subject_id == subject_id)
            rows = session.scalars(query.order_by(NutritionReportSnapshot.generated_at.desc())).all()
            return [self._snapshot(row, include_data=False) for row in rows]

    def snapshot(self, user_id: str, report_id: str) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            row = session.scalar(select(NutritionReportSnapshot).where(NutritionReportSnapshot.id == report_id,
                                                                       NutritionReportSnapshot.user_id == user_id))
            return self._snapshot(row) if row else None
