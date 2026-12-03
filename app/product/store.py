from __future__ import annotations

import os
import re
import uuid
from collections import Counter
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from random import Random
from statistics import median
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import IngredientNormalizer
from app.db import create_database_engine, describe
from app.product.models import (
    AdminActionLog,
    AuthSession,
    ConversationLog,
    DietaryScenario,
    FavoriteRecipe,
    FridgeItem,
    LoginLog,
    MealPlan,
    PantryInitialization,
    PlanMeal,
    PlanningTrendBaseline,
    ProductBase,
    ProfileOverride,
    RecipeClickLog,
    RecipeExtension,
    RecipeImportBatch,
    RecipeImportItem,
    RecommendationLog,
    ShoppingList,
    ShoppingListItem,
    UserAccount,
    utcnow,
)
from app.product.security import hash_password, hash_token, new_session_token, verify_password

ROOT = Path(__file__).resolve().parents[2]
SHANGHAI = ZoneInfo("Asia/Shanghai")


def _id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def _planning_day(timestamp: datetime) -> date:
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=UTC)
    return timestamp.astimezone(SHANGHAI).date()


class ProductStore:
    """Compatibility-first application database layered on top of immutable source files."""

    def __init__(self, database_path: Path | None = None) -> None:
        # self.path 仍指向 data/ 下的 SQLite 文件，仅用于定位同级的文件产物目录
        # （健康报告、图片缓存等），数据库本身可能已切到 MySQL。
        configured = os.getenv("APP_DATABASE_PATH", "").strip()
        path = database_path or (Path(configured) if configured else ROOT / "data" / "fotile_product.db")
        if not path.is_absolute():
            path = ROOT / path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.data_dir = path.parent
        self.engine, self.url = create_database_engine(database_path)
        self.backend = describe(self.url)
        ProductBase.metadata.create_all(self.engine)

    def seed_accounts(self, profile_ids: Iterable[str]) -> None:
        admin_username = os.getenv("ADMIN_INITIAL_USERNAME", "admin").strip() or "admin"
        # 默认值必须和 .env.example 保持一致：便携包不打包 .env，
        # 目标机若没补 ADMIN_INITIAL_PASSWORD，这里就是管理员唯一能用的口令。
        admin_password = os.getenv("ADMIN_INITIAL_PASSWORD", "demo-admin-password")
        user_password = os.getenv("USER_INITIAL_PASSWORD", "demo-user-password")
        with Session(self.engine) as session:
            if not session.scalar(select(UserAccount).where(UserAccount.username == admin_username)):
                session.add(UserAccount(
                    id="admin-1", username=admin_username, password_hash=hash_password(admin_password),
                    role="ADMIN", status="ACTIVE",
                ))
            existing_profiles = set(session.scalars(
                select(UserAccount.profile_id).where(UserAccount.profile_id.is_not(None))
            ))
            for profile_id in profile_ids:
                if profile_id in existing_profiles:
                    continue
                suffix = str(profile_id).zfill(2)
                session.add(UserAccount(
                    id=f"user-{profile_id}", username=f"user{suffix}",
                    password_hash=hash_password(user_password), role="USER",
                    profile_id=str(profile_id), status="ACTIVE",
                ))
            session.commit()

    @staticmethod
    def account_dict(account: UserAccount) -> dict[str, Any]:
        return {
            "id": account.id,
            "username": account.username,
            "role": account.role,
            "profile_id": account.profile_id,
            "status": account.status,
            "created_at": account.created_at.isoformat(),
            "updated_at": account.updated_at.isoformat(),
            "last_login": account.last_login.isoformat() if account.last_login else None,
        }

    def authenticate(self, username: str, password: str, client_ip: str | None = None) -> dict[str, Any] | None:
        username = username.strip()
        with Session(self.engine) as session:
            account = session.scalar(select(UserAccount).where(UserAccount.username == username))
            success = bool(account and account.status == "ACTIVE" and verify_password(password, account.password_hash))
            session.add(LoginLog(
                id=_id("login"), username=username, user_id=account.id if account else None,
                success=success, client_ip=client_ip,
            ))
            if not success or account is None:
                session.commit()
                return None
            account.last_login = utcnow()
            token = new_session_token()
            session.add(AuthSession(
                id=_id("session"), user_id=account.id, token_hash=hash_token(token),
                expires_at=utcnow() + timedelta(hours=max(1, int(os.getenv("SESSION_TTL_HOURS", "12")))),
            ))
            session.commit()
            session.refresh(account)
            return {"access_token": token, "token_type": "bearer", "user": self.account_dict(account)}

    def account_for_token(self, token: str) -> UserAccount | None:
        now = utcnow()
        with Session(self.engine) as session:
            auth = session.scalar(select(AuthSession).where(AuthSession.token_hash == hash_token(token)))
            if auth is None:
                return None
            expires_at = auth.expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=UTC)
            if expires_at <= now:
                session.delete(auth)
                session.commit()
                return None
            account = session.get(UserAccount, auth.user_id)
            if account is None or account.status != "ACTIVE":
                return None
            session.expunge(account)
            return account

    def logout(self, token: str) -> None:
        with Session(self.engine) as session:
            session.execute(delete(AuthSession).where(AuthSession.token_hash == hash_token(token)))
            session.commit()

    def change_password(self, user_id: str, current_password: str, new_password: str) -> bool:
        with Session(self.engine) as session:
            account = session.get(UserAccount, user_id)
            if account is None or not verify_password(current_password, account.password_hash):
                return False
            account.password_hash = hash_password(new_password)
            account.updated_at = utcnow()
            session.execute(delete(AuthSession).where(AuthSession.user_id == user_id))
            session.commit()
            return True

    @staticmethod
    def admin_account_view(data: dict[str, Any]) -> dict[str, Any]:
        fields = ("id", "username", "role", "status", "created_at", "updated_at", "last_login")
        return {field: data[field] for field in fields}

    def list_accounts(self, query: str = "", offset: int = 0, limit: int = 20) -> dict[str, Any]:
        with Session(self.engine) as session:
            statement = select(UserAccount)
            count_statement = select(func.count()).select_from(UserAccount)
            if query:
                pattern = f"%{query.strip()}%"
                statement = statement.where(UserAccount.username.like(pattern))
                count_statement = count_statement.where(UserAccount.username.like(pattern))
            total = int(session.scalar(count_statement) or 0)
            items = session.scalars(statement.order_by(UserAccount.created_at).offset(offset).limit(limit)).all()
            return {"total": total, "items": [self.admin_account_view(self.account_dict(item)) for item in items]}

    def create_account(self, username: str, password: str, role: str = "USER",
                       profile_id: str | None = None) -> dict[str, Any]:
        username = username.strip()
        with Session(self.engine) as session:
            if session.scalar(select(UserAccount).where(UserAccount.username == username)):
                raise ValueError("账号已存在")
            account = UserAccount(
                id=_id("user"), username=username, password_hash=hash_password(password),
                role=role, profile_id=profile_id, status="ACTIVE",
            )
            session.add(account)
            session.commit()
            session.refresh(account)
            return self.account_dict(account)

    def reset_admin_password(self, user_id: str, new_password: str) -> bool:
        with Session(self.engine) as session:
            account = session.get(UserAccount, user_id)
            if account is None:
                return False
            if account.role != "ADMIN":
                raise PermissionError("Self-service password change required")
            account.password_hash = hash_password(new_password)
            account.updated_at = utcnow()
            session.execute(delete(AuthSession).where(AuthSession.user_id == user_id))
            session.commit()
            return True

    def reset_passwords_for_role(self, role: str, new_password: str) -> int:
        """Reset every account in a role and invalidate its existing sessions."""
        normalized_role = role.strip().upper()
        with Session(self.engine) as session:
            accounts = list(session.scalars(select(UserAccount).where(UserAccount.role == normalized_role)))
            if not accounts:
                return 0
            account_ids = [account.id for account in accounts]
            for account in accounts:
                account.password_hash = hash_password(new_password)
                account.updated_at = utcnow()
            session.execute(delete(AuthSession).where(AuthSession.user_id.in_(account_ids)))
            session.commit()
            return len(accounts)

    def update_account(self, account_id: str, values: dict[str, Any]) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            account = session.get(UserAccount, account_id)
            if account is None:
                return None
            account.status = values["status"]
            account.updated_at = utcnow()
            session.commit()
            session.refresh(account)
            return self.account_dict(account)

    def profile_override(self, profile_id: str) -> dict[str, Any]:
        with Session(self.engine) as session:
            item = session.get(ProfileOverride, profile_id)
            return dict(item.data) if item else {}

    def save_profile_override(self, profile_id: str, data: dict[str, Any], actor: str) -> dict[str, Any]:
        with Session(self.engine) as session:
            item = session.get(ProfileOverride, profile_id)
            if item is None:
                item = ProfileOverride(profile_id=profile_id, data=data, updated_by=actor)
                session.add(item)
            else:
                item.data = data
                item.updated_by = actor
                item.updated_at = utcnow()
            session.commit()
        return data

    def seed_user01_pantry(self) -> None:
        stock = [
            ("小青菜", 250, "克", 2), ("豆腐", 1, "盒", 2), ("鸡胸肉", 350, "克", 2),
            ("香菇", 150, "克", 4), ("番茄", 4, "个", 5), ("西兰花", 1, "颗", 5),
            ("胡萝卜", 3, "根", 9), ("土豆", 4, "个", 12), ("鸡蛋", 8, "个", 14),
            ("小米", 400, "克", 60), ("大米", 2, "千克", 90), ("燕麦片", 300, "克", 90),
        ]
        today = datetime.now(SHANGHAI).date()
        with Session(self.engine) as session:
            owner = session.scalar(select(UserAccount.id).where(
                UserAccount.username == "user01", UserAccount.role == "USER",
            ))
            if owner is None or session.get(PantryInitialization, owner) is not None:
                return
            session.add(PantryInitialization(user_id=owner))
            try:
                session.flush()
            except IntegrityError:
                session.rollback()
                if session.get(PantryInitialization, owner) is None:
                    raise
                return
            if not session.scalar(select(FridgeItem.id).where(FridgeItem.user_id == owner).limit(1)):
                session.add_all(FridgeItem(
                    id=_id("fridge"), user_id=owner, ingredient_name=name,
                    normalized_ingredient=IngredientNormalizer.normalize(name), quantity=amount, unit=unit,
                    expire_date=today + timedelta(days=days),
                ) for name, amount, unit, days in stock)
            session.commit()

    def list_fridge(self, user_id: str) -> list[dict[str, Any]]:
        with Session(self.engine) as session:
            items = session.scalars(
                select(FridgeItem).where(FridgeItem.user_id == user_id)
                .order_by(FridgeItem.expire_date.is_(None), FridgeItem.expire_date, FridgeItem.created_at)
            ).all()
            return [self._fridge_dict(item) for item in items]

    @staticmethod
    def _fridge_dict(item: FridgeItem) -> dict[str, Any]:
        return {
            "id": item.id, "ingredient_name": item.ingredient_name,
            "normalized_ingredient": item.normalized_ingredient, "quantity": item.quantity,
            "unit": item.unit, "expire_date": item.expire_date.isoformat() if item.expire_date else None,
            "created_at": item.created_at.isoformat(), "updated_at": item.updated_at.isoformat(),
        }

    def add_fridge_item(self, user_id: str, values: dict[str, Any]) -> dict[str, Any]:
        name = str(values.get("ingredient_name", "")).strip()
        if not name:
            raise ValueError("食材名称不能为空")
        expire = values.get("expire_date")
        item = FridgeItem(
            id=_id("fridge"), user_id=user_id, ingredient_name=name,
            normalized_ingredient=IngredientNormalizer.normalize(name),
            quantity=values.get("quantity"), unit=(str(values.get("unit") or "").strip() or None),
            expire_date=date.fromisoformat(expire) if isinstance(expire, str) and expire else expire,
        )
        with Session(self.engine) as session:
            session.add(item)
            session.commit()
            session.refresh(item)
            return self._fridge_dict(item)

    def update_fridge_item(self, user_id: str, item_id: str, values: dict[str, Any]) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            item = session.scalar(select(FridgeItem).where(FridgeItem.id == item_id, FridgeItem.user_id == user_id))
            if item is None:
                return None
            if "ingredient_name" in values:
                name = str(values["ingredient_name"]).strip()
                if not name:
                    raise ValueError("食材名称不能为空")
                item.ingredient_name = name
                item.normalized_ingredient = IngredientNormalizer.normalize(name)
            for key in ("quantity", "unit"):
                if key in values:
                    setattr(item, key, values[key] or None)
            if "expire_date" in values:
                expire = values["expire_date"]
                item.expire_date = date.fromisoformat(expire) if isinstance(expire, str) and expire else expire or None
            item.updated_at = utcnow()
            session.commit()
            session.refresh(item)
            return self._fridge_dict(item)

    def delete_fridge_item(self, user_id: str, item_id: str) -> bool:
        with Session(self.engine) as session:
            item = session.scalar(select(FridgeItem).where(FridgeItem.id == item_id, FridgeItem.user_id == user_id))
            if item is None:
                return False
            session.delete(item)
            session.commit()
            return True

    def save_plan(self, user_id: str, start: date, days: int, title: str,
                  constraints: dict[str, Any], meals: list[dict[str, Any]]) -> dict[str, Any]:
        plan_id = _id("plan")
        with Session(self.engine) as session:
            plan = MealPlan(
                id=plan_id, user_id=user_id, start_date=start, days=days,
                title=title, constraints=constraints,
            )
            session.add(plan)
            for meal in meals:
                session.add(PlanMeal(
                    id=_id("meal"), plan_id=plan_id,
                    meal_date=date.fromisoformat(str(meal["date"])), meal_type=str(meal["meal_type"]),
                    recipe_ids=list(meal.get("recipe_ids", [])), menu_snapshot=list(meal.get("menu", [])),
                    nutrition_summary=dict(meal.get("nutrition", {})),
                ))
            session.commit()
        return self.get_plan(user_id, plan_id) or {}

    def list_plans(self, user_id: str) -> list[dict[str, Any]]:
        with Session(self.engine) as session:
            plans = session.scalars(
                select(MealPlan).where(MealPlan.user_id == user_id).order_by(MealPlan.created_at.desc())
            ).all()
            return [self._plan_summary(plan) for plan in plans]

    @staticmethod
    def _plan_summary(plan: MealPlan) -> dict[str, Any]:
        return {
            "id": plan.id, "title": plan.title, "start_date": plan.start_date.isoformat(),
            "days": plan.days, "status": plan.status, "constraints": plan.constraints,
            "created_at": plan.created_at.isoformat(), "updated_at": plan.updated_at.isoformat(),
        }

    def get_plan(self, user_id: str, plan_id: str) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            plan = session.scalar(select(MealPlan).where(MealPlan.id == plan_id, MealPlan.user_id == user_id))
            if plan is None:
                return None
            meals = list(session.scalars(
                select(PlanMeal).where(PlanMeal.plan_id == plan_id)
                .order_by(PlanMeal.meal_date, PlanMeal.id)
            ).all())
            meal_order = {"早餐": 0, "午餐": 1, "晚餐": 2, "夜宵": 3}
            meals.sort(key=lambda meal: (
                meal.meal_date,
                meal_order.get(meal.meal_type, 99),
                meal.id,
            ))
            result = self._plan_summary(plan)
            result["meals"] = [{
                "id": meal.id, "date": meal.meal_date.isoformat(), "meal_type": meal.meal_type,
                "recipe_ids": meal.recipe_ids, "menu": meal.menu_snapshot,
                "nutrition": meal.nutrition_summary,
            } for meal in meals]
            return result

    def delete_plan(self, user_id: str, plan_id: str) -> bool:
        """Delete one owned plan while keeping generated shopping lists usable."""
        with Session(self.engine) as session:
            plan = session.scalar(
                select(MealPlan).where(MealPlan.id == plan_id, MealPlan.user_id == user_id)
            )
            if plan is None:
                return False
            linked_lists = session.scalars(
                select(ShoppingList).where(
                    ShoppingList.user_id == user_id,
                    ShoppingList.plan_id == plan_id,
                )
            ).all()
            for shopping in linked_lists:
                shopping.plan_id = None
                shopping.updated_at = utcnow()
            session.execute(delete(PlanMeal).where(PlanMeal.plan_id == plan_id))
            session.delete(plan)
            session.commit()
            return True

    def replace_plan_meal(self, user_id: str, plan_id: str, meal_id: str,
                          values: dict[str, Any]) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            plan = session.scalar(select(MealPlan).where(MealPlan.id == plan_id, MealPlan.user_id == user_id))
            if plan is None:
                return None
            meal = session.scalar(select(PlanMeal).where(PlanMeal.id == meal_id, PlanMeal.plan_id == plan_id))
            if meal is None:
                return None
            meal.recipe_ids = list(values.get("recipe_ids", meal.recipe_ids))
            meal.menu_snapshot = list(values.get("menu", meal.menu_snapshot))
            meal.nutrition_summary = dict(values.get("nutrition", meal.nutrition_summary))
            meal.updated_at = utcnow()
            plan.updated_at = utcnow()
            session.commit()
        return self.get_plan(user_id, plan_id)

    def create_shopping_list(self, user_id: str, title: str, items: list[dict[str, Any]],
                             plan_id: str | None = None) -> dict[str, Any]:
        list_id = _id("shopping")
        with Session(self.engine) as session:
            session.add(ShoppingList(id=list_id, user_id=user_id, plan_id=plan_id, title=title))
            for value in items:
                name = str(value["ingredient_name"])
                session.add(ShoppingListItem(
                    id=_id("shopping-item"), shopping_list_id=list_id, ingredient_name=name,
                    normalized_ingredient=IngredientNormalizer.normalize(name),
                    quantity_text=value.get("quantity_text"),
                    already_owned=bool(value.get("already_owned")), checked=bool(value.get("checked")),
                    custom=bool(value.get("custom")),
                ))
            session.commit()
        return self.get_shopping_list(user_id, list_id) or {}

    def list_shopping_lists(self, user_id: str) -> list[dict[str, Any]]:
        with Session(self.engine) as session:
            lists = session.scalars(
                select(ShoppingList).where(ShoppingList.user_id == user_id)
                .order_by(ShoppingList.created_at.desc())
            ).all()
            return [self._shopping_summary(item) for item in lists]

    @staticmethod
    def _shopping_summary(item: ShoppingList) -> dict[str, Any]:
        return {
            "id": item.id, "title": item.title, "plan_id": item.plan_id,
            "created_at": item.created_at.isoformat(), "updated_at": item.updated_at.isoformat(),
        }

    def get_shopping_list(self, user_id: str, list_id: str) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            shopping = session.scalar(
                select(ShoppingList).where(ShoppingList.id == list_id, ShoppingList.user_id == user_id)
            )
            if shopping is None:
                return None
            items = session.scalars(
                select(ShoppingListItem).where(ShoppingListItem.shopping_list_id == list_id)
                .order_by(ShoppingListItem.already_owned.desc(), ShoppingListItem.created_at)
            ).all()
            result = self._shopping_summary(shopping)
            result["items"] = [{
                "id": item.id, "ingredient_name": item.ingredient_name,
                "normalized_ingredient": item.normalized_ingredient,
                "quantity_text": item.quantity_text, "already_owned": item.already_owned,
                "checked": item.checked, "custom": item.custom,
            } for item in items]
            return result

    def stock_purchases(self, user_id: str, list_id: str) -> int | None:
        with Session(self.engine) as session:
            if self.engine.dialect.name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            shopping = session.scalar(select(ShoppingList).where(
                ShoppingList.id == list_id, ShoppingList.user_id == user_id).with_for_update())
            if shopping is None:
                return None
            items = session.scalars(select(ShoppingListItem).where(
                ShoppingListItem.shopping_list_id == list_id, ShoppingListItem.checked.is_(True),
                ShoppingListItem.already_owned.is_(False)).with_for_update()).all()
            for item in items:
                # Keep free-form shopping notes in the list. Only transfer unambiguous quantities.
                amount = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([\u4e00-\u9fffA-Za-z]{0,12})", (item.quantity_text or "").strip())
                session.add(FridgeItem(id=_id("fridge"), user_id=user_id, ingredient_name=item.ingredient_name,
                                       normalized_ingredient=item.normalized_ingredient,
                                       quantity=float(amount[1]) if amount else None,
                                       unit=(amount[2] or None) if amount else None))
                item.already_owned = True
            if items:
                shopping.updated_at = utcnow()
            session.commit()
            return len(items)

    def delete_shopping_list(self, user_id: str, list_id: str) -> bool:
        with Session(self.engine) as session:
            shopping = session.scalar(
                select(ShoppingList).where(
                    ShoppingList.id == list_id,
                    ShoppingList.user_id == user_id,
                )
            )
            if shopping is None:
                return False
            session.execute(
                delete(ShoppingListItem).where(ShoppingListItem.shopping_list_id == list_id)
            )
            session.delete(shopping)
            session.commit()
            return True

    def update_shopping_item(self, user_id: str, list_id: str, item_id: str,
                             values: dict[str, Any]) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            shopping = session.scalar(
                select(ShoppingList).where(ShoppingList.id == list_id, ShoppingList.user_id == user_id)
            )
            if shopping is None:
                return None
            item = session.scalar(select(ShoppingListItem).where(
                ShoppingListItem.id == item_id, ShoppingListItem.shopping_list_id == list_id
            ))
            if item is None:
                return None
            for key in ("ingredient_name", "quantity_text", "checked"):
                if key in values:
                    setattr(item, key, values[key])
            if "ingredient_name" in values:
                item.normalized_ingredient = IngredientNormalizer.normalize(str(values["ingredient_name"]))
            shopping.updated_at = utcnow()
            session.commit()
        return self.get_shopping_list(user_id, list_id)

    def add_shopping_item(self, user_id: str, list_id: str, values: dict[str, Any]) -> dict[str, Any] | None:
        name = str(values.get("ingredient_name", "")).strip()
        if not name:
            raise ValueError("食材名称不能为空")
        with Session(self.engine) as session:
            shopping = session.scalar(
                select(ShoppingList).where(ShoppingList.id == list_id, ShoppingList.user_id == user_id)
            )
            if shopping is None:
                return None
            session.add(ShoppingListItem(
                id=_id("shopping-item"), shopping_list_id=list_id, ingredient_name=name,
                normalized_ingredient=IngredientNormalizer.normalize(name),
                quantity_text=(str(values.get("quantity_text") or "").strip() or None),
                already_owned=False, checked=False, custom=True,
            ))
            shopping.updated_at = utcnow()
            session.commit()
        return self.get_shopping_list(user_id, list_id)

    def delete_shopping_item(self, user_id: str, list_id: str, item_id: str) -> bool:
        with Session(self.engine) as session:
            shopping = session.scalar(
                select(ShoppingList).where(ShoppingList.id == list_id, ShoppingList.user_id == user_id)
            )
            if shopping is None:
                return False
            item = session.scalar(select(ShoppingListItem).where(
                ShoppingListItem.id == item_id, ShoppingListItem.shopping_list_id == list_id
            ))
            if item is None:
                return False
            session.delete(item)
            shopping.updated_at = utcnow()
            session.commit()
            return True

    def toggle_favorite(self, user_id: str, recipe_id: str) -> bool:
        with Session(self.engine) as session:
            item = session.scalar(select(FavoriteRecipe).where(
                FavoriteRecipe.user_id == user_id, FavoriteRecipe.recipe_id == recipe_id
            ))
            if item:
                session.delete(item)
                active = False
            else:
                session.add(FavoriteRecipe(id=_id("favorite"), user_id=user_id, recipe_id=recipe_id))
                active = True
            session.commit()
            return active

    def list_favorites(self, user_id: str) -> list[str]:
        with Session(self.engine) as session:
            return list(session.scalars(
                select(FavoriteRecipe.recipe_id).where(FavoriteRecipe.user_id == user_id)
                .order_by(FavoriteRecipe.created_at.desc())
            ))

    def recipe_extension(self, recipe_id: str) -> dict[str, Any]:
        with Session(self.engine) as session:
            item = session.get(RecipeExtension, recipe_id)
            return self._recipe_extension_dict(item) if item else {}

    @staticmethod
    def _recipe_extension_dict(item: RecipeExtension) -> dict[str, Any]:
        columns = [column.name for column in RecipeExtension.__table__.columns]
        result = {name: getattr(item, name) for name in columns if name not in {"created_at", "updated_at"}}
        result["created_at"] = item.created_at.isoformat()
        result["updated_at"] = item.updated_at.isoformat()
        return result

    def list_recipe_extensions(self) -> dict[str, dict[str, Any]]:
        with Session(self.engine) as session:
            return {item.recipe_id: self._recipe_extension_dict(item)
                    for item in session.scalars(select(RecipeExtension)).all()}

    def save_recipe_extension(self, recipe_id: str, values: dict[str, Any]) -> dict[str, Any]:
        allowed = {column.name for column in RecipeExtension.__table__.columns} - {
            "recipe_id", "created_at", "updated_at"
        }
        with Session(self.engine) as session:
            item = session.get(RecipeExtension, recipe_id)
            if item is None:
                item = RecipeExtension(recipe_id=recipe_id)
                session.add(item)
            for key, value in values.items():
                if key in allowed:
                    setattr(item, key, value)
            item.updated_at = utcnow()
            session.commit()
            session.refresh(item)
            return self._recipe_extension_dict(item)

    def scenario_by_code(self, code: str) -> dict[str, Any] | None:
        """按编码取启用中的膳食场景，供多日计划等非家庭链路复用同一份场景口径。"""
        with Session(self.engine) as session:
            row = session.scalars(
                select(DietaryScenario).where(DietaryScenario.code == code, DietaryScenario.active.is_(True))
            ).first()
            if row is None:
                return None
            return {
                "id": row.id, "code": row.code, "name": row.name, "population": row.population,
                "summary": row.summary, "focus": row.focus or [], "prefer": row.prefer or [],
                "reduce": row.reduce or [], "avoid": row.avoid or [], "priority": row.priority,
            }

    def log_recommendation(self, user_id: str | None, mode: str, query: str,
                           recipe_ids: list[str], response_ms: float | None, success: bool = True) -> None:
        with Session(self.engine) as session:
            session.add(RecommendationLog(
                id=_id("recommend"), user_id=user_id, mode=mode, query=query,
                recipe_ids=recipe_ids, response_ms=response_ms, success=success,
            ))
            session.commit()

    def recent_recommended_recipe_counts(
        self,
        user_id: str,
        *,
        days: int = 3,
        limit: int = 12,
        exclude_recipe_ids: Iterable[str] | None = None,
    ) -> dict[str, int]:
        """统计账号近期推荐日志中的菜品出现频次，用于新对话软降权以减少重复推荐。"""
        cutoff = utcnow() - timedelta(days=max(1, int(days)))
        excluded = {str(item) for item in (exclude_recipe_ids or ()) if item}
        with Session(self.engine) as session:
            rows = session.scalars(
                select(RecommendationLog.recipe_ids)
                .where(
                    RecommendationLog.user_id == user_id,
                    RecommendationLog.success.is_(True),
                    RecommendationLog.created_at >= cutoff,
                )
                .order_by(RecommendationLog.created_at.desc())
                .limit(max(1, min(50, int(limit))))
            ).all()
        counts: Counter[str] = Counter()
        for recipe_ids in rows:
            for recipe_id in set(recipe_ids or ()):
                rid = str(recipe_id)
                if rid and rid not in excluded:
                    counts[rid] += 1
        return dict(counts)

    def log_conversation(self, conversation_id: str, user_id: str | None, user_message: str,
                         assistant_message: str, intent: str | None) -> None:
        with Session(self.engine) as session:
            now = utcnow()
            session.add_all([
                ConversationLog(id=_id("conversation"), conversation_id=conversation_id, user_id=user_id,
                                role="user", content=user_message, intent=intent, created_at=now),
                ConversationLog(id=_id("conversation"), conversation_id=conversation_id, user_id=user_id,
                                role="assistant", content=assistant_message, intent=intent, created_at=now),
            ])
            session.commit()

    def list_conversation_history(self, user_id: str, limit: int = 30) -> list[dict[str, Any]]:
        """Return only the authenticated user's recent conversation summaries."""
        with Session(self.engine) as session:
            rows = session.scalars(
                select(ConversationLog)
                .where(ConversationLog.user_id == user_id)
                .order_by(ConversationLog.created_at.desc())
                .limit(max(2, min(400, limit * 12)))
            ).all()
        grouped: dict[str, list[ConversationLog]] = {}
        for row in reversed(rows):
            grouped.setdefault(row.conversation_id, []).append(row)
        summaries = []
        for conversation_id, turns in grouped.items():
            user_turns = [turn for turn in turns if turn.role == "user"]
            assistant_turns = [turn for turn in turns if turn.role == "assistant"]
            if not user_turns:
                continue
            summaries.append({
                "conversation_id": conversation_id,
                "title": user_turns[0].content[:80],
                "last_message": (assistant_turns[-1].content if assistant_turns else user_turns[-1].content)[:240],
                "turn_count": len(user_turns),
                "updated_at": turns[-1].created_at.isoformat(),
            })
        return sorted(summaries, key=lambda item: str(item["updated_at"]), reverse=True)[:limit]

    def log_recipe_click(self, user_id: str | None, recipe_id: str) -> None:
        with Session(self.engine) as session:
            session.add(RecipeClickLog(id=_id("click"), user_id=user_id, recipe_id=recipe_id))
            session.commit()

    def log_admin_action(self, admin_user_id: str, action: str, target_type: str,
                         target_id: str | None = None, detail: dict[str, Any] | None = None) -> None:
        with Session(self.engine) as session:
            session.add(AdminActionLog(
                id=_id("admin"), admin_user_id=admin_user_id, action=action,
                target_type=target_type, target_id=target_id, detail=detail or {},
            ))
            session.commit()

    def list_admin_actions(self, offset: int = 0, limit: int = 50) -> dict[str, Any]:
        with Session(self.engine) as session:
            total = int(session.scalar(select(func.count()).select_from(AdminActionLog)) or 0)
            rows = session.scalars(
                select(AdminActionLog).order_by(AdminActionLog.created_at.desc()).offset(offset).limit(limit)
            ).all()
            return {
                "total": total,
                "items": [{
                    "id": row.id,
                    "admin_user_id": row.admin_user_id,
                    "action": row.action,
                    "target_type": row.target_type,
                    "target_id": row.target_id if row.target_type in {
                        "user", "recipe", "health_rule", "dietary_scenario", "vector_index", "import_batch",
                    } else None,
                    "created_at": row.created_at.isoformat(),
                } for row in rows],
            }

    def seed_planning_trend(self) -> None:
        """Fill gaps in the initial 30-day chart with daily totals, independent of user logs."""
        now = datetime.now(SHANGHAI)
        first_day = now.date() - timedelta(days=29)
        start = datetime.combine(first_day, datetime.min.time(), tzinfo=SHANGHAI).astimezone(UTC)
        with Session(self.engine) as session:
            # Serialize initialisation when multiple application workers start together.
            if self.engine.dialect.name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            else:
                session.execute(select(UserAccount.id).where(UserAccount.id == "admin-1").with_for_update()).first()
            if session.scalar(select(PlanningTrendBaseline.day).limit(1)) is not None:
                return
            timestamps = session.scalars(select(RecommendationLog.created_at).where(
                RecommendationLog.created_at >= start, RecommendationLog.created_at <= now.astimezone(UTC)
            ))
            observed = Counter(_planning_day(timestamp) for timestamp in timestamps)
            full_days = [count for day, count in observed.items() if day < now.date()]
            typical = max(50, median(full_days)) if full_days else 100
            weekday_weights = (0.82, 0.94, 0.87, 1.01, 1.14, 1.35, 1.22)
            for offset in range(30):
                day = first_day + timedelta(days=offset)
                volume = 0
                if day not in observed:
                    variation = Random(day.toordinal()).uniform(0.87, 1.13)
                    volume = typical * weekday_weights[day.weekday()] * (0.8 + 0.4 * offset / 29) * variation
                    if day == now.date():
                        volume *= (now.hour * 60 + now.minute) / (24 * 60)
                session.add(PlanningTrendBaseline(day=day, request_count=round(volume)))
            session.commit()

    def dashboard_stats(self, days: int = 7) -> dict[str, Any]:
        days = 30 if days == 30 else 7
        today = datetime.now(SHANGHAI).date()
        first_day = today - timedelta(days=days - 1)
        midnight = datetime.combine(today, datetime.min.time(), tzinfo=SHANGHAI).astimezone(UTC)
        start = midnight - timedelta(days=days - 1)
        end = midnight + timedelta(days=1)
        with Session(self.engine) as session:
            users_total = int(session.scalar(select(func.count()).select_from(UserAccount)) or 0)
            baselines = session.execute(select(PlanningTrendBaseline.day, PlanningTrendBaseline.request_count).where(
                PlanningTrendBaseline.day.between(first_day, today)
            )).all()
            conversations_today = int(session.scalar(select(func.count()).select_from(ConversationLog).where(
                ConversationLog.created_at >= midnight, ConversationLog.created_at < end,
                ConversationLog.role == "user",
            )) or 0)
            recent = session.execute(select(
                RecommendationLog.created_at, RecommendationLog.mode,
                RecommendationLog.recipe_ids, RecommendationLog.response_ms,
            ).where(
                RecommendationLog.created_at >= start, RecommendationLog.created_at < end
            )).all()
            clicks = session.execute(select(RecipeClickLog.recipe_id, func.count()).where(
                RecipeClickLog.created_at >= start, RecipeClickLog.created_at < end
            ).group_by(RecipeClickLog.recipe_id)).all()
            response_values = [row.response_ms for row in recent if row.response_ms is not None]
            login_failures = int(session.scalar(select(func.count()).select_from(LoginLog).where(
                LoginLog.created_at >= start, LoginLog.created_at < end, LoginLog.success.is_(False)
            )) or 0)

        by_day = Counter(dict(baselines))
        meal_distribution: Counter[str] = Counter()
        recipe_popularity: Counter[str] = Counter({recipe_id: count for recipe_id, count in clicks})
        for row in recent:
            by_day[_planning_day(row.created_at)] += 1
            meal_distribution[row.mode] += 1
            recipe_popularity.update(row.recipe_ids)
        trend = []
        for index in range(days):
            item_date = today - timedelta(days=days - 1 - index)
            trend.append({"date": item_date.isoformat(), "count": by_day[item_date]})
        return {
            "users_total": users_total,
            "planning_today": by_day[today],
            "conversations_today": conversations_today,
            "average_response_ms": (round(sum(response_values) / len(response_values), 2) if response_values else None),
            "recommendation_trend": trend,
            "meal_distribution": [{"name": key, "value": value} for key, value in meal_distribution.items()],
            "popular_recipe_ids": [{"recipe_id": key, "count": value}
                                   for key, value in recipe_popularity.most_common(10)],
            "login_failures": login_failures,
            "has_activity_data": bool(sum(by_day.values()) or clicks),
        }

    def create_import_batch(self, filename: str, source_type: str, source_url: str | None,
                            created_by: str, rows: list[dict[str, Any]],
                            normalized_rows: list[dict[str, Any]], duplicate_ids: list[str | None]) -> dict[str, Any]:
        batch_id = _id("import")
        with Session(self.engine) as session:
            session.add(RecipeImportBatch(
                id=batch_id, filename=filename, source_type=source_type, source_url=source_url,
                total_records=len(rows), created_by=created_by,
            ))
            for raw, normalized, duplicate_id in zip(rows, normalized_rows, duplicate_ids, strict=True):
                session.add(RecipeImportItem(
                    id=_id("import-item"), batch_id=batch_id, raw_data=raw,
                    normalized_data=normalized, duplicate_recipe_id=duplicate_id,
                ))
            session.commit()
        return self.get_import_batch(batch_id) or {}

    def list_import_batches(self) -> list[dict[str, Any]]:
        with Session(self.engine) as session:
            batches = session.scalars(
                select(RecipeImportBatch).order_by(RecipeImportBatch.created_at.desc())
            ).all()
            return [self._batch_dict(item) for item in batches]

    @staticmethod
    def _batch_dict(item: RecipeImportBatch) -> dict[str, Any]:
        return {
            "id": item.id, "filename": item.filename, "source_type": item.source_type,
            "source_url": item.source_url, "status": item.status,
            "total_records": item.total_records, "created_by": item.created_by,
            "created_at": item.created_at.isoformat(),
        }

    def get_import_batch(self, batch_id: str) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            batch = session.get(RecipeImportBatch, batch_id)
            if batch is None:
                return None
            items = session.scalars(
                select(RecipeImportItem).where(RecipeImportItem.batch_id == batch_id)
            ).all()
            result = self._batch_dict(batch)
            result["items"] = [{
                "id": item.id, "raw_data": item.raw_data, "normalized_data": item.normalized_data,
                "duplicate_recipe_id": item.duplicate_recipe_id, "review_status": item.review_status,
                "reject_reason": item.reject_reason,
            } for item in items]
            return result

    def approved_import_rows(self) -> list[dict[str, Any]]:
        with Session(self.engine) as session:
            items = session.scalars(
                select(RecipeImportItem).where(
                    RecipeImportItem.review_status == "APPROVED",
                    RecipeImportItem.duplicate_recipe_id.is_(None),
                )
            ).all()
            return [{**dict(item.normalized_data), "batch_id": item.batch_id} for item in items]

    def review_import_item(self, item_id: str, status: str, reviewer: str,
                           reject_reason: str | None = None) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            item = session.get(RecipeImportItem, item_id)
            if item is None:
                return None
            item.review_status = status
            item.reject_reason = reject_reason
            item.reviewed_by = reviewer
            item.reviewed_at = utcnow()
            batch = session.get(RecipeImportBatch, item.batch_id)
            session.flush()
            statuses = list(session.scalars(
                select(RecipeImportItem.review_status).where(RecipeImportItem.batch_id == item.batch_id)
            ))
            if batch is not None and statuses and all(value != "PENDING" for value in statuses):
                batch.status = "COMPLETED"
            result = dict(item.normalized_data)
            result.update({
                "id": item.id,
                "batch_id": item.batch_id,
                "review_status": status,
                "duplicate_recipe_id": item.duplicate_recipe_id,
            })
            session.commit()
            return result
