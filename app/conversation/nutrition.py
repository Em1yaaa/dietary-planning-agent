from __future__ import annotations

from collections.abc import Iterable
from typing import ClassVar

from app.conversation.dish_groups import dish_family_key
from app.core import Recipe


# 只有这些形态才算"顶一顿饭的主食"。
PRIMARY_STAPLE_EXTRA_TERMS: tuple[str, ...] = ("肠粉", "烧麦", "烧卖", "凉皮", "麻薯", "糯米")

# 勾芡、裹粉、点心上的一点面粉都不算主食，这些信号必须先排除。
_NON_STAPLE_SIGNALS: tuple[str, ...] = ("粉丝", "粉条", "勾芡", "淀粉水")


def is_primary_staple(recipe: Recipe) -> bool:
    """这一道菜本身能不能顶一顿饭的主食。

    判定只看两件事：菜名点了主食（饭/面/粥/包子/饼…），或者第一主料就是米面薯。
    配料表里的一点土豆、面粉糊、勾芡用的淀粉都不算——否则一桌菜看起来"有主食"，
    实际端上来没有一口饭。组菜、营养校验、接口返回共用这一套口径。
    """
    name = "".join(str(recipe.name or "").split())
    if not name:
        return False
    if any(signal in name for signal in _NON_STAPLE_SIGNALS):
        return False
    terms = QualitativeNutritionEvaluator.staple_name_terms + PRIMARY_STAPLE_EXTRA_TERMS
    if any(term in name for term in terms) or name.endswith("饭"):
        return True
    if name.endswith("包") and any(
            term in (recipe.ingredients_raw or "") for term in QualitativeNutritionEvaluator.flour_terms):
        return True
    names = [ingredient.canonical_name or ingredient.raw_name for ingredient in recipe.ingredients]
    leading = names[0] if names else ""
    return bool(leading) and any(
        term in leading for term in QualitativeNutritionEvaluator.staple_ingredient_terms
    ) and not any(term in leading for term in QualitativeNutritionEvaluator.staple_ingredient_exceptions)


