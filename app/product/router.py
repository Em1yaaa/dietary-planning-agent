import base64
import binascii
import json
import os
import threading
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from app.llm.diet_gateway import SourceChoice, preference, save_preference
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from app.core import REPORTS, RecipeRepository
from app.product.models import UserAccount
from app.product.services import (
    IngredientReadinessService,
    MultiDayPlanner,
    RecipePresenter,
    ShoppingListService,
)
from app.product.store import ProductStore
from app.recommendation import (
    SingleMealRecommendationService,
    scenario_exclusions,
)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=10, max_length=200)


class FridgeItemRequest(BaseModel):
    ingredient_name: str = Field(min_length=1, max_length=120)
    quantity: float | None = Field(default=None, ge=0)
    unit: str | None = Field(default=None, max_length=24)
    expire_date: date | None = None


class FridgeItemPatch(BaseModel):
    ingredient_name: str | None = Field(default=None, min_length=1, max_length=120)
    quantity: float | None = Field(default=None, ge=0)
    unit: str | None = Field(default=None, max_length=24)
    expire_date: date | None = None


class PlanRequest(BaseModel):
    days: int = Field(default=3)
    start_date: date = Field(default_factory=date.today)
    query: str = Field(default="清淡家常，营养均衡", min_length=1, max_length=500)
    scenario_code: str | None = Field(default=None, max_length=48)


class ShoppingListRequest(BaseModel):
    manual: bool = False
    plan_id: str | None = None
    recipe_ids: list[str] = Field(default_factory=list, max_length=100)
    title: str = Field(default="本周待采购食材", min_length=1, max_length=160)


class ShoppingItemPatch(BaseModel):
    ingredient_name: str | None = Field(default=None, min_length=1, max_length=120)
    quantity_text: str | None = Field(default=None, max_length=120)
    checked: bool | None = None


class ShoppingItemCreate(BaseModel):
    ingredient_name: str = Field(min_length=1, max_length=120)
    quantity_text: str | None = Field(default=None, max_length=120)


class RecipeExtensionPatch(BaseModel):
    description: str | None = None
    image_url: str | None = None
    local_image: str | None = None
    image_source: str | None = None
    cuisine: str | None = None
    meal_types: list[str] | None = None
    difficulty: str | None = None
    servings: int | None = Field(default=None, ge=1, le=100)
    prep_time: int | None = Field(default=None, ge=0, le=1440)
    cooking_time: int | None = Field(default=None, ge=0, le=1440)
    total_time: int | None = Field(default=None, ge=0, le=1440)
    cooking_methods: list[str] | None = None
    spiciness: str | None = None
    sweetness: str | None = None
    saltiness: str | None = None
    texture: str | None = None
    nutrition_roles: list[str] | None = None
    health_tags: list[str] | None = None
    suitable_populations: list[str] | None = None
    unsuitable_populations: list[str] | None = None
    allergen_tags: list[str] | None = None
    season: str | None = None
    scene: str | None = None
    portable: bool | None = None
    family_friendly: bool | None = None
    recommendation_tags: list[str] | None = None
    source: str | None = None
    source_url: str | None = None
    source_type: str | None = None
    review_status: str | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    active: bool | None = None


class RecipeImageUpload(BaseModel):
    content_base64: str = Field(min_length=1)
    content_type: str


class ImportRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=180)
    content: str = Field(min_length=1, max_length=2_000_000)
    source_url: str | None = None


class ImportReviewRequest(BaseModel):
    status: str
    reject_reason: str | None = None


class UserPatch(BaseModel):
    model_config = {"extra": "forbid"}
    status: Literal["ACTIVE", "DISABLED"]


class UserCreate(BaseModel):
    model_config = {"extra": "forbid"}
    username: str = Field(min_length=3, max_length=80)
    password: str = Field(min_length=10, max_length=200)
    role: str = "USER"


class PasswordResetRequest(BaseModel):
    new_password: str = Field(min_length=10, max_length=200)


