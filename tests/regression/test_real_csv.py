from app.core import RecipeAuthenticityGuard, RecipeRepository
from app.rag import DenseRetriever


def test_complete_real_csv_regression(tmp_path):
    repository = RecipeRepository.load()
    assert len(repository.recipes) == 2000
    assert len({x.recipe_id for x in repository.recipes}) == 2000
    assert all(x.ingredients for x in repository.recipes)
    assert RecipeAuthenticityGuard(repository).validate(repository.recipes)
    assert DenseRetriever(repository, index_dir=tmp_path).vectors.shape[0] == 2000
