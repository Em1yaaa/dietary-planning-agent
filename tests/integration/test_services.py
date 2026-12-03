from app.core import RecipeRepository, load_profiles
from app.recommendation import HouseholdMenuRecommender, SingleMealRecommendationService


def test_single_service_real_data():
    service = SingleMealRecommendationService(RecipeRepository.load())
    result = service.recommend(load_profiles()[0], "30分钟内的清淡晚餐", dish_count=3)
    assert len(result["menu"]) == 3
    assert result["validation"]["hard_constraints_passed"] is True
    assert result["validation"]["allergen_passed"] is True
    assert result["validation"]["recipe_authenticity_passed"] is True
    assert result["qualitative_nutrition"]["balanced"] is True
    assert result["qualitative_nutrition"]["structure_score"] == 1.0
    assert all(item["provenance"]["authentic"] for item in result["menu"])


def test_household_menu_for_members():
    service = HouseholdMenuRecommender(SingleMealRecommendationService(RecipeRepository.load()))
    result = service.recommend(load_profiles()[:2], "六个人，45分钟内，主菜考虑鱼", 4)
    assert len(result["menu"]) == 4
    assert result["optimization"]["solver"] == "OR-Tools CP-SAT"
    assert result["compatibility_matrix"]
    assert result["qualitative_nutrition"]["balanced"] is True
