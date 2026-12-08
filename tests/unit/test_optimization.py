from app.core import RecipeRepository, load_profiles
from app.optimization import HouseholdMenuOptimizer, CompatibilityMatrix


def test_compatibility_matrix_and_cpsat():
    repository = RecipeRepository.load()
    users = load_profiles()[:2]
    recipes = repository.recipes[:100]
    matrix = CompatibilityMatrix().build(users, recipes)
    assert set(matrix) == {"1", "2"}
    selected, report = HouseholdMenuOptimizer().optimize(recipes, users, matrix, 3)
    assert len(selected) == 3
    assert report["solver"] == "OR-Tools CP-SAT"
    for user in users:
        assert all(matrix[str(user["id"])][recipe.recipe_id].allowed for recipe in selected)
