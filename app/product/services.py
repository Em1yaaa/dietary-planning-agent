from __future__ import annotations
import os

import base64
import csv
import hashlib
import html
import io
import json
from collections import Counter
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, ClassVar

from app.conversation import ConversationState
from app.conversation.dish_groups import dish_family_key
from app.conversation.intent import ConversationIntentParser
from app.conversation.nutrition import QualitativeNutritionEvaluator, is_primary_staple
from app.conversation.patch import ConversationStatePatcher
from app.conversation.validation import CurrentMenuValidator, FinalConstraintValidator
from app.core import IngredientNormalizer, Recipe, RecipeDataAdapter, RecipeRepository
from app.planner.dish_profile import DishProfileBook
from app.planner.composer import _protein_family
from app.product.store import ProductStore
from app.recommendation import RecommendationEligibilityPolicy, SingleMealRecommendationService


class RecipeImageService:
    """Use an editor's override, then the asset matched to this exact recipe record."""

    @staticmethod
    @lru_cache(maxsize=1)
    def catalog() -> dict[str, dict[str, Any]]:
        path = Path(__file__).with_name("recipe_images.json")
        return json.loads(path.read_text(encoding="utf-8"))

    placeholder = "/assets/images/recipes/recipe-placeholder.svg"

    palettes: ClassVar[tuple[tuple[tuple[str, ...], tuple[str, str, str, str]], ...]] = (
        (("鱼", "虾", "蟹", "贝", "鱿鱼", "海鲜", "蛤", "鲍"), ("#153f46", "#2f7375", "#9dc5b9", "#ef9a73")),
        (("牛", "羊", "猪", "排骨", "五花肉", "肉", "鸡", "鸭", "鹅"), ("#4a2b20", "#8d4f34", "#e1ad68", "#8aa467")),
        (("面", "饭", "粥", "饺", "包", "馒头", "饼", "粉", "米"), ("#57401f", "#a87632", "#edcf8c", "#6d8c72")),
        (("汤", "羹", "炖", "煲"), ("#273f39", "#587a67", "#d7bd83", "#a86743")),
        (("蛋糕", "甜", "冰淇淋", "布丁", "奶昔", "果汁", "茶", "饮"), ("#52343b", "#9e6570", "#efc5a8", "#8ba79c")),
        (("菜", "瓜", "豆", "茄", "笋", "菌", "菇", "藕", "萝卜", "菠菜", "白菜"), ("#1d4737", "#3f7c57", "#a8c779", "#d8a65d")),
    )
    default_palette: ClassVar[tuple[str, str, str, str]] = ("#243b34", "#50715f", "#d6ad68", "#a45f3e")

    @classmethod
    def _palette(cls, text: str) -> tuple[str, str, str, str]:
        for terms, palette in cls.palettes:
            if any(term in text for term in terms):
                return palette
        return cls.default_palette

    @staticmethod
    def _short(value: str, maximum: int) -> str:
        value = value.strip()
        return value if len(value) <= maximum else f"{value[:maximum - 1]}…"

    @classmethod
    @lru_cache(maxsize=4096)
    def _generated_cover(
        cls,
        recipe_id: str,
        name: str,
        ingredients: tuple[str, ...],
        methods: tuple[str, ...],
        minutes: int,
    ) -> str:
        identity = f"{recipe_id}|{name}".encode()
        digest = hashlib.sha256(identity).hexdigest()
        background, middle, food, accent = cls._palette(" ".join((name, *ingredients, *methods)))
        gradient_id = f"dish-{digest[:10]}"
        speckle_x = 410 + int(digest[10:12], 16) % 36
        speckle_y = 120 + int(digest[12:14], 16) % 28
        title_size = 45 if len(name) <= 7 else 38 if len(name) <= 10 else 31
        title_lines = [name] if len(name) <= 10 else [name[:10], cls._short(name[10:], 10)]
        title_markup = "".join(
            f'<text x="46" y="{174 + index * 48}" fill="#fffaf1" '
            f'font-size="{title_size}" font-weight="700">{html.escape(line)}</text>'
            for index, line in enumerate(title_lines)
        )
        ingredient_text = cls._short(" · ".join(ingredients[:3]) or "真实菜谱食材", 26)
        method_text = cls._short(" / ".join(methods[:2]) or "家常做法", 12)
        svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="640" height="420" viewBox="0 0 640 420">
