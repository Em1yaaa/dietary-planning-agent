from dataclasses import replace

import pytest

from app.conversation import ConversationState, ConversationStore
from app.conversation.service import ConversationAgentService
from app.conversation.style_evidence import simple_preparation
from app.core import RecipeRepository
from app.llm import LLMParseResult
from app.recommendation import SingleMealRecommendationService


@pytest.fixture(scope="module")
def service():
    repo = RecipeRepository.load()
    return ConversationAgentService(repo, SingleMealRecommendationService(repo), ConversationStore())


def test_weekend_dinner_changes_cuisine_without_becoming_a_banquet(service):
    session = "weekend-at-home"
    query = "周末想在家吃得有点仪式感，但我又不想做太复杂。"
    local = service.parser.parse(query, [], False)
    parsed = LLMParseResult(intent="INITIAL_PLAN", preferences=[
        {"type": "STYLE", "value": x} for x in ("PRESENTABLE", "HOSTING", "HOME_STYLE", "WESTERN_STYLE")
    ])
    intent = service._merge_semantic_intent(local, parsed, [], False, query)
    assert set(intent.style_preferences) == {"PRESENTABLE", "LOW_COMPLEXITY"}
    profile = {"过敏食材": ["海鲜"]}
    for msg, cuisine in ((query, "WESTERN_STYLE"), ("还是想要中式的，有仪式感就行", "CHINESE_STYLE")):
        result = service.turn(session, profile, msg, 4, intent_override=intent if msg == query else None)
        assert result["commit_status"] == "COMMITTED"
        assert result["validation"]["allergen_passed"]
        assert all(simple_preparation(r) and service.current_validator.supports_style(r, cuisine)
                   for r in service._recipes([d["recipe_id"] for d in result["current_menu"]]))
        assert "HOSTING" not in result["state_after"]["style_preferences"]
    assert "HOSTING" in service.parser.parse("周末请客吃饭", [], False).style_preferences
    excluded = service.turn(session, profile, "想有仪式感，但不要西餐", 4)
    assert "NO_WESTERN" in excluded["state_after"]["style_preferences"]
    assert not any(service.current_validator.supports_style(service.repository.get(d["recipe_id"]), "WESTERN_STYLE")
                   for d in excluded["current_menu"])


def test_plain_swaps_keep_a_side_and_explicit_requests_can_change_it(service, monkeypatch):
    names = ["牛筋彩椒串", "鱼香杏鲍菇", "西红柿豆腐羹", "排骨焖饭"]
    lookup = {r.name: r for r in service.repository.recipes}
    ids = [lookup[name].recipe_id for name in names]
    assert not simple_preparation(lookup["排骨焖饭"])
    assert not service.current_validator.supports_style(lookup["鱼香杏鲍菇"], "PRESENTABLE")
    state = service.store.get("swap-dinner-side")
    state.save_version(ids)
    state.dish_count = len(ids)
    state.style_preferences.update({"LOW_COMPLEXITY", "PRESENTABLE"})
    current = names[1]
    for _ in range(2):
        result = service.turn(state.conversation_id, {}, f"把{current}换一道，其他菜保持不变", 4)
        assert result["commit_status"] == "COMMITTED"
        menu = result["current_menu"]
        assert [d["recipe_id"] for i, d in enumerate(menu) if i != 1] == ids[:1] + ids[2:]
        assert service._swap_role(service.repository.get(menu[1]["recipe_id"])) == "VEG_SIDE"
        current = menu[1]["name"]
    dumpling = lookup["柳叶蒸饺"]
    monkeypatch.setattr(service, "_rank_candidates", lambda *_: [dumpling.recipe_id])
    blocked = service.turn(state.conversation_id, {}, f"把{current}换一道，其他菜保持不变", 4)
    assert blocked["needs_clarification"] and blocked["plan_diff"]["changed_count"] == 0
    requested = service.turn(state.conversation_id, {}, f"把{current}换成饺子，其他菜保持不变", 4)
    assert requested["commit_status"] == "COMMITTED"
    assert requested["current_menu"][1]["recipe_id"] == dumpling.recipe_id


