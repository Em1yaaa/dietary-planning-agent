from app.core import AllergenValidator, RecipeRepository, load_profiles
from app.recommendation import SingleMealRecommendationService


def test_all_50_profiles_safety_and_authenticity_sweep() -> None:
    repository = RecipeRepository.load()
    service = SingleMealRecommendationService(repository)
    profiles = load_profiles()
    assert len(profiles) == 50
    violations = 0
    checked = 0
    for profile in profiles:
        result = service.recommend(profile, "安排一顿家常晚餐", dish_count=3)
        assert result["validation"]["recipe_authenticity_passed"]
        for item in result["menu"]:
            recipe = repository.get(item["recipe_id"])
            assert recipe is not None
            violations += len(AllergenValidator.validate(recipe, [str(x) for x in profile.get("过敏食材", [])]))
            checked += 1
    assert checked == 150
    assert violations == 0
