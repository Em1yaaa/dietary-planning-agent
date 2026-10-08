import base64
import html
from pathlib import Path

from app.core import RecipeRepository
from app.product.services import RecipeImageService


def test_every_recipe_resolves_to_an_existing_local_image() -> None:
    repository = RecipeRepository.load()
    service = RecipeImageService()
    public_root = Path(__file__).resolve().parents[1] / "frontend" / "public"

    assert len(repository.recipes) == 2000
    generated_urls: set[str] = set()
    generated_bytes = 0
    for recipe in repository.recipes:
        image = service.resolve(recipe)
        assert image["url"] != service.placeholder
        if image["url"].startswith("/assets/images/recipes/"):
            assert (public_root / image["url"].lstrip("/")).is_file()
            continue
        assert image["url"].startswith("data:image/svg+xml;base64,")
        generated_urls.add(image["url"])
        encoded = image["url"].split(",", 1)[1]
        svg = base64.b64decode(encoded).decode()
        generated_bytes += len(svg.encode())
        assert recipe.name in html.unescape(svg)
        assert recipe.recipe_id in svg

    generated_count = sum(recipe.name not in service.curated for recipe in repository.recipes)
    assert len(generated_urls) == generated_count
    assert generated_bytes < 5 * 1024 * 1024
