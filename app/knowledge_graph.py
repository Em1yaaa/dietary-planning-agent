from __future__ import annotations

import os
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from app.conversation.nutrition import QualitativeNutritionEvaluator
from app.core import Recipe, RecipeRepository

try:
    from neo4j import GraphDatabase
except ImportError:  # pragma: no cover - exposed through the status endpoint
    GraphDatabase = None  # type: ignore[misc,assignment]


DATASET = "fotile-dietary-v1"
RECIPE_TARGETS = {
    "USES": "FotileIngredient",
    "COOKED_BY": "FotileCookingMethod",
    "SUITABLE_FOR_MEAL": "FotileMealType",
    "HAS_TASTE": "FotileTaste",
    "HAS_NUTRITION_ROLE": "FotileNutritionRole",
    "SUITABLE_FOR_POPULATION": "FotilePopulation",
    "TAGGED_AS": "FotileTag",
    "FROM_SOURCE": "FotileSource",
}
RECIPE_SEARCH_TARGETS = {
    **RECIPE_TARGETS,
    "CONTAINS": "FotileIngredient",
    "SUITABLE_FOR_FOOD": "FotileSymptom",
    "TABOO_FOR_FOOD": "FotileSymptom",
    "RESTRICTED_FOR": "FotileSymptom",
}
NODE_LABELS = {
    "FotileRecipe": "recipe",
    "FotileIngredient": "ingredient",
    "FotileTag": "tag",
    "FotileCookingMethod": "method",
    "FotileSource": "source",
    "FotileUser": "profile",
    "FotileHealthStatus": "health_status",
    "FotileAllergen": "allergen",
    "FotileHealthGoal": "health_goal",
    "FotileTastePreference": "taste",
    "FotileHealthMetric": "metric",
    "FotileProfileAttribute": "profile_attribute",
    "FotileMealType": "meal_type",
    "FotileTaste": "taste",
    "FotilePopulation": "population",
    "FotileNutritionRole": "nutrition_role",
}
RELATION_LABELS = {
    "USES": "使用食材",
    "TAGGED_AS": "具有标签",
    "COOKED_BY": "烹饪方式",
    "FROM_SOURCE": "数据来源",
    "HAS_STATUS": "健康状态",
    "ALLERGIC_TO": "过敏食材",
    "HAS_GOAL": "健康目标",
    "PREFERS_TASTE": "口味偏好",
    "HAS_METRIC": "体检指标",
    "HAS_ATTRIBUTE": "档案属性",
    "SUITABLE_FOR_MEAL": "适用餐次",
    "HAS_TASTE": "口味特征",
    "SUITABLE_FOR_POPULATION": "适宜人群",
    "HAS_NUTRITION_ROLE": "营养角色",
}


