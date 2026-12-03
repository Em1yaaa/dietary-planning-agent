from dataclasses import replace

import pytest

from app.conversation import ConversationStore
from app.conversation.intent import ConversationIntent, IntentAction
from app.conversation.service import ConversationAgentService
from app.conversation.taste import evidence, taste_request
from app.core import RecipeRepository
from app.recommendation import SingleMealRecommendationService


@pytest.fixture(scope="module")
def service():
    repo = RecipeRepository.load()
    return ConversationAgentService(repo, SingleMealRecommendationService(repo), ConversationStore())


@pytest.fixture
def dinner(service, request):
    by_name = {r.name: r for r in service.repository.recipes}
    menu = [by_name[n] for n in ("黄芪汽锅鸡", "香蒸贝贝南瓜", "乌米饭", "芙蓉蒸蛋")]
    state = service.store.get(request.node.name)
    state.save_version([r.recipe_id for r in menu])
    state.dish_count = 4
    state.meal_type = "晚餐"
    state.style_preferences.update({"LIGHT", "HOME_STYLE"})
    return state.conversation_id, menu


@pytest.mark.parametrize("message,direction", [
    ("可以辣一点吗", {"辣": 1}), ("辣味再明显点", {"辣": 1}), ("想再酸一些", {"酸": 1}),
    ("加点蒜香", {"蒜香": 1}), ("太甜了", {"甜": -1}), ("甜度低一点", {"甜": -1}),
    ("少放点盐", {"咸": -1}), ("少辣一点", {"辣": -1}), ("别太甜，十分钟做好", {}),
    ("一个人爱吃辣，另一个人想甜一点", {}), ("别更辣", {}),
    ("酸辣一点", {"酸": 1, "辣": 1}), ("芝麻多一点", {}),
])
def test_request_direction(message, direction):
    assert taste_request(message)[0] == direction


def test_relative_taste_after_a_swap_and_clarification(service, dinner):
    session, menu = dinner
    state = service.store.get(session)
    state.last_focus = state.last_replaced_recipe = menu[2].recipe_id
    wrong = ConversationIntent(action=IntentAction.REPLACE_ONE, dish_count=2,
                               target_recipe_names=[menu[2].name], include_ingredients=["芹菜"])
    vague = service.turn(session, {}, "口味重一点", intent_override=wrong)
    assert vague["needs_clarification"] and vague["plan_diff"]["changed_count"] == 0
    assert vague["state_after"]["desired_tastes"] == [] and "酱香" in vague["assistant_message"]
    changed = service.turn(session, {}, "可以辣一点吗", intent_override=wrong)
    assert changed["commit_status"] == "COMMITTED"
    assert changed["plan_diff"]["changed_count"] == 1
    assert changed["current_menu"][2]["recipe_id"] == menu[2].recipe_id
    new_id = changed["plan_diff"]["added"][0]
    old_id = changed["plan_diff"]["removed"][0]
    dish = service.repository.get(new_id)
    assert service._swap_role(dish) == service._swap_role(service.repository.get(old_id))
    assert evidence(dish, "辣")[1] in changed["assistant_message"]
    assert new_id in changed["constraint_validation"]["taste_matches"]["辣"]
    assert "辣味选择" in next(r["matched_requirements"] for r in changed["current_menu"] if r["recipe_id"] == new_id)
    reduced = service.turn(session, {}, "少辣一点")
    assert reduced["plan_diff"]["removed"] == [new_id]
    assert not evidence(service.repository.get(reduced["plan_diff"]["added"][0]), "辣")[0]
    assert "辣" not in reduced["state_after"]["desired_tastes"]
    assert reduced["plan_diff"]["added"] != [old_id]