@pytest.mark.parametrize("style,positive,negative", [
    ("WARM_STOMACH", "小米粥", "蘑菇菠菜意大利饭"),
    ("HOT_SERVING", "意式肉酱面", "凉拌海带丝"),
    ("SOFT_TEXTURE", "芙蓉蒸蛋", "意式肉酱面"),
    ("LIGHT", "白灼芥蓝", "凉拌海带丝"),
    ("LIGHT_FRESH", "白灼芥蓝", "火腿蒸芥菜"),
])
def test_dish_style_evidence_agrees_in_ranking_validation_and_chips(service, style, positive, negative):
    good, bad = [next(r for r in service.repository.recipes if r.name == name) for name in (positive, negative)]
    state = ConversationState("evidence")
    state.style_preferences.add(style)
    intent = service.parser.parse("安排一餐", [], False).model_copy(update={"style_preferences": [style]})
    assert service._rank_candidates([bad.recipe_id, good.recipe_id], intent, state, {})[0] == good.recipe_id
    for r, expected in [(good, True), (bad, False)]:
        result = service.final_validator.validate([r], {}, state)
        assert result["style_checks"][style] is expected
        assert service._menu_satisfies([r], intent) is expected
        assert bool(service.current_validator.matched_requirements(r, state, result)) is expected


def test_finishing_step_outweighs_preparation_heat(service):
    base = next(r for r in service.repository.recipes if r.name == "小米粥")
    chilled = replace(base, steps_raw="第1步：煮熟。；第2步：冷藏两小时后取出食用。")
    for style in ("HOT_SERVING", "WARM_STOMACH"):
        assert not service.current_validator.supports_style(chilled, style)


def test_temperature_alone_does_not_create_a_health_preference(service):
    text = "晚上有点饿，想吃个热乎点的夜宵"
    parsed = LLMParseResult(intent="INITIAL_PLAN", preferences=[
        {"type": "STYLE", "value": value} for value in ("HOT_SERVING", "WARM_STOMACH")
    ])
    intent = service._merge_semantic_intent(service.parser.parse(text, [], False), parsed, [], False, text)
    assert intent.style_preferences == ["HOT_SERVING"]
    profile = {"过敏食材": ["海鲜"]}
    result = service.turn("hot-late-meal", profile, text, 2, intent_override=intent)
    assert result["commit_status"] == "COMMITTED"
    assert any(service.current_validator.supports_style(service.repository.get(r["recipe_id"]), "WARM_STOMACH")
               for r in result["current_menu"])
    assert all("暖胃" not in label for r in result["current_menu"] for label in r["matched_requirements"])


def test_named_swaps_recover_context_from_a_legacy_menu(service):
    state = service.store.get("legacy-warm-swap")
    names = ["意式肉酱面", "火腿蒸芥菜"]
    ids = [next(r.recipe_id for r in service.repository.recipes if r.name == name) for name in names]
    state.save_version(ids)
    state.meal_type = "夜宵"
    state.dish_count = 2
    state.style_preferences.update({"HOT_SERVING", "WARM_STOMACH"})
    seen = {names[0]}
    for _ in range(2):
        result = service.turn(state.conversation_id, {"过敏食材": ["海鲜"]},
                              f"把{names[0]}换一道，其他菜保持不变", 2)
        assert result["commit_status"] == "COMMITTED"
        first, kept = result["current_menu"]
        updated_ids = [first["recipe_id"], kept["recipe_id"]]
        assert [d["recipe_id"] for d in result["intake_plan"]["dishes"]] == updated_ids
        assert set(result["intake_plan"]["participants"][0]["portions"]) == set(updated_ids)
        assert kept["recipe_id"] == ids[1]
        assert result["validation"]["allergen_passed"]
        assert any(label.startswith("暖胃偏好 · ") for label in first["matched_requirements"])
        assert all("暖胃" not in label for label in kept["matched_requirements"])
        assert first["name"] not in seen
        names[0] = first["name"]
        seen.add(first["name"])


def seeded_menu(service, session, first="鱼香春卷"):
    names = [first, "豆腐皮素菜卷", "当归北芪瘦肉汤", "苹果八宝饭"]
    ids = [next(r.recipe_id for r in service.repository.recipes if r.name == name) for name in names]
    state = service.store.get(session)
    state.save_version(ids)
    state.dish_count = len(ids)
    state.style_preferences.add("BLOOD_QI_SUPPORT")
    return ids


def test_consecutive_named_swaps_change_only_the_requested_position(service):
    session = "successive-single-swaps"
    ids = seeded_menu(service, session)
    for slot in (0, 1):
        target = service.repository.get(ids[slot]).name
        result = service.turn(session, {}, f"把{target}换一道，其他菜保持不变", 4)
        updated = [dish["recipe_id"] for dish in result["current_menu"]]
        assert result["commit_status"] == "COMMITTED"
        assert len(updated) == len(ids)
        assert [i for i, (a, b) in enumerate(zip(ids, updated)) if a != b] == [slot]
        assert result["plan_diff"]["removed"] == [ids[slot]]
        assert result["plan_diff"]["added"] == [updated[slot]]
        assert target in result["assistant_message"]
        ids = updated


