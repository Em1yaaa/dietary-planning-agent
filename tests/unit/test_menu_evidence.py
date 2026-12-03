from app.conversation.nutrition import QualitativeNutritionEvaluator
from app.core import CookingStepParser, CookingTimeEstimator, Ingredient, Recipe
from app.optimization import SharedIngredientOptimizer


def dish(name, *items):
    ingredients = [Ingredient(item, item, item) for item in items]
    return Recipe(name, name, "、".join(items), ingredients, "", [], "", {},
                  10, 1, [], [], [], [], [], "test", 1, name)


def test_elapsed_time_includes_waits_and_consecutive_stages():
    steps = CookingStepParser.parse("1. 浸泡1.5小时；2. 蒸十五分钟，再焖2～3分钟。可冷藏保存48小时")
    assert CookingTimeEstimator.estimate(steps, ["蒸"])[0] == 108


def test_blanching_time_does_not_replace_the_final_cooking_stage():
    steps = CookingStepParser.parse("汆烫15秒；包入肉馅；放进蒸箱，按开始烹饪")
    assert CookingTimeEstimator.estimate(steps, ["蒸"])[0] > 20


def test_kneading_time_cannot_verify_a_finished_bread():
    steps = CookingStepParser.parse("设置6分钟揉面，取出面团")
    assert CookingTimeEstimator.estimate(steps, [])[1] == 0


def test_spices_neither_supply_protein_nor_count_as_shared_produce():
    a = dish("红酒炖梨", "梨", "肉桂", "黑胡椒碎")
    b = dish("烤土豆", "土豆", "黑胡椒碎")
    assert "PROTEIN" not in QualitativeNutritionEvaluator().categories(a)
    assert not SharedIngredientOptimizer.reuse_coverage([a, b])["reused_core_ingredients"]


def test_mixed_staple_and_two_proteins_leave_a_vegetable_slot():
    dishes = [dish("西兰花饭团", "熟米饭", "西兰花"), dish("豆腐", "豆腐"), dish("牛肉卷", "牛肉")]
    assessment = QualitativeNutritionEvaluator().evaluate(dishes)
    assert assessment["missing_categories"] == ["VEGETABLE"]
    assert assessment["has_staple"] and assessment["has_vegetable"]