<title>{html.escape(name)}菜品专属封面</title><metadata>recipe:{html.escape(recipe_id)}</metadata>
<defs><linearGradient id="{gradient_id}" x1="0" y1="0" x2="1" y2="1"><stop stop-color="{background}"/><stop offset="1" stop-color="{middle}"/></linearGradient><filter id="shadow"><feDropShadow dx="0" dy="12" stdDeviation="13" flood-opacity=".25"/></filter></defs>
<rect width="640" height="420" rx="30" fill="url(#{gradient_id})"/>
<circle cx="570" cy="-4" r="180" fill="#fff" opacity=".035"/><circle cx="572" cy="-4" r="124" fill="none" stroke="#fff" stroke-opacity=".09"/>
<path d="M0 344C118 313 226 379 358 346S535 299 640 328V420H0Z" fill="#151a17" opacity=".18"/>
<g transform="translate(382 74)" filter="url(#shadow)"><ellipse cx="105" cy="125" rx="126" ry="121" fill="#f8ecdb"/><ellipse cx="105" cy="125" rx="104" ry="99" fill="{food}"/>
<path d="M42 135c30-50 66-62 126-49-8 61-45 91-103 91-18-5-27-19-23-42Z" fill="{accent}" opacity=".88"/>
<path d="M72 84c29 4 54 20 72 49-27 22-57 29-91 17 0-27 6-49 19-66Z" fill="{middle}" opacity=".9"/>
<circle cx="{speckle_x - 382}" cy="{speckle_y - 74}" r="17" fill="#f8df92"/><circle cx="139" cy="164" r="12" fill="#f8f2dc" opacity=".86"/>
<path d="M71 48c-14-18 8-25-2-43M111 38c-12-18 9-24 2-39M151 49c-10-15 8-22 4-37" fill="none" stroke="#fff" stroke-width="5" stroke-linecap="round" opacity=".42"/></g>
<rect x="46" y="46" width="124" height="34" rx="17" fill="#fff" opacity=".13"/><text x="108" y="68" text-anchor="middle" fill="#fffaf1" font-size="15" font-weight="600">{html.escape(method_text)}</text>
{title_markup}
<text x="47" y="{294 if len(title_lines) == 1 else 316}" fill="#fff" fill-opacity=".68" font-size="17">{html.escape(ingredient_text)}</text>
<g transform="translate(47 350)"><circle cx="7" cy="7" r="7" fill="{accent}"/><text x="25" y="13" fill="#fff" fill-opacity=".8" font-size="15">预计 {max(1, minutes)} 分钟 · 方太菜谱库</text></g>
</svg>'''
        encoded = base64.b64encode(svg.encode()).decode("ascii")
        return f"data:image/svg+xml;base64,{encoded}"

    def resolve(self, recipe: Recipe, extension: dict[str, Any] | None = None) -> dict[str, Any]:
        extension = extension or {}
        if extension.get("local_image"):
            return {"url": extension["local_image"], "source": extension.get("image_source") or "管理员上传"}
        if extension.get("image_url"):
            return {"url": extension["image_url"], "source": extension.get("image_source") or "已审核外部图片"}
        asset = self.catalog().get(recipe.recipe_id)
        if asset and asset["name"] == recipe.name:
            prefix = os.getenv("RECIPE_IMAGE_PREFIX", "/assets/images/recipes/")
            if not prefix.endswith("/"):
                prefix += "/"
            return {
                "url": prefix + asset["file"],
                "thumbnail_url": prefix + asset.get("thumb", asset["file"]),
                "source": asset["provider"],
                "source_url": asset.get("page"),
                "author": asset.get("author"),
                "kind": asset["kind"],
            }
        return {
            "url": self._generated_cover(
                recipe.recipe_id,
                recipe.name,
                tuple(ingredient.canonical_name for ingredient in recipe.ingredients[:4]),
                tuple(recipe.cooking_methods[:2]),
                recipe.estimated_cooking_time,
            ),
            "source": "菜谱专属本地封面",
            "kind": "cover",
        }


class IngredientReadinessService:
    pantry_terms: ClassVar[set[str]] = {
        "水", "纯净水", "油", "食用油", "植物油", "盐", "糖", "白糖", "冰糖", "淀粉", "生粉",
        "生抽", "老抽", "酱油", "料酒", "醋", "胡椒粉", "鸡精", "味精", "葱", "姜", "蒜",
    }

    @staticmethod
    def _matches(required: str, available: str) -> bool:
        return required == available or required in available or available in required

    def required_ingredients(self, recipe: Recipe) -> list[str]:
        values: list[str] = []
        for ingredient in recipe.ingredients:
            name = ingredient.canonical_name.strip()
            if not name or name in self.pantry_terms or name in values:
                continue
            values.append(name)
        return values[:12]

    def calculate(self, recipe: Recipe, fridge_items: list[dict[str, Any]]) -> dict[str, Any]:
        required = self.required_ingredients(recipe)
        available_inventory = [
            IngredientNormalizer.normalize(str(item.get("normalized_ingredient") or item.get("ingredient_name") or ""))
            for item in fridge_items
        ]
        available = [name for name in required if any(self._matches(name, item) for item in available_inventory)]
        missing = [name for name in required if name not in available]
        ratio = len(available) / len(required) if required else 1.0
        return {
            "required_ingredients": required,
            "available_ingredients": available,
            "missing_ingredients": missing,
            "completion_ratio": round(ratio, 4),
            "summary": f"已有 {len(available)} / {len(required)} 种主要食材" if required else "主要食材已齐全",
        }


class RecipePresenter:
    difficulty_labels = ((15, "简单"), (35, "适中"), (10_000, "稍有挑战"))

    def __init__(self, repository: RecipeRepository, store: ProductStore) -> None:
        self.repository = repository
        self.store = store
        self.images = RecipeImageService()
        self.readiness = IngredientReadinessService()
        self.nutrition = QualitativeNutritionEvaluator()

    def present(self, recipe: Recipe, profile: dict[str, Any] | None = None,
                fridge_items: list[dict[str, Any]] | None = None,
                base: dict[str, Any] | None = None) -> dict[str, Any]:
        extension = self.store.recipe_extension(recipe.recipe_id)
        item = dict(base or {})
        item.update({
            "recipe_id": recipe.recipe_id,
            "name": recipe.name,
            "description": extension.get("description") or self._description(recipe),
            "image": self.images.resolve(recipe, extension),
            "ingredients": [ingredient.canonical_name for ingredient in recipe.ingredients],
            "ingredients_raw": recipe.ingredients_raw,
            "steps": recipe.steps,
            "steps_raw": recipe.steps_raw,
            "estimated_minutes": extension.get("total_time") or recipe.estimated_cooking_time,
            "difficulty": extension.get("difficulty") or next(
                label for maximum, label in self.difficulty_labels if recipe.estimated_cooking_time <= maximum
            ),
            "cooking_methods": extension.get("cooking_methods") or recipe.cooking_methods,
            "taste_tags": [*recipe.taste_tags],
            "meal_types": extension.get("meal_types") or recipe.meal_tags,
            "health_tags": extension.get("health_tags") or recipe.health_tags,
            "nutrition_roles": extension.get("nutrition_roles") or sorted(self.nutrition.categories(recipe)),
            "suitable_populations": extension.get("suitable_populations") or recipe.population_tags,
            "unsuitable_populations": extension.get("unsuitable_populations") or [],
            "allergen_tags": extension.get("allergen_tags") or [],
            "cuisine": extension.get("cuisine"),
            "servings": extension.get("servings"),
            "prep_time": extension.get("prep_time"),
            "cooking_time": extension.get("cooking_time"),
            "spiciness": extension.get("spiciness"),
            "sweetness": extension.get("sweetness"),
            "saltiness": extension.get("saltiness"),
            "texture": extension.get("texture"),
            "season": extension.get("season"),
            "scene": extension.get("scene"),
            "portable": extension.get("portable"),
            "family_friendly": extension.get("family_friendly"),
            "recommendation_tags": extension.get("recommendation_tags") or [],
            "source": {
                "name": extension.get("source") or recipe.source_file,
                "url": extension.get("source_url"),
                "type": extension.get("source_type") or "ORIGINAL_CSV",
                "source_row": recipe.source_row,
                "confidence": extension.get("confidence"),
            },
            "recommendation_reason": self._reason(recipe, profile or {}),
            "active": extension.get("active", True),
            "review_status": extension.get("review_status", "APPROVED"),
        })
        item["ingredient_readiness"] = self.readiness.calculate(recipe, fridge_items or [])
        return item

    @staticmethod
    def _description(recipe: Recipe) -> str:
        method = "、".join(recipe.cooking_methods[:2]) or "家常做法"
        taste = "、".join(recipe.taste_tags[:2]) or "自然口味"
        return f"以真实菜谱为依据的{method}菜品，整体呈现{taste}风味。"

    @staticmethod
    def _reason(recipe: Recipe, profile: dict[str, Any]) -> str:
        goals = [str(value) for value in profile.get("健康需求", [])]
        matches = [goal for goal in goals if goal in recipe.health_tags]
        if matches:
            return f"与当前“{'、'.join(matches[:2])}”目标相符，并已通过忌口与过敏检查。"
        return "已核对菜谱来源及档案中的忌口和过敏食材。"


class MultiDayPlanner:
    """Generate a whole plan from three candidate pools rather than N independent meal calls."""

    meal_types = ("早餐", "午餐", "晚餐")
    # 一餐的候选池里只能有"端得上桌的菜"。检索会按语义把饮品、甜品、烘焙点心
    # 一并召回（“家常清淡”命中果蔬汁、银耳盅很自然），但把它们排进三餐，
    # 三天计划就会出现“人参茶＋龟苓膏”这种一餐，用户看到的第一眼就不可信。
    NON_DISH_COURSES: ClassVar[frozenset[str]] = frozenset(
        {"DESSERT", "BEVERAGE", "PASTRY", "OTHER"}
    )
    # 单餐池子的下限。一次检索只回 48 条，三天九餐分下来蔬菜必然见底，
    # 于是从全库按"餐次适配 + 是正经菜"补齐，保证每天都有菜可排。
    POOL_FLOOR = 64

    def __init__(self, repository: RecipeRepository, recommender: SingleMealRecommendationService,
                 presenter: RecipePresenter) -> None:
        self.repository = repository
        self.recommender = recommender
        self.presenter = presenter
        self.nutrition = QualitativeNutritionEvaluator()
        self.book = DishProfileBook.from_repository(repository)
        self.menu_validator = CurrentMenuValidator(recommender)

    def annotate_meals(self, meals: list[dict[str, Any]], query: str) -> None:
        pending = [meal for meal in meals if any("matched_requirements" not in dish for dish in meal["menu"])]
        if not pending:
            return
        intent = ConversationIntentParser(self.menu_validator.ontology).parse(query, [], False)
        state = ConversationState("plan")
        ConversationStatePatcher().apply(state, intent, 1)
        state.excluded_categories.update(intent.exclude_categories)
        final = FinalConstraintValidator(self.menu_validator)
        for meal in pending:
            state.meal_type = meal["meal_type"]
            dishes = [(dish, self.repository.get(dish["recipe_id"])) for dish in meal["menu"]]
            validation = final.validate([recipe for _, recipe in dishes if recipe], {}, state)
            for dish, recipe in dishes:
                if recipe and "matched_requirements" not in dish:
                    dish["matched_requirements"] = self.menu_validator.matched_requirements(recipe, state, validation)

    def _is_servable(self, recipe: Recipe, meal_type: str,
                     exclude_terms: list[str] | None = None,
                     exclude_tags: list[str] | None = None) -> bool:
        if not RecommendationEligibilityPolicy.is_recommendable(recipe):
            return False
        if self.book.of(recipe).course in self.NON_DISH_COURSES:
            return False
        # 素菜的门槛放低一档：早饭配一碟拌菜很常见，
        # 卡在 0.45 会让早餐只剩"菠菜汁馒头"这种颜色蔬菜。
        floor = .30 if self.book.of(recipe).course in {"VEG_SIDE", "COLD"} else .45
        if self.book.fit(recipe, meal_type) < floor:
            return False
        name = recipe.name
        if any(term and term in name for term in (exclude_terms or [])):
            return False
        if exclude_tags and (set(exclude_tags) & set(recipe.taste_tags)
                             or set(exclude_tags) & set(recipe.meal_tags)):
            return False
        return True

    def _meal_pool(self, meal_type: str, recalled: list[Recipe],
                   exclude_terms: list[str] | None = None,
                   exclude_tags: list[str] | None = None,
                   days: int = 3) -> list[Recipe]:
        ranked = [recipe for recipe in recalled
                  if self._is_servable(recipe, meal_type, exclude_terms, exclude_tags)]
        seen = {recipe.recipe_id for recipe in ranked}
        if len(ranked) < self.POOL_FLOOR:
            extra = [recipe for recipe in self.repository.recipes
                     if recipe.recipe_id not in seen
                     and self._is_servable(recipe, meal_type, exclude_terms, exclude_tags)]
            # 补齐时先看餐次契合度，再看耗时——早上不该排一道炖两小时的菜。
            extra.sort(key=lambda recipe: (-self.book.fit(recipe, meal_type),
                                           recipe.estimated_cooking_time or 999,
                                           recipe.recipe_id))
            for recipe in extra[:self.POOL_FLOOR - len(ranked)]:
                ranked.append(recipe)
                seen.add(recipe.recipe_id)
        return self._ensure_role_floor(ranked, seen, meal_type, exclude_terms, exclude_tags, days)

    def _ensure_role_floor(self, pool: list[Recipe], seen: set[str], meal_type: str,
                           exclude_terms: list[str] | None,
                           exclude_tags: list[str] | None, days: int = 3) -> list[Recipe]:
        """主食/蛋白/蔬菜各留一个保底量。

        按餐次契合度补池时，主食很容易被挤出前 64 名；排到第五天就会出现
        "番茄牛腩＋烤金菇牛肉卷＋糖醋藕带"这种一桌没有饭的晚饭。
        """
        # 保底量按天数走：一周 21 餐，若只留 10 道主食，第四天就没饭可配了。
        floors = {"STAPLE": min(40, 6 + days * 3), "PROTEIN": min(40, 6 + days * 2),
                  "VEGETABLE": min(40, 6 + days * 2)}
        counts = {role: 0 for role in floors}
        for recipe in pool:
            for role in floors:
                if role in self.nutrition.categories(recipe):
                    counts[role] += 1
        short = {role: floor - counts[role] for role, floor in floors.items() if counts[role] < floor}
        if not short:
            return pool
        extra = [recipe for recipe in self.repository.recipes
                 if recipe.recipe_id not in seen
                 and self._is_servable(recipe, meal_type, exclude_terms, exclude_tags)]
        extra.sort(key=lambda recipe: (-self.book.fit(recipe, meal_type),
                                       recipe.estimated_cooking_time or 999,
                                       recipe.recipe_id))
        for recipe in extra:
            categories = self.nutrition.categories(recipe)
            if not any(role in categories for role in short):
                continue
            pool.append(recipe)
            seen.add(recipe.recipe_id)
            for role in list(short):
                if role in categories:
                    short[role] -= 1
                    if short[role] <= 0:
                        short.pop(role)
            if not short:
                break
        return pool

    def generate(self, profile: dict[str, Any], fridge_items: list[dict[str, Any]], query: str,
                 days: int, start: date,
                 exclude_terms: list[str] | None = None,
                 exclude_tags: list[str] | None = None) -> dict[str, Any]:
        if days not in {1, 3, 7}:
            raise ValueError("规划天数仅支持 1、3 或 7 天")
        pools: dict[str, list[Recipe]] = {}
        filter_summary = {"terms": list(exclude_terms or []), "tags": list(exclude_tags or []),
                          "candidates_before": 0, "candidates_after": 0, "removed": 0, "applied": False}
        # Three batched retrievals cover every day. We deliberately do not invoke the single-meal
        # pipeline 9 or 21 times, keeping latency and cross-meal decisions under one planner.
        for meal_type in self.meal_types:
            result = self.recommender.recommend(
                profile, " ".join(filter(None, [query, meal_type])), meal_type=meal_type, dish_count=72,
                exclude_terms=exclude_terms, exclude_tags=exclude_tags,
            )
            detail = result.get("scenario_filter") or {}
            filter_summary["candidates_before"] += int(detail.get("candidates_before", 0) or 0)
            filter_summary["candidates_after"] += int(detail.get("candidates_after", 0) or 0)
            recipes = [self.repository.get(item["recipe_id"]) for item in result["menu"]]
            pools[meal_type] = self._meal_pool(
                meal_type, [recipe for recipe in recipes if recipe is not None],
                exclude_terms, exclude_tags, days,
            )
        filter_summary["removed"] = filter_summary["candidates_before"] - filter_summary["candidates_after"]
        filter_summary["applied"] = filter_summary["removed"] > 0

        used: set[str] = set()
        ingredient_frequency: Counter[str] = Counter()
        method_frequency: Counter[str] = Counter()
        protein_frequency: Counter[str] = Counter()
        meals: list[dict[str, Any]] = []
        for day_index in range(days):
            meal_date = start + timedelta(days=day_index)
            for meal_type in self.meal_types:
                candidates = self._rank(
                    pools[meal_type], used, ingredient_frequency, method_frequency,
                    protein_frequency, fridge_items, day_index,
                )
                fresh_candidates = [recipe for recipe in candidates if recipe.recipe_id not in used]
                selection_pool = fresh_candidates if len(fresh_candidates) >= 3 else candidates
                selected = self.nutrition.select_balanced(selection_pool, 3)
                if len(selected) < 3:
                    fallback = [recipe for recipe in pools[meal_type] if recipe not in selected]
                    selected.extend(fallback[:3 - len(selected)])
                selected = self._repair_grain_heavy_meal(selected, selection_pool, meal_type)
                for recipe in selected:
                    used.add(recipe.recipe_id)
                    ingredient_frequency.update(self._core_ingredients(recipe))
                    method_frequency.update(recipe.cooking_methods)
                    protein_frequency.update(self._protein_groups(recipe))
                assessment = self.nutrition.evaluate(selected, set(map(str, profile.get("健康需求", []))))
                intake = self.recommender.nutrition.calculate(selected, [profile], meal_type)
                menu = [self.presenter.present(
                    recipe, profile, fridge_items,
                    self.recommender._menu_item(recipe, profile, query, list(map(str, profile.get("过敏食材", []))), [], []),
                ) for recipe in selected]
                meals.append({
                    "date": meal_date.isoformat(), "meal_type": meal_type,
                    "recipe_ids": [recipe.recipe_id for recipe in selected], "menu": menu,
                    "nutrition": {**assessment, "intake_plan": intake,
                                  "quantitative_available": intake["quantitative_available"],
                                  "numeric_nutrition": intake["participants"][0]["known_intake"]
                                  if intake["quantitative_available"] else None},
                })
        self.annotate_meals(meals, query)
        daily = []
        for day_index in range(days):
            day = (start + timedelta(days=day_index)).isoformat()
            day_recipes = [self.repository.get(recipe_id) for meal in meals if meal["date"] == day
                           for recipe_id in meal["recipe_ids"]]
            valid = [recipe for recipe in day_recipes if recipe is not None]
            daily.append({"date": day, **self.nutrition.evaluate(valid), "numeric_nutrition": None})
        all_recipes = [self.repository.get(recipe_id) for meal in meals for recipe_id in meal["recipe_ids"]]
        multi = self.nutrition.evaluate([recipe for recipe in all_recipes if recipe is not None])
        return {
            "days": days,
            "start_date": start.isoformat(),
            "meals": meals,
            "daily_balance": daily,
            "multi_day_balance": {**multi, "numeric_nutrition": None},
            "strategy": {
                "batched_candidate_pools": len(pools),
                "duplicate_recipe_count": sum(count - 1 for count in Counter(
                    recipe_id for meal in meals for recipe_id in meal["recipe_ids"]
                ).values() if count > 1),
                "principles": ["菜品短期不重复", "主食蛋白质蔬菜结构", "烹饪方式多样", "适度复用现有食材"],
            },
            "scenario_filter": filter_summary,
        }

    GRAIN_COURSES: ClassVar[frozenset[str]] = frozenset(
        {"RICE", "NOODLE", "PORRIDGE", "BUN", "DUMPLING", "FLATBREAD", "PASTRY", "BREAD"}
    )

    def _grain_like(self, recipe: Recipe) -> bool:
        return is_primary_staple(recipe) or self.book.of(recipe).course in self.GRAIN_COURSES

    def _dish_group(self, recipe: Recipe) -> str | None:
        """同桌去重的分组键：同类主食按形态合并，蛋类单独成组。

        红糖馒头和菠菜汁馒头名字里没有可共用的家族词，但摆一桌就是凑数；
        蒸蛋、蛋羹、炒蛋同理。
        """
        if self._grain_like(recipe):
            return self.book.of(recipe).course
        if "蛋" in recipe.name:
            return "蛋类"
        # 主料家族：两道鱿鱼、两道鲈鱼、两道鸡翅摆一桌都是凑数。
        # 只看荤菜主料，素菜同族（两道青菜）比两道鱼轻得多，不在这里限。
        family = _protein_family(recipe)
        if family:
            return f"主料:{family}"
        return dish_family_key(recipe)

    def _repair_grain_heavy_meal(self, selected: list[Recipe], pool: list[Recipe],
                                 meal_type: str) -> list[Recipe]:
        """一顿里最多几道"主食型"，超了就把后面那道换掉。

        营养评估只看"有没有主食"，不看"是不是三道都是主食"：红糖馒头＋三鲜蛋羹＋
        菠菜汁馒头在它眼里是 balanced，但一桌三样面食不像一顿饭。早餐容得下两样
        （粥＋包子），午晚餐只留一道。
        """
        limit = 2 if meal_type == "早餐" else 1
        indexes = [index for index, recipe in enumerate(selected) if self._grain_like(recipe)]
        result = list(selected)
        for index in reversed(indexes[limit:]):
            replacement = self._replacement_for(result, pool, index, meal_type)
            if replacement is not None:
                result[index] = replacement
        # 同一家族只留一道：红糖馒头＋菠菜馒头这类"换个颜色算两道"的搭配，
        # 摆到桌上就是凑数。
        seen: set[str] = set()
        for index, recipe in enumerate(result):
            group = self._dish_group(recipe)
            if group and group in seen:
                replacement = self._replacement_for(result, pool, index, meal_type, avoid=group)
                if replacement is not None:
                    result[index] = replacement
                    group = self._dish_group(replacement)
            if group:
                seen.add(group)
        return result

    def _replacement_for(self, result: list[Recipe], pool: list[Recipe], index: int,
                         meal_type: str, avoid: str | None = None) -> Recipe | None:
        current = {recipe.recipe_id for recipe in result}
        families = {family for position, recipe in enumerate(result)
                    if position != index and (family := dish_family_key(recipe))}
        groups = {group for position, recipe in enumerate(result)
                  if position != index and (group := self._dish_group(recipe))}
        if avoid:
            groups.add(avoid)
        others = [recipe for position, recipe in enumerate(result) if position != index]
        missing = [role for role in self.nutrition.required_categories
                   if role not in self.nutrition.assign_required_roles(others)]
        rank = {recipe.recipe_id: position for position, recipe in enumerate(pool)}
        covered = set(self.nutrition.assign_required_roles(result))
        best: Recipe | None = None
        best_key: tuple[int, float, int] | None = None
        for recipe in pool:
            if recipe.recipe_id in current or self._grain_like(recipe):
                continue
            family = dish_family_key(recipe)
            if family and family in families:
                continue
            group = self._dish_group(recipe)
            if group and group in groups:
                continue
            trial = list(result)
            trial[index] = recipe
            # 换进来的那道不能把已经端得出来的角色换没了；能补上缺的角色更好。
            if not covered <= set(self.nutrition.assign_required_roles(trial)):
                continue
            categories = self.nutrition.categories(recipe)
            key = (sum(1 for role in missing if role in categories),
                   self.book.fit(recipe, meal_type),
                   -rank.get(recipe.recipe_id, 10 ** 6))
            if best_key is None or key > best_key:
                best, best_key = recipe, key
        return best

    def _rank(self, candidates: list[Recipe], used: set[str], ingredient_frequency: Counter[str],
              method_frequency: Counter[str], protein_frequency: Counter[str],
              fridge_items: list[dict[str, Any]], day_index: int) -> list[Recipe]:
        available = {
            IngredientNormalizer.normalize(str(item.get("normalized_ingredient") or item.get("ingredient_name") or ""))
            for item in fridge_items
        }
        original = {recipe.recipe_id: index for index, recipe in enumerate(candidates)}

        def score(recipe: Recipe) -> tuple[float, int]:
            core = self._core_ingredients(recipe)
            fridge_matches = sum(any(item in ingredient or ingredient in item for item in available) for ingredient in core)
            reuse_bonus = sum(1 for ingredient in core if ingredient_frequency[ingredient] == 1)
            repetition = sum(max(0, ingredient_frequency[ingredient] - 2) for ingredient in core)
            method_bonus = sum(1 for method in recipe.cooking_methods if method_frequency[method] == 0)
            protein_penalty = sum(protein_frequency[group] for group in self._protein_groups(recipe))
            value = fridge_matches * 3 + reuse_bonus * 1.5 + method_bonus * 2
            value -= repetition * 5 + protein_penalty * 0.8 + int(recipe.recipe_id in used) * 200
            value -= original[recipe.recipe_id] * 0.02 + day_index * int(recipe.recipe_id in used) * 30
            return value, -original[recipe.recipe_id]

        return sorted(candidates, key=score, reverse=True)

    @staticmethod
    def _core_ingredients(recipe: Recipe) -> set[str]:
        return set(IngredientReadinessService().required_ingredients(recipe)[:6])

    @staticmethod
    def _protein_groups(recipe: Recipe) -> set[str]:
        groups: dict[str, tuple[str, ...]] = {
            "禽肉": ("鸡", "鸭", "鹅"), "畜肉": ("猪", "牛", "羊", "肉"),
            "水产": ("鱼", "虾", "蟹", "贝", "鱿鱼"), "蛋奶": ("蛋", "奶"),
            "豆类": ("豆",),
        }
        text = recipe.ingredients_raw
        return {group for group, terms in groups.items() if any(term in text for term in terms)}


class ShoppingListService:
    def __init__(self, repository: RecipeRepository, readiness: IngredientReadinessService) -> None:
        self.repository = repository
        self.readiness = readiness

    def from_recipe_ids(self, recipe_ids: list[str], fridge_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        available = {
            IngredientNormalizer.normalize(str(item.get("normalized_ingredient") or item.get("ingredient_name") or ""))
            for item in fridge_items
        }
        required: list[str] = []
        for recipe_id in recipe_ids:
            recipe = self.repository.get(recipe_id)
            if recipe is None:
                continue
            for ingredient in self.readiness.required_ingredients(recipe):
                if ingredient not in required:
                    required.append(ingredient)
        return [{
            "ingredient_name": ingredient,
            "already_owned": any(
                ingredient == item or ingredient in item or item in ingredient for item in available
            ),
            "quantity_text": None,
        } for ingredient in required]


class RecipeImportService:
    required_aliases: ClassVar[dict[str, tuple[str, ...]]] = {
        "名称": ("名称", "name"),
        "食材清单": ("食材清单", "ingredients", "ingredients_raw"),
        "烹饪步骤": ("烹饪步骤", "steps", "steps_raw"),
        "label": ("label", "标签", "tags"),
    }

    def __init__(self, repository: RecipeRepository) -> None:
        self.repository = repository
        self.existing_names = {recipe.name.strip(): recipe.recipe_id for recipe in repository.recipes}

    def parse(self, filename: str, content: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str | None]]:
        if len(content.encode("utf-8")) > 2 * 1024 * 1024:
            raise ValueError("导入文件不得超过 2MB")
        suffix = Path(filename).suffix.lower()
        if suffix == ".csv":
            rows = [dict(row) for row in csv.DictReader(io.StringIO(content))]
        elif suffix == ".json":
            payload = json.loads(content)
            rows = payload if isinstance(payload, list) else [payload]
            if not all(isinstance(row, dict) for row in rows):
                raise ValueError("JSON 顶层必须是对象或对象数组")
        else:
            raise ValueError("仅支持 CSV 或 JSON 文件")
        if not rows:
            raise ValueError("导入文件没有可用记录")
        normalized: list[dict[str, Any]] = []
        duplicate_ids: list[str | None] = []
        for raw in rows:
            row: dict[str, Any] = {}
            for target, aliases in self.required_aliases.items():
                value = next((raw.get(alias) for alias in aliases if raw.get(alias) not in (None, "")), "")
                if isinstance(value, list):
                    value = "、".join(map(str, value))
                row[target] = str(value).strip()
            if not row["名称"] or not row["食材清单"]:
                raise ValueError("每条记录至少需要名称和食材清单")
            normalized.append({
                **row,
                "source_type": "EXTERNAL_IMPORT",
                "review_status": "PENDING",
                "confidence": None,
                "content_hash": hashlib.sha256(
                    "|".join(row[key] for key in ("名称", "食材清单", "烹饪步骤")).encode("utf-8")
                ).hexdigest(),
            })
            duplicate_ids.append(self.existing_names.get(row["名称"]))
        return rows, normalized, duplicate_ids

    @staticmethod
    def adapt_approved(normalized: dict[str, Any], source_name: str) -> Recipe:
        adapter = RecipeDataAdapter()
        return adapter.adapt(
            {key: str(normalized.get(key, "")) for key in adapter.required},
            source=source_name,
            source_row=1,
        )
