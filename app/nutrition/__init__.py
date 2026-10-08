from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class NutrientValue:
    value: float | None
    unit: str
    source: str
    confidence: float


class NutritionProvider:
    def nutrients(self, ingredient: str) -> dict[str, NutrientValue]:
        return {}


class NutritionCache:
    def __init__(self) -> None:
        self.values: dict[str, dict[str, NutrientValue]] = {}


class NutritionCalculator:
    def __init__(self, provider: NutritionProvider | None = None) -> None:
        self.provider, self.cache = provider or NutritionProvider(), NutritionCache()

    def calculate(self, recipes: list[Any]) -> dict[str, Any]:
        coverage, total = 0, 0
        for recipe in recipes:
            for ingredient in recipe.ingredients:
                total += 1
                values = self.cache.values.setdefault(ingredient.canonical_name,
                                                       self.provider.nutrients(ingredient.canonical_name))
                coverage += int(bool(values))
        confidence = coverage / total if total else 0.0
        unknown = NutrientValue(None, "g", "正式菜谱未提供数值营养，且未配置可验证成分库", confidence)
        return {"level": 4, "quantitative_available": bool(coverage),
                "coverage": confidence, "protein": asdict(unknown), "fat": asdict(unknown),
                "carbohydrate": asdict(unknown),
                "qualitative": "根据食材与标签进行定性多样性评价；不生成无法验证的精确营养值。"}


class NutritionEvaluator:
    @staticmethod
    def evaluate(result: dict[str, Any]) -> dict[str, Any]:
        return {"confidence": result["coverage"], "balanced": None if not result["quantitative_available"] else True,
                "reason": "数值来源覆盖不足时不判定精确营养平衡"}