class QualitativeNutritionEvaluator:
    """Evaluate meal structure without inventing nutrient amounts."""

    required_categories: ClassVar[tuple[str, ...]] = ("STAPLE", "PROTEIN", "VEGETABLE")
    category_labels: ClassVar[dict[str, str]] = {
        "STAPLE": "谷薯类主食", "PROTEIN": "蛋白质来源", "VEGETABLE": "蔬菜",
        "FRUIT": "水果", "DAIRY": "奶类",
    }
    pantry_terms: ClassVar[tuple[str, ...]] = (
        "水", "食用油", "植物油", "盐", "糖", "白糖", "冰糖", "白砂糖", "淀粉", "生粉",
        "生抽", "老抽", "酱油", "料酒", "醋", "胡椒粉", "葱", "姜", "蒜", "鸡精", "味精",
        "蚝油", "鱼露", "蒸鱼豉油", "辣椒", "花椒", "豆豉", "豆瓣酱", "番茄酱", "沙茶酱",
    )
    staple_name_terms: ClassVar[tuple[str, ...]] = (
        "米饭", "炒饭", "焖饭", "盖饭", "粥", "面", "米粉", "河粉", "粉丝", "米线",
        "馒头", "窝头", "包子", "饺", "馄饨", "饼", "糕", "吐司", "面包", "饭团",
        "汤圆", "年糕", "糍粑", "粽", "薯饭",
    )
    staple_ingredient_terms: ClassVar[tuple[str, ...]] = (
        "大米", "粳米", "糙米", "糯米", "黑米", "小米", "燕麦", "荞麦", "藜麦", "玉米",
        "红薯", "紫薯", "番薯", "马铃薯", "土豆", "山药", "芋头", "米粉", "河粉", "米线",
        "面条", "意面", "通心粉", "年糕", "馒头", "吐司", "面包",
    )
    staple_ingredient_exceptions: ClassVar[tuple[str, ...]] = (
        "小米椒", "玉米油", "玉米淀粉", "玉米粉", "玉米糖浆", "米醋", "米酒",
    )
    flour_terms: ClassVar[tuple[str, ...]] = ("面粉", "高筋粉", "中筋粉", "低筋粉", "全麦粉")
    protein_terms: ClassVar[tuple[str, ...]] = (
        "猪", "牛", "羊", "鸡", "鸭", "鹅", "鸽", "兔", "肉", "排骨", "火腿", "培根", "香肠",
        "鱼", "虾", "蟹", "鱿鱼", "章鱼", "墨鱼", "贝", "蛤", "蚝", "花甲", "海参", "鲍鱼",
        "鸡蛋", "鸭蛋", "鹌鹑蛋", "蛋液", "牛奶", "酸奶", "奶酪", "豆腐", "豆干", "豆制品",
        "黄豆", "黑豆", "青豆", "毛豆", "鹰嘴豆", "芸豆", "蚕豆",
    )
    protein_exceptions: ClassVar[tuple[str, ...]] = (
        "鸡精", "鸡腿菇", "鱼露", "鱼腥草", "蒸鱼豉油", "牛蒡", "素鸡", "素肉", "蛋糕", "蛋挞", "肉桂", "肉豆蔻",
    )
    vegetable_terms: ClassVar[tuple[str, ...]] = (
        "白菜", "青菜", "生菜", "菠菜", "油菜", "菜心", "芹菜", "韭菜", "苋菜", "茼蒿", "空心菜",
        "西兰花", "花菜", "菜花", "卷心菜", "包菜", "娃娃菜", "芥蓝", "莴笋", "竹笋", "冬笋",
        "萝卜", "胡萝卜", "番茄", "西红柿", "茄子", "黄瓜", "冬瓜", "南瓜", "丝瓜", "苦瓜",
        "西葫芦", "青椒", "彩椒", "甜椒", "辣椒", "洋葱", "香菇", "蘑菇", "口蘑", "金针菇", "木耳",
        "莲藕", "芦笋", "秋葵", "豆角", "四季豆", "荷兰豆", "豌豆苗", "黄豆芽", "绿豆芽",
        "蒜薹", "茭白", "荸荠", "紫甘蓝", "海带", "紫菜",
    )
    fruit_terms: ClassVar[tuple[str, ...]] = (
        "苹果", "梨", "香蕉", "橙", "柑", "柚", "葡萄", "草莓", "蓝莓", "桃", "猕猴桃",
        "菠萝", "芒果", "火龙果", "西瓜", "哈密瓜", "木瓜", "山楂", "水果",
    )
    dairy_terms: ClassVar[tuple[str, ...]] = ("牛奶", "酸奶", "奶酪", "奶粉")

    def __init__(self) -> None:
        self._classification_cache: dict[str, dict[str, list[str]]] = {}
        self._category_cache: dict[str, set[str]] = {}

    @staticmethod
    def _contains(name: str, terms: Iterable[str]) -> bool:
        return any(term in name for term in terms)

    def _is_pantry(self, name: str) -> bool:
        return any(name == term or name.startswith(term) for term in self.pantry_terms)

    def classify_recipe(self, recipe: Recipe) -> dict[str, list[str]]:
        """Return category evidence from the dish name and parsed ingredients."""
        if recipe.recipe_id in self._classification_cache:
            return self._classification_cache[recipe.recipe_id]
        evidence: dict[str, list[str]] = {category: [] for category in self.category_labels}
        if self._contains(recipe.name, self.staple_name_terms):
            evidence["STAPLE"].append(f"菜名：{recipe.name}")
        for index, ingredient in enumerate(recipe.ingredients):
            name = ingredient.canonical_name or ingredient.raw_name
            if not name or self._is_pantry(name):
                continue
            if (self._contains(name, self.staple_ingredient_terms)
                    and not self._contains(name, self.staple_ingredient_exceptions)) or self._contains(name, self.flour_terms) and (
                self._contains(recipe.name, self.staple_name_terms)
                or index == 0 and (ingredient.amount is None or ingredient.amount >= 30)
            ):
                evidence["STAPLE"].append(name)
            if self._contains(name, self.protein_terms) and not self._contains(name, self.protein_exceptions):
                evidence["PROTEIN"].append(name)
            if self._contains(name, self.vegetable_terms):
                evidence["VEGETABLE"].append(name)
            if self._contains(name, self.fruit_terms):
                evidence["FRUIT"].append(name)
            if self._contains(name, self.dairy_terms):
                evidence["DAIRY"].append(name)
        if recipe.name.endswith(("蔬菜汁", "果蔬汁", "果汁", "奶昔", "冰沙", "蔬果汁")) or (
                recipe.name.endswith("汁") and any(term in recipe.steps_raw for term in ("榨汁", "过滤果渣", "破壁机"))):
            evidence["VEGETABLE"] = []
        classified = {category: list(dict.fromkeys(values)) for category, values in evidence.items() if values}
        self._classification_cache[recipe.recipe_id] = classified
        return classified

    def categories(self, recipe: Recipe) -> set[str]:
        if recipe.recipe_id not in self._category_cache:
            self._category_cache[recipe.recipe_id] = set(self.classify_recipe(recipe))
        return self._category_cache[recipe.recipe_id]

    def assign_required_roles(self, menu: list[Recipe]) -> dict[str, str]:
        """Assign each required role to a different dish.

        A mixed soup may contain rice, meat and vegetables, but it must not single-handedly
        make an otherwise incomplete table appear nutritionally complete.
        """
        best: dict[str, str] = {}

        def search(role_index: int, used: set[str], assigned: dict[str, str]) -> None:
            nonlocal best
            if len(assigned) > len(best):
                best = dict(assigned)
            if role_index >= len(self.required_categories):
                return
            role = self.required_categories[role_index]
            for recipe in menu:
                if recipe.recipe_id in used or role not in self.categories(recipe):
                    continue
                assigned[role] = recipe.recipe_id
                used.add(recipe.recipe_id)
                search(role_index + 1, used, assigned)
                used.remove(recipe.recipe_id)
                assigned.pop(role, None)
            search(role_index + 1, used, assigned)

        search(0, set(), {})
        return best

    def select_balanced(self, candidates: list[Recipe], count: int,
                        pinned: list[Recipe] | None = None) -> list[Recipe]:
        """Assign distinct staple, protein and vegetable roles when space permits."""
        if count <= 0:
            return []
        rank = {recipe.recipe_id: index for index, recipe in enumerate(candidates)}
        selected: list[Recipe] = []
        for recipe in pinned or []:
            if recipe.recipe_id in rank and recipe not in selected and len(selected) < count:
                selected.append(recipe)
        remaining = [recipe for recipe in candidates if recipe not in selected]
        assigned_roles = set(self.assign_required_roles(selected))

        for role in self.required_categories:
            if len(selected) >= count or role in assigned_roles:
                continue
            eligible = [recipe for recipe in remaining if role in self.categories(recipe)]
            if not eligible:
                continue

            def role_score(recipe: Recipe, role: str = role) -> tuple[float, int]:
                categories = self.categories(recipe)
                purity_bonus = 0
                if role == "VEGETABLE" and "PROTEIN" not in categories:
                    purity_bonus = 80
                elif role == "STAPLE" and self._contains(recipe.name, self.staple_name_terms):
                    purity_bonus = 45
                elif role == "PROTEIN" and "STAPLE" not in categories:
                    purity_bonus = 25
                family = dish_family_key(recipe)
                duplicate_family_penalty = 120 if family and any(
                    dish_family_key(selected_recipe) == family for selected_recipe in selected
                ) else 0
                return purity_bonus - duplicate_family_penalty - rank[recipe.recipe_id], -rank[recipe.recipe_id]

            chosen = max(eligible, key=role_score)
            selected.append(chosen)
            remaining.remove(chosen)
            assigned_roles.add(role)
        while remaining and len(selected) < count:
            used_families = {family for recipe in selected if (family := dish_family_key(recipe))}
            chosen = min(
                remaining,
                key=lambda recipe: (
                    int(bool(dish_family_key(recipe) and dish_family_key(recipe) in used_families)),
                    rank[recipe.recipe_id],
                ),
            )
            selected.append(chosen)
            remaining.remove(chosen)
        return selected[:count]

    def evaluate(self, menu: list[Recipe], health_goals: set[str] | None = None) -> dict[str, object]:
        classifications = [
            {"recipe_id": recipe.recipe_id, "name": recipe.name,
             "categories": sorted(self.categories(recipe)), "evidence": self.classify_recipe(recipe)}
            for recipe in menu
        ]
        covered = {category for item in classifications for category in item["categories"]}
        role_assignment = self.assign_required_roles(menu)
        missing = [category for category in self.required_categories if category not in role_assignment]
        score = len(role_assignment) / len(self.required_categories)
        fried = [recipe.name for recipe in menu
                 if any(term in recipe.document for term in ("油炸", "炸制", "煎炸"))]
        parts = [f"包含{self.category_labels[category]}" for category in self.required_categories
                 if category in covered]
        if not fried:
            parts.append("未识别到油炸菜品")
        if health_goals and "减脂" in health_goals:
            parts.append("优先采用较清淡的烹饪方式以适配减脂需求")
        for category in missing:
            label = self.category_labels[category]
            parts.append(f"{label}仅出现在混合菜中，可另配一份" if category in covered else f"建议补充{label}")
        return {
            "mode": "QUALITATIVE_MEAL_STRUCTURE",
            "reference": "中国居民平衡膳食餐盘（2022）",
            "required_categories": list(self.required_categories),
            "required_category_labels": [self.category_labels[x] for x in self.required_categories],
            "covered_categories": sorted(covered), "missing_categories": missing,
            "role_assignment": role_assignment,
            "covered_required_count": len(role_assignment),
            "structure_score": score, "balanced": not missing,
            "has_staple": "STAPLE" in covered, "has_protein": "PROTEIN" in covered,
            "has_vegetable": "VEGETABLE" in covered, "has_fruit": "FRUIT" in covered,
            "has_dairy": "DAIRY" in covered, "dish_classification": classifications,
            "fried_dishes": fried, "quantitative_available": False,
            "quantitative_reason": "本项评价主食、蛋白质来源与蔬菜的搭配。摄入估算与缺项详见本餐的逐人分量。",
            "summary": "，".join(parts) + "。",
        }
