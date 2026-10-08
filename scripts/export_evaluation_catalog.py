"""Export the exact unmodified competition catalog's stable IDs for evaluator lookup."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.core import RecipeRepository


def main():
    repository = RecipeRepository.load()
    source = ROOT / "参考资料/recipes_sample_2000.csv"
    result = {"version": "competition-2026-10-08", "total": len(repository.recipes),
              "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
              "id_policy": "Original CSV has no official ID column; stable existing project content-hash IDs.",
              "recipes": [{"id": recipe.recipe_id, "name": recipe.name, "source_row": recipe.source_row}
                          for recipe in repository.recipes]}
    target = ROOT / "output/api/recipe-id-catalog.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Exported {len(repository.recipes)} source recipes: {target}")


if __name__ == "__main__":
    main()
