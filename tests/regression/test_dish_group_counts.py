from __future__ import annotations

from app.api import profiles, repository, single_service
from app.conversation import ConversationStore
from app.conversation.dish_groups import dish_family_key
from app.conversation.intent import ConversationIntentParser, IntentAction, TargetScope
from app.conversation.service import ConversationAgentService
from app.llm import LLMParseResult, LLMProvider

MENU_NAMES = ("白菜香菇素包子", "芙蓉蒸蛋", "苏式绿豆汤", "家常菜肉包子")


def _menu():
    return [next(recipe for recipe in repository.recipes if recipe.name == name) for name in MENU_NAMES]


class WholeMenuCountMistakeProvider(LLMProvider):
    """Simulate a model confusing one dish family with the whole-menu count."""

    def structured_parse(self, message: str):
        return self.parse_turn(message, {})

    def parse_turn(self, message: str, context: dict):
        return LLMParseResult(
            intent="ADD_CONSTRAINT",
            target_scope="MENU",
            constraints=[{"type": "DISH_COUNT", "operator": "SET", "value": 1}],
        ), {"llm_ttft_ms": 1.0, "llm_total_ms": 1.0}


def test_category_count_is_not_parsed_as_whole_menu_count() -> None:
    intent = ConversationIntentParser().parse("一个包子就够了", _menu(), True)

    assert intent.action == IntentAction.UPDATE_CONSTRAINT
    assert intent.target_scope == TargetScope.MATCHING_DISHES
    assert intent.dish_count is None
    assert intent.dish_group_counts == {}
    assert intent.cardinality == [{
        "type": "MAX", "target_type": "FOOD_CATEGORY", "target": "BUN", "value": 1,
    }]


def test_category_count_survives_incorrect_model_parse_and_changes_one_dish_only() -> None:
    store = ConversationStore()
    service = ConversationAgentService(
        repository,
        single_service,
        store,
        WholeMenuCountMistakeProvider(),
        require_llm=False,
        generate_model_reply=False,
    )
    state = store.get("dish-group-count-regression")
    state.current_menu = [recipe.recipe_id for recipe in _menu()]
    state.menu_version = 1
    state.meal_type = "晚餐"
    state.dish_count = 4

    result = service.turn(
        "dish-group-count-regression",
        profiles["13"],
        "一个包子就够了",
        4,
    )

    assert result["state_after"]["dish_count"] == 4
    assert result["state_after"]["dish_group_counts"] == {"包子": 1}
    assert len(result["current_menu"]) == 4
    assert sum("包子" in item["name"] for item in result["current_menu"]) <= 1
    assert result["plan_diff"]["changed_count"] == 1
    assert result["plan_diff"]["kept_count"] == 3
    assert result["constraint_validation"]["dish_group_counts_passed"]
    assert "最多 1 道" in result["assistant_message"]


def test_balanced_selection_avoids_repeating_the_same_staple_family() -> None:
    from app.conversation.nutrition import QualitativeNutritionEvaluator

    alternative = next(recipe for recipe in repository.recipes if recipe.name == "蚝油炒冬瓜条")
    selected = QualitativeNutritionEvaluator().select_balanced([*_menu(), alternative], 4)

    families = [family for recipe in selected if (family := dish_family_key(recipe))]
    assert families.count("包子") == 1
