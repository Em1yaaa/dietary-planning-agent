import pytest

from app.core import IngredientParser, Recipe
from app.nutrition import NutritionCalculator, NutritionEvaluator, diners
from app.nutrition.ingredients import batch, ingredient_amount
from app.nutrition.reference import reference


def dish(name, ingredients):
    return Recipe(name, name, ingredients, IngredientParser().parse(ingredients), "蒸熟", [], "", {},
                  15, 1, ["蒸"], [], ["晚餐"], [], [], "test", 1, name)


def test_independent_reference_weights_and_ambiguous_units():
    assert ingredient_amount("大米100g")[1] == (360, 6.61, .58, 79.34)
    assert ingredient_amount("米饭100g")[1][0] == 130
    assert ingredient_amount("鸡蛋2个")[1][0] == 143
    assert ingredient_amount("大蒜2瓣")[0]["grams"] == 6
    assert ingredient_amount("食用油1/2茶匙")[0]["grams"] == 2.25
    assert ingredient_amount("食用油2勺")[1] is None
    assert ingredient_amount("鸡蛋1-2个")[1] is None
    assert ingredient_amount("鲈鱼1条")[1] is None
    assert batch(dish("测试", "未知食材100克；盐适量"))["known_per_batch"] == {}


def test_partial_does_not_count_as_balanced_or_invent_a_shortfall():
    person = {"id": "father", "年龄": 35, "性别": "男", "劳动强度": "低"}
    partial = NutritionCalculator().calculate([dish("米饭", "大米100克；油适量")], [person], "晚餐")
    row = partial["participants"][0]
    assert row["known_intake"]["kcal"] == 360
    assert row["deviation_pct"] is None and row["known_excess_pct"] == {}
    assert row["status"] == "partial" and NutritionEvaluator.evaluate(partial)["balanced"] is None
    assert partial["dishes"][0]["ingredients"][1]["missing"]


def test_portions_conserve_meal_totals_and_preserve_member_boundaries():
    family = {"_participant_profiles": [
        {"id": "dad", "年龄": 35, "性别": "男", "劳动强度": "高"},
        {"id": "child", "age": 8, "sex": "女", "activity_level": "低", "allergens": ["鸡蛋"]}]}
    people = diners(family, 3, [{"participant": "participant_2", "exclude_tastes": ["辣"]}])
    menu = [dish("主食", "大米200克"), dish("鸡蛋羹", "鸡蛋3个；植物油10克"), dish("时蔬", "西兰花200克")]
    output = NutritionCalculator().calculate(menu, people, "晚餐")
    father, child, guest = output["participants"]
    assert father["reference"]["target_kcal"] == 900 and child["reference"]["target_kcal"] == 465
    assert child["portions"]["鸡蛋羹"] == 0 and child["deviation_pct"].keys() == {"kcal"}
    assert guest["reference"] is None and guest["deviation_pct"] is None
    assert father["portions_adjusted"] and father["known_intake"]["kcal"] != child["known_intake"]["kcal"]
    assert abs(father["known_intake"]["kcal"] - 900) < abs(sum(
        d["known_per_batch"]["kcal"] / (2 if d["name"] == "鸡蛋羹" else 3) for d in output["dishes"]) - 900)
    for d in output["dishes"]:
        assert d["planned_batches"] == pytest.approx(sum(p["portions"][d["recipe_id"]] for p in output["participants"]), abs=2e-6)
    for key in ("kcal", "protein_g", "fat_g", "carb_g"):
        assert sum(p["known_intake"][key] for p in output["participants"]) == pytest.approx(
            sum(d["planned_batches"] * d["known_per_batch"][key] for d in output["dishes"]), abs=.03)


def test_guest_taste_and_special_population():
    guests = diners({"id": "host"}, 2, [{"participant": "guest_1", "exclude_tastes": ["辣"]}])
    hot, rice = dish("辣拌西兰花", "西兰花200克"), dish("米饭", "大米100克")
    plan = NutritionCalculator().calculate([hot, rice], guests, "晚餐")
    assert [p["portions"][hot.recipe_id] for p in plan["participants"]] == [1, 0]
    assert [p["portions"][rice.recipe_id] for p in plan["participants"]] == [.5, .5]
    pregnant = {"年龄": 29, "性别": "女", "劳动强度": "低", "特殊人群": ["孕妇"]}
    assert reference(pregnant, "晚餐")[0] is None
    assert reference({"年龄": 80, "性别": "女", "劳动强度": "高"}, "早餐")[0] is None
    assert reference({"年龄": 65, "性别": "男", "劳动强度": "低"}, "夜宵")[0] is None


def test_frying_oil_removed_from_estimate_when_recipe_drains_it():
    fried = dish("炸薯条", "土豆200克；食用油500克")
    fried.steps_raw = "炸至金黄后取出沥油"
    evidence = batch(fried)
    assert not evidence["complete"]
    assert evidence["known_per_batch"]["kcal"] < 200
    assert "留存油量未知" in evidence["ingredients"][1]["missing"]


def test_member_food_safety_precedes_nutrition_selection():
    from app.constraint import ConstraintCompiler, ConstraintValidator
    pregnant = {"id": "p", "特殊人群": ["孕妇"]}
    children = {"id": "c", "age": 3}
    eggs = [dish("温泉蛋", "鸡蛋2个"), dish("全熟蒸蛋", "鸡蛋2个")]
    restrictions = ConstraintCompiler().compile(pregnant, "晚餐")
    assert not ConstraintValidator().validate(eggs[:1], restrictions)["passed"]
    assert ConstraintValidator().validate(eggs[1:], restrictions)["passed"]
    plan = NutritionCalculator().calculate(eggs, [pregnant, children, {}], "晚餐")
    assert [p["portions"]["温泉蛋"] for p in plan["participants"]] == [0, 0, 1]