def test_explicit_name_wins_over_extra_model_target(service):
    session = "model-added-second-target"
    ids = seeded_menu(service, session, first="甜烧白")
    message = "把豆腐皮素菜卷换一道，其他菜保持不变"
    intent = service.parser.parse(message, service._recipes(ids), True)
    intent.target_recipe_names = ["豆腐皮素菜卷", "甜烧白"]
    result = service.turn(session, {}, message, 4, intent_override=intent)
    assert result["plan_diff"]["removed"] == [ids[1]]
    assert [r["recipe_id"] for r in result["current_menu"]][0] == ids[0]


def test_no_safe_single_replacement_keeps_original_menu(service, monkeypatch):
    session = "single-swap-without-candidate"
    ids = seeded_menu(service, session)
    monkeypatch.setattr(service, "_rank_candidates", lambda *_: ids)
    result = service.turn(session, {}, "把第三道换一道，其他菜保持不变", 4)
    assert result["needs_clarification"] and result["commit_status"] == "ROLLED_BACK"
    assert result["plan_diff"]["changed_count"] == 0
    assert service.store.get(session).current_menu == ids
    assert service.store.get(session).menu_version == 1


def test_ordinal_and_followup_refer_to_the_same_slot(service):
    session = "swap-and-swap-again"
    ids = seeded_menu(service, session)
    for message in ("把第三道换一道", "把刚换的再换一道"):
        response = service.turn(session, {}, message, 4)
        assert response["plan_diff"]["removed"] == [ids[2]]
        ids[2] = response["plan_diff"]["added"][0]
        assert service.store.get(session).display_order == ids


@pytest.mark.parametrize("subject", ["第九道", "不在菜单里的菜名"])
def test_unresolved_single_target_does_not_replace_another_dish(service, subject):
    session = f"unknown-{subject}"
    ids = seeded_menu(service, session)
    result = service.turn(session, {}, f"把{subject}换一道，其他菜保持不变", 4)
    assert result["needs_clarification"]
    assert result["plan_diff"]["changed_count"] == 0
    assert service.store.get(session).current_menu == ids


def test_repeated_swaps_never_reoffer_a_dish_from_either_slot(service):
    session = "light-dinner-repeated-swaps"
    names = ["黄芪汽锅鸡", "蚕豆炒韭菜", "乌米饭", "芙蓉蒸蛋"]
    ids = [next(r.recipe_id for r in service.repository.recipes if r.name == name) for name in names]
    state = service.store.get(session)
    state.save_version(ids)
    state.style_preferences.update({"HOME_STYLE", "LIGHT_FRESH"})
    seen = set(names)
    for slot in (1, 1, 3, 3, 3, 1):
        target = service.repository.get(ids[slot]).name
        result = service.turn(session, {}, f"把{target}换一道，其他菜保持不变", 4)
        menu = result["current_menu"]
        assert result["commit_status"] == "COMMITTED"
        assert result["plan_diff"]["removed"] == [ids[slot]]
        assert menu[slot]["name"] not in seen
        seen.add(menu[slot]["name"])
        ids[slot] = menu[slot]["recipe_id"]
        assert [r["recipe_id"] for r in menu] == ids


def test_exhausted_same_name_variants_do_not_change_another_slot(service, monkeypatch):
    session = "swapped-dish-aliases"
    original = seeded_menu(service, session, first="蚝油生菜")
    aliases = [r for r in service.repository.recipes if r.name == "蚝油生菜"]
    assert len(aliases) >= 2
    result = service.turn(session, {}, "把蚝油生菜换一道，其他菜保持不变", 4)
    assert result["plan_diff"]["removed"] == [original[0]]
    before = service.store.get(session)
    rank = service._rank_candidates
    monkeypatch.setattr(service, "_rank_candidates", lambda ids, *args: rank(
        [recipe.recipe_id for recipe in aliases], *args))
    result = service.turn(session, {}, "把第二道换一道，其他菜保持不变", 4)
    after = service.store.get(session)
    assert result["commit_status"] == "ROLLED_BACK"
    assert result["needs_clarification"]
    assert after.current_menu == before.current_menu and after.menu_version == before.menu_version
    assert after.menu_history == before.menu_history
    assert service._allowed_recipes(aliases, {}, after) == []
    assert service._allowed_recipes(aliases, {}, service.store.get("another-dinner")) == aliases


