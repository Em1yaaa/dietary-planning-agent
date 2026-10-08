import pytest

from app.conversation import ConversationState, MinimalChangePlanner
from app.conversation.intent import ConversationIntent, ConversationIntentParser, IntentAction, TargetScope
from app.conversation.patch import ConversationStatePatcher
from app.conversation.validation import CurrentMenuValidator
from app.core import RecipeRepository
from app.recommendation import SingleMealRecommendationService

PARSER_CASES = [
    ("今晚吃啥", "INITIAL_PLAN", "晚餐"), ("简单点的早餐", "INITIAL_PLAN", "早餐"),
    ("中午吃清爽点", "INITIAL_PLAN", "午餐"), ("暖胃一点", "ADD_CONSTRAINT", None),
    ("家常一点", "ADD_CONSTRAINT", None), ("不要太麻烦", "ADD_CONSTRAINT", None),
    ("别太甜", "ADD_CONSTRAINT", None), ("十分钟左右", "ADD_CONSTRAINT", None),
    ("半小时内", "ADD_CONSTRAINT", None), ("整体45分钟内", "ADD_CONSTRAINT", None),
    ("不想吃虾", "EXCLUDE_INGREDIENT", None), ("不要虾", "EXCLUDE_INGREDIENT", None),
    ("别放虾", "EXCLUDE_INGREDIENT", None), ("虾就算了", "EXCLUDE_INGREDIENT", None),
    ("想吃虾", "INCLUDE_INGREDIENT", None), ("不想吃辣的", "EXCLUDE_TASTE", None),
    ("别做辣的", "EXCLUDE_TASTE", None), ("不要辣", "EXCLUDE_TASTE", None),
    ("换一道辣的", "REPLACE_ONE", None), ("其中一个换成辣一点的", "REPLACE_ONE", None),
    ("全部来辣的", "REPLAN_ALL", None), ("重新来一套", "REPLAN_ALL", None),
    ("这个方案都不要", "REPLAN_ALL", None), ("撤销", "UNDO", None),
    ("回到上一版", "ROLLBACK", None), ("最近没什么精神", "ADD_CONSTRAINT", None),
    ("老人牙口不好", "ADD_CONSTRAINT", None), ("有点仪式感", "ADD_CONSTRAINT", None),
    ("热乎点的夜宵", "INITIAL_PLAN", "夜宵"), ("四菜一汤营养均衡", "INITIAL_PLAN", None),
    ("一家四口吃晚饭", "INITIAL_PLAN", "晚餐"), ("两个人吃午饭", "INITIAL_PLAN", "午餐"),
]


@pytest.mark.parametrize(("message", "action", "meal"), PARSER_CASES)
def test_parser_semantic_matrix(message: str, action: str, meal: str | None) -> None:
    result = ConversationIntentParser().parse(message, [], action != "INITIAL_PLAN")
    assert result.action.value == action
    if meal: assert result.meal_type == meal


REPOSITORY = RecipeRepository.load()
RECOMMENDER = SingleMealRecommendationService(REPOSITORY)
VALIDATOR = CurrentMenuValidator(RECOMMENDER)
TIME_RECIPES = sorted(REPOSITORY.recipes, key=lambda x: x.estimated_cooking_time)[:10] + sorted(
    REPOSITORY.recipes, key=lambda x: x.estimated_cooking_time, reverse=True)[:10]


@pytest.mark.parametrize("recipe", TIME_RECIPES, ids=lambda x: x.recipe_id)
def test_current_menu_validator_time_evidence(recipe) -> None:
    state = ConversationState("validator")
    state.max_dish_time_minutes = recipe.estimated_cooking_time
    exact = VALIDATOR.validate([recipe], {}, state)
    assert exact.passed
    assert exact.dish_results[0].evidence["time_minutes"] == recipe.estimated_cooking_time
    state.max_dish_time_minutes = max(0, recipe.estimated_cooking_time - 1)
    state.time_tolerance_minutes = 0
    below = VALIDATOR.validate([recipe], {}, state)
    assert below.passed is (recipe.estimated_cooking_time == 0)


