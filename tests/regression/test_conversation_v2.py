from __future__ import annotations

from app.api import profiles, repository, single_service
from app.conversation import ConversationState, ConversationStore
from app.conversation.constraint_reducer import ConstraintReducer
from app.conversation.intent import ConversationIntentParser, IntentAction
from app.conversation.interpreter import TurnFrameInterpreter
from app.conversation.models import (
    ConstraintKind,
    ConstraintScope,
    EntityType,
    SpeechAct,
    TurnConstraint,
    TurnFrame,
)
from app.conversation.ontology import FoodCategoryOntology
from app.conversation.service import ConversationAgentService
from app.llm import LocalRuleFallbackProvider

MENU_NAMES = ("白菜香菇素包子", "芙蓉蒸蛋", "苏式绿豆汤", "家常菜肉包子")


def _menu():
    return [next(recipe for recipe in repository.recipes if recipe.name == name) for name in MENU_NAMES]


def _service(conversation_id: str = "conversation-v2"):
    store = ConversationStore()
    service = ConversationAgentService(
        repository, single_service, store, LocalRuleFallbackProvider(),
        require_llm=False, generate_model_reply=False,
    )
    state = store.get(conversation_id)
    state.current_menu = [recipe.recipe_id for recipe in _menu()]
    state.display_order = list(state.current_menu)
    state.menu_version = 1
    state.meal_type = "晚餐"
    state.dish_count = 4
    return service, store


def test_golden_a_category_exclusion_replaces_only_matching_dishes() -> None:
    service, _ = _service("golden-a")
    result = service.turn("golden-a", profiles["13"], "不想吃包子", 4)

    names = [item["name"] for item in result["current_menu"]]
    assert not any("包子" in name for name in names)
    assert "芙蓉蒸蛋" in names
    assert "苏式绿豆汤" in names
    assert result["state_after"]["excluded_categories"] == ["BUN"]
    assert result["constraint_validation"]["count_constraints_passed"]


def test_golden_b_max_count_changes_exactly_one_overflow_slot() -> None:
    service, _ = _service("golden-b")
    result = service.turn("golden-b", profiles["13"], "一个包子就够了", 4)

    names = [item["name"] for item in result["current_menu"]]
    assert sum("包子" in name for name in names) == 1
    assert result["plan_diff"]["changed_count"] == 1
    assert {"芙蓉蒸蛋", "苏式绿豆汤"} <= set(names)
    assert result["state_after"]["count_constraints"][0]["type"] == "MAX_COUNT"


def test_golden_c_category_exclusion_survives_reaffirmed_preferences() -> None:
    service, _ = _service("golden-c")
    service.turn("golden-c", profiles["13"], "不想吃包子", 4)
    result = service.turn("golden-c", profiles["13"], "今晚想吃清淡一点的家常饭", 4)

    assert result["state_after"]["excluded_categories"] == ["BUN"]
    assert not any("包子" in item["name"] for item in result["current_menu"])
    assert result["plan_diff"]["changed_count"] == 0


def test_golden_d_new_max_supersedes_exclusion_without_forcing_addition() -> None:
    service, _ = _service("golden-d")
    service.turn("golden-d", profiles["13"], "不想吃包子", 4)
    result = service.turn("golden-d", profiles["13"], "包子可以吃一个", 4)

    assert result["state_after"]["excluded_categories"] == []
    assert result["state_after"]["count_constraints"][0]["type"] == "MAX_COUNT"
    assert not any("包子" in item["name"] for item in result["current_menu"])
    assert result["plan_diff"]["changed_count"] == 0


def test_query_is_side_effect_free_and_idempotent() -> None:
    service, store = _service("query-idempotent")
    first = service.turn(
        "query-idempotent", profiles["13"], "这套菜单怎么样？", 4,
        client_message_id="message-1",
    )
    second = service.turn(
        "query-idempotent", profiles["13"], "这套菜单怎么样？", 4,
        client_message_id="message-1",
    )

    assert first == second
    assert first["state_before"]["current_menu"] == first["state_after"]["current_menu"]
    assert store.get("query-idempotent").menu_version == 1
    assert first.get("reason_codes", True)


def test_reference_question_does_not_change_menu() -> None:
    service, store = _service("reference-query")
    state = store.get("reference-query")
    state.last_focus = state.current_menu[1]
    before = list(state.current_menu)
    result = service.turn("reference-query", profiles["13"], "这个菜辣吗？", 4)

    assert result["turn_frame"]["menu_mutation_allowed"] is False
    assert result["current_menu"]
    assert store.get("reference-query").current_menu == before


