import unittest

from app.core import (
    AllergenOntology,
    Constraint,
    ConstraintConflictDetector,
    DietaryAgent,
    IngredientParser,
    RecipeAuthenticityGuard,
    RecipeRepository,
    load_profiles,
)


class CoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = RecipeRepository.load()

    def test_real_dataset(self):
        self.assertEqual(len(self.repo.recipes), 2000)
        self.assertEqual(self.repo.encoding, "gb18030")
        self.assertEqual(len({x.recipe_id for x in self.repo.recipes}), 2000)

    def test_same_name_different_ids(self):
        by_name = {}
        for recipe in self.repo.recipes:
            by_name.setdefault(recipe.name, []).append(recipe.recipe_id)
        duplicate = next(ids for ids in by_name.values() if len(ids) > 1)
        self.assertEqual(len(duplicate), len(set(duplicate)))

    def test_ingredient_parser(self):
        item = IngredientParser().parse("主料：花生碎20克（碾碎）")[0]
        self.assertEqual((item.canonical_name, item.amount, item.unit, item.preparation), ("花生", 20.0, "克", "碾碎"))

    def test_allergen_aliases(self):
        self.assertTrue(AllergenOntology.violates("海鲜", IngredientParser().parse("虾仁100克")))
        self.assertTrue(AllergenOntology.violates("螃蟹", IngredientParser().parse("蟹肉50克")))
        self.assertTrue(AllergenOntology.violates("鸡蛋", IngredientParser().parse("全蛋液30克")))

    def test_conflict(self):
        constraints = [Constraint("1", "INGREDIENT", "花生", "EXCLUDE", "HARD", "PROFILE"),
                       Constraint("2", "INGREDIENT", "花生", "REQUIRE", "SOFT", "CURRENT_QUERY")]
        self.assertEqual(len(ConstraintConflictDetector.detect(constraints)), 1)

    def test_authenticity_and_safety(self):
        agent = DietaryAgent(self.repo)
        profile = next(x for x in load_profiles() if x["过敏食材"])
        result = agent.recommend(profile, "晚餐清淡一点", 3)
        self.assertEqual(result["validation"]["allergen_violations"], 0)
        self.assertTrue(result["validation"]["recipe_authenticity"])
        self.assertTrue(RecipeAuthenticityGuard(self.repo).validate(self.repo.recipes[:10]))


if __name__ == "__main__":
    unittest.main()
