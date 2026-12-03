from __future__ import annotations

import re
from enum import Enum
from typing import Any, ClassVar

from pydantic import BaseModel, Field

from app.conversation.dish_groups import infer_referenced_dish_group
from app.conversation.ontology import FoodCategoryOntology

# 这些别名指向的是"具体某样食材"，不是"整个类目"。用户说"不吃鸡蛋"时只该排除鸡蛋。
CONCRETE_INGREDIENT_ALIASES: frozenset[str] = frozenset({
    "鸡蛋", "鸭蛋", "鹅蛋", "鹌鹑蛋", "皮蛋", "咸蛋",
    "牛奶", "豆腐", "豆浆", "豆干", "腐竹", "虾", "虾仁", "鱼",
})
MEAL_TYPE_ALIASES: dict[str, str] = {    "BREAKFAST": "早餐", "早餐": "早餐", "早饭": "早餐",
    "LUNCH": "午餐", "午餐": "午餐", "午饭": "午餐", "中午": "午餐",
    "DINNER": "晚餐", "晚餐": "晚餐", "晚饭": "晚餐", "今晚": "晚餐",
    "SNACK": "夜宵", "LATE_NIGHT": "夜宵", "夜宵": "夜宵", "宵夜": "夜宵",
}
STYLE_ALIASES: dict[str, str] = {
    "LOW_COMPLEXITY": "LOW_COMPLEXITY", "简单": "LOW_COMPLEXITY", "快手": "LOW_COMPLEXITY",
    "操作简便": "LOW_COMPLEXITY", "别太难做": "LOW_COMPLEXITY",
    "HOME_STYLE": "HOME_STYLE", "家常": "HOME_STYLE",
    "LIGHT": "LIGHT", "清淡": "LIGHT", "淡口": "LIGHT",
    "LIGHT_FRESH": "LIGHT_FRESH", "清爽": "LIGHT_FRESH", "开胃清爽": "LIGHT_FRESH",
    "SUMMER_FRIENDLY": "SUMMER_FRIENDLY", "夏季适宜": "SUMMER_FRIENDLY", "适合夏天": "SUMMER_FRIENDLY",
    "WARM_STOMACH": "WARM_STOMACH", "暖胃": "WARM_STOMACH",
    "MILD_SIDE_DISH": "MILD_SIDE_DISH", "不抢味": "MILD_SIDE_DISH", "清淡小菜": "MILD_SIDE_DISH",
    "PRESENTABLE": "PRESENTABLE", "正式": "PRESENTABLE", "仪式感": "PRESENTABLE",
    "HOSTING": "HOSTING", "体面/招待": "HOSTING", "招待": "HOSTING", "宴客": "HOSTING",
    "WESTERN_STYLE": "WESTERN_STYLE", "西式": "WESTERN_STYLE", "西餐": "WESTERN_STYLE",
    "CHINESE_STYLE": "CHINESE_STYLE", "中式": "CHINESE_STYLE", "中餐": "CHINESE_STYLE",
    "NO_WESTERN": "NO_WESTERN", "NO_CHINESE": "NO_CHINESE",
    "HOT_SERVING": "HOT_SERVING", "热乎": "HOT_SERVING", "温热": "HOT_SERVING",
    "FAT_LOSS": "FAT_LOSS", "减脂": "FAT_LOSS", "控制体重": "FAT_LOSS",
    "BALANCED": "BALANCED", "营养均衡": "BALANCED",
    "SOFT_TEXTURE": "SOFT_TEXTURE", "软烂": "SOFT_TEXTURE", "老人友好": "SOFT_TEXTURE",
    "BLOOD_QI_SUPPORT": "BLOOD_QI_SUPPORT", "补气血": "BLOOD_QI_SUPPORT",
    "PACKABLE": "PACKABLE", "便当": "PACKABLE", "带饭友好": "PACKABLE", "便当/带饭友好": "PACKABLE",
    "SHARED_INGREDIENTS": "SHARED_INGREDIENTS", "食材共用": "SHARED_INGREDIENTS",
    "食材共用/减少重复采购": "SHARED_INGREDIENTS", "食材共用/一锅多做": "SHARED_INGREDIENTS",
    "LOW_SODIUM": "LOW_SODIUM", "低盐": "LOW_SODIUM",
    "APPETIZING": "APPETIZING", "下饭": "APPETIZING",
    "SMALL_PORTION": "SMALL_PORTION", "别太撑": "SMALL_PORTION",
}
DISH_TYPE_ALIASES: dict[str, str] = {
    "SOUP": "SOUP", "汤": "SOUP", "汤羹": "SOUP",
    "NOODLE": "NOODLE", "面": "NOODLE", "面食": "NOODLE",
    "SIDE_DISH": "SIDE_DISH", "小菜": "SIDE_DISH", "配菜": "SIDE_DISH",
    "STAPLE": "STAPLE", "主食": "STAPLE", "PROTEIN": "PROTEIN", "蛋白质": "PROTEIN",
    "VEGETABLE": "VEGETABLE", "蔬菜": "VEGETABLE",
}
INGREDIENT_ALIASES: dict[str, str] = {
    "西红柿": "番茄", "蕃茄": "番茄", "马铃薯": "土豆", "洋芋": "土豆", "蛋": "鸡蛋", "大虾": "虾", "河虾": "虾",
    "基围虾": "虾", "明虾": "虾", "青虾": "虾", "鲜虾": "虾", "虾仁": "虾", "蟹": "螃蟹",
}


