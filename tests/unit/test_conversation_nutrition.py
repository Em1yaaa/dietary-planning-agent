from app.conversation import MinimalChangePlanner, SemanticPreferenceResolver
from app.conversation.nutrition import QualitativeNutritionEvaluator
from app.core import Ingredient, Recipe
from app.nutrition import NutritionCalculator


def recipe(name: str, ingredients: list[str]) -> Recipe:
    parsed = [Ingredient(value, value, value) for value in ingredients]
    return Recipe(name, name, "、".join(ingredients), parsed, "蒸熟", [], "", {}, 15, 1.0,
                  ["蒸"], [], [], [], [], "test", 1, name)


def test_plan_diff_and_minimal_change():
    result, diff = MinimalChangePlanner().patch(["A", "B", "C"], ["X", "Y"], {"B"}, 3)
    assert result == ["A", "C", "X"]
    assert diff.keep == ["A", "C"] and diff.remove == ["B"]
    assert diff.minimal_change_score == 2 / 3


def test_semantic_preferences():
    assert SemanticPreferenceResolver().resolve("想吃简单点的暖胃家常菜") == {
        "complexity": "low", "temperature": "warm", "cooking_method": "煮炖", "scene": "home"}


def test_nutrition_confidence_without_source():
    result = NutritionCalculator().calculate([])
    assert result["protein"]["value"] is None
    assert result["protein"]["confidence"] == 0.0


def test_qualitative_structure_requires_staple_protein_and_vegetable():
    evaluator = QualitativeNutritionEvaluator()
    menu = [
        recipe("杂粮饭", ["糙米", "小米"]),
        recipe("清蒸鸡胸", ["鸡胸肉"]),
        recipe("清炒西兰花", ["西兰花"]),
    ]

    result = evaluator.evaluate(menu)

    assert result["balanced"] is True
    assert result["structure_score"] == 1.0
    assert result["missing_categories"] == []


def test_condiments_do_not_create_a_false_protein_source():
    evaluator = QualitativeNutritionEvaluator()
    side = recipe("清炒白菜", ["白菜", "鸡精", "鱼露", "蒸鱼豉油"])

    classification = evaluator.classify_recipe(side)

    assert "VEGETABLE" in classification
    assert "PROTEIN" not in classification


def test_balanced_selector_uses_distinct_meal_roles():
    evaluator = QualitativeNutritionEvaluator()
    candidates = [
        recipe("白菜肉包子", ["面粉", "猪肉", "白菜"]),
        recipe("蒸鸡蛋", ["鸡蛋"]),
        recipe("清炒菠菜", ["菠菜"]),
    ]

    selected = evaluator.select_balanced(candidates, 3)

    assert selected == candidates
    assert evaluator.evaluate(selected)["balanced"] is True