def test_removing_one_constraint_id_does_not_remove_other_requirements() -> None:
    service, store = _service("remove-one")
    first = service.turn("remove-one", profiles["13"], "今晚清淡一点，别吃包子", 4)
    category = next(item for item in first["effective_constraints"] if item.get("target") == "BUN")
    service.turn(
        "remove-one", profiles["13"], "取消这项要求，其他条件保持不变", 4,
        remove_constraint_id=category["constraint_id"],
    )
    state = store.get("remove-one")
    assert "BUN" not in state.excluded_categories
    assert "LIGHT" in state.style_preferences
    assert any(item.get("target") == "BUN" and not item.get("active")
               for item in state.inactive_constraints)


def test_explicit_reset_clears_persistent_constraints_but_repeated_request_does_not() -> None:
    service, store = _service("explicit-reset")
    service.turn("explicit-reset", profiles["13"], "不想吃包子，清淡一点", 4)
    service.turn("explicit-reset", profiles["13"], "今晚还是清淡一点", 4)
    assert "BUN" in store.get("explicit-reset").excluded_categories

    service.turn("explicit-reset", profiles["13"], "清空之前的要求", 4)
    state = store.get("explicit-reset")
    assert state.excluded_categories == set()
    assert state.active_constraints == []


def test_1200_synthetic_constraint_sequences_preserve_lifecycle_invariants() -> None:
    ontology = FoodCategoryOntology(repository.recipes)
    reducer = ConstraintReducer(ontology)
    categories = ["BUN", "DUMPLING", "NOODLE", "SOUP", "DESSERT", "SEAFOOD_DISH"]
    for index in range(1200):
        category = categories[index % len(categories)]
        state = ConversationState(f"synthetic-{index}")
        exclusion = TurnFrame(
            intent="ADD_CONSTRAINT",
            speech_act=SpeechAct.COMMAND,
            constraints=[TurnConstraint(
                type=ConstraintKind.EXCLUDE,
                target_type=EntityType.FOOD_CATEGORY,
                target=category,
                scope=ConstraintScope.SESSION,
            )],
        )
        reducer.apply(state, exclusion, 1, current_menu=[])
        assert category in state.excluded_categories
        assert len(state.active_constraints) == 1

        maximum = TurnFrame(
            intent="UPDATE_CONSTRAINT",
            speech_act=SpeechAct.CORRECTION,
            constraints=[TurnConstraint(
                type=ConstraintKind.MAX_COUNT,
                target_type=EntityType.FOOD_CATEGORY,
                target=category,
                value=index % 3,
                scope=ConstraintScope.CURRENT_MEAL,
            )],
        )
        delta = reducer.apply(state, maximum, 2, current_menu=[])
        assert category not in state.excluded_categories
        assert len(state.count_constraints) == 1
        assert state.count_constraints[0]["type"] == "MAX_COUNT"
        assert len(delta.deactivated) == 1


def test_parser_generalizes_category_and_cardinality_paraphrases() -> None:
    parser = ConversationIntentParser(FoodCategoryOntology(repository.recipes))
    cases = {
        "包子就算了": ("BUN", None),
        "别给我饺子": ("DUMPLING", None),
        "最多一碗汤": ("SOUP", "MAX"),
        "至少来两个素菜": ("VEGETABLE_DISH", "MIN"),
        "再来一道荤菜": ("MEAT_DISH", "ADD"),
        "只来一道辣菜": ("SPICY_DISH", "MAX"),
        "就要三道菜": ("DISH", "EXACT"),
    }
    for message, (target, operator) in cases.items():
        intent = parser.parse(message, _menu(), True)
        if operator is None:
            assert target in intent.exclude_categories
        else:
            assert intent.cardinality[0]["target"] == target
            assert intent.cardinality[0]["type"] == operator
            assert intent.action == IntentAction.UPDATE_CONSTRAINT


def test_interpreter_uses_last_category_for_elliptical_maximum() -> None:
    ontology = FoodCategoryOntology(repository.recipes)
    state = ConversationState("ellipsis")
    reducer = ConstraintReducer(ontology)
    reducer.apply(state, TurnFrame(
        intent="ADD_CONSTRAINT",
        speech_act=SpeechAct.COMMAND,
        constraints=[TurnConstraint(
            type=ConstraintKind.EXCLUDE,
            target_type=EntityType.FOOD_CATEGORY,
            target="SOUP",
            scope=ConstraintScope.SESSION,
        )],
    ), 1, current_menu=_menu())
    intent = ConversationIntentParser(ontology).parse("一个就行", _menu(), True)
    frame = TurnFrameInterpreter(ontology).interpret("一个就行", intent, state, _menu())
    assert frame.cardinality[0].target == "SOUP"
    assert frame.cardinality[0].type == ConstraintKind.MAX_COUNT
