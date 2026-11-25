from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(UTC)


class ProductBase(DeclarativeBase):
    pass


class UserAccount(ProductBase):
    __tablename__ = "user_accounts"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    role: Mapped[str] = mapped_column(String(16), default="USER", index=True)
    profile_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    last_login: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuthSession(ProductBase):
    __tablename__ = "auth_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("user_accounts.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ProfileOverride(ProductBase):
    __tablename__ = "profile_overrides"

    profile_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class FridgeItem(ProductBase):
    __tablename__ = "fridge_items"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("user_accounts.id", ondelete="CASCADE"), index=True)
    ingredient_name: Mapped[str] = mapped_column(String(120))
    normalized_ingredient: Mapped[str] = mapped_column(String(120), index=True)
    quantity: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit: Mapped[str | None] = mapped_column(String(24), nullable=True)
    expire_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class RecipeExtension(ProductBase):
    __tablename__ = "recipe_extensions"

    recipe_id: Mapped[str] = mapped_column(String(96), primary_key=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    local_image: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_source: Mapped[str | None] = mapped_column(String(120), nullable=True)
    cuisine: Mapped[str | None] = mapped_column(String(80), nullable=True)
    meal_types: Mapped[list[str]] = mapped_column(JSON, default=list)
    difficulty: Mapped[str | None] = mapped_column(String(32), nullable=True)
    servings: Mapped[int | None] = mapped_column(Integer, nullable=True)
    prep_time: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cooking_time: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_time: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cooking_methods: Mapped[list[str]] = mapped_column(JSON, default=list)
    spiciness: Mapped[str | None] = mapped_column(String(32), nullable=True)
    sweetness: Mapped[str | None] = mapped_column(String(32), nullable=True)
    saltiness: Mapped[str | None] = mapped_column(String(32), nullable=True)
    texture: Mapped[str | None] = mapped_column(String(64), nullable=True)
    nutrition_roles: Mapped[list[str]] = mapped_column(JSON, default=list)
    health_tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    suitable_populations: Mapped[list[str]] = mapped_column(JSON, default=list)
    unsuitable_populations: Mapped[list[str]] = mapped_column(JSON, default=list)
    allergen_tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    season: Mapped[str | None] = mapped_column(String(32), nullable=True)
    scene: Mapped[str | None] = mapped_column(String(64), nullable=True)
    portable: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    family_friendly: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    recommendation_tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    source: Mapped[str | None] = mapped_column(String(160), nullable=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_type: Mapped[str] = mapped_column(String(32), default="ORIGINAL_CSV")
    review_status: Mapped[str] = mapped_column(String(24), default="APPROVED", index=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    imported_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class MealPlan(ProductBase):
    __tablename__ = "meal_plans"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("user_accounts.id", ondelete="CASCADE"), index=True)
    start_date: Mapped[date] = mapped_column(Date, index=True)
    days: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(160))
    constraints: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(24), default="ACTIVE", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class PlanMeal(ProductBase):
    __tablename__ = "plan_meals"
    __table_args__ = (UniqueConstraint("plan_id", "meal_date", "meal_type", name="uq_plan_meal_slot"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    plan_id: Mapped[str] = mapped_column(ForeignKey("meal_plans.id", ondelete="CASCADE"), index=True)
    meal_date: Mapped[date] = mapped_column(Date, index=True)
    meal_type: Mapped[str] = mapped_column(String(24))
    recipe_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    menu_snapshot: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    nutrition_summary: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ShoppingList(ProductBase):
    __tablename__ = "shopping_lists"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("user_accounts.id", ondelete="CASCADE"), index=True)
    plan_id: Mapped[str | None] = mapped_column(ForeignKey("meal_plans.id", ondelete="SET NULL"), nullable=True)
    title: Mapped[str] = mapped_column(String(160))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ShoppingListItem(ProductBase):
    __tablename__ = "shopping_list_items"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    shopping_list_id: Mapped[str] = mapped_column(ForeignKey("shopping_lists.id", ondelete="CASCADE"), index=True)
    ingredient_name: Mapped[str] = mapped_column(String(120))
    normalized_ingredient: Mapped[str] = mapped_column(String(120), index=True)
    quantity_text: Mapped[str | None] = mapped_column(String(120), nullable=True)
    already_owned: Mapped[bool] = mapped_column(Boolean, default=False)
    checked: Mapped[bool] = mapped_column(Boolean, default=False)
    custom: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class FavoriteRecipe(ProductBase):
    __tablename__ = "favorite_recipes"
    __table_args__ = (UniqueConstraint("user_id", "recipe_id", name="uq_user_favorite_recipe"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("user_accounts.id", ondelete="CASCADE"), index=True)
    recipe_id: Mapped[str] = mapped_column(String(96), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RecommendationLog(ProductBase):
    __tablename__ = "recommendation_logs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    mode: Mapped[str] = mapped_column(String(24), index=True)
    query: Mapped[str] = mapped_column(Text)
    recipe_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    success: Mapped[bool] = mapped_column(Boolean, default=True)
    response_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class ConversationLog(ProductBase):
    __tablename__ = "conversation_logs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(String(96), index=True)
    user_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    intent: Mapped[str | None] = mapped_column(String(48), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class RecipeClickLog(ProductBase):
    __tablename__ = "recipe_click_logs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    recipe_id: Mapped[str] = mapped_column(String(96), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class LoginLog(ProductBase):
    __tablename__ = "login_logs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    username: Mapped[str] = mapped_column(String(80), index=True)
    user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    success: Mapped[bool] = mapped_column(Boolean)
    client_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class AdminActionLog(ProductBase):
    __tablename__ = "admin_action_logs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    admin_user_id: Mapped[str] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(80), index=True)
    target_type: Mapped[str] = mapped_column(String(64))
    target_id: Mapped[str | None] = mapped_column(String(96), nullable=True)
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class RecipeImportBatch(ProductBase):
    __tablename__ = "recipe_import_batches"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    filename: Mapped[str] = mapped_column(String(180))
    source_type: Mapped[str] = mapped_column(String(32))
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="PENDING", index=True)
    total_records: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class RecipeImportItem(ProductBase):
    __tablename__ = "recipe_import_items"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    batch_id: Mapped[str] = mapped_column(ForeignKey("recipe_import_batches.id", ondelete="CASCADE"), index=True)
    raw_data: Mapped[dict[str, Any]] = mapped_column(JSON)
    normalized_data: Mapped[dict[str, Any]] = mapped_column(JSON)
    duplicate_recipe_id: Mapped[str | None] = mapped_column(String(96), nullable=True)
    review_status: Mapped[str] = mapped_column(String(24), default="PENDING", index=True)
    reject_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Household(ProductBase):
    __tablename__ = "households"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    owner_user_id: Mapped[str] = mapped_column(ForeignKey("user_accounts.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class HouseholdMember(ProductBase):
    __tablename__ = "household_members"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"), index=True)
    profile_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    display_name: Mapped[str] = mapped_column(String(80))
    relationship: Mapped[str] = mapped_column(String(24), default="其他")
    member_type: Mapped[str] = mapped_column(String(32), default="ADULT")
    birth_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    age: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sex: Mapped[str | None] = mapped_column(String(16), nullable=True)
    height_cm: Mapped[float | None] = mapped_column(Float, nullable=True)
    weight_kg: Mapped[float | None] = mapped_column(Float, nullable=True)
    activity_level: Mapped[str | None] = mapped_column(String(32), nullable=True)
    diagnosed_conditions: Mapped[list[str]] = mapped_column(JSON, default=list)
    allergies: Mapped[list[str]] = mapped_column(JSON, default=list)
    dislikes: Mapped[list[str]] = mapped_column(JSON, default=list)
    preferences: Mapped[list[str]] = mapped_column(JSON, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class MemberHealthGoal(ProductBase):
    __tablename__ = "member_health_goals"
    __table_args__ = (UniqueConstraint("member_id", "goal_code", name="uq_member_health_goal"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    member_id: Mapped[str] = mapped_column(ForeignKey("household_members.id", ondelete="CASCADE"), index=True)
    goal_code: Mapped[str] = mapped_column(String(48), index=True)
    source: Mapped[str] = mapped_column(String(24), default="USER_CONFIRMED")
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class HealthReport(ProductBase):
    __tablename__ = "health_reports"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"), index=True)
    member_id: Mapped[str] = mapped_column(ForeignKey("household_members.id", ondelete="CASCADE"), index=True)
    original_filename: Mapped[str] = mapped_column(String(180))
    stored_filename: Mapped[str] = mapped_column(String(180), unique=True)
    content_type: Mapped[str] = mapped_column(String(80))
    file_size: Mapped[int] = mapped_column(Integer)
    source_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    report_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), default="PENDING", index=True)
    parser_version: Mapped[str] = mapped_column(String(32), default="generic-cn-v1")
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class HealthMetricRecord(ProductBase):
    __tablename__ = "health_metric_records"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    report_id: Mapped[str] = mapped_column(ForeignKey("health_reports.id", ondelete="CASCADE"), index=True)
    member_id: Mapped[str] = mapped_column(ForeignKey("household_members.id", ondelete="CASCADE"), index=True)
    metric_code: Mapped[str] = mapped_column(String(32), index=True)
    metric_name: Mapped[str] = mapped_column(String(80))
    raw_name: Mapped[str] = mapped_column(String(120))
    value_numeric: Mapped[float | None] = mapped_column(Float, nullable=True)
    value_text: Mapped[str | None] = mapped_column(String(120), nullable=True)
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    raw_unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reference_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    reference_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    reference_text: Mapped[str | None] = mapped_column(String(120), nullable=True)
    reference_source: Mapped[str] = mapped_column(String(16), default="UNKNOWN")
    abnormal_flag: Mapped[str] = mapped_column(String(24), default="UNKNOWN")
    sample_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    confirmed_by_user: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    ignored: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class HealthKnowledgeRule(ProductBase):
    __tablename__ = "health_knowledge_rules"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(180))
    metric_code: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    condition_code: Mapped[str | None] = mapped_column(String(48), nullable=True, index=True)
    goal_code: Mapped[str | None] = mapped_column(String(48), nullable=True, index=True)
    trigger: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    dietary_strategy: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    priority: Mapped[int] = mapped_column(Integer, default=50)
    source_organization: Mapped[str] = mapped_column(String(160))
    source_document: Mapped[str] = mapped_column(String(240))
    publication_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    applicable_population: Mapped[str] = mapped_column(String(240), default="一般人群")
    source_version: Mapped[str] = mapped_column(String(48), default="1.0")
    review_status: Mapped[str] = mapped_column(String(24), default="PENDING", index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class DietaryScenario(ProductBase):
    """膳食场景模板：把特定生理/治疗/作息阶段转换成可执行的营养侧重与忌口提示。"""

    __tablename__ = "dietary_scenarios"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    code: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(80))
    population: Mapped[str] = mapped_column(String(120), default="一般人群")
    summary: Mapped[str] = mapped_column(String(240), default="")
    focus: Mapped[list[Any]] = mapped_column(JSON, default=list)
    prefer: Mapped[list[Any]] = mapped_column(JSON, default=list)
    reduce: Mapped[list[Any]] = mapped_column(JSON, default=list)
    avoid: Mapped[list[Any]] = mapped_column(JSON, default=list)
    source_organization: Mapped[str] = mapped_column(String(160), default="")
    source_document: Mapped[str] = mapped_column(String(240), default="")
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    priority: Mapped[int] = mapped_column(Integer, default=50)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    # 内置模板版本：种子内容随代码升级，管理员改过的启用状态始终保留。
    seed_rev: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Appliance(ProductBase):
    __tablename__ = "appliances"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"), index=True)
    brand: Mapped[str] = mapped_column(String(80), default="方太")
    category: Mapped[str] = mapped_column(String(32), index=True)
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    display_name: Mapped[str] = mapped_column(String(120))
    capabilities: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(24), default="AVAILABLE")
    source: Mapped[str] = mapped_column(String(32), default="USER_CONFIRMED")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class RecipeApplianceProfile(ProductBase):
    __tablename__ = "recipe_appliance_profiles"
    __table_args__ = (UniqueConstraint("recipe_id", "appliance_category", name="uq_recipe_appliance"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    recipe_id: Mapped[str] = mapped_column(String(96), index=True)
    appliance_category: Mapped[str] = mapped_column(String(32), index=True)
    mode: Mapped[str | None] = mapped_column(String(64), nullable=True)
    temperature_c: Mapped[float | None] = mapped_column(Float, nullable=True)
    duration_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    preheat: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    source: Mapped[str] = mapped_column(String(64), default="RECIPE_METHOD")
    review_status: Mapped[str] = mapped_column(String(24), default="AUTO_DERIVED", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class HouseholdMealPlan(ProductBase):
    __tablename__ = "household_meal_plans"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    household_id: Mapped[str] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"), index=True)
    created_by: Mapped[str] = mapped_column(ForeignKey("user_accounts.id", ondelete="CASCADE"), index=True)
    participant_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    query: Mapped[str] = mapped_column(Text)
    shared_recipe_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    member_adjustments: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    conflict_explanations: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class PlanExecutionRecord(ProductBase):
    __tablename__ = "plan_execution_records"
    __table_args__ = (UniqueConstraint("user_id", "meal_id", name="uq_user_plan_meal_execution"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("user_accounts.id", ondelete="CASCADE"), index=True)
    plan_id: Mapped[str] = mapped_column(ForeignKey("meal_plans.id", ondelete="CASCADE"), index=True)
    meal_id: Mapped[str] = mapped_column(ForeignKey("plan_meals.id", ondelete="CASCADE"), index=True)
    meal_date: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(16), default="PENDING")
    feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class GroupProfile(ProductBase):
    __tablename__ = "group_profiles"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_user_id: Mapped[str] = mapped_column(ForeignKey("user_accounts.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    group_type: Mapped[str] = mapped_column(String(40))
    people_count: Mapped[int] = mapped_column(Integer)
    age_group: Mapped[str | None] = mapped_column(String(80), nullable=True)
    special_requirements: Mapped[list[str]] = mapped_column(JSON, default=list)
    meal_types: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class GroupMealEntry(ProductBase):
    __tablename__ = "group_meal_entries"
    __table_args__ = (UniqueConstraint("group_id", "meal_date", "meal_type", name="uq_group_meal_slot"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    group_id: Mapped[str] = mapped_column(ForeignKey("group_profiles.id", ondelete="CASCADE"), index=True)
    meal_date: Mapped[date] = mapped_column(Date, index=True)
    meal_type: Mapped[str] = mapped_column(String(24))
    recipe_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    source: Mapped[str] = mapped_column(String(24), default="MANUAL")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class NutritionReportSnapshot(ProductBase):
    __tablename__ = "nutrition_report_snapshots"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("user_accounts.id", ondelete="CASCADE"), index=True)
    report_type: Mapped[str] = mapped_column(String(16), index=True)
    subject_id: Mapped[str] = mapped_column(String(64), index=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    source_version: Mapped[str] = mapped_column(String(48), default="nutrition-report-v1")
    version: Mapped[int] = mapped_column(Integer)
    snapshot_data: Mapped[dict[str, Any]] = mapped_column(JSON)