PLANNER_CASES = [(size, invalid) for size in range(1, 9) for invalid in range(size)]


@pytest.mark.parametrize(("size", "invalid_index"), PLANNER_CASES)
def test_minimal_change_planner_matrix(size: int, invalid_index: int) -> None:
    old = [f"old-{x}" for x in range(size)]
    candidates = [f"new-{x}" for x in range(size + 2)]
    result, diff = MinimalChangePlanner().patch(old, candidates, {old[invalid_index]}, size)
    assert len(result) == size
    assert set(old) - {old[invalid_index]} <= set(result)
    assert diff.remove == [old[invalid_index]]
    assert len(diff.add) == 1


PATCH_CASES = [
    ("include", "虾"), ("include", "鱼"), ("include", "鸡翅"), ("include", "鸡蛋"), ("include", "番茄"),
    ("exclude", "虾"), ("exclude", "鱼"), ("exclude", "鸡翅"), ("exclude", "鸡蛋"), ("exclude", "番茄"),
    ("style", "HOME_STYLE"), ("style", "LOW_COMPLEXITY"), ("style", "LIGHT_FRESH"),
    ("style", "WARM_STOMACH"), ("style", "SOFT_TEXTURE"), ("health", "补气血"),
    ("health", "减脂"), ("taste", "辣"), ("sweet", "LOW_OR_MODERATE"), ("time", "10"),
]


@pytest.mark.parametrize(("kind", "value"), PATCH_CASES)
def test_constraint_patch_matrix(kind: str, value: str) -> None:
    kwargs = {}
    action = IntentAction.ADD_CONSTRAINT
    if kind == "include": action, kwargs = IntentAction.INCLUDE_INGREDIENT, {"include_ingredients": [value]}
    elif kind == "exclude": action, kwargs = IntentAction.EXCLUDE_INGREDIENT, {"exclude_ingredients": [value]}
    elif kind == "style": kwargs = {"style_preferences": [value]}
    elif kind == "health": kwargs = {"health_goals": [value]}
    elif kind == "taste": action, kwargs = IntentAction.EXCLUDE_TASTE, {"exclude_tastes": [value]}
    elif kind == "sweet": kwargs = {"sweetness_level": value}
    elif kind == "time": kwargs = {"max_dish_time_minutes": int(value)}
    state = ConversationState(f"patch-{kind}-{value}")
    patch = ConversationStatePatcher().apply(state, ConversationIntent(action=action, target_scope=TargetScope.MENU, **kwargs), 1)
    assert patch.added


CONFLICT_PAIRS = (
    [(f"想吃{value}", f"不想吃{value}", "ingredient", value) for value in ("虾", "鱼", "鸡翅", "鸡蛋", "番茄")]
    + [("不要辣", phrase, "taste", "辣") for phrase in ("还是可以吃辣", "可以吃辣", "稍微来点辣", "现在想吃辣", "改成可以吃辣")]
    + [(first, second, "time", expected) for first, second, expected in (
        ("十分钟内", "半小时内也行", 30), ("半小时内", "十分钟内", 10), ("20分钟内", "40分钟内", 40),
        ("45分钟内", "15分钟内", 15), ("60分钟内", "30分钟内", 30))]
) * 2


@pytest.mark.parametrize(("first", "second", "kind", "expected"), CONFLICT_PAIRS)
def test_latest_constraint_overrides_previous(first: str, second: str, kind: str, expected) -> None:
    parser = ConversationIntentParser(); patcher = ConversationStatePatcher(); state = ConversationState("override")
    patcher.apply(state, parser.parse(first, [], True), 1)
    patcher.apply(state, parser.parse(second, [], True), 2)
    if kind == "ingredient":
        assert expected in state.excluded_ingredients and expected not in state.desired_ingredients
    elif kind == "taste":
        assert expected not in state.excluded_tastes
    else:
        assert state.max_dish_time_minutes == expected
