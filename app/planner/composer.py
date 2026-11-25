"""按餐桌结构组菜：每个位置只挑最合适的一道，并保证荤素、做法、主料不打架。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from app.conversation.dish_groups import dish_family_key
from app.conversation.nutrition import is_primary_staple
from app.core import Recipe
from app.optimization import SharedIngredientOptimizer
from app.planner.dish_profile import VEGETABLE_TERMS, DishProfileBook
from app.planner.structure import DINNER_FORBIDDEN_COURSES, Slot

# 同一主料在同一餐出现两次就腻了；这些按"主料家族"归并。
PROTEIN_FAMILIES: dict[str, tuple[str, ...]] = {
    "鸡": ("鸡", "鸡腿", "鸡胸", "鸡翅", "凤爪", "掌中宝", "仔鸡"),
    "鸭": ("鸭", "鸭掌", "鸭脖"),
    "牛": ("牛", "牛腩", "牛排", "牛肉", "里脊", "肥牛", "牛肚"),
    "羊": ("羊", "羊排", "羊肉"),
    "猪": ("猪", "排骨", "五花", "肉末", "肉馅", "里脊", "猪蹄", "肚", "肥肠", "狮子头", "肉糜"),
    "鱼": ("鱼", "鳕鱼", "鲈鱼", "带鱼", "黄鱼", "三文鱼", "石斑", "鳜鱼", "鱼片", "鱼丸"),
    "虾蟹": ("虾", "蟹", "龙虾", "小青龙", "波龙", "虾滑"),
    "贝类": ("蛤", "蛏", "扇贝", "蚝", "鲍鱼", "花甲", "青口"),
    "蛋": ("鸡蛋", "蛋", "鹌鹑蛋", "鸭蛋"),
    "豆腐": ("豆腐", "豆干", "腐竹", "豆皮", "素鸡"),
}

COLD_HINT_TERMS = ("凉拌", "拌", "沙拉", "冷盘", "白切", "口水", "冰镇", "拍黄瓜")
SPICY_HINT_TERMS = ("辣", "麻", "剁椒", "泡椒", "小米椒")
# 夜宵不该出现的重菜：宴席大菜、厚肉、腌制重盐。
NIGHT_HEAVY_TERMS = ("惠灵顿", "龙虾", "小青龙", "牛排", "羊排", "烤全羊", "肘子", "扣肉",
                     "东坡肉", "佛跳墙", "腊肠", "腊肉", "红烧肉", "回锅肉", "粉蒸肉",
                     "辣子鸡", "香锅", "干锅", "水煮鱼", "毛血旺", "烧烤")

# 能作为"谷薯主食"的实证：米面薯类真实出现在食材里。
STAPLE_EVIDENCE_TERMS = (
    "大米", "粳米", "糙米", "糯米", "黑米", "小米", "燕麦", "荞麦", "藜麦", "玉米",
    "红薯", "紫薯", "番薯", "地瓜", "马铃薯", "土豆", "山药", "芋头", "南瓜",
    "米粉", "河粉", "米线", "面条", "意面", "通心粉", "年糕", "馒头", "吐司", "面包",
)
STAPLE_FORBIDDEN_COURSES = frozenset(DINNER_FORBIDDEN_COURSES | {"OTHER"})


def _staple_evidence(recipe: Recipe) -> bool:
    return any(term in (recipe.ingredients_raw or "") for term in STAPLE_EVIDENCE_TERMS)


def _name_key(name: str) -> str:
    return "".join(str(name or "").split()).casefold()


@dataclass(slots=True)
class Composition:
    menu: list[Recipe]
    filled: dict[str, int]
    notes: list[str]


def _protein_family(recipe: Recipe) -> str | None:
    text = recipe.name + "|" + (recipe.ingredients_raw or "")
    for family, terms in PROTEIN_FAMILIES.items():
        if any(term in text for term in terms):
            return family
    return None


def _veggie_family(recipe: Recipe) -> str | None:
    """素菜的主蔬菜，用来避免'韭菜豆芽 + 韭菜香干'同框。"""
    for ingredient in recipe.ingredients:
        name = ingredient.canonical_name or ingredient.raw_name
        for term in VEGETABLE_TERMS:
            if term in name:
                return term
    return None


def _main_family(recipe: Recipe) -> str | None:
    return _protein_family(recipe) or _veggie_family(recipe)


def _method_set(recipe: Recipe) -> set[str]:
    methods = {method for method in (recipe.cooking_methods or []) if method}
    if not methods:
        for term in ("蒸", "炒", "炖", "煮", "烤", "煎", "焖", "凉拌", "炸"):
            if term in recipe.name or term in (recipe.steps_raw or ""):
                methods.add(term)
    return methods


def _is_spicy(recipe: Recipe) -> bool:
    if "辣" in (recipe.taste_tags or []):
        return True
    return any(term in recipe.name for term in SPICY_HINT_TERMS)


class MenuComposer:
    """Deterministic slot filling. No randomness: identical input → identical menu."""

    def __init__(self, book: DishProfileBook) -> None:
        self.book = book

    # ---------------------------------------------------------------- 槽位分桶
    def _pool_for(self, slot: Slot, candidates: list[Recipe], meal: str | None) -> list[Recipe]:
        if slot.allow:
            # 用户点名了形态（包子/粥/面包），这个位置就只放他要的。
            return [recipe for recipe in candidates if self.book.of(recipe).course in slot.allow]
        exact = [recipe for recipe in candidates if self.book.of(recipe).course == slot.course]
        if slot.course == "STAPLE":
            if meal == "早餐":
                # 早餐的主食就是包子、粥、饼、面包这些，不端意面上来。
                exact = [recipe for recipe in candidates
                         if self.book.of(recipe).course in {"RICE", "NOODLE", "BUN", "PORRIDGE",
                                                            "FLATBREAD", "BREAD", "DUMPLING"}]
            elif meal == "夜宵":
                # 夜宵要热乎好消化：一碗汤面、馄饨、粥优先；没有这些才退到饭和饼。
                hot = [recipe for recipe in candidates
                       if self.book.of(recipe).course in {"NOODLE", "WONTON", "PORRIDGE", "DUMPLING"}]
                if hot:
                    exact = hot
                else:
                    exact = [recipe for recipe in candidates
                             if self.book.of(recipe).course in {"RICE", "NOODLE", "PORRIDGE",
                                                                "DUMPLING", "WONTON", "FLATBREAD"}]
            else:
                # 正餐主食位只认"顶一顿饭"的谷薯：米饭、面食、含米面薯的饭类。
                # 粉丝汤、土豆配菜、面包吐司包子都不占正餐主食位。
                exact = [recipe for recipe in candidates
                         if self.book.of(recipe).course not in STAPLE_FORBIDDEN_COURSES
                         and is_primary_staple(recipe)]
        if slot.course == "MEAT_MAIN" and meal == "早餐":
            # 早餐的蛋白位是蛋奶豆，不是红烧肉和牛排。
            light = [recipe for recipe in exact if any(
                term in (recipe.name + recipe.ingredients_raw)
                for term in ("鸡蛋", "蛋", "牛奶", "酸奶", "豆浆", "豆腐", "豆干", "燕麦", "小米", "山药"))]
            if len(light) >= slot.count:
                return light
            exact = light + [recipe for recipe in exact if recipe not in light]
        if meal == "夜宵":
            # 夜宵要轻、要热乎：宴席大菜和厚肉不往这个时段放。
            light = [recipe for recipe in exact
                     if not any(term in recipe.name for term in NIGHT_HEAVY_TERMS)
                     and recipe.estimated_cooking_time <= 30]
            if light:
                exact = light
        if len(exact) >= slot.count:
            return exact
        # 池子不够时按语义最近的类别借，顺序即降级顺序。
        fallback = {
            "MEAT_MAIN": ["COLD", "SOUP", "VEG_SIDE"],
            "VEG_SIDE": ["COLD", "SOUP", "MEAT_MAIN"],
            "COLD": ["VEG_SIDE", "MEAT_MAIN"],
            "SOUP": ["VEG_SIDE", "MEAT_MAIN"],
            "STAPLE": ["VEG_SIDE"],
        }.get(slot.course, [])
        borrowed = list(exact)
        for course in fallback:
            extra = [recipe for recipe in candidates
                     if self.book.of(recipe).course == course and recipe not in borrowed]
            borrowed.extend(extra)
            if len(borrowed) >= slot.count:
                break
        return borrowed

    # ---------------------------------------------------------------- 单道打分
    def _score(self, recipe: Recipe, slot: Slot, meal: str | None, rank: int,
               chosen: list[Recipe], *, festive: bool, goals: set[str],
               style_ids: set[str] | None = None, shared: bool = False) -> float:
        book = self.book.of(recipe)
        value = 0.0
        # 检索相关性仍然主导，但角色匹配优先级更高，避免"相关性高但不像菜"。
        value -= rank * 0.35
        value += 12.0 * book.meal_fit.get(meal or "晚餐", 0.5)
        if slot.allow:
            # 用户点名了形态，先说到的那个优先。
            if book.course == slot.allow[0]:
                value += 24
            elif book.course in slot.allow:
                value += 10
        if slot.course == "STAPLE":
            if book.course == "RICE":
                value += 30
            elif book.course == "NOODLE":
                value += 22
            elif book.course == "DUMPLING":
                value += 8
            elif _staple_evidence(recipe):
                value += 6
            if meal == "早餐" and book.course in {"BUN", "PORRIDGE", "FLATBREAD", "BREAD"}:
                value += 18
            if meal == "夜宵":
                # "热乎点"是夜宵的核心诉求：汤面、馄饨、粥比一份炒饭更像夜宵。
                if book.course in {"NOODLE", "WONTON", "PORRIDGE", "DUMPLING"}:
                    value += 20
                elif book.course == "RICE":
                    value += 6
        if meal == "早餐" and slot.course == "MEAT_MAIN":
            # 早餐的蛋白位优先蛋奶豆，不要红烧肉。
            if any(term in (recipe.name + recipe.ingredients_raw)
                   for term in ("鸡蛋", "蛋", "牛奶", "酸奶", "豆浆", "豆腐", "燕麦")):
                value += 14
            value -= 10 * book.meal_fit.get("午餐", 1.0)
        if festive:
            value += 8 if "宴客" in book.scene else 0
            value -= 10 if "家常" in book.scene and recipe.name.endswith(("丝", "片")) else 0
        value += 4 * len(set(book.functions) & goals)
        # 用户点名了场景风格（家常、清淡、暖胃…）时，至少得有一道菜能举证。
        if style_ids and recipe.recipe_id in style_ids:
            value += 10
        # 用户说"别分开做两套"时，优先挑能和已有菜共用主料的那道。
        if shared and chosen:
            own = SharedIngredientOptimizer.core_ingredients(recipe)
            used = {ingredient for item in chosen
                    for ingredient in SharedIngredientOptimizer.core_ingredients(item)}
            value += 16 * len(own & used) - 6 * len(own - used)

        # 多样性：主料、做法、口味、家族
        family = _main_family(recipe)
        used_families = {_main_family(item) for item in chosen}
        if family and family in used_families:
            value -= 26
        used_methods: set[str] = set()
        for item in chosen:
            used_methods |= _method_set(item)
        new_methods = _method_set(recipe) - used_methods
        value += 6 * len(new_methods) if used_methods else 0
        if used_methods and not new_methods:
            value -= 7
        if any(_is_spicy(item) for item in chosen) and _is_spicy(recipe):
            value -= 12
        if any(dish_family_key(item) == dish_family_key(recipe) and dish_family_key(recipe) for item in chosen):
            value -= 30
        # 冷热搭配：一桌全是凉菜不好
        cold_chosen = sum(any(term in item.name for term in COLD_HINT_TERMS) for item in chosen)
        if any(term in recipe.name for term in COLD_HINT_TERMS) and cold_chosen >= max(1, len(chosen) // 2):
            value -= 14
        return value

    # ---------------------------------------------------------------- 角色兜底
    def ensure_roles(self, menu: list[Recipe], nutrition: Any, limit: int | None = None,
                     exclude_ids: set[str] | None = None, *, meal: str | None = None,
                     role_pools: dict[str, list[Recipe]] | None = None) -> tuple[list[Recipe], list[str]]:
        """一餐必须有蛋白质来源和蔬菜，缺了就补，不能靠"有菜就行"糊过去。

        早餐最容易出问题：一碗南瓜泥加一个面包，看着像一顿，实际一颗蛋白都没有。
        """
        if not nutrition or not menu or not role_pools:
            return menu, []
        exclude_ids = set(exclude_ids or set())
        taken_ids = {recipe.recipe_id for recipe in menu}
        taken_names = {_name_key(recipe.name) for recipe in menu}
        cap = limit or 12
        added: list[str] = []
        for role in ("PROTEIN", "VEGETABLE"):
            if any(role in nutrition.categories(recipe) for recipe in menu):
                continue
            # 补蔬菜就用素菜/凉菜，补蛋白就用荤菜；不能让汤和甜品顶位，
            # 否则补出来的是"三汤一饭"。
            allowed = {"VEGETABLE": {"VEG_SIDE", "COLD"}, "PROTEIN": {"MEAT_MAIN", "COLD"}}[role]
            has_soup = any(self.book.of(recipe).course == "SOUP" for recipe in menu)
            pool = [recipe for recipe in role_pools.get(role, [])
                    if recipe.recipe_id not in taken_ids and recipe.recipe_id not in exclude_ids
                    and _name_key(recipe.name) not in taken_names
                    and self.book.of(recipe).course in allowed
                    and not (has_soup and self.book.of(recipe).course == "SOUP")
                    and self.fit(recipe, meal) >= .5]
            if not pool:
                continue
            best = max(pool, key=lambda recipe: (12 * self.fit(recipe, meal)
                                                 - 4 * len(recipe.ingredients)))
            if len(menu) < cap:
                menu = menu + [best]
            else:
                # 顶掉同角色里最弱的一道：优先凉菜，其次素菜，再其次荤菜。
                for course in ("COLD", "VEG_SIDE", "MEAT_MAIN"):
                    indexes = [index for index, recipe in enumerate(menu)
                               if self.book.of(recipe).course == course
                               and role not in nutrition.categories(recipe)]
                    if indexes:
                        menu = list(menu)
                        menu[indexes[-1]] = best
                        break
                else:
                    continue
            taken_ids.add(best.recipe_id)
            taken_names.add(_name_key(best.name))
            added.append("蛋白质来源" if role == "PROTEIN" else "蔬菜")
        return menu, added

    def fit(self, recipe: Recipe, meal: str | None) -> float:
        return self.book.fit(recipe, meal)

    # ---------------------------------------------------------------- 谷薯兜底
    def ensure_staple(self, menu: list[Recipe], candidates: list[Recipe], nutrition: Any,
                      limit: int | None = None, exclude_ids: set[str] | None = None,
                      *, meal: str | None = None,
                      staple_pool: list[Recipe] | None = None) -> tuple[list[Recipe], bool]:
        """一餐必须有一份能吃饱的谷薯主食，没有就补一道，绝不拿包子/面包凑数。

        检索池常常只有几百道菜、里面可能一道米饭都没有，所以主食从全库主食池里取；
        宁可重复一天里用过的菜，也不能端出一桌没有主食的饭。
        """
        if not menu:
            return menu, False
        if any(is_primary_staple(recipe) for recipe in menu):
            return menu, False
        exclude_ids = set(exclude_ids or set())
        chosen_ids = {recipe.recipe_id for recipe in menu}
        taken_names = {_name_key(recipe.name) for recipe in menu}
        breakfast = meal == "早餐"
        if breakfast:
            forbidden: set[str] = set()
        elif meal == "夜宵":
            forbidden = set(STAPLE_FORBIDDEN_COURSES) - {"PORRIDGE"}
        else:
            forbidden = set(STAPLE_FORBIDDEN_COURSES)

        def pool_from(source: list[Recipe], *, strict: bool) -> list[Recipe]:
            result = []
            for recipe in source:
                if recipe.recipe_id in chosen_ids:
                    continue
                if strict and recipe.recipe_id in exclude_ids:
                    continue
                if strict and _name_key(recipe.name) in taken_names:
                    continue
                if self.book.of(recipe).course in forbidden:
                    continue
                if not is_primary_staple(recipe):
                    continue
                result.append(recipe)
            return result

        # 先严格（不重复、不撞名），再退到忽略跨餐次去重，最后退到只看全库。
        pool = pool_from(staple_pool or candidates, strict=True)
        if not pool:
            pool = pool_from(staple_pool or candidates, strict=False)
        if not pool and staple_pool:
            pool = pool_from(candidates, strict=False)
        if not pool:
            return menu, False

        # 优先真正的米饭/杂粮饭，其次薯类；避免再来一道完整盖饭。
        def preference(recipe: Recipe) -> int:
            course = self.book.of(recipe).course
            name = recipe.name
            if course == "RICE" and not any(term in name for term in ("拌饭", "盖浇", "煲仔", "焖饭")):
                return 3
            if any(term in name for term in ("南瓜", "红薯", "地瓜", "玉米", "山药", "芋头", "土豆", "紫薯")):
                return 2
            if course in {"RICE", "NOODLE"}:
                return 1
            return 0
        best = max(pool, key=preference)
        cap = limit or 12
        if len(menu) < cap:
            return menu + [best], True
        for course in ("COLD", "VEG_SIDE", "SOUP", "MEAT_MAIN"):
            for index, recipe in enumerate(menu):
                if self.book.of(recipe).course == course:
                    replaced = list(menu)
                    replaced[index] = best
                    return replaced, True
        return menu, False

    # ---------------------------------------------------------------- 多轮护栏
    def _replace_index(self, menu: list[Recipe], protected: set[str],
                       prefer: tuple[str, ...]) -> int | None:
        """挑一个"顶掉也不心疼"的位置：优先同角色有重复的，其次按 prefer 顺序。"""
        counts: dict[str, int] = {}
        for recipe in menu:
            course = self.book.of(recipe).course
            counts[course] = counts.get(course, 0) + 1
        for course in prefer:
            for index in reversed(range(len(menu))):
                recipe = menu[index]
                if recipe.recipe_id in protected or self.book.of(recipe).course != course:
                    continue
                return index
        for index in reversed(range(len(menu))):
            recipe = menu[index]
            course = self.book.of(recipe).course
            if recipe.recipe_id in protected:
                continue
            if counts.get(course, 0) > 1 and course not in {"STAPLE", "MEAT_MAIN"}:
                return index
        return None

    def repair_table(self, menu: list[Recipe], meal: str | None, *,
                     nutrition: Any = None, exclude_ids: set[str] | None = None,
                     protected_ids: set[str] | None = None,
                     staple_pool: list[Recipe] | None = None,
                     role_pools: dict[str, list[Recipe]] | None = None,
                     goals: set[str] | None = None) -> tuple[list[Recipe], list[str]]:
        """多轮改菜之后的护栏：一桌正餐不能没有主食，也不能只剩素菜。

        局部替换最容易出的事故：用户说"一个人想吃辣"，系统把唯一的一碗饭换成
        剁椒芋艿，菜单看着还是 5 道，其实整桌没有主食、没有主菜。
        """
        if not menu:
            return menu, []
        exclude_ids = set(exclude_ids or set())
        protected = set(protected_ids or set())
        menu = list(menu)
        notes: list[str] = []
        taken_ids = {recipe.recipe_id for recipe in menu}
        taken_names = {_name_key(recipe.name) for recipe in menu}

        def usable(recipe: Recipe) -> bool:
            return (recipe.recipe_id not in taken_ids and recipe.recipe_id not in exclude_ids
                    and _name_key(recipe.name) not in taken_names)

        # 1) 主食：正餐和夜宵必须有，早餐也必须有。
        if not any(is_primary_staple(recipe) for recipe in menu):
            if meal == "早餐":
                allowed = {"RICE", "NOODLE", "BUN", "PORRIDGE", "FLATBREAD", "BREAD", "DUMPLING"}
            elif meal == "夜宵":
                allowed = {"RICE", "NOODLE", "PORRIDGE", "DUMPLING", "WONTON", "FLATBREAD"}
            else:
                allowed = set()
            pool = [recipe for recipe in (staple_pool or [])
                    if usable(recipe) and is_primary_staple(recipe)
                    and (not allowed or self.book.of(recipe).course in allowed)]
            if pool:
                best = max(pool, key=lambda recipe: (3 if self.book.of(recipe).course == "RICE" else 1)
                           - 0.001 * len(recipe.ingredients))
                index = self._replace_index(menu, protected, ("COLD", "SOUP", "VEG_SIDE"))
                if index is not None:
                    taken_ids.discard(menu[index].recipe_id)
                    taken_names.discard(_name_key(menu[index].name))
                    menu[index] = best
                    taken_ids.add(best.recipe_id)
                    taken_names.add(_name_key(best.name))
                    notes.append("把最不占位的一道换成主食，保证这顿饭吃得饱")

        # 2) 主菜：正餐不能只剩素菜和汤。
        # 但"一碗面/一盘饺子配个小菜"本身就是一顿完整的饭，面就是这桌的主食兼主菜，
        # 这时候再塞一道芝士牛肉卷进去，反而把用户点的小菜挤掉了。
        noodle_meal = (len(menu) <= 3
                       and any(self.book.of(recipe).course in {"NOODLE", "DUMPLING", "WONTON"}
                               for recipe in menu)
                       and not any(self.book.of(recipe).course == "MEAT_MAIN" for recipe in menu))
        if meal not in {"早餐", "夜宵"} and not noodle_meal:
            has_main = any(self.book.of(recipe).course == "MEAT_MAIN" for recipe in menu)
            if not has_main and role_pools:
                pool = [recipe for recipe in role_pools.get("PROTEIN", [])
                        if usable(recipe) and self.book.of(recipe).course == "MEAT_MAIN"
                        and self.fit(recipe, meal) >= .5]
                if pool:
                    goals = goals or set()
                    best = max(pool, key=lambda recipe: 4 * len(set(self.book.of(recipe).functions) & goals)
                               - 0.001 * len(recipe.ingredients))
                    index = self._replace_index(menu, protected, ("COLD", "SOUP", "VEG_SIDE"))
                    if index is not None:
                        taken_ids.discard(menu[index].recipe_id)
                        taken_names.discard(_name_key(menu[index].name))
                        menu[index] = best
                        taken_ids.add(best.recipe_id)
                        taken_names.add(_name_key(best.name))
                        notes.append("补回一道主菜，避免整桌只剩素菜")

        if nutrition is not None:
            # limit = 当前道数：只允许"一换一"，不许悄悄把菜数撑大。
            menu, added = self.ensure_roles(menu, nutrition, len(menu), exclude_ids,
                                            meal=meal, role_pools=role_pools)
            notes.extend(f"补充一份{role}以构成完整餐盘" for role in added)
        return menu, notes

    # ---------------------------------------------------------------- 入口
    def compose(self, candidates: list[Recipe], slots: Iterable[Slot], meal: str | None,
                *, goals: set[str] | None = None, festive_people: int = 1,
                exclude_ids: set[str] | None = None, limit: int | None = None,
                nutrition: Any = None, required: list[Recipe] | None = None,
                exclude_names: set[str] | None = None,
                staple_pool: list[Recipe] | None = None,
                role_pools: dict[str, list[Recipe]] | None = None,
                style_ids: set[str] | None = None,
                shared_ingredients: bool = False) -> Composition:
        slots = [slot for slot in slots if slot.count > 0]
        exclude_ids = set(exclude_ids or set())
        # 题库里同名菜有多个来源行，必须按菜名去重，否则同一道菜会反复上桌。
        used_names = {_name_key(name) for name in (exclude_names or set())}
        rank = {recipe.recipe_id: index for index, recipe in enumerate(candidates)}
        festive = festive_people >= 5
        goals = goals or set()
        chosen: list[Recipe] = []
        chosen_ids: set[str] = set()
        notes: list[str] = []
        filled: dict[str, int] = {}
        cap = limit or 12
        # 每个菜品位置的容量。降级借菜时不能把汤借成三道，也不能借成全是凉菜。
        capacity: dict[str, int] = {}
        for slot in slots:
            capacity[slot.course] = capacity.get(slot.course, 0) + slot.count

        # 用户点名的菜先落位，再按结构补足其余位置。
        for recipe in required or []:
            if recipe.recipe_id in chosen_ids or recipe.recipe_id in exclude_ids:
                continue
            if len(chosen) >= cap:
                break
            chosen.append(recipe)
            chosen_ids.add(recipe.recipe_id)
            used_names.add(_name_key(recipe.name))

        for slot in slots:
            if slot.course == "STAPLE":
                # 用户点名的那道可能本身就是一份饭/面（番茄盖浇饭），它已经占了主食位。
                already = sum(1 for recipe in chosen if is_primary_staple(recipe))
            else:
                already = sum(1 for recipe in chosen if self.book.of(recipe).course == slot.course)
            need = slot.count - already
            filled[slot.course] = min(already, slot.count)
            if need <= 0 or len(chosen) >= cap:
                continue
            used = {course: 0 for course in capacity}
            for recipe in chosen:
                course = self.book.of(recipe).course
                used[course] = used.get(course, 0) + 1

            def within_capacity(recipe: Recipe) -> bool:
                course = self.book.of(recipe).course
                if course == slot.course:
                    return True
                # 借位上限：本来有专位的一类（汤、荤菜）用完就停，没有专位的一类最多补一道，
                # 否则一个空位会把整桌菜借成"三汤一饭"。
                return used.get(course, 0) < max(capacity.get(course, 0), 1)

            source = list(candidates)
            if slot.course == "STAPLE":
                # 主食位从全库主食池补，检索池里常常一道米饭都没有。
                extra = staple_pool if staple_pool is not None else self.book.staples
                seen_ids = {recipe.recipe_id for recipe in source}
                for extra_recipe in extra:
                    if extra_recipe.recipe_id in seen_ids:
                        continue
                    source.append(extra_recipe)
                    # 全库主食池里的菜不在检索池里，没有名次。若按 9999 计，
                    # 排序分会被扣到 -3500，于是永远选不上——夜宵明明有粥和汤面，
                    # 最后却只能端一份意大利饭上来。
                    rank.setdefault(extra_recipe.recipe_id, len(candidates))
            def family_ok(recipe: Recipe) -> bool:
                """同一主料别在一桌菜里重复上。

                用户说"主菜可以考虑鱼或者鸡翅"，结果端上来嫩烤鱼＋香辣烤鱼——
                两道鱼等于没做选择。小桌（≤3 道）同族只留一道，大桌最多两道。
                """
                family = _main_family(recipe)
                if not family:
                    return True
                same = sum(1 for item in chosen if _main_family(item) == family)
                return same < (1 if cap <= 3 else 2)

            pool = [recipe for recipe in self._pool_for(slot, source, meal)
                    if recipe.recipe_id not in chosen_ids and recipe.recipe_id not in exclude_ids
                    and _name_key(recipe.name) not in used_names
                    # 主食只占主食位。粥、饭、面跑去当"素菜"或"蛋白菜"，
                    # 会让一餐出现两道谷薯，整桌菜就散了。
                    and (slot.course == "STAPLE" or not is_primary_staple(recipe))
                    and family_ok(recipe)
                    and within_capacity(recipe)]
            taken = 0
            while pool and taken < need and len(chosen) < cap:
                best = max(pool, key=lambda recipe: self._score(
                    recipe, slot, meal, rank.get(recipe.recipe_id, 9999), chosen,
                    festive=festive, goals=goals, style_ids=style_ids,
                    shared=shared_ingredients))
                chosen.append(best)
                chosen_ids.add(best.recipe_id)
                used_names.add(_name_key(best.name))
                best_course = self.book.of(best).course
                used[best_course] = used.get(best_course, 0) + 1
                pool = [recipe for recipe in pool if recipe.recipe_id != best.recipe_id
                        and within_capacity(recipe)]
                taken += 1
            filled[slot.course] = min(already + taken, slot.count)
            if already + taken < slot.count:
                notes.append(f"{slot.label}只找到{already + taken}道可用真实菜谱")

        if nutrition is not None:
            chosen, added = self.ensure_staple(chosen, candidates, nutrition, limit,
                                               exclude_ids=exclude_ids, meal=meal,
                                               staple_pool=staple_pool)
            if added:
                notes.append("补充一道谷薯类主食以构成完整餐盘")
            chosen, roles_added = self.ensure_roles(chosen, nutrition, limit,
                                                    exclude_ids=exclude_ids, meal=meal,
                                                    role_pools=role_pools)
            for role in roles_added:
                notes.append(f"补充一份{role}以构成完整餐盘")

        return Composition(chosen, filled, notes)