def normalize_meal_type(value: str | None) -> str | None:
    if value is None:
        return None
    token = str(value).strip()
    return MEAL_TYPE_ALIASES.get(token.upper()) or MEAL_TYPE_ALIASES.get(token)


def normalize_style(value: str) -> str | None:
    token = str(value).strip()
    direct = STYLE_ALIASES.get(token.upper()) or STYLE_ALIASES.get(token)
    if direct:
        return direct
    return next((normalized for alias, normalized in STYLE_ALIASES.items() if alias in token), None)


def normalize_dish_type(value: str) -> str | None:
    token = str(value).strip()
    return DISH_TYPE_ALIASES.get(token.upper()) or DISH_TYPE_ALIASES.get(token)


def normalize_sweetness(value: str | None) -> str | None:
    if value is None:
        return None
    token = str(value).strip().upper()
    if token in {"LOW", "LOW_OR_MODERATE", "NOT_TOO_SWEET", "LESS_SWEET"}:
        return "LOW_OR_MODERATE"
    if any(term in str(value) for term in ("不太甜", "别太甜", "不过甜", "少甜", "低糖", "甜腻", "太甜")):
        return "LOW_OR_MODERATE"
    return None


def normalize_ingredient(value: str) -> str:
    token = str(value).strip()
    return INGREDIENT_ALIASES.get(token, token)


class IntentAction(str, Enum):
    INITIAL_PLAN = "INITIAL_PLAN"
    ADD_CONSTRAINT = "ADD_CONSTRAINT"
    UPDATE_CONSTRAINT = "UPDATE_CONSTRAINT"
    REMOVE_CONSTRAINT = "REMOVE_CONSTRAINT"
    INCLUDE_INGREDIENT = "INCLUDE_INGREDIENT"
    EXCLUDE_INGREDIENT = "EXCLUDE_INGREDIENT"
    INCLUDE_TASTE = "INCLUDE_TASTE"
    EXCLUDE_TASTE = "EXCLUDE_TASTE"
    REPLACE_ONE = "REPLACE_ONE"
    REPLACE_SPECIFIC_DISH = "REPLACE_SPECIFIC_DISH"
    REPLACE_MATCHING_DISHES = "REPLACE_MATCHING_DISHES"
    ADD_DISH = "ADD_DISH"
    REMOVE_DISH = "REMOVE_DISH"
    REJECT_DISH = "REJECT_DISH"
    REJECT_PLAN = "REJECT_PLAN"
    REPLAN_ALL = "REPLAN_ALL"
    UNDO = "UNDO"
    ROLLBACK = "ROLLBACK"
    QUERY_PLAN = "QUERY_PLAN"
    ASK_ABOUT_DISH = "ASK_ABOUT_DISH"
    ASK_ABOUT_MENU = "ASK_ABOUT_MENU"
    CONFIRM = "CONFIRM"
    GENERAL_CHAT = "GENERAL_CHAT"
    CLARIFY = "CLARIFY"


class TargetScope(str, Enum):
    ONE_DISH = "ONE_DISH"
    SPECIFIC_DISH = "SPECIFIC_DISH"
    MATCHING_DISHES = "MATCHING_DISHES"
    MENU = "MENU"
    WHOLE_PLAN = "WHOLE_PLAN"
    CONVERSATION = "CONVERSATION"
    MEMBER = "MEMBER"


class ConstraintPatchModel(BaseModel):
    type: str
    operator: str
    value: str | int | list[str]
    tolerance: int | None = None
    persistence: str = "CONVERSATION"


class ConversationIntent(BaseModel):
    action: IntentAction
    target_scope: TargetScope | None = None
    target_recipe_ids: list[str] = Field(default_factory=list)
    target_recipe_names: list[str] = Field(default_factory=list)
    include_ingredients: list[str] = Field(default_factory=list)
    exclude_ingredients: list[str] = Field(default_factory=list)
    include_tastes: list[str] = Field(default_factory=list)
    taste_adjustments: dict[str, int] = Field(default_factory=dict)
    exclude_tastes: list[str] = Field(default_factory=list)
    cooking_methods: list[str] = Field(default_factory=list)
    health_goals: list[str] = Field(default_factory=list)
    meal_type: str | None = None
    max_dish_time_minutes: int | None = None
    max_total_time_minutes: int | None = None
    sweetness_level: str | None = None
    spiciness_level: str | None = None
    style_preferences: list[str] = Field(default_factory=list)
    desired_dish_types: list[str] = Field(default_factory=list)
    available_ingredients: list[str] = Field(default_factory=list)
    ingredient_policy: str | None = None
    choice_groups: list[dict[str, Any]] = Field(default_factory=list)
    menu_blueprint: dict[str, int] = Field(default_factory=dict)
    dish_group_counts: dict[str, int] = Field(default_factory=dict)
    exclude_categories: list[str] = Field(default_factory=list)
    allow_categories: list[str] = Field(default_factory=list)
    cardinality: list[dict[str, Any]] = Field(default_factory=list)
    dish_count: int | None = None
    people_count: int | None = None
    member_constraints: list[str] = Field(default_factory=list)
    participant_contexts: list[dict[str, Any]] = Field(default_factory=list)
    replace_count: int | None = None
    semantic_preferences: list[str] = Field(default_factory=list)
    patches: list[ConstraintPatchModel] = Field(default_factory=list)
    confidence: float = 1.0
    needs_clarification: bool = False
    clarification_question: str | None = None

    @property
    def max_time_minutes(self) -> int | None:
        return self.max_dish_time_minutes or self.max_total_time_minutes