def create_product_router(
    store: ProductStore,
    repository: RecipeRepository,
    recommender: SingleMealRecommendationService,
    profiles: dict[str, dict[str, Any]],
) -> APIRouter:
    router = APIRouter(prefix="/api/v1")
    bearer = HTTPBearer(auto_error=False)
    presenter = RecipePresenter(repository, store)
    planner = MultiDayPlanner(repository, recommender, presenter)
    shopping_service = ShoppingListService(repository, IngredientReadinessService())

    def current_account(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> UserAccount:
        if credentials is None:
            raise HTTPException(401, "请先登录")
        account = store.account_for_token(credentials.credentials)
        if account is None:
            raise HTTPException(401, "登录状态已失效，请重新登录")
        return account

    def require_admin(account: Annotated[UserAccount, Depends(current_account)]) -> UserAccount:
        if account.role != "ADMIN":
            raise HTTPException(403, "此功能仅管理员可用")
        return account

    @router.get("/model-source")
    def model_source(account: Annotated[UserAccount, Depends(current_account)]) -> dict:
        return preference(store, account)

    @router.put("/model-source")
    def set_model_source(choice: SourceChoice, account: Annotated[UserAccount, Depends(current_account)]) -> dict:
        return save_preference(store, account, choice)

    run_lock = threading.Lock()

    def with_nutrition_benchmark(report: dict[str, Any]) -> dict[str, Any]:
        path = REPORTS / "nutrition_acceptance.json"
        if path.is_file():
            study = json.loads(path.read_text(encoding="utf-8"))
            report["nutrition_acceptance"] = {key: study[key] for key in ("generated_at", "summary", "recipe_count", "complete_recipes")}
            if study.get("protocol", {}).get("summary"):
                report["nutrition_acceptance"]["protocol"] = {key: study["protocol"][key] for key in ("scope", "attempts", "summary")}
        return report

    @router.get("/evaluation/latest", dependencies=[Depends(require_admin)])
    def evaluation_latest() -> dict[str, Any]:
        path = REPORTS / "latest.json"
        if not path.is_file():
            return {"status": "not_run"}
        report = json.loads(path.read_text(encoding="utf-8"))
        report.pop("multi_user", None)  # Compatibility with older installation reports.
        return with_nutrition_benchmark(report)

    @router.post("/evaluation/run", dependencies=[Depends(require_admin)])
    def evaluation_run() -> dict[str, Any]:
        from evaluation.harness.run import main

        if not run_lock.acquire(blocking=False):
            raise HTTPException(409, "已有评测正在运行")
        try:
            return with_nutrition_benchmark(main())
        finally:
            run_lock.release()

    def merged_profile(profile_id: str | None) -> dict[str, Any]:
        if not profile_id or profile_id not in profiles:
            raise HTTPException(404, "健康档案不存在")
        return {**profiles[profile_id], **store.profile_override(profile_id)}

    def account_profile(account: UserAccount) -> dict[str, Any]:
        if account.role != "USER":
            raise HTTPException(403, "健康档案仅对用户本人开放")
        return merged_profile(account.profile_id)

    @router.post("/auth/login")
    def login(payload: LoginRequest, request: Request) -> dict[str, Any]:
        client_ip = request.client.host if request.client else None
        result = store.authenticate(payload.username, payload.password, client_ip)
        if result is None:
            raise HTTPException(401, "用户名或密码不正确")
        return result

    @router.post("/auth/logout")
    def logout(
        account: Annotated[UserAccount, Depends(current_account)],
        authorization: Annotated[str | None, Header()] = None,
    ) -> dict[str, Any]:
        _ = account
        if authorization and authorization.lower().startswith("bearer "):
            store.logout(authorization.split(" ", 1)[1])
        return {"success": True}

    @router.get("/me")
    def me(account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        return store.account_dict(account)

    @router.post("/me/password")
    def change_my_password(payload: PasswordChangeRequest,
                           account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        if payload.current_password == payload.new_password:
            raise HTTPException(400, "新密码不能与当前密码相同")
        if not store.change_password(account.id, payload.current_password, payload.new_password):
            raise HTTPException(400, "当前密码不正确")
        return {"success": True, "message": "密码已更新，请重新登录"}

    @router.get("/me/profile")
    def my_profile(account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        return account_profile(account)

    @router.get("/me/home")
    def my_home(account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        profile = account_profile(account)
        fridge = store.list_fridge(account.id)
        plans = store.list_plans(account.id)
        favorites = store.list_favorites(account.id)
        return {
            "greeting_name": account.username,
            "profile_summary": {
                "health_status": profile.get("特殊人群", []),
                "allergens": profile.get("过敏食材", []),
                "goals": profile.get("健康需求", []),
                "taste": profile.get("口味偏好") or "家常",
            },
            "fridge_count": len(fridge),
            "expiring_count": sum(
                1 for item in fridge
                if item.get("expire_date") and item["expire_date"] <= datetime.now(UTC).date().isoformat()
            ),
            "recent_plans": plans[:3],
            "favorite_recipe_ids": favorites[:6],
            "quick_actions": ["安排今晚晚餐", "看看冰箱能做什么", "规划未来三天", "给全家安排晚餐"],
        }

    @router.get("/fridge")
    def fridge(account: Annotated[UserAccount, Depends(current_account)]) -> list[dict[str, Any]]:
        return store.list_fridge(account.id)

    @router.post("/fridge", status_code=201)
    def add_fridge(payload: FridgeItemRequest,
                   account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        return store.add_fridge_item(account.id, payload.model_dump(mode="json"))

    @router.post("/fridge/bulk", status_code=201)
    def add_fridge_bulk(payload: list[FridgeItemRequest],
                        account: Annotated[UserAccount, Depends(current_account)]) -> list[dict[str, Any]]:
        if len(payload) > 100:
            raise HTTPException(400, "一次最多录入 100 种食材")
        return [store.add_fridge_item(account.id, item.model_dump(mode="json")) for item in payload]

    @router.patch("/fridge/{item_id}")
    def update_fridge(item_id: str, payload: FridgeItemPatch,
                      account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        try:
            result = store.update_fridge_item(account.id, item_id, payload.model_dump(mode="json", exclude_unset=True))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if result is None:
            raise HTTPException(404, "冰箱食材不存在")
        return result

    @router.delete("/fridge/{item_id}")
    def delete_fridge(item_id: str,
                      account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        if not store.delete_fridge_item(account.id, item_id):
            raise HTTPException(404, "冰箱食材不存在")
        return {"success": True}

    @router.get("/recipes/{recipe_id}/detail")
    def recipe_detail(recipe_id: str, account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        recipe = repository.get(recipe_id)
        if recipe is None:
            raise HTTPException(404, "菜谱不存在")
        if account.role == "ADMIN":
            result = presenter.present(recipe)
            result.pop("recommendation_reason")
            result.pop("ingredient_readiness")
            return result
        store.log_recipe_click(account.id, recipe_id)
        result = presenter.present(recipe, account_profile(account), store.list_fridge(account.id))
        result["favorite"] = recipe_id in store.list_favorites(account.id)
        return result

    @router.post("/recipes/{recipe_id}/favorite")
    def favorite_recipe(recipe_id: str,
                        account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        if repository.get(recipe_id) is None:
            raise HTTPException(404, "菜谱不存在")
        return {"recipe_id": recipe_id, "favorite": store.toggle_favorite(account.id, recipe_id)}

    @router.get("/me/favorites")
    def favorites(account: Annotated[UserAccount, Depends(current_account)]) -> list[dict[str, Any]]:
        profile = account_profile(account)
        fridge_items = store.list_fridge(account.id)
        return [presenter.present(recipe, profile, fridge_items) for recipe_id in store.list_favorites(account.id)
                if (recipe := repository.get(recipe_id)) is not None]

    @router.get("/me/conversations")
    def conversation_history(
        account: Annotated[UserAccount, Depends(current_account)],
        limit: int = Query(default=20, ge=1, le=100),
    ) -> list[dict[str, Any]]:
        return store.list_conversation_history(account.id, limit)

    @router.post("/plans", status_code=201)
    def create_plan(payload: PlanRequest,
                    account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        scenario = store.scenario_by_code(payload.scenario_code) if payload.scenario_code else None
        exclude_terms, exclude_tags = scenario_exclusions(scenario)
        try:
            generated = planner.generate(
                account_profile(account), store.list_fridge(account.id), payload.query,
                payload.days, payload.start_date,
                exclude_terms=exclude_terms or None, exclude_tags=exclude_tags or None,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        title = "今日膳食" if payload.days == 1 else f"未来 {payload.days} 天膳食计划"
        constraints = {"query": payload.query}
        if scenario:
            constraints["scenario"] = {key: scenario.get(key) for key in ("code", "name", "focus", "avoid")}
            constraints["scenario_filter"] = generated.get("scenario_filter")
        result = store.save_plan(
            account.id, payload.start_date, payload.days, title,
            constraints, generated["meals"],
        )
        result.update({key: generated[key] for key in ("daily_balance", "multi_day_balance", "strategy")})
        result["scenario"] = ({key: scenario.get(key) for key in ("code", "name", "focus", "avoid")}
                              if scenario else None)
        result["scenario_filter"] = generated.get("scenario_filter")
        store.log_recommendation(
            account.id, f"{payload.days}日计划", payload.query,
            [recipe_id for meal in generated["meals"] for recipe_id in meal["recipe_ids"]], None,
        )
        return result

    @router.get("/plans")
    def plans(account: Annotated[UserAccount, Depends(current_account)]) -> list[dict[str, Any]]:
        return store.list_plans(account.id)

    @router.get("/plans/{plan_id}")
    def plan_detail(plan_id: str, account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        result = store.get_plan(account.id, plan_id)
        if result is None:
            raise HTTPException(404, "膳食计划不存在")
        planner.annotate_meals(result["meals"], (result.get("constraints") or {}).get("query") or "")
        return result

    @router.delete("/plans/{plan_id}")
    def delete_plan(plan_id: str,
                    account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        if not store.delete_plan(account.id, plan_id):
            raise HTTPException(404, "膳食计划不存在")
        return {"success": True}

    @router.post("/plans/{plan_id}/copy", status_code=201)
    def copy_plan(plan_id: str,
                  account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        existing = store.get_plan(account.id, plan_id)
        if existing is None:
            raise HTTPException(404, "膳食计划不存在")
        return store.save_plan(
            account.id,
            date.fromisoformat(existing["start_date"]),
            int(existing["days"]),
            f"{existing['title']}（副本）",
            dict(existing.get("constraints") or {}),
            list(existing["meals"]),
        )

    @router.post("/plans/{plan_id}/regenerate", status_code=201)
    def regenerate_plan(plan_id: str,
                        account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        existing = store.get_plan(account.id, plan_id)
        if existing is None:
            raise HTTPException(404, "膳食计划不存在")
        query = str((existing.get("constraints") or {}).get("query") or "家常营养均衡")
        constraints = dict(existing.get("constraints") or {})
        exclude_terms, exclude_tags = scenario_exclusions(constraints.get("scenario"))
        generated = planner.generate(
            account_profile(account), store.list_fridge(account.id), query,
            int(existing["days"]), date.fromisoformat(existing["start_date"]),
            exclude_terms=exclude_terms or None, exclude_tags=exclude_tags or None,
        )
        if constraints.get("scenario"):
            constraints["scenario_filter"] = generated.get("scenario_filter")
        return store.save_plan(
            account.id, date.fromisoformat(existing["start_date"]), int(existing["days"]),
            f"{existing['title']}（重新生成）", constraints, generated["meals"],
        )

    @router.post("/plans/{plan_id}/meals/{meal_id}/replace")
    def replace_meal(plan_id: str, meal_id: str, payload: PlanRequest,
                     account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        existing = store.get_plan(account.id, plan_id)
        if existing is None:
            raise HTTPException(404, "膳食计划不存在")
        target = next((meal for meal in existing["meals"] if meal["id"] == meal_id), None)
        if target is None:
            raise HTTPException(404, "这一餐不存在")
        exclude_terms, exclude_tags = scenario_exclusions((existing.get("constraints") or {}).get("scenario"))
        generated = planner.generate(
            account_profile(account), store.list_fridge(account.id),
            f"{payload.query} {target['meal_type']}", 1, date.fromisoformat(target["date"]),
            exclude_terms=exclude_terms or None, exclude_tags=exclude_tags or None,
        )
        replacement = next(meal for meal in generated["meals"] if meal["meal_type"] == target["meal_type"])
        result = store.replace_plan_meal(account.id, plan_id, meal_id, replacement)
        if result is None:
            raise HTTPException(404, "这一餐不存在")
        return result

    @router.post("/shopping-list", status_code=201)
    def create_shopping_list(payload: ShoppingListRequest,
                             account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        recipe_ids = list(payload.recipe_ids)
        if payload.plan_id:
            plan = store.get_plan(account.id, payload.plan_id)
            if plan is None:
                raise HTTPException(404, "膳食计划不存在")
            recipe_ids.extend(recipe_id for meal in plan["meals"] for recipe_id in meal["recipe_ids"])
        recipe_ids = list(dict.fromkeys(recipe_ids))
        if not recipe_ids and not payload.manual:
            raise HTTPException(400, "请选择菜谱或膳食计划")
        items = shopping_service.from_recipe_ids(recipe_ids, store.list_fridge(account.id))
        return store.create_shopping_list(account.id, payload.title, items, payload.plan_id)

    @router.get("/shopping-list")
    def shopping_lists(account: Annotated[UserAccount, Depends(current_account)]) -> list[dict[str, Any]]:
        return store.list_shopping_lists(account.id)

    @router.post("/shopping-list/{list_id}/stock")
    def stock_purchases(list_id: str, account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        count = store.stock_purchases(account.id, list_id)
        if count is None:
            raise HTTPException(404, "购物清单不存在")
        return {"stocked": count}

    @router.get("/shopping-list/{list_id}")
    def shopping_list(list_id: str, account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        result = store.get_shopping_list(account.id, list_id)
        if result is None:
            raise HTTPException(404, "购物清单不存在")
        return result

    @router.delete("/shopping-list/{list_id}")
    def delete_shopping_list(list_id: str,
                             account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        if not store.delete_shopping_list(account.id, list_id):
            raise HTTPException(404, "购物清单不存在")
        return {"success": True}

    @router.post("/shopping-list/{list_id}/items", status_code=201)
    def add_shopping_item(list_id: str, payload: ShoppingItemCreate,
                          account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        try:
            result = store.add_shopping_item(account.id, list_id, payload.model_dump())
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if result is None:
            raise HTTPException(404, "购物清单不存在")
        return result

    @router.patch("/shopping-list/{list_id}/items/{item_id}")
    def update_shopping_item(list_id: str, item_id: str, payload: ShoppingItemPatch,
                             account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        result = store.update_shopping_item(
            account.id, list_id, item_id, payload.model_dump(mode="json", exclude_unset=True)
        )
        if result is None:
            raise HTTPException(404, "购物清单项目不存在")
        return result

    @router.delete("/shopping-list/{list_id}/items/{item_id}")
    def delete_shopping_item(list_id: str, item_id: str,
                             account: Annotated[UserAccount, Depends(current_account)]) -> dict[str, Any]:
        if not store.delete_shopping_item(account.id, list_id, item_id):
            raise HTTPException(404, "购物清单项目不存在")
        return {"success": True}

    @router.get("/admin/dashboard")
    def admin_dashboard(account: Annotated[UserAccount, Depends(require_admin)],
                        days: int = Query(default=7)) -> dict[str, Any]:
        _ = account
        stats = store.dashboard_stats(days)
        popular = []
        for item in stats.pop("popular_recipe_ids"):
            recipe = repository.get(item["recipe_id"])
            if recipe is not None:
                popular.append({"name": recipe.name, "count": item["count"], "recipe_id": recipe.recipe_id})
        extensions = store.list_recipe_extensions()
        time_bands = dict.fromkeys(("15 分钟以内", "16–30 分钟", "31–60 分钟", "60 分钟以上"), 0)
        for recipe in repository.recipes:
            minutes = extensions.get(recipe.recipe_id, {}).get("total_time") or recipe.estimated_cooking_time
            if minutes <= 15:
                band = "15 分钟以内"
            elif minutes <= 30:
                band = "16–30 分钟"
            elif minutes <= 60:
                band = "31–60 分钟"
            else:
                band = "60 分钟以上"
            time_bands[band] += 1
        return {
            **stats,
            "recipes_total": len(repository.recipes),
            "system_health": "正常" if repository.recipes else "需要检查",
            "recipe_time_distribution": [{"name": name, "value": count} for name, count in time_bands.items()],
            "popular_recipes": popular,
        }

    @router.get("/admin/users")
    def admin_users(account: Annotated[UserAccount, Depends(require_admin)], q: str = "", offset: int = 0,
                    limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
        _ = account
        return store.list_accounts(q, offset, limit)

    @router.post("/admin/users", status_code=201)
    def admin_create_user(payload: UserCreate,
                          account: Annotated[UserAccount, Depends(require_admin)]) -> dict[str, Any]:
        if payload.role not in {"USER", "ADMIN"}:
            raise HTTPException(400, "角色必须是 USER 或 ADMIN")
        try:
            result = store.create_account(payload.username, payload.password, payload.role)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        store.log_admin_action(account.id, "CREATE_USER", "user", result["id"], {"role": payload.role})
        return store.admin_account_view(result)

    @router.patch("/admin/users/{account_id}")
    def admin_update_user(account_id: str, payload: UserPatch,
                          account: Annotated[UserAccount, Depends(require_admin)]) -> dict[str, Any]:
        values = payload.model_dump(exclude_unset=True)
        result = store.update_account(account_id, values)
        if result is None:
            raise HTTPException(404, "用户不存在")
        store.log_admin_action(account.id, "UPDATE_USER", "user", account_id, values)
        return store.admin_account_view(result)

    @router.post("/admin/users/{account_id}/reset-password")
    def admin_reset_password(account_id: str, payload: PasswordResetRequest,
                             account: Annotated[UserAccount, Depends(require_admin)]) -> dict[str, Any]:
        try:
            if not store.reset_admin_password(account_id, payload.new_password):
                raise HTTPException(404, "用户不存在")
        except PermissionError as exc:
            raise HTTPException(403, "家庭用户只能自行修改密码") from exc
        store.log_admin_action(account.id, "RESET_USER_PASSWORD", "user", account_id)
        return {"success": True, "message": "密码已重置，原会话已经失效"}

    @router.get("/admin/recipes")
    def admin_recipes(account: Annotated[UserAccount, Depends(require_admin)], q: str = "", review_status: str = "",
                      active: bool | None = None, offset: int = 0,
                      limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
        _ = account
        extensions = store.list_recipe_extensions()
        values = []
        for recipe in repository.recipes:
            extension = extensions.get(recipe.recipe_id, {})
            if q and q not in recipe.document:
                continue
            if review_status and extension.get("review_status", "APPROVED") != review_status:
                continue
            if active is not None and extension.get("active", True) != active:
                continue
            values.append(presenter.present(recipe, base={"provenance": {"source_row": recipe.source_row}}))
        return {"total": len(values), "items": values[offset:offset + limit]}

    @router.patch("/admin/recipes/{recipe_id}")
    def admin_update_recipe(recipe_id: str, payload: RecipeExtensionPatch,
                            account: Annotated[UserAccount, Depends(require_admin)]) -> dict[str, Any]:
        recipe = repository.get(recipe_id)
        if recipe is None:
            raise HTTPException(404, "菜谱不存在")
        values = payload.model_dump(exclude_unset=True)
        if image_url := values.get("image_url"):
            allowed_domains = {
                value.strip().lower()
                for value in os.getenv("IMAGE_DOMAIN_ALLOWLIST", "").split(",")
                if value.strip()
            }
            parsed = urlparse(str(image_url))
            if parsed.scheme != "https" or not parsed.hostname or parsed.hostname.lower() not in allowed_domains:
                raise HTTPException(400, "外部图片必须使用 HTTPS，且域名需在服务器白名单中")
        result = store.save_recipe_extension(recipe_id, values)
        if "active" in values:
            if values["active"]:
                recommender.disabled_recipe_ids.discard(recipe_id)
            else:
                recommender.disabled_recipe_ids.add(recipe_id)
        store.log_admin_action(account.id, "UPDATE_RECIPE_EXTENSION", "recipe", recipe_id, {"fields": list(values)})
        return {**presenter.present(recipe), "extension": result}

    @router.post("/admin/recipes/{recipe_id}/image")
    def admin_upload_recipe_image(recipe_id: str, payload: RecipeImageUpload,
                                  account: Annotated[UserAccount, Depends(require_admin)]) -> dict[str, Any]:
        recipe = repository.get(recipe_id)
        if recipe is None:
            raise HTTPException(404, "菜谱不存在")
        extensions = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
        extension = extensions.get(payload.content_type.lower())
        if extension is None:
            raise HTTPException(400, "仅支持 JPG、PNG 或 WebP 图片")
        encoded = payload.content_base64.split(",", 1)[-1]
        try:
            content = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise HTTPException(400, "图片内容无法识别") from exc
        if not content or len(content) > 5 * 1024 * 1024:
            raise HTTPException(400, "图片大小必须在 5MB 以内")
        signatures = {
            "jpg": (b"\xff\xd8\xff",),
            "png": (b"\x89PNG\r\n\x1a\n",),
            "webp": (b"RIFF",),
        }
        if not any(content.startswith(signature) for signature in signatures[extension]):
            raise HTTPException(400, "图片内容与文件类型不一致")
        if extension == "webp" and content[8:12] != b"WEBP":
            raise HTTPException(400, "WebP 图片内容无效")
        root = Path(__file__).resolve().parents[2]
        configured_dir = Path(os.getenv(
            "RECIPE_UPLOAD_DIR", "frontend/public/assets/images/recipes/uploads"
        ))
        image_dir = configured_dir if configured_dir.is_absolute() else root / configured_dir
        image_dir.mkdir(parents=True, exist_ok=True)
        filename = f"{recipe_id}.{extension}"
        (image_dir / filename).write_bytes(content)
        url_prefix = os.getenv("RECIPE_UPLOAD_URL_PREFIX", "/assets/images/recipes/uploads").rstrip("/")
        local_image = f"{url_prefix}/{filename}"
        result = store.save_recipe_extension(recipe_id, {
            "local_image": local_image,
            "image_source": "管理员本地上传",
        })
        store.log_admin_action(account.id, "UPLOAD_RECIPE_IMAGE", "recipe", recipe_id)
        return {**presenter.present(recipe), "extension": result}

    @router.post("/admin/vector-index/refresh")
    def admin_refresh_vector(account: Annotated[UserAccount, Depends(require_admin)]) -> dict[str, Any]:
        recommender.retriever = type(recommender.retriever)(repository)
        store.log_admin_action(account.id, "REFRESH_VECTOR_INDEX", "vector_index")
        return {"status": "ready", "documents": len(repository.recipes)}

    @router.get("/admin/logs")
    def admin_logs(account: Annotated[UserAccount, Depends(require_admin)], offset: int = 0,
                   limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
        _ = account
        return store.list_admin_actions(offset, limit)

    return router
