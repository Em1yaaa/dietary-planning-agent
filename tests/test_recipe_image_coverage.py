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
    operation_entries = {
        "高温快煮", "酸奶发酵", "乳化", "测试菜", "68℃慢煮", "气电灶测试菜谱",
        "果蔬清洗", "颠勺", "59℃慢煮", "停刀烧煮",
    }
    cover_only = set()
    generated_urls: set[str] = set()
    generated_bytes = 0
    for recipe in repository.recipes:
        image = service.resolve(recipe)
        assert image["url"] != service.placeholder
        if image["url"].startswith("/assets/images/recipes/"):
            assert (public_root / image["url"].lstrip("/")).is_file()
            continue
        assert image["url"].startswith("data:image/svg+xml;base64,")
        cover_only.add(recipe.name)
        generated_urls.add(image["url"])
        encoded = image["url"].split(",", 1)[1]
        svg = base64.b64decode(encoded).decode()
        generated_bytes += len(svg.encode())
        assert recipe.name in html.unescape(svg)
        assert recipe.recipe_id in svg

    catalog = service.catalog()
    names_by_file: dict[str, str] = {}
    assert not set(catalog).difference(recipe.recipe_id for recipe in repository.recipes)
    for recipe in repository.recipes:
        asset = catalog.get(recipe.recipe_id)
        if asset is None:
            continue
        assert asset["name"] == recipe.name
        assert names_by_file.setdefault(asset["file"], recipe.name) == recipe.name
        resolved = service.resolve(recipe)
        for key in ("url", "thumbnail_url"):
            file = public_root / resolved[key].lstrip("/")
            assert file.is_file()
            if file.suffix == ".webp":
                with file.open("rb") as image_file:
                    header = image_file.read(12)
                assert header[:4] == b"RIFF" and header[8:] == b"WEBP"
        if asset["kind"] == "photo":
            assert asset["page"].startswith("https://") and asset["ingredients"]
    generated_count = len(repository.recipes) - len(catalog)
    assert cover_only == operation_entries
    assert len(generated_urls) == generated_count
    assert generated_bytes < 5 * 1024 * 1024


def test_recipe_editor_image_overrides_the_catalog() -> None:
    recipe = RecipeRepository.load().recipes[0]
    image = RecipeImageService().resolve(recipe, {"local_image": "/new.webp", "image_source": "我的配图"})
    assert image == {"url": "/new.webp", "source": "我的配图"}