class SemanticPreferenceResolver:
    mapping: ClassVar[dict[str, str]] = {
        "简单": "LOW_COMPLEXITY", "别太难做": "LOW_COMPLEXITY", "不要太麻烦": "LOW_COMPLEXITY",
        "太麻烦": "LOW_COMPLEXITY", "家常": "HOME_STYLE", "清爽": "LIGHT_FRESH",
        "适合夏天": "SUMMER_FRIENDLY", "暖胃": "WARM_STOMACH", "不抢味": "MILD_SIDE_DISH",
        "别太抢味": "MILD_SIDE_DISH", "不太抢味": "MILD_SIDE_DISH", "别抢味": "MILD_SIDE_DISH",
        "味道别太重": "MILD_SIDE_DISH", "清淡小菜": "MILD_SIDE_DISH",
        "仪式感": "PRESENTABLE", "正式": "PRESENTABLE", "热乎": "HOT_SERVING",
        "减脂": "FAT_LOSS", "营养均衡": "BALANCED", "牙口不好": "SOFT_TEXTURE",
        "没什么精神": "BLOOD_QI_SUPPORT", "补气血": "BLOOD_QI_SUPPORT", "带去公司": "PACKABLE",
        "胃口不太好": "LIGHT_FRESH", "清淡": "LIGHT", "下饭": "APPETIZING",
        "淡口": "LIGHT",
        "软烂": "SOFT_TEXTURE", "好嚼": "SOFT_TEXTURE", "容易嚼": "SOFT_TEXTURE",
        "热腾腾": "HOT_SERVING", "热汤热饭": "HOT_SERVING", "暖和一下胃": "WARM_STOMACH",
        "食材能共用": "SHARED_INGREDIENTS", "不想分开做": "SHARED_INGREDIENTS",
        "食材尽量共用": "SHARED_INGREDIENTS", "尽量共用食材": "SHARED_INGREDIENTS",
        "同一批食材": "SHARED_INGREDIENTS", "控制体重": "FAT_LOSS", "管理体重": "FAT_LOSS",
        "别费事": "LOW_COMPLEXITY", "省事": "LOW_COMPLEXITY", "操作简便": "LOW_COMPLEXITY",
        "不想做太复杂": "LOW_COMPLEXITY", "不想太复杂": "LOW_COMPLEXITY",
        "别太复杂": "LOW_COMPLEXITY", "别做太复杂": "LOW_COMPLEXITY",
        "别整得太难做": "LOW_COMPLEXITY", "别搞得太难": "LOW_COMPLEXITY",
        "体面": "PRESENTABLE", "别太撑": "SMALL_PORTION",
    }

    def resolve(self, text: str) -> list[str]:
        styles = [value for phrase, value in self.mapping.items() if phrase in text]
        for match in re.finditer(r"西餐|西式|中餐|中式|招待|宴客|请客|待客|客人来|来客人|朋友来家|请(?:几[个位]?人|朋友|同事|亲友|亲戚)(?:来|到)家", text):
            prefix = text[max(0, match.start() - 6):match.start()]
            word = match.group()
            negated = re.search(r"(?:不想|不要|不喜欢|不|不用|别)(?:做|吃|选|走|搞|想吃)?(?:一顿)?$", prefix)
            if word in {"西餐", "西式", "中餐", "中式"}:
                if negated:
                    styles.append("NO_WESTERN" if word.startswith("西") else "NO_CHINESE")
                else:
                    styles = [s for s in styles if s not in {"WESTERN_STYLE", "CHINESE_STYLE"}]
                    styles.append("WESTERN_STYLE" if word.startswith("西") else "CHINESE_STYLE")
            elif not negated:
                styles.append("HOSTING")
        for clause in re.split(r"[，。！？；,.!?;]", text):
            if re.search(r"(?:不要|不想|不用|别).*?(?:共用|公用|同一种)", clause):
                continue
            if re.search(r"食材[共公]用|[共公]用(?:一种)?(?:食材|主料)|(?:两|2)道菜.*同一种(?:食材|主料)", clause):
                styles.append("SHARED_INGREDIENTS")
        return list(dict.fromkeys(styles))