def test_undo_restores_menu_and_only_rewinds_the_last_swap(service):
    session = "undo-second-swap"
    original = seeded_menu(service, session)
    first = service.turn(session, {}, "把第一道换一道", 4)
    first_menu = [r["recipe_id"] for r in first["current_menu"]]
    assert first["plan_diff"]["removed"] == [original[0]]
    second = service.turn(session, {}, "把第二道换一道", 4)
    assert second["plan_diff"]["removed"] == [original[1]]
    undo = service.turn(session, {}, "撤销上一步", 4)
    state = service.store.get(session)
    assert [r["recipe_id"] for r in undo["current_menu"]] == first_menu == state.display_order
    assert [r.recipe_id for r in service._allowed_recipes(service._recipes(original[:2]), {}, state)] == [original[1]]


def test_two_diners_keep_spice_shared_ingredients_and_time_across_turns(service):
    session = "two-diners-shared-dinner"
    state = service.store.get(session)
    state.people_count, state.dish_count, state.meal_type = 2, 4, "晚餐"
    names = ["拉丝洋葱圈", "西红柿豆腐羹", "小米炖菌菇", "土豆蒸饭"]
    recipes = [next(r for r in service.repository.recipes if r.name == name) for name in names]
    state.save_version([r.recipe_id for r in recipes])
    assert not service.current_validator.spicy.spicy_option(recipes[0])
    greens = next(r for r in service.repository.recipes if r.name == "白灼芥蓝")
    assert not service.current_validator.matches_choice_ingredient(greens, "鱼")
    fish_balls = next(r for r in service.repository.recipes if r.name == "牛奶麻辣烫")
    assert not service.current_validator.matches_choice_ingredient(fish_balls, "鱼")
    for turn, query in enumerate((
        "一个人想吃辣，一个人一点辣都不想碰。",
        "最好大部分食材能共用，我不想分开做两套，主菜可以考虑鱼或者鸡翅。",
        "然后整体别超过45分钟，太麻烦的不行",
    )):
        result = service.turn(session, {}, query, 4)
        assert result["commit_status"] == "COMMITTED"
        validation = result["constraint_validation"]
        members = validation["member_constraints"]
        assert members["split_tastes"] and members["spicy_dishes"] and members["non_spicy_dishes"]
        for dish in result["current_menu"]:
            labels = dish["matched_requirements"]
            assert ("辣味选择" in labels) == (dish["name"] in members["spicy_dishes"])
            assert ("不辣选择" in labels) == (dish["name"] in members["non_spicy_dishes"])
            expected = [key for key, names in validation["ingredient_reuse"]["shared_dishes"].items()
                        if turn >= 1 and dish["name"] in names]
            assert [label for label in labels if label.startswith("共用")] == (["共用" + "、".join(expected)] if expected else [])
            assert not any("45 分钟" in label for label in labels)
        assert any(name in result["assistant_message"] for name in members["spicy_dishes"])
        assert any(name in result["assistant_message"] for name in members["non_spicy_dishes"])
        if turn == 0:
            assert result["plan_diff"]["changed_count"] == 1
        else:
            assert validation["choice_groups"][0]["passed"]
            assert validation["ingredient_reuse"]["covered_dishes"] >= 2
            assert any(name in result["assistant_message"] for name in validation["ingredient_reuse"]["shared_dishes"])
        if turn == 2:
            assert validation["estimated_total_minutes"] <= validation["max_total_time_minutes"] == 45
            assert all(d["estimated_minutes"] <= 30 for d in result["current_menu"])


def test_model_routed_member_preferences_edit_the_existing_dinner(service, monkeypatch):
    from app.chain.pipeline import DietChain
    from app.llm import LLMParseResult

    ids = seeded_menu(service, "existing-model-routed-dinner")
    names = [r.name for r in service._recipes(ids)]
    def parse(message, context):
        assert context["has_plan"] and context["current_menu_names"] == names
        return LLMParseResult(intent="INITIAL_PLAN", constraints=[
            {"type": "TASTE", "operator": "EXCLUDE", "value": "辣"},
        ]), {}

    monkeypatch.setattr(service.semantic_provider, "parse_turn", parse)
    chain = DietChain(service, intent_llm=object(), threshold=1.01)
    routed = chain.intent_chain.invoke("一个人想吃辣，一个人一点辣都不想碰。", names, has_plan=True)
    assert routed.source == "LLM"
    assert routed.intent.action.value == "ADD_CONSTRAINT"
    assert set(routed.intent.member_constraints) == {"MEMBER_SPICY", "MEMBER_NO_SPICY"}
    assert routed.intent.exclude_tastes == []