class KnowledgeGraphUnavailable(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Neo4jSettings:
    uri: str
    username: str
    password: str
    database: str

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Neo4jSettings:
        values = env or os.environ
        return cls(
            uri=values.get("NEO4J_URI", "").strip(),
            username=values.get("NEO4J_USERNAME", "").strip(),
            password=values.get("NEO4J_PASSWORD", "").strip(),
            database=values.get("NEO4J_DATABASE", "neo4j").strip() or "neo4j",
        )

    @property
    def configured(self) -> bool:
        return bool(self.uri and bool(self.username) == bool(self.password))

    @property
    def auth(self) -> tuple[str, str] | None:
        return (self.username, self.password) if self.username and self.password else None


class Neo4jKnowledgeGraph:
    """A read/write projection of the immutable recipe repository into Neo4j."""

    def __init__(
        self,
        repository: RecipeRepository,
        settings: Neo4jSettings | None = None,
        driver_factory: Callable[..., Any] | None = None,
        profiles: Mapping[str, Mapping[str, Any]] | list[Mapping[str, Any]] | None = None,
    ) -> None:
        self.repository = repository
        profile_values = profiles.values() if isinstance(profiles, Mapping) else profiles or []
        self.profiles = tuple(dict(profile) for profile in profile_values)
        self.settings = settings or Neo4jSettings.from_env()
        self._driver_factory = driver_factory
        self._driver: Any | None = None
        self._driver_lock = threading.Lock()
        self._sync_lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return self.settings.configured and (GraphDatabase is not None or self._driver_factory is not None)

    def _get_driver(self) -> Any:
        if not self.settings.configured:
            raise KnowledgeGraphUnavailable(
                "Neo4j 尚未配置，请设置 NEO4J_URI、NEO4J_USERNAME、NEO4J_PASSWORD 和 NEO4J_DATABASE"
            )
        if GraphDatabase is None and self._driver_factory is None:
            raise KnowledgeGraphUnavailable("缺少 neo4j Python 驱动，请重新安装 requirements.txt")
        with self._driver_lock:
            if self._driver is None:
                factory = self._driver_factory or GraphDatabase.driver
                if self.settings.auth is None:
                    self._driver = factory(self.settings.uri)
                else:
                    self._driver = factory(self.settings.uri, auth=self.settings.auth)
        return self._driver

    def close(self) -> None:
        with self._driver_lock:
            if self._driver is not None:
                self._driver.close()
                self._driver = None

    def _execute(self, query: str, parameters: dict[str, Any] | None = None) -> list[Any]:
        result = self._get_driver().execute_query(
            query,
            parameters_=parameters or {},
            database_=self.settings.database,
        )
        return list(result.records if hasattr(result, "records") else result[0])

    def status(self, local: dict[str, int] | None = None) -> dict[str, Any]:
        fallback_recipes = int((local or {}).get("recipes", 0))
        if not self.configured:
            message = (
                "Neo4j 尚未配置"
                if self.settings.configured
                else "请在 .env 中配置 NEO4J_URI、NEO4J_USERNAME、NEO4J_PASSWORD"
            )
            return {
                "configured": False,
                "connected": False,
                "fallback": True,
                "database": self.settings.database,
                "recipes": fallback_recipes,
                "nodes": 0,
                "relationships": 0,
                "message": f"{message}；当前展示本地菜谱库规模，图谱统计需启动 neo4j 服务后可用。",
            }
        try:
            self._get_driver().verify_connectivity()
            records = self._execute(
                """
                MATCH (recipe:FotileRecipe {dataset: $dataset})
                WHERE size(labels(recipe)) = 1
                OPTIONAL MATCH (recipe)-[relationship]->(target {dataset: $dataset})
                WHERE labels(target) = [$targets[type(relationship)]]
                WITH count(DISTINCT recipe) AS recipes, count(DISTINCT target) AS targets,
                     count(relationship) AS relationships
                RETURN recipes + targets AS nodes, relationships, recipes
                """,
                {"dataset": DATASET, "targets": RECIPE_TARGETS},
            )
            row = dict(records[0]) if records else {}
            return {
                "configured": True,
                "connected": True,
                "fallback": False,
                "database": self.settings.database,
                "recipes": int(row.get("recipes", 0)),
                "nodes": int(row.get("nodes", 0)),
                "relationships": int(row.get("relationships", 0)),
                "message": "Neo4j 图数据库已连接",
            }
        except Exception:  # status remains available during driver/network failures
            return {
                "configured": True,
                "connected": False,
                "fallback": True,
                "database": self.settings.database,
                "recipes": fallback_recipes,
                "nodes": 0,
                "relationships": 0,
                "message": "Neo4j 连接失败，当前展示本地菜谱库规模。",
            }

    @staticmethod
    def _recipe_row(recipe: Recipe) -> dict[str, Any]:
        ingredients = list(dict.fromkeys(
            ingredient.canonical_name for ingredient in recipe.ingredients
            if ingredient.canonical_name
        ))
        tags = [
            {
                "key": f"{DATASET}|tag|{category}|{value}",
                "name": value,
                "category": category,
            }
            for category, values in recipe.tags.items()
            for value in values
            if value
        ]
        methods = list(dict.fromkeys(method for method in recipe.cooking_methods if method))
        nutrition_roles = sorted(QualitativeNutritionEvaluator().categories(recipe))

        def named_rows(kind: str, values: list[str]) -> list[dict[str, str]]:
            return [
                {"key": f"{DATASET}|{kind}|{value}", "name": value}
                for value in dict.fromkeys(value for value in values if value)
            ]

        return {
            "key": f"{DATASET}|recipe|{recipe.recipe_id}",
            "id": recipe.recipe_id,
            "name": recipe.name,
            "ingredients": [
                {"key": f"{DATASET}|ingredient|{name}", "name": name}
                for name in ingredients
            ],
            "tags": tags,
            "methods": [
                {"key": f"{DATASET}|method|{method}", "name": method}
                for method in methods
            ],
            "meal_types": named_rows("meal-type", recipe.meal_tags),
            "tastes": named_rows("taste", recipe.taste_tags),
            "populations": named_rows("population", recipe.population_tags),
            "nutrition_roles": named_rows("nutrition-role", nutrition_roles),
            "minutes": recipe.estimated_cooking_time,
            "source_file": recipe.source_file,
            "source_row": recipe.source_row,
            "source_key": f"{DATASET}|source|{recipe.source_file}",
            "content_hash": recipe.content_hash,
        }

    @staticmethod
    def _profile_row(profile: Mapping[str, Any]) -> dict[str, Any]:
        profile_id = str(profile.get("id", ""))

        def entities(key: str, kind: str) -> list[dict[str, str]]:
            raw = profile.get(key, [])
            values = raw if isinstance(raw, list) else [raw]
            names = list(dict.fromkeys(str(value).strip() for value in values if str(value).strip()))
            return [
                {"key": f"{DATASET}|{kind}|{name}", "name": name}
                for name in names
            ]

        attributes = []
        for category in ("性别", "劳动强度", "孕周期"):
            value = profile.get(category)
            if value is not None and str(value).strip():
                text = str(value).strip()
                attributes.append({
                    "key": f"{DATASET}|profile-attribute|{category}|{text}",
                    "name": text,
                    "category": category,
                })
        metrics = []
        raw_metrics = profile.get("体检指标", {})
        if isinstance(raw_metrics, Mapping):
            for name, value in raw_metrics.items():
                if value is None or str(value).strip() == "":
                    continue
                text = str(value).strip()
                metrics.append({
                    "key": f"{DATASET}|health-metric|{name}|{text}",
                    "name": str(name),
                    "value": text,
                })
        return {
            "key": f"{DATASET}|profile|{profile_id}",
            "id": profile_id,
            "gender": profile.get("性别"),
            "age": profile.get("年龄"),
            "activity_level": profile.get("劳动强度"),
            "pregnancy_stage": profile.get("孕周期"),
            "height_cm": profile.get("身高_cm"),
            "weight_kg": profile.get("体重_kg"),
            "bmi": profile.get("BMI"),
            "statuses": entities("特殊人群", "health-status"),
            "allergens": entities("过敏食材", "allergen"),
            "goals": entities("健康需求", "health-goal"),
            "tastes": entities("口味偏好", "taste"),
            "metrics": metrics,
            "attributes": attributes,
        }

    def sync(self, batch_size: int = 100) -> dict[str, Any]:
        with self._sync_lock:
            driver = self._get_driver()
            driver.verify_connectivity()
            constraints = {
                "fotile_recipe_key": "FotileRecipe",
                "fotile_ingredient_key": "FotileIngredient",
                "fotile_tag_key": "FotileTag",
                "fotile_method_key": "FotileCookingMethod",
                "fotile_source_key": "FotileSource",
                "fotile_user_key": "FotileUser",
                "fotile_health_status_key": "FotileHealthStatus",
                "fotile_allergen_key": "FotileAllergen",
                "fotile_health_goal_key": "FotileHealthGoal",
                "fotile_taste_key": "FotileTastePreference",
                "fotile_health_metric_key": "FotileHealthMetric",
                "fotile_profile_attribute_key": "FotileProfileAttribute",
                "fotile_meal_type_key": "FotileMealType",
                "fotile_recipe_taste_key": "FotileTaste",
                "fotile_population_key": "FotilePopulation",
                "fotile_nutrition_role_key": "FotileNutritionRole",
            }
            for constraint, label in constraints.items():
                self._execute(
                    f"CREATE CONSTRAINT {constraint} IF NOT EXISTS "
                    f"FOR (node:{label}) REQUIRE node.key IS UNIQUE"
                )
            self._execute(
                """
                MATCH (node)
                WHERE node.dataset = $dataset
                  AND (node:FotileRecipe OR node:FotileIngredient OR node:FotileTag
                       OR node:FotileCookingMethod OR node:FotileSource OR node:FotileUser
                       OR node:FotileHealthStatus OR node:FotileAllergen
                       OR node:FotileHealthGoal OR node:FotileTastePreference
                       OR node:FotileHealthMetric OR node:FotileProfileAttribute
                       OR node:FotileMealType OR node:FotileTaste
                       OR node:FotilePopulation OR node:FotileNutritionRole)
                DETACH DELETE node
                """,
                {"dataset": DATASET},
            )
            query = """
                UNWIND $rows AS row
                MERGE (recipe:FotileRecipe {key: row.key})
                SET recipe.dataset = $dataset,
                    recipe.id = row.id,
                    recipe.name = row.name,
                    recipe.minutes = row.minutes,
                    recipe.source_row = row.source_row,
                    recipe.content_hash = row.content_hash
                MERGE (source:FotileSource {key: row.source_key})
                SET source.dataset = $dataset, source.name = row.source_file
                MERGE (recipe)-[sourceRel:FROM_SOURCE]->(source)
                SET sourceRel.dataset = $dataset
                FOREACH (ingredientRow IN row.ingredients |
                    MERGE (ingredient:FotileIngredient {key: ingredientRow.key})
                    SET ingredient.dataset = $dataset, ingredient.name = ingredientRow.name
                    MERGE (recipe)-[ingredientRel:USES]->(ingredient)
                    SET ingredientRel.dataset = $dataset)
                FOREACH (tagRow IN row.tags |
                    MERGE (tag:FotileTag {key: tagRow.key})
                    SET tag.dataset = $dataset, tag.name = tagRow.name, tag.category = tagRow.category
                    MERGE (recipe)-[tagRel:TAGGED_AS]->(tag)
                    SET tagRel.dataset = $dataset)
                FOREACH (methodRow IN row.methods |
                    MERGE (method:FotileCookingMethod {key: methodRow.key})
                    SET method.dataset = $dataset, method.name = methodRow.name
                    MERGE (recipe)-[methodRel:COOKED_BY]->(method)
                    SET methodRel.dataset = $dataset)
                FOREACH (mealTypeRow IN row.meal_types |
                    MERGE (mealType:FotileMealType {key: mealTypeRow.key})
                    SET mealType.dataset = $dataset, mealType.name = mealTypeRow.name
                    MERGE (recipe)-[mealRel:SUITABLE_FOR_MEAL]->(mealType)
                    SET mealRel.dataset = $dataset)
                FOREACH (tasteRow IN row.tastes |
                    MERGE (taste:FotileTaste {key: tasteRow.key})
                    SET taste.dataset = $dataset, taste.name = tasteRow.name
                    MERGE (recipe)-[tasteRel:HAS_TASTE]->(taste)
                    SET tasteRel.dataset = $dataset)
                FOREACH (populationRow IN row.populations |
                    MERGE (population:FotilePopulation {key: populationRow.key})
                    SET population.dataset = $dataset, population.name = populationRow.name
                    MERGE (recipe)-[populationRel:SUITABLE_FOR_POPULATION]->(population)
                    SET populationRel.dataset = $dataset)
                FOREACH (nutritionRow IN row.nutrition_roles |
                    MERGE (nutrition:FotileNutritionRole {key: nutritionRow.key})
                    SET nutrition.dataset = $dataset, nutrition.name = nutritionRow.name
                    MERGE (recipe)-[nutritionRel:HAS_NUTRITION_ROLE]->(nutrition)
                    SET nutritionRel.dataset = $dataset)
            """
            rows = [self._recipe_row(recipe) for recipe in self.repository.recipes]
            for start in range(0, len(rows), batch_size):
                self._execute(query, {"dataset": DATASET, "rows": rows[start:start + batch_size]})
            profile_query = """
                UNWIND $rows AS row
                MERGE (profile:FotileUser {key: row.key})
                SET profile.dataset = $dataset,
                    profile.id = row.id,
                    profile.gender = row.gender,
                    profile.age = row.age,
                    profile.activity_level = row.activity_level,
                    profile.pregnancy_stage = row.pregnancy_stage,
                    profile.height_cm = row.height_cm,
                    profile.weight_kg = row.weight_kg,
                    profile.bmi = row.bmi
                FOREACH (statusRow IN row.statuses |
                    MERGE (status:FotileHealthStatus {key: statusRow.key})
                    SET status.dataset = $dataset, status.name = statusRow.name
                    MERGE (profile)-[statusRel:HAS_STATUS]->(status)
                    SET statusRel.dataset = $dataset)
                FOREACH (allergenRow IN row.allergens |
                    MERGE (allergen:FotileAllergen {key: allergenRow.key})
                    SET allergen.dataset = $dataset, allergen.name = allergenRow.name
                    MERGE (profile)-[allergenRel:ALLERGIC_TO]->(allergen)
                    SET allergenRel.dataset = $dataset)
                FOREACH (goalRow IN row.goals |
                    MERGE (goal:FotileHealthGoal {key: goalRow.key})
                    SET goal.dataset = $dataset, goal.name = goalRow.name
                    MERGE (profile)-[goalRel:HAS_GOAL]->(goal)
                    SET goalRel.dataset = $dataset)
                FOREACH (tasteRow IN row.tastes |
                    MERGE (taste:FotileTastePreference {key: tasteRow.key})
                    SET taste.dataset = $dataset, taste.name = tasteRow.name
                    MERGE (profile)-[tasteRel:PREFERS_TASTE]->(taste)
                    SET tasteRel.dataset = $dataset)
                FOREACH (metricRow IN row.metrics |
                    MERGE (metric:FotileHealthMetric {key: metricRow.key})
                    SET metric.dataset = $dataset, metric.name = metricRow.name,
                        metric.value = metricRow.value
                    MERGE (profile)-[metricRel:HAS_METRIC]->(metric)
                    SET metricRel.dataset = $dataset)
                FOREACH (attributeRow IN row.attributes |
                    MERGE (attribute:FotileProfileAttribute {key: attributeRow.key})
                    SET attribute.dataset = $dataset, attribute.name = attributeRow.name,
                        attribute.category = attributeRow.category
                    MERGE (profile)-[attributeRel:HAS_ATTRIBUTE]->(attribute)
                    SET attributeRel.dataset = $dataset)
            """
            profile_rows = [self._profile_row(profile) for profile in self.profiles]
            for start in range(0, len(profile_rows), batch_size):
                self._execute(
                    profile_query,
                    {"dataset": DATASET, "rows": profile_rows[start:start + batch_size]},
                )
            semantic = self.sync_semantic_layer(batch_size=max(50, batch_size))
            result = self.status()
            result.update({
                "status": "synced",
                "source_recipes": len(self.repository.recipes),
                "source_users": len(self.profiles),
                "semantic_layer": semantic,
            })
            return result

    def sync_semantic_layer(self, batch_size: int = 200) -> dict[str, int]:
        """按报告第 14/15 页的 8 概念、7 关系补齐营养语义层。

        新增概念：食物种类、营养素、症状、食物图片
        新增关系：含有(CONTAINS)、分类(BELONGS_TO)、富含(RICH_IN)、
                  宜搭配(PAIR_WITH)、有图像(HAS_IMAGE)、宜用(SUITABLE_FOR_FOOD)、
                  忌用(TABOO_FOR_FOOD)、限制(RESTRICTED_FOR)
        """
        from app.ontology import lookup
        from app.ontology.foods import EFFICACIES

        for label in ("FotileFoodCategory", "FotileNutrient", "FotileSymptom", "FotileFoodImage"):
            self._execute(
                f"CREATE CONSTRAINT fotile_{label.lower()}_key IF NOT EXISTS "
                f"FOR (node:{label}) REQUIRE node.key IS UNIQUE"
            )
        self._execute(
            """
            MATCH (node)
            WHERE node.dataset = $dataset
              AND (node:FotileFoodCategory OR node:FotileNutrient
                   OR node:FotileSymptom OR node:FotileFoodImage)
            DETACH DELETE node
            """,
            {"dataset": DATASET},
        )
        # 清掉早期用错主键前缀写进来的重复食材节点（food::xxx），保持单一食材词表
        self._execute(
            """
            MATCH (node:FotileIngredient)
            WHERE node.key STARTS WITH 'food::'
            DETACH DELETE node
            """
        )

        # 食物 -> 食物种类 / 营养素
        nutrient_index: dict[str, dict[str, set[str]]] = {}
        pair_counts: dict[tuple[str, str], int] = {}
        for recipe in self.repository.recipes:
            ingredients = (recipe.ontology or {}).get("ingredients") or []
            for item in ingredients:
                info = lookup(item)
                if info is None:
                    continue
                category, rich, _nature, _effs = info
                bucket = nutrient_index.setdefault(item, {"categories": set(), "nutrients": set()})
                bucket["categories"].add(category)
                bucket["nutrients"].update(rich)
            ordered = sorted(set(ingredients))
            for index, left in enumerate(ordered):
                for right in ordered[index + 1:]:
                    key = (left, right) if left < right else (right, left)
                    pair_counts[key] = pair_counts.get(key, 0) + 1

        food_rows = [
            {
                "food_key": f"{DATASET}|ingredient|{name}",
                "name": name,
                "categories": sorted(value["categories"]),
                "nutrients": sorted(value["nutrients"]),
            }
            for name, value in nutrient_index.items()
        ]
        for start in range(0, len(food_rows), batch_size):
            self._execute(
                """
                UNWIND $rows AS row
                MERGE (food:FotileIngredient {key: row.food_key})
                SET food.dataset = $dataset, food.name = row.name
                FOREACH (categoryName IN row.categories |
                    MERGE (category:FotileFoodCategory {key: $dataset + '|food-category|' + categoryName})
                    SET category.dataset = $dataset, category.name = categoryName
                    MERGE (food)-[rel:BELONGS_TO]->(category)
                    SET rel.dataset = $dataset)
                FOREACH (nutrientName IN row.nutrients |
                    MERGE (nutrient:FotileNutrient {key: $dataset + '|nutrient|' + nutrientName})
                    SET nutrient.dataset = $dataset, nutrient.name = nutrientName
                    MERGE (food)-[rel:RICH_IN]->(nutrient)
                    SET rel.dataset = $dataset)
                """,
                {"dataset": DATASET, "rows": food_rows[start:start + batch_size]},
            )

        # 食物 -宜搭配-> 食物（同现 ≥ PAIR_MIN 次）
        pair_min = 20
        pair_rows = [
            {"left": f"{DATASET}|ingredient|{a}", "right": f"{DATASET}|ingredient|{b}", "weight": count}
            for (a, b), count in pair_counts.items() if count >= pair_min
        ]
        for start in range(0, len(pair_rows), batch_size):
            self._execute(
                """
                UNWIND $rows AS row
                MATCH (left:FotileIngredient {key: row.left})
                MATCH (right:FotileIngredient {key: row.right})
                MERGE (left)-[rel:PAIR_WITH]->(right)
                SET rel.dataset = $dataset, rel.weight = row.weight
                """,
                {"dataset": DATASET, "rows": pair_rows[start:start + batch_size]},
            )

        # 菜谱 -> 症状（宜用 / 忌用 / 限制）、菜谱 -> 食物图片
        recipe_rows = []
        for recipe in self.repository.recipes:
            ontology = recipe.ontology or {}
            ingredients = ontology.get("ingredients") or []
            restricted: list[str] = []
            efficacies = set(ontology.get("efficacies", []))
            nutrients = set(ontology.get("nutrients", []))
            taboo = set(ontology.get("taboo_symptoms", []))
            tastes = set(recipe.taste_tags)
            # 限制 = 不构成禁忌但需控量。两条口径都要求同时命中「营养信号 + 口味/主食占比」，
            # 否则只要含钠就把整本菜谱挂上高血压，限制边会失去区分度。
            if "钠" in nutrients and "低钠" not in efficacies and {"咸", "辣"} & tastes and "高血压" not in taboo:
                restricted.append("高血压")
            if "碳水化合物" in nutrients and "控糖" not in efficacies and "糖尿病" not in taboo:
                if ingredients:
                    staple = sum(1 for item in ingredients if (lookup(item) or (None,))[0] == "谷薯类")
                    if staple / len(ingredients) >= 0.34:
                        restricted.append("糖尿病")
            recipe_rows.append({
                "recipe_key": f"{DATASET}|recipe|{recipe.recipe_id}",
                "ingredients": [f"{DATASET}|ingredient|{item}" for item in ingredients],
                "suitable": ontology.get("suitable_symptoms", []),
                "taboo": ontology.get("taboo_symptoms", []),
                "restricted": sorted(set(restricted)),
                "image_key": f"{DATASET}|food-image|{recipe.recipe_id}",
                "image_alt": recipe.name,
                "has_local_image": bool(getattr(recipe, "local_image", None)),
            })

        for start in range(0, len(recipe_rows), batch_size):
            self._execute(
                """
                UNWIND $rows AS row
                MATCH (recipe:FotileRecipe {key: row.recipe_key})
                FOREACH (foodKey IN row.ingredients |
                    MERGE (food:FotileIngredient {key: foodKey})
                    MERGE (recipe)-[rel:CONTAINS]->(food)
                    SET rel.dataset = $dataset)
                FOREACH (name IN row.suitable |
                    MERGE (symptom:FotileSymptom {key: $dataset + '|symptom|' + name})
                    SET symptom.dataset = $dataset, symptom.name = name, symptom.kind = 'SUITABLE'
                    MERGE (recipe)-[rel:SUITABLE_FOR_FOOD]->(symptom)
                    SET rel.dataset = $dataset)
                FOREACH (name IN row.taboo |
                    MERGE (symptom:FotileSymptom {key: $dataset + '|symptom|' + name})
                    SET symptom.dataset = $dataset, symptom.name = name, symptom.kind = 'TABOO'
                    MERGE (recipe)-[rel:TABOO_FOR_FOOD]->(symptom)
                    SET rel.dataset = $dataset)
                FOREACH (name IN row.restricted |
                    MERGE (symptom:FotileSymptom {key: $dataset + '|symptom|' + name})
                    SET symptom.dataset = $dataset, symptom.name = name, symptom.kind = 'RESTRICTED'
                    MERGE (recipe)-[rel:RESTRICTED_FOR]->(symptom)
                    SET rel.dataset = $dataset)
                MERGE (image:FotileFoodImage {key: row.image_key})
                SET image.dataset = $dataset, image.alt = row.image_alt,
                    image.has_local = row.has_local_image
                MERGE (recipe)-[rel:HAS_IMAGE]->(image)
                SET rel.dataset = $dataset
                """,
                {"dataset": DATASET, "rows": recipe_rows[start:start + batch_size]},
            )
        return {"foods": len(food_rows), "pairs": len(pair_rows), "recipes": len(recipe_rows),
                "efficacy_terms": len(EFFICACIES)}

    def sync_recipe(self, recipe: Recipe) -> dict[str, Any]:
        """Incrementally project one approved recipe without rebuilding the graph."""
        row = self._recipe_row(recipe)
        self._execute(
            """
            MATCH (recipe:FotileRecipe {key: $key})-[relationship]->()
            DELETE relationship
            """,
            {"key": row["key"]},
        )
        self._execute(
            """
            UNWIND $rows AS row
            MERGE (recipe:FotileRecipe {key: row.key})
            SET recipe.dataset = $dataset, recipe.id = row.id, recipe.name = row.name,
                recipe.minutes = row.minutes, recipe.source_row = row.source_row,
                recipe.content_hash = row.content_hash
            MERGE (source:FotileSource {key: row.source_key})
            SET source.dataset = $dataset, source.name = row.source_file
            MERGE (recipe)-[:FROM_SOURCE {dataset: $dataset}]->(source)
            FOREACH (item IN row.ingredients |
                MERGE (target:FotileIngredient {key: item.key})
                SET target.dataset = $dataset, target.name = item.name
                MERGE (recipe)-[:USES {dataset: $dataset}]->(target))
            FOREACH (item IN row.tags |
                MERGE (target:FotileTag {key: item.key})
                SET target.dataset = $dataset, target.name = item.name, target.category = item.category
                MERGE (recipe)-[:TAGGED_AS {dataset: $dataset}]->(target))
            FOREACH (item IN row.methods |
                MERGE (target:FotileCookingMethod {key: item.key})
                SET target.dataset = $dataset, target.name = item.name
                MERGE (recipe)-[:COOKED_BY {dataset: $dataset}]->(target))
            FOREACH (item IN row.meal_types |
                MERGE (target:FotileMealType {key: item.key})
                SET target.dataset = $dataset, target.name = item.name
                MERGE (recipe)-[:SUITABLE_FOR_MEAL {dataset: $dataset}]->(target))
            FOREACH (item IN row.tastes |
                MERGE (target:FotileTaste {key: item.key})
                SET target.dataset = $dataset, target.name = item.name
                MERGE (recipe)-[:HAS_TASTE {dataset: $dataset}]->(target))
            FOREACH (item IN row.populations |
                MERGE (target:FotilePopulation {key: item.key})
                SET target.dataset = $dataset, target.name = item.name
                MERGE (recipe)-[:SUITABLE_FOR_POPULATION {dataset: $dataset}]->(target))
            FOREACH (item IN row.nutrition_roles |
                MERGE (target:FotileNutritionRole {key: item.key})
                SET target.dataset = $dataset, target.name = item.name
                MERGE (recipe)-[:HAS_NUTRITION_ROLE {dataset: $dataset}]->(target))
            """,
            {"dataset": DATASET, "rows": [row]},
        )
        return {"status": "synced", "recipe_id": recipe.recipe_id}

    def sync_profile(self, profile: Mapping[str, Any]) -> dict[str, Any]:
        """Incrementally update one profile and its outgoing health relationships."""
        row = self._profile_row(profile)
        self._execute(
            "MATCH (profile:FotileUser {key: $key})-[relationship]->() DELETE relationship",
            {"key": row["key"]},
        )
        self._execute(
            """
            UNWIND $rows AS row
            MERGE (profile:FotileUser {key: row.key})
            SET profile.dataset = $dataset, profile.id = row.id, profile.gender = row.gender,
                profile.age = row.age, profile.activity_level = row.activity_level,
                profile.pregnancy_stage = row.pregnancy_stage, profile.height_cm = row.height_cm,
                profile.weight_kg = row.weight_kg, profile.bmi = row.bmi
            FOREACH (item IN row.statuses |
                MERGE (target:FotileHealthStatus {key: item.key})
                SET target.dataset = $dataset, target.name = item.name
                MERGE (profile)-[:HAS_STATUS {dataset: $dataset}]->(target))
            FOREACH (item IN row.allergens |
                MERGE (target:FotileAllergen {key: item.key})
                SET target.dataset = $dataset, target.name = item.name
                MERGE (profile)-[:ALLERGIC_TO {dataset: $dataset}]->(target))
            FOREACH (item IN row.goals |
                MERGE (target:FotileHealthGoal {key: item.key})
                SET target.dataset = $dataset, target.name = item.name
                MERGE (profile)-[:HAS_GOAL {dataset: $dataset}]->(target))
            FOREACH (item IN row.tastes |
                MERGE (target:FotileTastePreference {key: item.key})
                SET target.dataset = $dataset, target.name = item.name
                MERGE (profile)-[:PREFERS_TASTE {dataset: $dataset}]->(target))
            FOREACH (item IN row.metrics |
                MERGE (target:FotileHealthMetric {key: item.key})
                SET target.dataset = $dataset, target.name = item.name, target.value = item.value
                MERGE (profile)-[:HAS_METRIC {dataset: $dataset}]->(target))
            FOREACH (item IN row.attributes |
                MERGE (target:FotileProfileAttribute {key: item.key})
                SET target.dataset = $dataset, target.name = item.name, target.category = item.category
                MERGE (profile)-[:HAS_ATTRIBUTE {dataset: $dataset}]->(target))
            """,
            {"dataset": DATASET, "rows": [row]},
        )
        return {"status": "synced", "profile_id": str(profile.get("id", ""))}

    @staticmethod
    def _fair_relation_records(
        records: list[Any], recipe_ids: list[str], edge_limit: int,
    ) -> list[Any]:
        """Round-robin edges so a verbose recipe cannot starve later recipes."""
        relation_order = tuple(RECIPE_TARGETS)
        buckets: dict[str, list[Any]] = {recipe_id: [] for recipe_id in recipe_ids}
        for record in records:
            values = dict(record)
            recipe_id = str(values.get("recipeId", ""))
            expected_label = RECIPE_TARGETS.get(values.get("relationshipType"))
            if recipe_id in buckets and expected_label and values.get("targetLabel") == expected_label:
                buckets[recipe_id].append(record)
        for recipe_id, bucket in buckets.items():
            typed: dict[str, list[Any]] = {kind: [] for kind in relation_order}
            for record in bucket:
                kind = str(dict(record).get("relationshipType", ""))
                if kind in typed:
                    typed[kind].append(record)
            for group in typed.values():
                group.sort(key=lambda record: str(dict(record).get("target", {}).get("name", "")))
            interleaved: list[Any] = []
            while any(typed.values()):
                for kind in relation_order:
                    if typed[kind]:
                        interleaved.append(typed[kind].pop(0))
            buckets[recipe_id] = interleaved
        budget = max(min(max(1, edge_limit), 170), len(recipe_ids))
        selected: list[Any] = []
        while len(selected) < budget:
            progressed = False
            for recipe_id in recipe_ids:
                if buckets[recipe_id] and len(selected) < budget:
                    selected.append(buckets[recipe_id].pop(0))
                    progressed = True
            if not progressed:
                break
        return selected

    def graph(self, query: str = "", recipe_limit: int = 12, edge_limit: int = 88) -> dict[str, Any]:
        status = self.status()
        if not status["connected"]:
            raise KnowledgeGraphUnavailable(status["message"])
        if status["recipes"] == 0:
            return {"nodes": [], "edges": [], "summary": status, "query": query}
        recipe_records = self._execute(
            """
            MATCH (recipe:FotileRecipe {dataset: $dataset})
            WHERE size(labels(recipe)) = 1
            OPTIONAL MATCH (recipe)-[relationship]->(entity {dataset: $dataset})
            WHERE labels(entity) = [$targets[type(relationship)]]
            WITH recipe,
                 collect(DISTINCT CASE WHEN entity:FotileIngredient THEN entity.name ELSE NULL END) AS ingredientNames,
                 collect(entity.name) AS relatedNames
            WHERE $query = ""
               OR toLower(recipe.name) CONTAINS toLower($query)
               OR any(name IN ingredientNames WHERE toLower(name) CONTAINS toLower($query))
               OR any(name IN relatedNames WHERE name IS NOT NULL AND toLower(name) CONTAINS toLower($query))
            RETURN recipe { .id, .name, .minutes, .source_row } AS recipe, ingredientNames
            ORDER BY recipe.source_row, recipe.name
            LIMIT $recipeLimit
            """,
            {
                "dataset": DATASET,
                "targets": RECIPE_SEARCH_TARGETS,
                "query": query.strip(),
                "recipeLimit": max(1, min(recipe_limit, 30)),
            },
        )
        nodes: dict[str, dict[str, Any]] = {}
        recipe_ids: list[str] = []
        for record in recipe_records:
            values = dict(record)
            recipe = dict(values["recipe"])
            recipe_id = str(recipe["id"])
            node_id = f"recipe:{recipe_id}"
            recipe_ids.append(recipe_id)
            nodes[node_id] = {
                "id": node_id,
                "label": str(recipe.get("name", "未命名菜谱")),
                "type": "recipe",
                "properties": {
                    "recipe_id": recipe_id,
                    "estimated_minutes": recipe.get("minutes"),
                    "source_row": recipe.get("source_row"),
                    "ingredients": values.get("ingredientNames", []),
                },
            }
        if not recipe_ids:
            return {"nodes": [], "edges": [], "summary": status, "query": query}
        relation_records = self._execute(
            """
            MATCH (recipe:FotileRecipe {dataset: $dataset})-[relationship]->(target {dataset: $dataset})
            WHERE size(labels(recipe)) = 1 AND recipe.id IN $recipeIds
              AND labels(target) = [$targets[type(relationship)]]
            RETURN recipe.id AS recipeId, type(relationship) AS relationshipType,
                   labels(target)[0] AS targetLabel, target { .key, .name, .category } AS target
            ORDER BY recipe.source_row, relationshipType, target.name
            """,
            {
                "dataset": DATASET,
                "targets": RECIPE_TARGETS,
                "recipeIds": recipe_ids,
            },
        )
        relation_records = self._fair_relation_records(relation_records, recipe_ids, edge_limit)
        edges: list[dict[str, Any]] = []
        for index, record in enumerate(relation_records):
            values = dict(record)
            relationship_type = str(values["relationshipType"])
            target_label = str(values["targetLabel"])
            target = dict(values["target"])
            target_key = str(target["key"])
            target_id = f"entity:{target_key}"
            target_type = NODE_LABELS[target_label]
            properties = {
                key: target[key] for key in ("name", "category") if target.get(key) is not None
            }
            nodes.setdefault(target_id, {
                "id": target_id,
                "label": str(target.get("name", target_type)),
                "type": target_type,
                "properties": properties,
            })
            edges.append({
                "id": f"edge:{index}:{values['recipeId']}:{target_key}",
                "source": f"recipe:{values['recipeId']}",
                "target": target_id,
                "type": relationship_type,
                "label": RELATION_LABELS.get(relationship_type, relationship_type),
            })
        return {
            "nodes": list(nodes.values()),
            "edges": edges,
            "summary": {
                **status,
                "visible_recipes": len(recipe_ids),
                "visible_nodes": len(nodes),
                "visible_relationships": len(edges),
            },
            "query": query,
        }

    @staticmethod
    def _fair_profile_relation_records(
        records: list[Any], profile_ids: list[str], edge_limit: int,
    ) -> list[Any]:
        """Keep every visible profile connected before adding its remaining relations."""
        relation_order = (
            "HAS_STATUS", "ALLERGIC_TO", "HAS_GOAL", "PREFERS_TASTE",
            "HAS_METRIC", "HAS_ATTRIBUTE",
        )
        buckets: dict[str, list[Any]] = {profile_id: [] for profile_id in profile_ids}
        for record in records:
            values = dict(record)
            profile_id = str(values.get("profileId", ""))
            if profile_id in buckets:
                buckets[profile_id].append(record)
        for profile_id, bucket in buckets.items():
            typed: dict[str, list[Any]] = {kind: [] for kind in relation_order}
            for record in bucket:
                kind = str(dict(record).get("relationshipType", ""))
                if kind in typed:
                    typed[kind].append(record)
            for group in typed.values():
                group.sort(key=lambda record: str(dict(record).get("target", {}).get("name", "")))
            interleaved: list[Any] = []
            while any(typed.values()):
                for kind in relation_order:
                    if typed[kind]:
                        interleaved.append(typed[kind].pop(0))
            buckets[profile_id] = interleaved
        budget = max(min(max(1, edge_limit), 180), len(profile_ids))
        selected: list[Any] = []
        while len(selected) < budget:
            progressed = False
            for profile_id in profile_ids:
                if buckets[profile_id] and len(selected) < budget:
                    selected.append(buckets[profile_id].pop(0))
                    progressed = True
            if not progressed:
                break
        return selected

    def profile_graph(
        self, query: str = "", profile_limit: int = 12, edge_limit: int = 96,
    ) -> dict[str, Any]:
        status = self.status()
        if not status["connected"]:
            raise KnowledgeGraphUnavailable(status["message"])
        normalized_query = query.strip()
        profile_id_only = normalized_query.startswith("用户")
        if normalized_query.startswith("用户"):
            normalized_query = normalized_query.removeprefix("用户").strip()
        profile_records = self._execute(
            """
            MATCH (profile:FotileUser {dataset: $dataset})
            OPTIONAL MATCH (profile)-[]->(entity)
            WITH profile, collect(
                toLower(coalesce(toString(entity.name), "") + " " +
                        coalesce(toString(entity.value), "") + " " +
                        coalesce(toString(entity.category), ""))
            ) AS entityTerms
            WHERE ($profileIdOnly AND profile.id = $query)
               OR (NOT $profileIdOnly AND (
                    $query = ""
                    OR toLower(profile.id) CONTAINS toLower($query)
                    OR toLower(coalesce(profile.gender, "")) CONTAINS toLower($query)
                    OR any(term IN entityTerms WHERE term CONTAINS toLower($query))
               ))
            RETURN properties(profile) AS profile, entityTerms
            ORDER BY toInteger(profile.id)
            LIMIT $profileLimit
            """,
            {
                "dataset": DATASET,
                "query": normalized_query,
                "profileIdOnly": profile_id_only,
                "profileLimit": max(1, min(profile_limit, 24)),
            },
        )
        nodes: dict[str, dict[str, Any]] = {}
        profile_ids: list[str] = []
        for record in profile_records:
            profile = dict(dict(record)["profile"])
            profile_id = str(profile["id"])
            node_id = f"profile:{profile_id}"
            profile_ids.append(profile_id)
            nodes[node_id] = {
                "id": node_id,
                "label": f"用户 {profile_id}",
                "type": "profile",
                "properties": {
                    "profile_id": profile_id,
                    "gender": profile.get("gender"),
                    "age": profile.get("age"),
                    "bmi": profile.get("bmi"),
                    "height_cm": profile.get("height_cm"),
                    "weight_kg": profile.get("weight_kg"),
                    "activity_level": profile.get("activity_level"),
                    "pregnancy_stage": profile.get("pregnancy_stage"),
                },
            }
        if not profile_ids:
            return {"nodes": [], "edges": [], "summary": status, "query": query}
        relation_records = self._execute(
            """
            MATCH (profile:FotileUser {dataset: $dataset})-[relationship]->(target)
            WHERE profile.id IN $profileIds
              AND type(relationship) IN [
                "HAS_STATUS", "ALLERGIC_TO", "HAS_GOAL", "PREFERS_TASTE",
                "HAS_METRIC", "HAS_ATTRIBUTE"
              ]
            RETURN profile.id AS profileId, type(relationship) AS relationshipType,
                   labels(target)[0] AS targetLabel, properties(target) AS target
            ORDER BY toInteger(profile.id), relationshipType, target.name
            """,
            {"dataset": DATASET, "profileIds": profile_ids},
        )
        relation_records = self._fair_profile_relation_records(
            relation_records, profile_ids, edge_limit,
        )
        edges: list[dict[str, Any]] = []
        for index, record in enumerate(relation_records):
            values = dict(record)
            target = dict(values["target"])
            target_key = str(target["key"])
            target_id = f"entity:{target_key}"
            target_type = NODE_LABELS.get(str(values["targetLabel"]), "entity")
            nodes.setdefault(target_id, {
                "id": target_id,
                "label": str(target.get("name", target_type)),
                "type": target_type,
                "properties": {
                    key: value for key, value in target.items()
                    if key not in {"key", "dataset"}
                },
            })
            relationship_type = str(values["relationshipType"])
            edges.append({
                "id": f"profile-edge:{index}:{values['profileId']}:{target_key}",
                "source": f"profile:{values['profileId']}",
                "target": target_id,
                "type": relationship_type,
                "label": RELATION_LABELS.get(relationship_type, relationship_type),
            })
        return {
            "nodes": list(nodes.values()),
            "edges": edges,
            "summary": {
                **status,
                "visible_profiles": len(profile_ids),
                "visible_nodes": len(nodes),
                "visible_relationships": len(edges),
            },
            "query": query,
        }