class ConversationIntentParser:
    ingredient_aliases: ClassVar[dict[str, str]] = {
        **INGREDIENT_ALIASES,
    }
    ingredient_vocabulary: ClassVar[tuple[str, ...]] = (
        "花生", "鸡蛋", "牛奶", "虾", "螃蟹", "海鲜", "豆制品", "芒果", "鱼", "鸡翅", "番茄", "土豆",
        "牛肉", "猪肉", "鸡肉", "鸭肉", "羊肉", "豆腐", "豆皮", "香干", "茄子", "白菜", "青菜",
        "菠菜", "芹菜", "莴笋", "冬瓜", "南瓜", "黄瓜", "萝卜", "胡萝卜", "香菇", "木耳",
        "米饭", "大米", "小米", "面条", "面粉", "燕麦", "玉米", "红薯", "山药", "西兰花",
    )
    chinese_numbers: ClassVar[dict[str, int]] = {
        "一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
        "十": 10, "半小时": 30,
    }

    def __init__(self, ontology: FoodCategoryOntology | None = None) -> None:
        self.semantic = SemanticPreferenceResolver()
        self.ontology = ontology or FoodCategoryOntology()

    def parse(self, message: str, current_menu: list[Any], has_plan: bool) -> ConversationIntent:
        text = message.strip()
        names = [x.name for x in current_menu]
        matched = [name for name in names if name in text or self._short_name(name) in text]
        if re.search(r"撤销|撤回", text):
            return ConversationIntent(action=IntentAction.UNDO, target_scope=TargetScope.CONVERSATION)
        if re.search(r"回到上一版|上一版好|回滚", text):
            return ConversationIntent(action=IntentAction.ROLLBACK, target_scope=TargetScope.CONVERSATION)
        if has_plan and re.fullmatch(r"(?:好|好的|可以|行|没问题|就这样|确认|按这个来)[。！! ]*", text):
            return ConversationIntent(action=IntentAction.CONFIRM, target_scope=TargetScope.MENU)
        question = bool(re.search(r"吗[？?。 ]*$|呢[？?。 ]*$|辣不辣|怎么样|为什么|适合吗|能吃吗", text))
        if has_plan and question and matched:
            return ConversationIntent(
                action=IntentAction.ASK_ABOUT_DISH,
                target_scope=TargetScope.SPECIFIC_DISH,
                target_recipe_names=matched,
            )
        if has_plan and question and re.search(r"这个菜|这道菜", text):
            return ConversationIntent(action=IntentAction.ASK_ABOUT_DISH, target_scope=TargetScope.SPECIFIC_DISH)
        if has_plan and question and re.search(r"菜单|这套|搭配", text):
            return ConversationIntent(action=IntentAction.ASK_ABOUT_MENU, target_scope=TargetScope.MENU)
        if re.search(r"这个方案(?:都)?不要|全部换掉|(?:这几个|这些菜|整套)都不要|重新(?:给我)?一套|重新推荐|重新来", text):
            return ConversationIntent(action=IntentAction.REPLAN_ALL, target_scope=TargetScope.WHOLE_PLAN)
        if matched and re.search(r"不想吃这个|不要了|换掉|不要|替换", text):
            return ConversationIntent(action=IntentAction.REPLACE_SPECIFIC_DISH, target_scope=TargetScope.SPECIFIC_DISH,
                                      target_recipe_names=matched, replace_count=len(matched))
        if re.search(r"这个不要|这道不要", text) and not matched:
            return ConversationIntent(action=IntentAction.CLARIFY, target_scope=TargetScope.SPECIFIC_DISH,
                                      confidence=.3, needs_clarification=True,
                                      clarification_question="你想换掉哪一道？目前菜单是" + "、".join(names) + "。")
        ingredients = self._ingredients(text)
        matching = [x.name for x in current_menu if any(self._has_ingredient(x, target) for target in ingredients)]
        if re.search(r"这个.*菜.*换掉", text) and len(matching) == 1:
            return ConversationIntent(action=IntentAction.REPLACE_SPECIFIC_DISH, target_scope=TargetScope.SPECIFIC_DISH,
                                      target_recipe_names=matching, replace_count=1)
        if re.search(r"换(?:一|1)道|换(?:一|1)个|其中一(?:道|个)|(?:第[一二三四五六七八九十两\d]+|最后一)[道个][^，。；]*换|换掉(?:第[一二三四五六七八九十两\d]+|最后一)[道个]", text) or (matched and "换成" in text):
            subject, _, replacement = text.partition("换")
            replacement = re.split(r"[，,。；;]", replacement, maxsplit=1)[0]
            tastes = [x for x in ("辣", "酸", "甜", "清淡") if x in replacement and f"不{x}" not in replacement]
            return ConversationIntent(action=IntentAction.REPLACE_ONE, target_scope=TargetScope.ONE_DISH,
                                      target_recipe_names=[name for name in matched if self._short_name(name) in subject],
                                      include_ingredients=self._ingredients(replacement) if replacement.startswith(("成", "为")) else [],
                                      include_tastes=tastes, replace_count=1,
                                      patches=[ConstraintPatchModel(type="TASTE", operator="MATCH_ONE", value=tastes)])
        if re.search(r"全部换|都换成|全部来", text):
            tastes = [x for x in ("辣", "酸", "甜", "清淡") if x in text]
            return ConversationIntent(action=IntentAction.REPLAN_ALL, target_scope=TargetScope.WHOLE_PLAN, include_tastes=tastes)
        if has_plan and re.search(r"别全是(?:肉|荤)|不要全是(?:肉|荤)", text):
            return ConversationIntent(
                action=IntentAction.UPDATE_CONSTRAINT,
                target_scope=TargetScope.MATCHING_DISHES,
                cardinality=[{"type": "MAX", "target_type": "FOOD_CATEGORY",
                              "target": "MEAT_DISH", "value": max(0, len(current_menu) - 1)}],
                confidence=.98,
            )
        if has_plan and re.search(r"少来点主食|主食少一点|少点主食", text):
            current = sum(self.ontology.matches(recipe, "STAPLE") for recipe in current_menu)
            return ConversationIntent(
                action=IntentAction.UPDATE_CONSTRAINT,
                target_scope=TargetScope.MATCHING_DISHES,
                cardinality=[{"type": "MAX", "target_type": "FOOD_CATEGORY",
                              "target": "STAPLE", "value": max(0, current - 1)}],
                confidence=.98,
            )
        if re.search(r"取消不吃|取消不要|取消不辣|取消.*忌|还是可以吃", text):
            return ConversationIntent(action=IntentAction.REMOVE_CONSTRAINT, target_scope=TargetScope.CONVERSATION,
                                      include_ingredients=ingredients, include_tastes=["辣"] if "辣" in text else [])
        cardinality = self._cardinality(text, current_menu)
        if cardinality is not None:
            category, expected, operator = cardinality
            base = self._parse_constraints(text, has_plan)
            base.action = IntentAction.UPDATE_CONSTRAINT
            base.target_scope = TargetScope.MATCHING_DISHES
            base.cardinality.append({
                "type": operator,
                "target_type": "FOOD_CATEGORY" if category != "DISH" else "DISH",
                "target": category,
                "value": expected,
            })
            base.patches.append(ConstraintPatchModel(
                type=f"{operator}_COUNT", operator=operator, value=[category, str(expected)],
            ))
            base.confidence = .99
            return base
        category_mentions = self.ontology.detect_mentions(text)
        if category_mentions and re.search(r"(?:也|还是)?可以吃|能吃了|取消.*(?:不吃|不要)", text):
            categories = [category for category, _ in category_mentions]
            base = self._parse_constraints(text, has_plan)
            base.action = IntentAction.REMOVE_CONSTRAINT
            base.target_scope = TargetScope.CONVERSATION
            base.allow_categories = categories
            base.confidence = .99
            return base
        if category_mentions and re.search(r"不想吃|不吃|不要|别吃|别给|就算了|换掉所有|全部换掉", text):
            # 否定只在同一句里生效："四菜一汤……小孩不吃辣"不是在说"不要汤"。
            # 之前按整句判断，谁提一句"不吃辣"，整桌连汤都被排除了。
            categories: list[str] = []
            concrete: list[str] = []
            segments = [segment for segment in re.split(r"[，。！？；,.!?;]+", text) if segment]
            for segment in segments:
                if not re.search(r"不想吃|不吃|不要|别吃|别给|算了|换掉|全部换掉|忌|戒", segment):
                    continue
                # "不吃鸡蛋"说的是那一样食材，不是"所有蛋类菜"：只排除食材，
                # 否则连蛋挞、蛋花汤都会被一并清掉。别名"蛋"落在具体食材词里时，
                # 以具体食材为准。
                hits = [word for word in CONCRETE_INGREDIENT_ALIASES if word in segment]
                for category, alias in category_mentions:
                    if alias not in segment:
                        continue
                    if any(alias in word for word in hits):
                        concrete.extend(word for word in hits if alias in word)
                    else:
                        categories.append(category)
            categories = list(dict.fromkeys(categories))
            concrete = list(dict.fromkeys(concrete))
            if not categories and not concrete:
                return self._parse_constraints(text, has_plan)
            base = self._parse_constraints(text, has_plan)
            base.target_scope = TargetScope.MATCHING_DISHES
            base.exclude_categories = categories
            if concrete:
                base.exclude_ingredients = list(dict.fromkeys([*base.exclude_ingredients, *concrete]))
                base.action = IntentAction.EXCLUDE_INGREDIENT
            else:
                base.action = IntentAction.ADD_CONSTRAINT
            base.confidence = .99
            return base
        return self._parse_constraints(text, has_plan)

    def _cardinality(self, text: str, current_menu: list[Any]) -> tuple[str, int, str] | None:
        compact = re.sub(r"\s+", "", text)
        # Durations, diner counts and meal portions have separate dimensions.
        # Their numbers and comparators cannot set the number of dishes.
        quantity = r"[零一二两三四五六七八九十\d]+"
        compact = re.sub(rf"(?:最多|至少|最少|至多|不少于|不超过|别超过)?"
                         rf"(?:{quantity}|半)(?:个?小时|分钟|个?人(?:份)?|[份顿](?:早|午|晚)(?:餐|饭))", "", compact)
        number_matches = list(re.finditer(r"([零一二两三四五六七八九十\d]+)(?:个|道|份|种|碗)?", compact))
        parsed_numbers = [(match, self._number(match.group(1))) for match in number_matches]
        valid_numbers = [(match, value) for match, value in parsed_numbers
                         if value is not None and 0 <= value <= 12]
        if not valid_numbers:
            return None
        _, parsed_value = valid_numbers[-1]
        value = int(parsed_value)
        mentions = self.ontology.detect_mentions(compact)
        target = mentions[0][0] if mentions else (
            "SPICY_DISH" if re.search(r"辣的", compact) else
            ("DISH" if re.search(r"道菜|个菜|样菜", compact) else "")
        )
        if not target:
            group = infer_referenced_dish_group(compact, current_menu)
            target = self.ontology.canonical(group or "") or ""
        if not target:
            return None
        if re.search(r"再来|再加|加一道|添一道", compact):
            operator = "ADD"
        elif re.search(r"至少|最少|不少于", compact):
            operator = "MIN"
        elif re.search(r"最多|至多|不超过|别超过|只留|保留|就够|够了|足够|只要|只来|不用那么多|可以吃|就行|即可", compact):
            operator = "MAX"
        elif re.search(r"正好|恰好|就要|改成|必须", compact):
            operator = "EXACT"
        else:
            return None
        return target, value, operator

    def _dish_group_count(self, text: str, current_menu: list[Any]) -> tuple[str, int] | None:
        compact = re.sub(r"\s+", "", text)
        if not re.search(r"只要|只留|保留|留下|最多|至多|就够|够了|足够|就行|即可|改成|来[一二两三四五六七八九十\d]+|要[一二两三四五六七八九十\d]+", compact):
            return None
        group = infer_referenced_dish_group(compact, current_menu)
        if not group:
            return None
        escaped = re.escape(group)
        aliases = [escaped]
        # The inferred canonical label may be represented by a shorter noun in the sentence.
        if group == "面食": aliases.extend(("面", "面条"))
        elif group == "米饭": aliases.append("饭")
        elif group == "饺子": aliases.append("饺")
        elif group == "汤": aliases.append("汤羹")
        group_pattern = "(?:" + "|".join(sorted(set(aliases), key=len, reverse=True)) + ")"
        number = r"([零一二两三四五六七八九十\d]+)"
        patterns = (
            rf"{number}(?:个|道|份|种|碗)?{group_pattern}",
            rf"{group_pattern}.{{0,6}}?{number}(?:个|道|份|种|碗)?",
        )
        for pattern in patterns:
            match = re.search(pattern, compact)
            if match and (value := self._number(match.group(1))) is not None and 0 <= value <= 12:
                return group, value
        return None

    def _parse_constraints(self, text: str, has_plan: bool) -> ConversationIntent:
        include = self._included_ingredients(text)
        exclude = self._excluded_ingredients(text)
        include = [value for value in include if value not in exclude]
        exclude_tastes = ["辣"] if re.search(r"不想吃辣|不吃辣|不能吃辣|不要辣|不辣|别[^，,。；;]*辣|一点辣(?:味)?都(?:不想碰|不要)|不太能吃辣", text) else []
        include_tastes = ["辣"] if re.search(r"想吃辣|可以吃辣|稍微.*辣|整体.*辣", text) and not exclude_tastes else []
        # 素食是"整类排除"而不是某一种食材：用户说"我是素食"却端上蹄花汤，是最典型的翻车。
        vegetarian_categories: list[str] = []
        if re.search(r"纯素|全素|严格素|净素|vegan", text, re.IGNORECASE):
            vegetarian_categories = ["MEAT_DISH", "SEAFOOD_DISH", "EGG_DISH", "DAIRY_DISH"]
        elif re.search(r"素食|吃素|吃斋|不沾荤|不吃荤|只吃素|素的就行", text):
            vegetarian_categories = ["MEAT_DISH", "SEAFOOD_DISH"]
        sweetness = "LOW_OR_MODERATE" if re.search(
            r"(?:别|不要|不想吃|不想要|不能).*?(?:太甜|甜腻)|甜度.*(?:低|少)|少甜|低糖|不过甜", text
        ) else None
        time_value = self._time(text)
        explicit_per_dish = bool(re.search(r"每(?:一)?道|单道|每个菜", text))
        explicit_total = bool(re.search(
            r"整体|整桌|总共|一共|全部|从.*(?:到|至).*|(?:搞定|弄好|完成|端上桌)|别超过|不超过", text
        ))
        total_time = time_value if time_value is not None and explicit_total and not explicit_per_dish else None
        dish_time = time_value if time_value is not None and not total_time else None
        meal = self._meal(text)
        styles = self.semantic.resolve(text)
        health = [x for x in ("补气血", "养胃", "减脂", "控糖", "降压", "降尿酸",
                              "高蛋白", "低脂", "低盐", "增肌") if x in text]
        if "没什么精神" in text and "补气血" not in health: health.append("补气血")
        people = self._people(text)
        spicy_member = bool(re.search(r"(?:一个人|一位|有人|一个).*?(?:想吃辣|爱吃辣|能吃辣)", text))
        non_spicy_member = bool(re.search(r"(?:另一个|另一位|有人|一个).*?(?:不吃辣|不能吃辣|完全不吃辣|一点辣.*不)", text))
        member_constraints = (["MEMBER_SPICY", "MEMBER_NO_SPICY"]
                              if spicy_member and non_spicy_member else [])
        participant_contexts: list[dict[str, Any]] = []
        if member_constraints:
            participant_contexts = [{"participant": "participant_1", "prefer_tastes": ["辣"]},
                                    {"participant": "participant_2", "exclude_tastes": ["辣"]}]
        if re.search(r"小孩|孩子|儿童", text):
            child_no_spicy = bool(re.search(r"(?:小孩|孩子|儿童).*?(?:不吃辣|不能吃辣|不要辣)", text))
            participant_contexts.append({"group": "children", "exclude_tastes": ["辣"] if child_no_spicy else []})
            if child_no_spicy and "MEMBER_NO_SPICY" not in member_constraints:
                member_constraints.append("MEMBER_NO_SPICY")
        if re.search(r"老人|长辈", text):
            needs_soft = "牙口" in text or "软烂" in text
            participant_contexts.append({"group": "elderly", "styles": ["SOFT_TEXTURE"] if needs_soft else []})
            if needs_soft and "MEMBER_SOFT" not in member_constraints:
                member_constraints.append("MEMBER_SOFT")
        if re.search(r"孕妇|怀孕|备孕", text):
            participant_contexts.append({"group": "pregnancy", "safety": "PROFILE_RULES"})
        if member_constraints:
            people = None
            include_tastes = []
            exclude_tastes = []
        inventory_context = bool(re.search(
            r"(?:家里|冰箱|手头|现有|现在).*(?:只|就)?(?:剩|有)|只有|只剩|就剩|(?:就|只|只能)用.*(?:这些|食材)",
            text,
        ))
        available = self._ingredients(text) if inventory_context else []
        ingredient_policy = None
        if available:
            ingredient_policy = "ONLY_AVAILABLE" if re.search(
                r"只有|只剩|就剩|除此之外.*(?:没有|没了)|其他食材.*(?:没有|没了)|只能用|就用.*这些|只用|用这些", text
            ) else "PREFER_AVAILABLE"
        dish_types = []
        if "面" in text: dish_types.append("NOODLE")
        if "汤" in text: dish_types.append("SOUP")
        if re.search(r"小菜|配菜|配一(?:道|个)", text): dish_types.append("SIDE_DISH")
        menu_blueprint, dish_count = self._menu_blueprint(text, dish_types, has_plan)
        if dish_count is None and meal == "夜宵":
            # 夜宵不是正餐，用户说"有点饿""垫垫"时端三菜一汤是错位的。
            # 没点名菜数就按"一道主食/汤 + 一道小菜"的两道来，撑不着也够顶。
            dish_count = 2
        choice_groups = self._choice_groups(text, self._ingredients(text))
        choice_values = {value for group in choice_groups for value in group.get("values", [])}
        if choice_values:
            include = [value for value in include if value not in choice_values]
        patches: list[ConstraintPatchModel] = []
        for value in exclude: patches.append(ConstraintPatchModel(type="INGREDIENT", operator="EXCLUDE", value=value))
        for value in include: patches.append(ConstraintPatchModel(type="INGREDIENT", operator="INCLUDE", value=value))
        for value in exclude_tastes: patches.append(ConstraintPatchModel(type="TASTE", operator="EXCLUDE", value=value))
        if sweetness: patches.append(ConstraintPatchModel(type="SWEETNESS", operator="LTE", value=sweetness))
        if dish_time is not None: patches.append(ConstraintPatchModel(type="MAX_DISH_TIME", operator="LTE", value=dish_time, tolerance=2 if "左右" in text else 0))
        if total_time is not None: patches.append(ConstraintPatchModel(type="MAX_TOTAL_TIME", operator="LTE", value=total_time))
        action = IntentAction.INITIAL_PLAN if not has_plan else IntentAction.ADD_CONSTRAINT
        if exclude: action = IntentAction.EXCLUDE_INGREDIENT
        elif exclude_tastes: action = IntentAction.EXCLUDE_TASTE
        elif include and not available: action = IntentAction.INCLUDE_INGREDIENT
        elif include_tastes: action = IntentAction.INCLUDE_TASTE
        return ConversationIntent(
            action=action, target_scope=TargetScope.MEMBER if member_constraints else TargetScope.MENU,
            include_ingredients=include, exclude_ingredients=exclude, include_tastes=include_tastes,
            exclude_tastes=exclude_tastes, health_goals=health, meal_type=meal,
            max_dish_time_minutes=dish_time, max_total_time_minutes=total_time, sweetness_level=sweetness,
            spiciness_level="NONE" if exclude_tastes else None, style_preferences=styles,
            desired_dish_types=dish_types, available_ingredients=available, dish_count=dish_count,
            people_count=people, member_constraints=member_constraints, semantic_preferences=styles, patches=patches,
            participant_contexts=participant_contexts,
            ingredient_policy=ingredient_policy, choice_groups=choice_groups, menu_blueprint=menu_blueprint,
            exclude_categories=vegetarian_categories,
            confidence=.95 if any((patches, meal, styles, health, people, dish_types, available,
                                   vegetarian_categories, member_constraints)) else .65,
        )

    def _menu_blueprint(self, text: str, dish_types: list[str],
                        has_plan: bool = False) -> tuple[dict[str, int], int | None]:
        blueprint: dict[str, int] = {}
        dish_count: int | None = None
        compact = re.sub(r"\s+", "", text)
        soup_pattern = re.search(
            r"([一二两三四五六七八九十\d]+)(?:个|道)?菜(?:外加|加上|配|和|再加)?一(?:碗|道|个)?汤", compact
        )
        if "四菜一汤" in compact:
            blueprint = {"SOUP": 1, "NON_SOUP": 4}
            dish_count = 5
        elif soup_pattern:
            non_soup = self._number(soup_pattern.group(1))
            if non_soup is not None:
                blueprint = {"SOUP": 1, "NON_SOUP": non_soup}
                dish_count = non_soup + 1
        elif "NOODLE" in dish_types and "SIDE_DISH" in dish_types:
            blueprint = {"NOODLE": 1, "SIDE_DISH": 1}
            dish_count = 2
        elif has_plan and "SOUP" in dish_types and re.search(
                r"(?:再加|再来|再添|加上|加|来|添|补|配)(?:一|两|个|碗|道|份)?(?:碗|道|份|个)?(?:热)?(?:汤|羹)", compact):
            # "再加一碗汤"是在已有的桌上添一道，汤碗本身要占一个新的位子，
            # 不能把用户上一轮定好的面或者小菜顶掉。
            blueprint = {"SOUP": 1}
        if dish_count is None:
            count_match = re.search(r"([一二两三四五六七八九十\d]+)(?:道|个|样)(?:菜|就够|即可|足够)", compact)
            if count_match:
                dish_count = self._number(count_match.group(1))
        return blueprint, dish_count

    def _choice_groups(self, text: str, ingredients: list[str]) -> list[dict[str, Any]]:
        if len(ingredients) < 2:
            return []
        disjunction = re.search(r"或者|或是|任选(?:其)?一|选一个|二选一|其中一个", text)
        if not disjunction:
            return []
        return [{"type": "INGREDIENT", "operator": "ANY_OF", "values": ingredients}]

    def _time(self, text: str) -> int | None:
        match = re.search(r"(\d+)\s*分钟", text)
        if match: return int(match.group(1))
        if "半小时" in text: return 30
        match = re.search(r"([一二两三四五六七八九十]+)\s*分钟", text)
        if not match: return None
        token = match.group(1)
        if token in self.chinese_numbers: return self.chinese_numbers[token]
        if token.startswith("十"): return 10 + self.chinese_numbers.get(token[1:], 0)
        if "十" in token:
            tens, ones = token.split("十", 1)
            return self.chinese_numbers.get(tens, 0) * 10 + self.chinese_numbers.get(ones, 0)
        return None

    def _people(self, text: str) -> int | None:
        match = re.search(r"(\d+)\s*个人|([一二两三四五六七八九十]+)\s*(?:个人|口)", text)
        if match:
            return int(match.group(1)) if match.group(1) else self.chinese_numbers.get(match.group(2))
        if "一家四口" in text: return 4
        if "请几个人" in text: return None
        return None

    def _number(self, token: str) -> int | None:
        if token.isdigit():
            return int(token)
        if token in self.chinese_numbers:
            return self.chinese_numbers[token]
        if token.startswith("十"):
            return 10 + self.chinese_numbers.get(token[1:], 0)
        if "十" in token:
            tens, ones = token.split("十", 1)
            return self.chinese_numbers.get(tens, 0) * 10 + self.chinese_numbers.get(ones, 0)
        return None

    @staticmethod
    def _meal(text: str) -> str | None:
        aliases = {"早餐": "早餐", "早饭": "早餐", "中午": "午餐", "午饭": "午餐", "午餐": "午餐",
                   "晚饭": "晚餐", "晚餐": "晚餐", "今晚": "晚餐", "夜宵": "夜宵", "宵夜": "夜宵",
                   "加餐": "夜宵"}
        if re.search(r"晚上.*(?:有点饿|垫垫|别太撑)", text):
            return "夜宵"
        aliases["晚上"] = "晚餐"
        return next((value for key, value in aliases.items() if key in text), None)

    def _ingredients(self, text: str) -> list[str]:
        values = []
        for item in (*self.ingredient_vocabulary, *self.ingredient_aliases):
            if item in text: values.append(self.ingredient_aliases.get(item, item))
        return list(dict.fromkeys(values))

    def _excluded_ingredients(self, text: str) -> list[str]:
        return self._ingredients(text) if re.search(
            r"不想吃|不要|别(?:给我)?放|算了|别有|不吃|去掉|排除|(?:所有|凡是)?含.*(?:换掉|替换)|带.*(?:换掉|替换)",
            text,
        ) else []

    def _included_ingredients(self, text: str) -> list[str]:
        return self._ingredients(text) if re.search(r"想吃|来点|考虑|要吃", text) else []

    @staticmethod
    def _short_name(name: str) -> str:
        for prefix in ("家常", "清炒", "红烧", "香煎", "蒜蓉", "肉末"):
            if name.startswith(prefix) and len(name) > len(prefix) + 1: return name[len(prefix):]
        return name

    @staticmethod
    def _has_ingredient(recipe: Any, target: str) -> bool:
        return any(target in getattr(x, "raw_name", "") or target in getattr(x, "canonical_name", "")
                   for x in getattr(recipe, "ingredients", []))