@pytest.mark.parametrize("direction,taste", [("酸一点", "酸"), ("酱香", "酱香"), ("蒜香", "蒜香")])
def test_answer_to_scoped_clarification_keeps_the_slot(service, dinner, direction, taste):
    session, menu = dinner
    question = service.turn(session, {}, "第二道口味重一点")
    assert question["needs_clarification"]
    result = service.turn(session, {}, direction)
    assert result["plan_diff"]["removed"] == [menu[1].recipe_id]
    assert evidence(service.repository.get(result["plan_diff"]["added"][0]), taste)[0] > 0


def test_no_valid_option_and_hard_exclusion_preserve_state(service, dinner, monkeypatch):
    session, menu = dinner
    state = service.store.get(session)
    dumpling = next(r for r in service.repository.recipes if r.name == "芹菜猪肉蒸饺")
    monkeypatch.setattr(service, "_rank_candidates", lambda *args: [dumpling.recipe_id])
    result = service.turn(session, {}, "再辣一些")
    assert result["needs_clarification"] and result["commit_status"] == "ROLLED_BACK"
    assert result["menu_version"] == state.menu_version
    assert result["state_after"]["desired_tastes"] == []
    state = service.store.get(session)
    state.excluded_tastes.add("辣")
    conflict = service.turn(session, {}, "辣一点")
    assert conflict["needs_clarification"] and conflict["plan_diff"]["changed_count"] == 0
    assert "辣" in conflict["state_after"]["excluded_tastes"]
    assert conflict["state_after"]["current_menu"] == [r.recipe_id for r in menu]


def test_evidence_disagrees_with_bare_tag_and_optional_dip(service, dinner):
    session, menu = dinner
    dish = replace(menu[1], taste_tags=["辣", "咸"], ingredients_raw="南瓜；盐；辣椒粉（可选）",
                   steps_raw="蒸熟。喜欢辣的，可以加入辣椒粉。")
    assert evidence(dish, "辣")[0] == evidence(dish, "咸")[0] == 0
    state = service.store.get(session)
    state.desired_tastes.add("辣")
    check = service.final_validator.validate([dish], {}, state)
    assert not check["desired_tastes_passed"]
    assert "辣味选择" not in service.current_validator.matched_requirements(dish, state, check)
    assert not service.current_validator.spicy.evaluate(dish)[0]


def test_taste_question_never_changes_menu(service, dinner):
    session, _ = dinner
    result = service.turn(session, {}, "哪一道更辣一点？")
    assert not result["plan_diff"]["changed_count"]
    assert not result["state_after"]["desired_tastes"]


def test_initial_flavour_then_preserve_named_dish_and_undo(service, dinner):
    session, menu = dinner
    first = service.turn(session + "-fresh", {}, "今晚安排三道菜，想吃辣一点")
    assert first["constraint_validation"]["taste_matches"]["辣"]
    keep = menu[1]
    result = service.turn(session, {}, f"保留{keep.name}，其他菜酸一点")
    assert result["plan_diff"]["changed_count"] == 1 and keep.recipe_id in result["plan_diff"]["kept"]
    assert "酸" in result["state_after"]["desired_tastes"]
    restored = service.turn(session, {}, "回到上一版")
    assert [r["recipe_id"] for r in restored["current_menu"]] == [r.recipe_id for r in menu]
    assert "酸" not in restored["state_after"]["desired_tastes"]
    assert restored["constraint_validation"]["desired_tastes_passed"]


def test_explicit_exclusion_in_clarification_is_remembered(service, dinner):
    session, _ = dinner
    question = service.turn(session, {}, "口味重一点，但不要辣")
    assert question["needs_clarification"]
    conflict = service.turn(session, {}, "辣一点")
    assert conflict["needs_clarification"] and conflict["plan_diff"]["changed_count"] == 0
    result = service.turn(session, {}, "蒜香")
    assert result["commit_status"] == "COMMITTED" and "辣" in result["state_after"]["excluded_tastes"]
    assert all(service.current_validator.spicy.evaluate(service.repository.get(r["recipe_id"]))[0]
               for r in result["current_menu"])
