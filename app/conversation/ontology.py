from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, ClassVar

from app.core import Recipe


@dataclass(frozen=True)
class CategoryEvidence:
    category: str
    source: str
    confidence: float
    evidence: tuple[str, ...]


class FoodCategoryOntology:
    """Preloaded, explainable food-category index over immutable recipe metadata."""

    labels: ClassVar[dict[str, str]] = {
        "BUN": "包子",
        "DUMPLING": "饺子",
        "WONTON": "馄饨",
        "NOODLE": "面条",
        "RICE": "米饭",
        "PORRIDGE": "粥",
        "SOUP": "汤",
        "DESSERT": "甜品",
        "COLD_DISH": "凉菜",
        "HOT_DISH": "热菜",
        "STAPLE": "主食",
        "MEAT_DISH": "荤菜",
        "VEGETABLE_DISH": "素菜",
        "SEAFOOD_DISH": "海鲜菜",
        "FISH_DISH": "鱼类菜",
        "CHICKEN_DISH": "鸡肉菜",
        "BEEF_DISH": "牛肉菜",
        "PORK_DISH": "猪肉菜",
        "EGG_DISH": "蛋类菜",
        "SOY_DISH": "豆制品菜",
        "SPICY_DISH": "辣菜",
    }
    aliases: ClassVar[dict[str, tuple[str, ...]]] = {
        "BUN": ("包子",),
        "DUMPLING": ("饺子", "水饺", "蒸饺", "煎饺"),
        "WONTON": ("馄饨", "云吞"),
        "NOODLE": ("面条", "面食", "汤面", "拌面"),
        "RICE": ("米饭", "炒饭", "盖饭", "焖饭"),
        "PORRIDGE": ("粥",),
        "SOUP": ("汤", "汤羹"),
        "DESSERT": ("甜品", "甜点"),
        "COLD_DISH": ("凉菜", "冷菜"),
        "HOT_DISH": ("热菜",),
        "STAPLE": ("主食",),
        "MEAT_DISH": ("荤菜", "肉菜"),
        "VEGETABLE_DISH": ("素菜", "蔬菜菜"),
        "SEAFOOD_DISH": ("海鲜", "海鲜菜"),
        "FISH_DISH": ("鱼类菜", "鱼菜"),
        "CHICKEN_DISH": ("鸡肉菜",),
        "BEEF_DISH": ("牛肉菜",),
        "PORK_DISH": ("猪肉菜",),
        "EGG_DISH": ("蛋类菜", "鸡蛋菜"),
        "SOY_DISH": ("豆制品菜", "豆腐菜"),
        "SPICY_DISH": ("辣菜", "辣的菜"),
    }
    parents: ClassVar[dict[str, tuple[str, ...]]] = {
        "BUN": ("STAPLE",),
        "DUMPLING": ("STAPLE",),
        "WONTON": ("STAPLE",),
        "NOODLE": ("STAPLE",),
        "RICE": ("STAPLE",),
        "PORRIDGE": ("STAPLE",),
        "FISH_DISH": ("SEAFOOD_DISH", "MEAT_DISH"),
        "SEAFOOD_DISH": ("MEAT_DISH",),
        "CHICKEN_DISH": ("MEAT_DISH",),
        "BEEF_DISH": ("MEAT_DISH",),
        "PORK_DISH": ("MEAT_DISH",),
        "EGG_DISH": ("MEAT_DISH",),
    }
    form_terms: ClassVar[dict[str, tuple[str, ...]]] = {
        "BUN": ("包子",),
        "DUMPLING": ("饺", "水饺", "蒸饺", "煎饺"),
        "WONTON": ("馄饨", "云吞"),
        "NOODLE": ("面", "面条", "面片", "面疙瘩"),
        "RICE": ("米饭", "炒饭", "盖饭", "焖饭"),
        "PORRIDGE": ("粥",),
        "SOUP": ("汤", "羹"),
        "DESSERT": ("冰淇淋", "布丁", "慕斯", "甜品", "甜点", "糖水"),
        "COLD_DISH": ("凉拌", "冷盘", "冰镇"),
    }
    ingredient_terms: ClassVar[dict[str, tuple[str, ...]]] = {
        "SEAFOOD_DISH": ("虾", "蟹", "贝", "鱿鱼", "海参", "鲍鱼"),
        "FISH_DISH": ("鱼", "鳕鱼", "鲈鱼", "鳙鱼", "龙利鱼", "巴沙鱼"),
        "CHICKEN_DISH": ("鸡肉", "鸡腿", "鸡翅", "鸡胸"),
        "BEEF_DISH": ("牛肉", "牛腩", "牛排", "牛筋"),
        "PORK_DISH": ("猪肉", "五花肉", "肉糜", "排骨", "猪蹄"),
        "EGG_DISH": ("鸡蛋", "鸭蛋", "鹌鹑蛋", "蛋液"),
        "SOY_DISH": ("豆腐", "豆皮", "腐竹", "香干", "豆干"),
    }
    vegetable_terms: ClassVar[tuple[str, ...]] = (
        "白菜", "青菜", "菠菜", "芹菜", "莴笋", "冬瓜", "南瓜", "黄瓜", "萝卜",
        "茄子", "西兰花", "豆角", "生菜", "香菇", "木耳", "土豆", "番茄",
    )
    spicy_terms: ClassVar[tuple[str, ...]] = (
        "辣椒", "小米椒", "泡椒", "剁椒", "辣椒油", "辣椒酱", "辣椒粉",
    )

    def __init__(self, recipes: Iterable[Recipe] = ()) -> None:
        self._index: dict[str, dict[str, CategoryEvidence]] = {}
        for recipe in recipes:
            self._index[recipe.recipe_id] = self._classify(recipe)

    def classify(self, recipe: Recipe) -> dict[str, CategoryEvidence]:
        return self._index.setdefault(recipe.recipe_id, self._classify(recipe))

    def matches(self, recipe: Recipe, category: str, minimum_confidence: float = .8) -> bool:
        canonical = self.canonical(category) or category
        evidence = self.classify(recipe).get(canonical)
        return bool(evidence and evidence.confidence >= minimum_confidence)

    def evidence(self, recipe: Recipe, category: str) -> dict[str, Any] | None:
        canonical = self.canonical(category) or category
        item = self.classify(recipe).get(canonical)
        if item is None:
            return None
        return {
            "category": item.category,
            "label": self.label(item.category),
            "source": item.source,
            "confidence": item.confidence,
            "evidence": list(item.evidence),
        }

    @classmethod
    def canonical(cls, value: str) -> str | None:
        token = str(value).strip()
        upper = token.upper()
        if upper in cls.labels:
            return upper
        matches = [
            (len(alias), category)
            for category, aliases in cls.aliases.items()
            for alias in aliases
            if alias == token
        ]
        return max(matches)[1] if matches else None

    @classmethod
    def label(cls, category: str) -> str:
        return cls.labels.get(category, category)

    @classmethod
    def detect_mentions(cls, text: str) -> list[tuple[str, str]]:
        hits: list[tuple[int, str, str]] = []
        for category, aliases in cls.aliases.items():
            for alias in aliases:
                if alias in text:
                    hits.append((len(alias), category, alias))
        hits.sort(reverse=True)
        selected: list[tuple[str, str]] = []
        selected_categories: set[str] = set()
        for _, category, raw in hits:
            if category in selected_categories:
                continue
            if any(category in cls.parents.get(child, ()) for child in selected_categories):
                continue
            selected.append((category, raw))
            selected_categories.add(category)
        return selected

    def _classify(self, recipe: Recipe) -> dict[str, CategoryEvidence]:
        result: dict[str, CategoryEvidence] = {}
        name = recipe.name
        ingredients = [str(item.canonical_name or item.raw_name) for item in recipe.ingredients[:12]]
        ingredient_text = "、".join(ingredients)
        document = recipe.document

        def add(category: str, source: str, confidence: float, evidence: list[str]) -> None:
            current = result.get(category)
            item = CategoryEvidence(category, source, confidence, tuple(dict.fromkeys(evidence)))
            if current is None or item.confidence > current.confidence:
                result[category] = item

        for category, terms in self.form_terms.items():
            hits = [term for term in terms if term in name]
            if hits:
                add(category, "RECIPE_NAME", 1.0, hits)
        for category, terms in self.ingredient_terms.items():
            hits = [term for term in terms if term in ingredient_text]
            if hits:
                add(category, "CORE_INGREDIENT", .98, hits)
        animal_categories = {
            category for category in self.ingredient_terms if category != "SOY_DISH"
            and category in result
        }
        vegetable_hits = [term for term in self.vegetable_terms if term in ingredient_text]
        if vegetable_hits and not animal_categories:
            add("VEGETABLE_DISH", "CORE_INGREDIENT", .92, vegetable_hits)
        if animal_categories:
            add("MEAT_DISH", "ONTOLOGY_PARENT", .98, sorted(animal_categories))
        if "SOY_DISH" in result and not animal_categories:
            add("VEGETABLE_DISH", "ONTOLOGY_RULE", .85, ["豆制品素菜"])
        spicy_hits = [term for term in self.spicy_terms if term in ingredient_text]
        if spicy_hits or "辣" in recipe.taste_tags:
            add("SPICY_DISH", "TASTE_OR_INGREDIENT", .98, spicy_hits or ["辣味标签"])
        if not any(term in name for term in ("凉拌", "冷盘", "冰镇", "冰")):
            add("HOT_DISH", "COOKING_METADATA", .82, recipe.cooking_methods[:3] or ["非冷菜"])
        for child, parents in self.parents.items():
            if child not in result:
                continue
            for parent in parents:
                add(parent, "ONTOLOGY_PARENT", result[child].confidence, [child])
        if any(term in document for term in ("主食", "谷物")):
            add("STAPLE", "RECIPE_METADATA", .82, ["结构化标签"])
        return result


def count_target_matches(
    recipe: Recipe,
    target_type: str,
    target: str,
    ontology: FoodCategoryOntology,
) -> bool:
    if target_type in {"FOOD_CATEGORY", "NUTRITION_ROLE", "TASTE"}:
        return ontology.matches(recipe, target)
    if target_type == "COOKING_METHOD":
        return target in recipe.cooking_methods or target in recipe.name
    return target_type == "DISH"
