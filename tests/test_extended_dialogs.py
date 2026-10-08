from app.conversation.intent import ConversationIntentParser
from evaluation.extended_dialogs import CASES


def test_at_least_150_semantic_extensions() -> None:
    assert 150 <= len(CASES) <= 300
    parser = ConversationIntentParser()
    for case in CASES:
        intent = parser.parse(case["message"], [], True)
        expected = case["expected"]
        if "exclude_taste" in expected: assert expected["exclude_taste"] in intent.exclude_tastes, case
        if "exclude_ingredient" in expected: assert expected["exclude_ingredient"] in intent.exclude_ingredients, case
        if "style" in expected: assert expected["style"] in intent.style_preferences, case
        if "sweetness" in expected: assert intent.sweetness_level == expected["sweetness"], case
        if "dish_time" in expected: assert intent.max_dish_time_minutes == expected["dish_time"], case
        if "meal_type" in expected: assert intent.meal_type == expected["meal_type"], case
        if "available_ingredients" in expected:
            assert set(expected["available_ingredients"]) <= set(intent.available_ingredients), case
        if "ingredient_policy" in expected: assert intent.ingredient_policy == expected["ingredient_policy"], case
        if "choice_ingredients" in expected:
            assert any(set(group.get("values", [])) == set(expected["choice_ingredients"])
                       for group in intent.choice_groups), case
        if "menu_blueprint" in expected: assert intent.menu_blueprint == expected["menu_blueprint"], case
        if "dish_count" in expected: assert intent.dish_count == expected["dish_count"], case
        if "member_constraints" in expected:
            assert set(expected["member_constraints"]) <= set(intent.member_constraints), case
        if "total_time" in expected: assert intent.max_total_time_minutes == expected["total_time"], case
        if "dish_types" in expected: assert set(expected["dish_types"]) <= set(intent.desired_dish_types), case
