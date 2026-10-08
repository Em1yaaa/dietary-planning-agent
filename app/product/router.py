import base64
import binascii
import os
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from app.core import RecipeRepository
from app.knowledge_graph import KnowledgeGraphUnavailable, Neo4jKnowledgeGraph
from app.product.models import UserAccount
from app.product.services import (
    IngredientReadinessService,
    MultiDayPlanner,
    RecipeImportService,
    RecipePresenter,
    ShoppingListService,
)
from app.product.store import ProductStore
from app.recommendation import GroupMealRecommendationService, SingleMealRecommendationService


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


class ShoppingListRequest(BaseModel):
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


class ProfilePatch(BaseModel):
    data: dict[str, Any]


class UserPatch(BaseModel):
    role: str | None = None
    status: str | None = None
    profile_id: str | None = None


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=80)
    password: str = Field(min_length=10, max_length=200)
    role: str = "USER"
    profile_id: str | None = None


class PasswordResetRequest(BaseModel):
    new_password: str = Field(min_length=10, max_length=200)


def create_product_router(
    store: ProductStore,
    repository: RecipeRepository,
    recommender: SingleMealRecommendationService,
    profiles: dict[str, dict[str, Any]],
    knowledge_graph: Neo4jKnowledgeGraph,
    group_recommender: GroupMealRecommendationService | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1")
    bearer = HTTPBearer(auto_error=False)
    presenter = RecipePresenter(repository, store)
    planner = MultiDayPlanner(repository, recommender, presenter)
    shopping_service = ShoppingListService(repository, IngredientReadinessService())
    import_service = RecipeImportService(repository)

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

    def merged_profile(profile_id: str | None) -> dict[str, Any]:
        if not profile_id or profile_id not in profiles:
            raise HTTPException(404, "健康档案不存在")
        return {**profiles[profile_id], **store.profile_override(profile_id)}

    def account_profile(account: UserAccount) -> dict[str, Any]:
        if account.role == "ADMIN" and not account.profile_id:
            return merged_profile(next(iter(profiles)))
        return merged_profile(account.profile_id)

    def user_for_profile(profile_id: str | None) -> str | None:
        return f"user-{profile_id}" if profile_id else None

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
        try:
            generated = planner.generate(
                account_profile(account), store.list_fridge(account.id), payload.query,
                payload.days, payload.start_date,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        title = "今日膳食" if payload.days == 1 else f"未来 {payload.days} 天膳食计划"
        result = store.save_plan(
            account.id, payload.start_date, payload.days, title,
            {"query": payload.query}, generated["meals"],
        )
        result.update({key: generated[key] for key in ("daily_balance", "multi_day_balance", "strategy")})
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
        generated = planner.generate(
            account_profile(account), store.list_fridge(account.id), query,
            int(existing["days"]), date.fromisoformat(existing["start_date"]),
        )
        return store.save_plan(
            account.id, date.fromisoformat(existing["start_date"]), int(existing["days"]),
            f"{existing['title']}（重新生成）", {"query": query}, generated["meals"],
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
        generated = planner.generate(
            account_profile(account), store.list_fridge(account.id),
            f"{payload.query} {target['meal_type']}", 1, date.fromisoformat(target["date"]),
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
        if not recipe_ids:
            raise HTTPException(400, "请选择菜谱或膳食计划")
        items = shopping_service.from_recipe_ids(recipe_ids, store.list_fridge(account.id))
        return store.create_shopping_list(account.id, payload.title, items, payload.plan_id)

    @router.get("/shopping-list")
    def shopping_lists(account: Annotated[UserAccount, Depends(current_account)]) -> list[dict[str, Any]]:
        return store.list_shopping_lists(account.id)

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
        health_needs = Counter(
            str(goal) for profile_id in profiles for goal in merged_profile(profile_id).get("健康需求", [])
        )
        try:
            graph_status = knowledge_graph.status()
        except RuntimeError:
            graph_status = {"connected": False, "nodes": None}
        return {
            **stats,
            "recipes_total": len(repository.recipes),
            "knowledge_graph_nodes": graph_status.get("nodes"),
            "knowledge_graph_connected": bool(graph_status.get("connected")),
            "system_health": "正常" if repository.recipes else "需要检查",
            "health_need_distribution": [{"name": key, "value": value} for key, value in health_needs.most_common()],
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
        if payload.profile_id and payload.profile_id not in profiles:
            raise HTTPException(400, "关联的健康档案不存在")
        try:
            result = store.create_account(payload.username, payload.password, payload.role, payload.profile_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        store.log_admin_action(account.id, "CREATE_USER", "user", result["id"], {"role": payload.role})
        return result

    @router.patch("/admin/users/{account_id}")
    def admin_update_user(account_id: str, payload: UserPatch,
                          account: Annotated[UserAccount, Depends(require_admin)]) -> dict[str, Any]:
        values = payload.model_dump(exclude_unset=True)
        if values.get("role") not in {None, "USER", "ADMIN"}:
            raise HTTPException(400, "角色必须是 USER 或 ADMIN")
        if values.get("status") not in {None, "ACTIVE", "DISABLED"}:
            raise HTTPException(400, "状态必须是 ACTIVE 或 DISABLED")
        result = store.update_account(account_id, values)
        if result is None:
            raise HTTPException(404, "用户不存在")
        store.log_admin_action(account.id, "UPDATE_USER", "user", account_id, values)
        return result

    @router.post("/admin/users/{account_id}/reset-password")
    def admin_reset_password(account_id: str, payload: PasswordResetRequest,
                             account: Annotated[UserAccount, Depends(require_admin)]) -> dict[str, Any]:
        if not store.reset_password(account_id, payload.new_password):
            raise HTTPException(404, "用户不存在")
        store.log_admin_action(account.id, "RESET_USER_PASSWORD", "user", account_id)
        return {"success": True, "message": "密码已重置，原会话已经失效"}

    @router.get("/admin/profiles")
    def admin_profiles(account: Annotated[UserAccount, Depends(require_admin)],
                       q: str = "") -> list[dict[str, Any]]:
        _ = account
        values = [merged_profile(profile_id) for profile_id in profiles]
        return [profile for profile in values if not q or q in str(profile)]

    @router.patch("/admin/profiles/{profile_id}")
    def admin_update_profile(profile_id: str, payload: ProfilePatch,
                             account: Annotated[UserAccount, Depends(require_admin)]) -> dict[str, Any]:
        if profile_id not in profiles:
            raise HTTPException(404, "健康档案不存在")
        result = store.save_profile_override(profile_id, payload.data, account.id)
        store.log_admin_action(account.id, "UPDATE_PROFILE", "profile", profile_id, {"fields": list(result)})
        merged = merged_profile(profile_id)
        if knowledge_graph.configured:
            try:
                knowledge_graph.sync_profile(merged)
            except (KnowledgeGraphUnavailable, RuntimeError):
                pass
        return merged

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
            targets = [recommender]
            if group_recommender is not None:
                targets.append(group_recommender.single)
            for target in targets:
                if values["active"]:
                    target.disabled_recipe_ids.discard(recipe_id)
                else:
                    target.disabled_recipe_ids.add(recipe_id)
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

    @router.post("/admin/imports", status_code=201)
    def admin_import(payload: ImportRequest,
                     account: Annotated[UserAccount, Depends(require_admin)]) -> dict[str, Any]:
        if os.getenv("EXTERNAL_IMPORT_ENABLED", "true").lower() not in {"1", "true", "yes", "on"}:
            raise HTTPException(403, "外部数据导入功能当前未开启")
        try:
            rows, normalized, duplicates = import_service.parse(payload.filename, payload.content)
        except (ValueError, UnicodeError) as exc:
            raise HTTPException(400, str(exc)) from exc
        result = store.create_import_batch(
            payload.filename, "CSV" if payload.filename.lower().endswith(".csv") else "JSON",
            payload.source_url, account.id, rows, normalized, duplicates,
        )
        store.log_admin_action(account.id, "IMPORT_RECIPES", "import_batch", result["id"], {"count": len(rows)})
        return result

    @router.get("/admin/imports")
    def admin_imports(account: Annotated[UserAccount, Depends(require_admin)]) -> list[dict[str, Any]]:
        _ = account
        return store.list_import_batches()

    @router.get("/admin/imports/{batch_id}")
    def admin_import_detail(batch_id: str,
                            account: Annotated[UserAccount, Depends(require_admin)]) -> dict[str, Any]:
        _ = account
        result = store.get_import_batch(batch_id)
        if result is None:
            raise HTTPException(404, "导入批次不存在")
        return result

    @router.post("/admin/import-items/{item_id}/review")
    def admin_review_import(item_id: str, payload: ImportReviewRequest,
                            account: Annotated[UserAccount, Depends(require_admin)]) -> dict[str, Any]:
        status = payload.status.upper()
        if status not in {"APPROVED", "REJECTED"}:
            raise HTTPException(400, "审核状态必须是 APPROVED 或 REJECTED")
        result = store.review_import_item(item_id, status, account.id, payload.reject_reason)
        if result is None:
            raise HTTPException(404, "导入记录不存在")
        if status == "APPROVED" and not result.get("duplicate_recipe_id"):
            recipe = import_service.adapt_approved(result, f"external:{result['batch_id']}")
            if repository.get(recipe.recipe_id) is None:
                repository.recipes.append(recipe)
                repository._by_id[recipe.recipe_id] = recipe
                import_service.existing_names[recipe.name.strip()] = recipe.recipe_id
                store.save_recipe_extension(recipe.recipe_id, {
                    "source": f"外部导入 {result['batch_id']}", "source_type": "EXTERNAL_IMPORT",
                    "review_status": "APPROVED", "active": True, "imported_payload": result,
                })
                # Increment only on administrator approval, never on a chat turn.
                recommender.retriever.add_recipe(recipe)
                recommender.disabled_recipe_ids.discard(recipe.recipe_id)
                if group_recommender is not None:
                    group_recommender.single.retriever.add_recipe(recipe)
                    group_recommender.single.disabled_recipe_ids.discard(recipe.recipe_id)
                if knowledge_graph.configured:
                    try:
                        knowledge_graph.sync_recipe(recipe)
                    except (KnowledgeGraphUnavailable, RuntimeError):
                        pass
        store.log_admin_action(account.id, f"REVIEW_IMPORT_{status}", "import_item", item_id)
        return result

    @router.post("/admin/vector-index/refresh")
    def admin_refresh_vector(account: Annotated[UserAccount, Depends(require_admin)]) -> dict[str, Any]:
        recommender.retriever = type(recommender.retriever)(repository)
        if group_recommender is not None:
            group_recommender.single.retriever = type(group_recommender.single.retriever)(repository)
        store.log_admin_action(account.id, "REFRESH_VECTOR_INDEX", "vector_index")
        return {"status": "ready", "documents": len(repository.recipes)}

    @router.post("/admin/knowledge-graph/sync")
    def admin_sync_graph(account: Annotated[UserAccount, Depends(require_admin)]) -> dict[str, Any]:
        result = knowledge_graph.sync()
        store.log_admin_action(account.id, "SYNC_NEO4J", "knowledge_graph", detail={"recipes": len(repository.recipes)})
        return result

    @router.get("/admin/logs")
    def admin_logs(account: Annotated[UserAccount, Depends(require_admin)], offset: int = 0,
                   limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
        _ = account
        return store.list_admin_actions(offset, limit)

    return router
