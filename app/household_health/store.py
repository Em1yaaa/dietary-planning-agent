from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.product.models import (
    Appliance,
    HealthKnowledgeRule,
    HealthMetricRecord,
    HealthReport,
    Household,
    HouseholdMealPlan,
    HouseholdMember,
    MemberHealthGoal,
    utcnow,
)
from app.product.store import ProductStore


def _id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


class HouseholdHealthStore:
    def __init__(self, product_store: ProductStore) -> None:
        self.product_store = product_store
        self.engine = product_store.engine

    def seed_rules(self) -> None:
        rules = [
            {
                "id": "rule-salt-control", "title": "少盐与清淡烹饪优先", "metric_code": "SBP",
                "goal_code": "SALT_CONTROL", "trigger": {"abnormal_flags": ["HIGH"]},
                "dietary_strategy": {"prefer": ["清蒸", "炖煮", "少盐"], "reduce": ["腌制", "明显高盐调味"]},
                "priority": 90, "source_organization": "世界卫生组织",
                "source_document": "Guideline: sodium intake for adults and children", "publication_year": 2012,
                "source_url": "https://www.who.int/publications/i/item/9789241504836",
                "applicable_population": "一般成人和儿童公共健康膳食参考",
            },
            {
                "id": "rule-glucose-control", "title": "减少明显高糖食品并关注主食结构", "metric_code": "FPG",
                "goal_code": "GLUCOSE_CONTROL", "trigger": {"abnormal_flags": ["HIGH"]},
                "dietary_strategy": {"prefer": ["蔬菜覆盖", "多样主食"], "reduce": ["甜品", "含糖饮料"]},
                "priority": 88, "source_organization": "世界卫生组织",
                "source_document": "Healthy diet", "publication_year": 2025,
                "source_url": "https://www.who.int/news-room/fact-sheets/detail/healthy-diet",
                "applicable_population": "一般人群健康饮食参考",
            },
            {
                "id": "rule-uric-acid-aware", "title": "尿酸关注人群合理膳食", "metric_code": "UA",
                "goal_code": "URIC_ACID_AWARE", "trigger": {"abnormal_flags": ["HIGH"]},
                "dietary_strategy": {"prefer": ["食物多样", "清淡少油"], "reduce": ["高果糖饮料", "大量酒精"]},
                "priority": 92, "source_organization": "国家卫生健康委员会",
                "source_document": "成人高尿酸血症与痛风食养指南（2024年版）", "publication_year": 2024,
                "source_url": "https://www.nhc.gov.cn/sps/c100088/202402/9ba512ba8e314a47a181db11d2fa188d.shtml",
                "applicable_population": "成人尿酸指标关注或已有相关诊断者，需结合医生意见",
            },
            {
                "id": "rule-balanced-meal", "title": "每餐保持多类食物和烹饪多样性", "goal_code": "GENERAL_HEALTH",
                "trigger": {}, "dietary_strategy": {"prefer": ["主食", "蛋白质来源", "蔬菜", "少油烹饪"]},
                "priority": 50, "source_organization": "国家卫生健康委员会",
                "source_document": "营养健康食堂建设指南", "publication_year": 2020,
                "source_url": "https://www.nhc.gov.cn/cms-search/downFiles/30881d1a4cd2435196f2b518073b54a8.pdf",
                "applicable_population": "一般人群",
            },
        ]
        with Session(self.engine) as session:
            for row in rules:
                item = session.get(HealthKnowledgeRule, row["id"])
                if item is None:
                    session.add(HealthKnowledgeRule(**row, review_status="APPROVED", active=True, source_version="1.0"))
            session.commit()

    @staticmethod
    def _household(item: Household) -> dict[str, Any]:
        return {"id": item.id, "name": item.name, "owner_user_id": item.owner_user_id,
                "created_at": item.created_at.isoformat(), "updated_at": item.updated_at.isoformat()}

    @staticmethod
    def _member(item: HouseholdMember, goals: list[str] | None = None) -> dict[str, Any]:
        return {
            "id": item.id, "household_id": item.household_id, "profile_id": item.profile_id,
            "display_name": item.display_name, "relationship": item.relationship, "member_type": item.member_type,
            "birth_date": item.birth_date.isoformat() if item.birth_date else None, "age": item.age, "sex": item.sex,
            "height_cm": item.height_cm, "weight_kg": item.weight_kg, "activity_level": item.activity_level,
            "diagnosed_conditions": item.diagnosed_conditions or [], "allergies": item.allergies or [],
            "dislikes": item.dislikes or [], "preferences": item.preferences or [], "goals": goals or [],
            "is_active": item.is_active,
        }

    def list_households(self, user_id: str) -> list[dict[str, Any]]:
        with Session(self.engine) as session:
            rows = session.scalars(select(Household).where(Household.owner_user_id == user_id).order_by(Household.created_at)).all()
            return [self._household(row) for row in rows]

    def create_household(self, user_id: str, name: str) -> dict[str, Any]:
        with Session(self.engine) as session:
            item = Household(id=_id("household"), name=name, owner_user_id=user_id)
            session.add(item); session.commit(); session.refresh(item)
            return self._household(item)

    def owned_household(self, user_id: str, household_id: str) -> Household | None:
        with Session(self.engine) as session:
            return session.scalar(select(Household).where(Household.id == household_id, Household.owner_user_id == user_id))

    def household_summary(self, user_id: str, household_id: str) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            household = session.scalar(select(Household).where(Household.id == household_id, Household.owner_user_id == user_id))
            if household is None: return None
            members = session.scalars(select(HouseholdMember).where(HouseholdMember.household_id == household_id).order_by(HouseholdMember.created_at)).all()
            result = self._household(household)
            result["members"] = [self._member(member, list(session.scalars(select(MemberHealthGoal.goal_code).where(
                MemberHealthGoal.member_id == member.id, MemberHealthGoal.active.is_(True)
            )))) for member in members]
            result["appliances"] = [self._appliance(item) for item in session.scalars(select(Appliance).where(Appliance.household_id == household_id)).all()]
            result["reports_count"] = len(session.scalars(select(HealthReport).where(HealthReport.household_id == household_id)).all())
            result["attention_count"] = len(session.scalars(select(HealthMetricRecord).where(
                HealthMetricRecord.member_id.in_([member.id for member in members] or [""]),
                HealthMetricRecord.confirmed_by_user.is_(True),
                HealthMetricRecord.abnormal_flag.in_(["HIGH", "LOW"]),
            )).all())
            return result

    def add_member(self, user_id: str, household_id: str, values: dict[str, Any]) -> dict[str, Any] | None:
        if not self.owned_household(user_id, household_id): return None
        goals = list(values.pop("goals", []))
        with Session(self.engine) as session:
            member = HouseholdMember(id=_id("member"), household_id=household_id, **values)
            session.add(member)
            for goal in goals: session.add(MemberHealthGoal(id=_id("goal"), member_id=member.id, goal_code=goal))
            session.commit(); session.refresh(member)
            return self._member(member, goals)

    def member(self, user_id: str, member_id: str) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            item = session.scalar(select(HouseholdMember).join(Household).where(
                HouseholdMember.id == member_id, Household.owner_user_id == user_id
            ))
            if item is None: return None
            goals = list(session.scalars(select(MemberHealthGoal.goal_code).where(MemberHealthGoal.member_id == member_id,
                                                                                MemberHealthGoal.active.is_(True))))
            result = self._member(item, goals)
            metrics = session.scalars(select(HealthMetricRecord).where(
                HealthMetricRecord.member_id == member_id, HealthMetricRecord.confirmed_by_user.is_(True),
                HealthMetricRecord.ignored.is_(False),
            ).order_by(HealthMetricRecord.sample_date, HealthMetricRecord.created_at)).all()
            result["confirmed_metrics"] = [self._metric(metric) for metric in metrics]
            result["health_attention"] = [self._metric(metric) for metric in metrics if metric.abnormal_flag in {"HIGH", "LOW"}]
            return result

    def set_goals(self, user_id: str, member_id: str, goals: list[str]) -> dict[str, Any] | None:
        if self.member(user_id, member_id) is None: return None
        with Session(self.engine) as session:
            session.execute(delete(MemberHealthGoal).where(MemberHealthGoal.member_id == member_id))
            for goal in goals: session.add(MemberHealthGoal(id=_id("goal"), member_id=member_id, goal_code=goal))
            session.commit()
        return self.member(user_id, member_id)

    @staticmethod
    def _metric(item: HealthMetricRecord) -> dict[str, Any]:
        return {column.name: (getattr(item, column.name).isoformat() if isinstance(getattr(item, column.name), date)
                              else getattr(item, column.name)) for column in HealthMetricRecord.__table__.columns}

    @staticmethod
    def _report(item: HealthReport) -> dict[str, Any]:
        return {
            "id": item.id, "household_id": item.household_id, "member_id": item.member_id,
            "original_filename": item.original_filename, "content_type": item.content_type,
            "file_size": item.file_size, "source_name": item.source_name,
            "report_date": item.report_date.isoformat() if item.report_date else None,
            "status": item.status, "parser_version": item.parser_version, "summary": item.summary,
            "error_message": item.error_message, "created_at": item.created_at.isoformat(),
        }

    def create_report(self, user_id: str, household_id: str, member_id: str, filename: str,
                      stored_filename: str, content_type: str, file_size: int, report_date: date | None,
                      source_name: str | None) -> dict[str, Any] | None:
        member = self.member(user_id, member_id)
        if member is None or member["household_id"] != household_id: return None
        with Session(self.engine) as session:
            item = HealthReport(id=_id("report"), household_id=household_id, member_id=member_id,
                                original_filename=filename, stored_filename=stored_filename,
                                content_type=content_type, file_size=file_size, report_date=report_date,
                                source_name=source_name, status="PROCESSING")
            session.add(item); session.commit(); session.refresh(item)
            return self._report(item)

    def save_parsed_metrics(self, report_id: str, metrics: list[dict[str, Any]], status: str,
                            summary: str, error_message: str | None = None) -> dict[str, Any]:
        with Session(self.engine) as session:
            report = session.get(HealthReport, report_id)
            if report is None: raise ValueError("报告不存在")
            session.execute(delete(HealthMetricRecord).where(HealthMetricRecord.report_id == report_id))
            for values in metrics:
                session.add(HealthMetricRecord(id=_id("metric"), report_id=report_id,
                                               member_id=report.member_id, **values))
            report.status, report.summary, report.error_message = status, summary, error_message
            report.updated_at = utcnow()
            household_id = report.household_id
            session.commit()
        return self.report_for_owner(household_id, report_id) or {}

    def report_for_owner(self, household_id: str, report_id: str) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            report = session.scalar(select(HealthReport).where(HealthReport.id == report_id,
                                                               HealthReport.household_id == household_id))
            if report is None: return None
            result = self._report(report)
            result["metrics"] = [self._metric(item) for item in session.scalars(select(HealthMetricRecord).where(
                HealthMetricRecord.report_id == report_id).order_by(HealthMetricRecord.metric_code)
            ).all()]
            return result

    def list_reports(self, user_id: str, household_id: str) -> list[dict[str, Any]] | None:
        if not self.owned_household(user_id, household_id): return None
        with Session(self.engine) as session:
            return [self._report(row) for row in session.scalars(select(HealthReport).where(
                HealthReport.household_id == household_id).order_by(HealthReport.created_at.desc())
            ).all()]

    def confirm_metrics(self, user_id: str, report_id: str, decisions: list[dict[str, Any]]) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            report = session.scalar(select(HealthReport).join(Household).where(
                HealthReport.id == report_id, Household.owner_user_id == user_id
            ))
            if report is None: return None
            by_id = {item.id: item for item in session.scalars(select(HealthMetricRecord).where(
                HealthMetricRecord.report_id == report_id)).all()}
            for decision in decisions:
                item = by_id.get(str(decision.get("metric_id")))
                if item is None: continue
                item.ignored = str(decision.get("action", "CONFIRM")).upper() == "IGNORE"
                item.confirmed_by_user = not item.ignored
                for field in ("value_numeric", "unit", "reference_low", "reference_high"):
                    if field in decision and decision[field] is not None: setattr(item, field, decision[field])
            report.status = "CONFIRMED" if any(x.confirmed_by_user for x in by_id.values()) else "NEEDS_CONFIRMATION"
            report.updated_at = utcnow(); session.commit()
            household_id = report.household_id
        return self.report_for_owner(household_id, report_id)

    def delete_report(self, user_id: str, report_id: str) -> str | None:
        """Delete an owned report and its derived metrics, returning the private stored filename."""
        with Session(self.engine) as session:
            report = session.scalar(select(HealthReport).join(Household).where(
                HealthReport.id == report_id, Household.owner_user_id == user_id,
            ))
            if report is None:
                return None
            stored_filename = report.stored_filename
            session.execute(delete(HealthMetricRecord).where(HealthMetricRecord.report_id == report_id))
            session.delete(report)
            session.commit()
            return stored_filename

    @staticmethod
    def _appliance(item: Appliance) -> dict[str, Any]:
        return {"id": item.id, "household_id": item.household_id, "brand": item.brand,
                "category": item.category, "model": item.model, "display_name": item.display_name,
                "capabilities": item.capabilities or {}, "status": item.status, "source": item.source}

    def add_appliance(self, user_id: str, household_id: str, values: dict[str, Any]) -> dict[str, Any] | None:
        if not self.owned_household(user_id, household_id): return None
        with Session(self.engine) as session:
            item = Appliance(id=_id("appliance"), household_id=household_id, **values)
            session.add(item); session.commit(); session.refresh(item)
            return self._appliance(item)

    def list_appliances(self, user_id: str, household_id: str) -> list[dict[str, Any]] | None:
        if not self.owned_household(user_id, household_id): return None
        with Session(self.engine) as session:
            return [self._appliance(item) for item in session.scalars(select(Appliance).where(
                Appliance.household_id == household_id).order_by(Appliance.created_at)
            ).all()]

    def rules(self, active_only: bool = True) -> list[dict[str, Any]]:
        with Session(self.engine) as session:
            statement = select(HealthKnowledgeRule)
            if active_only:
                statement = statement.where(HealthKnowledgeRule.active.is_(True))
            rows = session.scalars(statement.order_by(HealthKnowledgeRule.priority.desc())).all()
            return [{column.name: getattr(row, column.name) for column in HealthKnowledgeRule.__table__.columns} for row in rows]

    def update_rule(self, rule_id: str, values: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"review_status", "active", "priority", "applicable_population"}
        with Session(self.engine) as session:
            row = session.get(HealthKnowledgeRule, rule_id)
            if row is None: return None
            for key, value in values.items():
                if key in allowed and value is not None: setattr(row, key, value)
            row.updated_at = utcnow(); session.commit(); session.refresh(row)
            return {column.name: getattr(row, column.name) for column in HealthKnowledgeRule.__table__.columns}

    def admin_health_stats(self) -> dict[str, Any]:
        with Session(self.engine) as session:
            report_total = int(session.scalar(select(func.count()).select_from(HealthReport)) or 0)
            confirmed = int(session.scalar(select(func.count()).select_from(HealthReport).where(
                HealthReport.status == "CONFIRMED")) or 0)
            pending = int(session.scalar(select(func.count()).select_from(HealthReport).where(
                HealthReport.status == "NEEDS_CONFIRMATION")) or 0)
            parsed = int(session.scalar(select(func.count()).select_from(HealthReport).where(
                HealthReport.error_message.is_(None))) or 0)
            metric_rows = session.scalars(select(HealthMetricRecord.metric_code).where(
                HealthMetricRecord.confirmed_by_user.is_(True),
                HealthMetricRecord.abnormal_flag.in_(["HIGH", "LOW"]),
            )).all()
            distribution: dict[str, int] = {}
            for code in metric_rows: distribution[code] = distribution.get(code, 0) + 1
            return {
                "reports_total": report_total, "reports_confirmed": confirmed,
                "reports_pending_confirmation": pending,
                "parse_success_rate": round(parsed / report_total, 4) if report_total else None,
                "attention_distribution": [{"metric_code": key, "count": value}
                                           for key, value in sorted(distribution.items())],
                "privacy_mode": "AGGREGATED_ONLY",
            }

    def save_household_plan(self, user_id: str, household_id: str, participant_ids: list[str], query: str,
                            result: dict[str, Any]) -> str:
        with Session(self.engine) as session:
            item = HouseholdMealPlan(id=_id("household-plan"), household_id=household_id, created_by=user_id,
                                     participant_ids=participant_ids, query=query,
                                     shared_recipe_ids=[str(x.get("recipe_id")) for x in result.get("shared_dishes", [])],
                                     member_adjustments={x["member_id"]: x for x in result.get("member_adjustments", [])},
                                     conflict_explanations=result.get("conflict_explanations", []),
                                     evidence=result.get("evidence", []))
            session.add(item); session.commit()
            return item.id
