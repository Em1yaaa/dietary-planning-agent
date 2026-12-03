from __future__ import annotations

import uuid
from collections import Counter
from datetime import date, timedelta
from math import floor
from typing import Any

from sqlalchemy import and_, delete, func, select
from sqlalchemy.orm import Session

from app.household_health.health_scores import health_date, health_history
from app.household_health.presets import initial_members
from app.product.models import (
    Appliance,
    DietaryScenario,
    HealthKnowledgeRule,
    HealthMetricRecord,
    HealthReport,
    Household,
    HouseholdMealPlan,
    HouseholdMember,
    MemberHealthGoal,
    ProfileOverride,
    UserAccount,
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

    def seed_scenarios(self) -> None:
        # 内置场景模板的版本号：改动下方 SCENARIOS 内容时递增即可让存量库同步刷新。
        seed_rev = 6
        scenarios = [
            {
                "id": "scene-pregnancy", "code": "PREGNANCY", "name": "孕期", "population": "孕妇",
                "summary": "在保证能量充足的前提下，侧重叶酸、铁、钙与优质蛋白，严格回避生食与酒精。",
                "focus": ["叶酸与铁", "钙与优质蛋白", "少食多餐"], "prefer": ["深绿色蔬菜", "瘦肉", "蛋奶", "豆制品"],
                "reduce": ["咖啡因", "腌制食品", "高糖零食"],
                "avoid": ["刺身", "生鱼", "生食", "溏心蛋", "未灭菌", "白酒", "黄酒", "酒酿"],
                "source_organization": "中国营养学会", "source_document": "中国居民膳食指南（2022）孕期妇女膳食指南",
                "source_url": "http://dg.cnsoc.org/", "priority": 95, "sort_order": 10,
            },
            {
                "id": "scene-lactation", "code": "LACTATION", "name": "产后哺乳", "population": "哺乳期女性",
                "summary": "增加优质蛋白与汤水摄入，兼顾钙铁补充，回避酒精与过量咖啡因。",
                "focus": ["优质蛋白", "汤水与水分", "钙与铁"], "prefer": ["鱼汤", "瘦肉", "奶类", "杂粮"],
                "reduce": ["浓咖啡", "浓茶", "高油催奶汤"],
                "avoid": ["白酒", "黄酒", "酒酿", "咖啡", "浓茶"],
                "source_organization": "中国营养学会", "source_document": "中国居民膳食指南（2022）哺乳期妇女膳食指南",
                "source_url": "http://dg.cnsoc.org/", "priority": 90, "sort_order": 20,
            },
            {
                "id": "scene-post-op", "code": "POST_OP", "name": "术后恢复", "population": "术后恢复期人群",
                "summary": "以易消化、软烂、高蛋白为主，减少辛辣油炸与粗硬食物，帮助组织修复。",
                "focus": ["易消化", "高蛋白", "少渣软食"], "prefer": ["蒸煮炖", "鱼虾", "蛋羹", "软烂主食"],
                "reduce": ["油炸", "粗纤维过多", "高盐"],
                "avoid": ["麻辣", "香辣", "辣椒", "辣酱", "花椒", "油炸", "煎炸", "炸制", "烧烤", "炭烤",
                          "白酒", "啤酒", "酒酿", "蛋糕", "甜品", "甜点", "冰淇淋", "蜂蜜"],
                "source_organization": "国家卫生健康委员会", "source_document": "成人围手术期营养支持指南（临床营养实践参考）",
                "source_url": None, "priority": 88, "sort_order": 30,
            },
            {
                "id": "scene-training", "code": "INTENSE_TRAINING", "name": "高强度运动期", "population": "规律高强度训练人群",
                "summary": "提高优质蛋白与碳水比例，关注补水与电解质，训练前后安排易吸收的一餐。",
                "focus": ["优质蛋白", "优质碳水", "补水与电解质"], "prefer": ["鸡胸", "鱼", "蛋奶", "米饭面食", "蔬果"],
                "reduce": ["油炸", "酒精", "空热量零食"],
                "avoid": [],
                "source_organization": "中国营养学会", "source_document": "中国居民膳食指南（2022）运动人群膳食建议",
                "source_url": "http://dg.cnsoc.org/", "priority": 80, "sort_order": 40,
            },
            {
                "id": "scene-late-night", "code": "LATE_NIGHT", "name": "熬夜期", "population": "作息不规律、夜间工作人群",
                "summary": "夜宵清淡易消化，补充B族维生素与优质蛋白，避免高糖高油加重负担。",
                "focus": ["B族维生素", "优质蛋白", "清淡夜宵"], "prefer": ["杂粮", "奶类", "蛋类", "深色蔬菜"],
                "reduce": ["高糖饮料", "油炸夜宵", "过饱"],
                "avoid": ["咖啡", "浓茶", "甜品", "蛋糕", "油炸", "冰淇淋"],
                "source_organization": "中国营养学会", "source_document": "中国居民膳食指南（2022）一般人群膳食建议",
                "source_url": "http://dg.cnsoc.org/", "priority": 70, "sort_order": 50,
            },
            {
                "id": "scene-glucose", "code": "GLUCOSE_CONTROL", "name": "控糖", "population": "血糖关注人群",
                "summary": "以低升糖主食与充足蔬菜打底，保证蛋白质，回避含糖饮料与甜点。",
                "focus": ["低升糖主食", "蔬菜覆盖", "蛋白质来源"], "prefer": ["杂粮饭", "豆类", "绿叶菜", "鱼虾"],
                "reduce": ["精制主食", "高糖水果过量", "勾芡"],
                "avoid": ["糖醋", "拔丝", "蜜汁", "蛋糕", "甜品", "甜点", "冰淇淋", "蜂蜜", "含糖", "粥"],
                "source_organization": "国家卫生健康委员会", "source_document": "成人糖尿病食养指南（2023年版）",
                "source_url": "https://www.nhc.gov.cn/sps/c100088/202301/", "priority": 92, "sort_order": 60,
            },
            {
                "id": "scene-salt", "code": "SALT_CONTROL", "name": "控压少盐", "population": "血压关注人群",
                "summary": "清淡烹饪、减少加工与腌制食品，增加高钾蔬果与天然食材风味。",
                "focus": ["少盐清淡", "高钾蔬果", "天然风味"], "prefer": ["清蒸", "炖煮", "新鲜蔬果", "薯类"],
                "reduce": ["酱油", "盐", "高钠调味"],
                "avoid": ["腌制", "腌", "腊肉", "腊肠", "咸鱼", "咸菜", "酱菜", "火腿", "培根", "香肠",
                          "豆瓣酱", "腐乳", "咸", "卤", "酱油", "酱汁"],
                "source_organization": "国家卫生健康委员会", "source_document": "成人高血压食养指南（2023年版）",
                "source_url": "https://www.nhc.gov.cn/sps/c100088/202301/", "priority": 92, "sort_order": 70,
            },
            {
                "id": "scene-child", "code": "CHILD_GROWTH", "name": "儿童成长", "population": "学龄儿童",
                "summary": "保证优质蛋白与钙铁锌，控制添加糖与油炸，兼顾口味接受度与过敏安全。",
                "focus": ["优质蛋白", "钙铁锌", "少添加糖"], "prefer": ["奶类", "蛋类", "鱼虾", "蔬果", "杂粮"],
                "reduce": ["油炸", "含糖饮料", "重口味调味"],
                "avoid": ["白酒", "啤酒", "咖啡", "辣椒", "麻辣"],
                "source_organization": "中国营养学会", "source_document": "中国学龄儿童膳食指南（2022）",
                "source_url": "http://dg.cnsoc.org/", "priority": 85, "sort_order": 80,
            },
        ]
        with self.engine.begin() as connection:
            columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(dietary_scenarios)")}
            if "seed_rev" not in columns:
                connection.exec_driver_sql("ALTER TABLE dietary_scenarios ADD COLUMN seed_rev INTEGER DEFAULT 0")
        with Session(self.engine) as session:
            for row in scenarios:
                existing = session.get(DietaryScenario, row["id"])
                if existing is None:
                    session.add(DietaryScenario(**row, active=True, seed_rev=seed_rev))
                    continue
                # 模板内容由代码维护，只在版本升级时覆盖；管理员控制的启用状态不动。
                if (existing.seed_rev or 0) < seed_rev:
                    for key in ("name", "population", "summary", "focus", "prefer", "reduce", "avoid",
                                "priority", "sort_order"):
                        setattr(existing, key, row[key])
                    existing.seed_rev = seed_rev
            session.commit()

    def scenarios(self, active_only: bool = True) -> list[dict[str, Any]]:
        with Session(self.engine) as session:
            statement = select(DietaryScenario)
            if active_only:
                statement = statement.where(DietaryScenario.active.is_(True))
            rows = session.scalars(statement.order_by(DietaryScenario.sort_order, DietaryScenario.code)).all()
            return [self._scenario(row) for row in rows]

    def scenario(self, code: str) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            row = session.scalars(
                select(DietaryScenario).where(DietaryScenario.code == code, DietaryScenario.active.is_(True))
            ).first()
            return self._scenario(row) if row is not None else None

    def update_scenario(self, scenario_id: str, changes: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"name", "population", "summary", "focus", "prefer", "reduce", "avoid", "priority", "active"}
        with Session(self.engine) as session:
            row = session.get(DietaryScenario, scenario_id)
            if row is None:
                return None
            for key, value in changes.items():
                if key in allowed and value is not None:
                    setattr(row, key, value)
            row.updated_at = utcnow()
            session.commit()
            session.refresh(row)
            return self._scenario(row)

    @staticmethod
    def _scenario(item: DietaryScenario) -> dict[str, Any]:
        return {
            "id": item.id, "code": item.code, "name": item.name, "population": item.population,
            "summary": item.summary, "focus": item.focus or [], "prefer": item.prefer or [],
            "reduce": item.reduce or [], "avoid": item.avoid or [], "priority": item.priority,
            "sort_order": item.sort_order, "active": item.active,
            "source_organization": item.source_organization, "source_document": item.source_document,
            "source_url": item.source_url,
        }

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
            rows = session.scalars(select(Household).where(Household.owner_user_id == user_id).order_by(Household.created_at, Household.id)).all()
            return [self._household(row) for row in rows]

    def seed_user01_family(self) -> None:
        presets = [
            ("father", "爸爸", "父亲", "ADULT", 58, "男", "URIC_ACID_AWARE", "家常小炒"),
            ("mother", "妈妈", "母亲", "ADULT", 55, "女", "GENERAL_HEALTH", "清蒸时蔬"),
            ("grandpa", "爷爷", "祖父母", "ELDERLY", 76, "男", "ELDERLY_FRIENDLY", "软嫩炖菜"),
            ("child", "小雨", "女儿", "CHILD", 9, "女", "CHILD_GROWTH", "番茄和鸡蛋"),
        ]
        with Session(self.engine) as session:
            if self.engine.dialect.name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            owner = session.scalar(select(UserAccount).where(
                UserAccount.username == "user01", UserAccount.role == "USER").with_for_update())
            if owner is None:
                return
            family = session.scalar(select(Household).where(
                Household.owner_user_id == owner.id).order_by(Household.created_at, Household.id))
            if family is None:
                family = Household(id=_id("household"), name="我的家庭", owner_user_id=owner.id)
                session.add(family)
                session.flush()
            members = session.scalars(select(HouseholdMember).where(HouseholdMember.household_id == family.id)).all()
            for key, name, relation, kind, age, sex, goal, preference in presets:
                if any(m.id == f"member-user01-{key}" or m.relationship == relation or m.display_name == name or
                       (kind != "ADULT" and m.member_type == kind) for m in members):
                    continue
                member = HouseholdMember(id=f"member-user01-{key}", household_id=family.id,
                                         display_name=name, relationship=relation, member_type=kind,
                                         age=age, sex=sex, preferences=[preference])
                session.add(member)
                session.flush()
                session.add(MemberHealthGoal(id=_id("goal"), member_id=member.id, goal_code=goal))
            session.commit()

    def seed_account_families(self, profiles: dict[str, dict[str, Any]]) -> None:
        # Only the original 50 accounts are preconfigured. User01 already has its four-person family.
        candidates = {f"user-{n}": str(n) for n in range(2, 51) if str(n) in profiles}
        if not candidates:
            return
        with Session(self.engine) as session:
            if self.engine.dialect.name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            owners = session.scalars(select(UserAccount).where(
                UserAccount.id.in_(list(candidates)), UserAccount.role == "USER"
            ).order_by(UserAccount.id).with_for_update()).all()
            existing = set(session.scalars(select(Household.owner_user_id).where(
                Household.owner_user_id.in_(list(candidates))
            )))
            overrides = dict(session.execute(select(ProfileOverride.profile_id, ProfileOverride.data).where(
                ProfileOverride.profile_id.in_(list(candidates.values()))
            )).all())
            for owner in owners:
                profile_id = candidates[owner.id]
                if owner.id in existing or owner.profile_id != profile_id:
                    continue
                family = Household(id=_id("household"), name="我的家庭", owner_user_id=owner.id)
                session.add(family)
                session.flush()
                profile = {**profiles[profile_id], **(overrides.get(profile_id) or {})}
                for values in initial_members(int(profile_id), profile):
                    goals = values.pop("goals")
                    member = HouseholdMember(id=_id("member"), household_id=family.id, **values)
                    session.add(member)
                    session.flush()
                    session.add_all(MemberHealthGoal(
                        id=_id("goal"), member_id=member.id, goal_code=goal, source="INITIAL"
                    ) for goal in goals)
            session.commit()

    def family_rankings(self, today: date | None = None, sort_by: str = "total") -> dict[str, Any]:
        today = today or health_date()
        last_week = today - timedelta(days=7)
        # Match the first household opened by the user's family dashboard, including its tie-breaker.
        primary_household = select(Household.id).where(Household.owner_user_id == UserAccount.id).order_by(
            Household.created_at, Household.id
        ).limit(1).correlate(UserAccount).scalar_subquery()
        projection = select(UserAccount.username, HouseholdMember.id).select_from(UserAccount).outerjoin(
            HouseholdMember, and_(HouseholdMember.household_id == primary_household, HouseholdMember.is_active.is_(True))
        ).where(UserAccount.role == "USER", UserAccount.status == "ACTIVE")
        counts: Counter[str] = Counter()
        current: Counter[str] = Counter()
        previous: Counter[str] = Counter()
        with Session(self.engine) as session:
            for username, member_id in session.execute(projection):
                counts[username] += int(member_id is not None)
                if member_id is not None:
                    current[username] += int(health_history(member_id, today, days=1)[0]["score"])
                    previous[username] += int(health_history(member_id, last_week, days=1)[0]["score"])

        def average_score(total: int, count: int) -> float:
            return floor(10 * total / count + 0.5) / 10

        def positions(totals: Counter[str]) -> dict[str, int]:
            values = {name: (average_score(totals[name], count) if sort_by == "average" else totals[name])
                      for name, count in counts.items() if count}
            ranks = {}
            by_value = {}
            for place, name in enumerate(sorted(values, key=values.__getitem__, reverse=True), 1):
                ranks[name] = by_value.setdefault(values[name], place)
            return ranks

        ranks, old_ranks = positions(current), positions(previous)
        items = [
            {"username": name, "member_count": counts[name], "rank": ranks.get(name),
             "score": current[name] if counts[name] else None,
             "average_score": average_score(current[name], counts[name]) if counts[name] else None,
             "rank_change": old_ranks[name] - ranks[name] if name in ranks else None}
            for name in sorted(counts, key=lambda name: (ranks.get(name, len(counts) + 1), name))
        ]
        return {"as_of": today.isoformat(), "items": items}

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
            members = session.scalars(select(HouseholdMember).where(
                HouseholdMember.household_id == household_id, HouseholdMember.is_active.is_(True)
            ).order_by(HouseholdMember.created_at, HouseholdMember.id)).all()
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

    def delete_appliance(self, user_id: str, household_id: str, appliance_id: str) -> bool:
        with Session(self.engine) as session:
            owned = select(Household.id).where(Household.owner_user_id == user_id, Household.id == household_id)
            result = session.execute(delete(Appliance).where(Appliance.id == appliance_id, Appliance.household_id.in_(owned)))
            session.commit()
            return result.rowcount == 1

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
            return {
                "reports_total": report_total, "reports_confirmed": confirmed,
                "reports_pending_confirmation": pending,
                "parse_success_rate": round(parsed / report_total, 4) if report_total else None,
                "privacy_mode": "AGGREGATED_ONLY",
            }

    @staticmethod
    def _plan(item: Any) -> dict[str, Any]:
        return {
            "id": item.id,
            "household_id": item.household_id,
            "created_by": item.created_by,
            "participant_ids": list(item.participant_ids or []),
            "query": item.query,
            "shared_recipe_ids": [str(value) for value in (item.shared_recipe_ids or [])],
            "created_at": item.created_at.isoformat() if item.created_at else None,
        }

    def household_plan(self, user_id: str, plan_id: str) -> dict[str, Any] | None:
        """按 id 取家庭配餐方案，只允许方案所属家庭的 owner 读取。"""
        with Session(self.engine) as session:
            item = session.scalar(select(HouseholdMealPlan).join(
                Household, Household.id == HouseholdMealPlan.household_id,
            ).where(HouseholdMealPlan.id == plan_id, Household.owner_user_id == user_id))
            return self._plan(item) if item is not None else None

    def latest_household_plan(self, user_id: str, household_id: str) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            item = session.scalar(select(HouseholdMealPlan).join(
                Household, Household.id == HouseholdMealPlan.household_id,
            ).where(HouseholdMealPlan.household_id == household_id,
                    Household.owner_user_id == user_id,
                    ).order_by(HouseholdMealPlan.created_at.desc()))
            return self._plan(item) if item is not None else None

    def save_household_plan(self, user_id: str, household_id: str, participant_ids: list[str], query: str,
                            result: dict[str, Any], *, conversation_key: str | None = None) -> str:
        plan_id = (f"household-plan-{uuid.uuid5(uuid.NAMESPACE_URL, conversation_key).hex}"
                   if conversation_key else _id("household-plan"))
        with Session(self.engine) as session:
            if conversation_key:
                if self.engine.dialect.name == "sqlite":
                    session.connection().exec_driver_sql("BEGIN IMMEDIATE")
                else:
                    session.scalar(select(Household.id).where(Household.id == household_id).with_for_update())
            item = session.get(HouseholdMealPlan, plan_id) if conversation_key else None
            if item is None:
                item = HouseholdMealPlan(id=plan_id, household_id=household_id, created_by=user_id, query=query)
                session.add(item)
            item.participant_ids = list(dict.fromkeys(participant_ids))
            item.shared_recipe_ids = [str(dish["recipe_id"]) for dish in result["shared_dishes"]]
            item.member_adjustments = {row["member_id"]: row for row in result.get("member_adjustments", [])}
            item.conflict_explanations = result.get("conflict_explanations", [])
            item.evidence = result.get("evidence", [])
            session.commit()
            return plan_id

    def recent_household_recipe_counts(
        self,
        household_id: str,
        *,
        days: int = 3,
        limit: int = 8,
        exclude_conversation_key: str | None = None,
        exclude_recipe_ids: list[str] | set[str] | None = None,
    ) -> dict[str, int]:
        """统计家庭近期共餐方案中已推荐菜品的频次（排除当前会话），用于新对话软降权。"""
        cutoff = utcnow() - timedelta(days=max(1, int(days)))
        current_plan_id = (
            f"household-plan-{uuid.uuid5(uuid.NAMESPACE_URL, exclude_conversation_key).hex}"
            if exclude_conversation_key else None
        )
        excluded = {str(item) for item in (exclude_recipe_ids or ()) if item}
        with Session(self.engine) as session:
            stmt = (
                select(HouseholdMealPlan.id, HouseholdMealPlan.shared_recipe_ids)
                .where(
                    HouseholdMealPlan.household_id == household_id,
                    HouseholdMealPlan.created_at >= cutoff,
                )
                .order_by(HouseholdMealPlan.created_at.desc())
                .limit(max(1, min(30, int(limit))))
            )
            rows = session.execute(stmt).all()
        counts: Counter[str] = Counter()
        for plan_id, recipe_ids in rows:
            if current_plan_id and plan_id == current_plan_id:
                continue
            for recipe_id in set(recipe_ids or ()):
                rid = str(recipe_id)
                if rid and rid not in excluded:
                    counts[rid] += 1
        return dict(counts)
