"""LangDiet-Qwen 实体词典：把自然语言里的词对齐到系统可消费的实体。

词典不是手写清单，而是从三处真实数据源编译而来，保证「用户说的词」与「库里有的东西」
永远同源：
- ``app.ontology.foods.FOOD_TABLE``：食材、食性、功效
- ``RecipeRepository``：2000 道菜谱名、口味、烹饪方式、餐次、人群
- ``app.conversation.ontology.FoodCategoryOntology.labels``：菜品类目

匹配策略是**最长匹配优先**，因为中文菜名/食材名存在包含关系（「蒸蛋」⊂「牛奶蒸蛋」，
「鸡」⊂「鸡蛋」）。按长度倒序扫一遍，命中即占位，避免重复切词。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from app.conversation.ontology import FoodCategoryOntology
from app.ontology.foods import EFFICACIES, FOOD_CATEGORIES, SYMPTOM_EFFICACY

# 口味词：报告表 2 要求「识别口味」，这里是判别 EXCLUDE_TASTE / INCLUDE_TASTE 的锚点
TASTE_WORDS: dict[str, str] = {
    "辣": "辣", "麻辣": "麻", "麻": "麻", "香辣": "辣", "微辣": "辣", "中辣": "辣",
    "特辣": "辣", "重辣": "辣", "不辣": "辣", "少辣": "辣",
    "咸": "咸", "咸香": "咸", "咸鲜": "咸", "重口": "咸", "重口味": "咸", "口重": "咸",
    "甜": "甜", "甜口": "甜", "香甜": "甜", "甜味": "甜", "少甜": "甜", "微甜": "甜",
    "酸": "酸", "酸甜": "酸", "酸辣": "酸", "偏酸": "酸",
    "苦": "苦", "清苦": "苦",
    "清淡": "清淡", "清口": "清淡", "淡口": "清淡", "清爽": "清淡", "寡淡": "清淡",
    "鲜": "鲜", "鲜美": "鲜", "鲜香": "鲜",
    "油腻": "油腻", "油": "油腻", "少油": "油腻", "不油": "油腻",
    "口味重": "咸", "味重": "咸", "味道重": "咸", "口味偏重": "咸", "口重": "咸",
}

# 语料里没出现、但用户一定会提的调味品。不补的话「另外别放味精」会直接判成无效输入。
PANTRY_WORDS: tuple[str, ...] = (
    "味精", "鸡精", "蚝油", "生抽", "老抽", "料酒", "淀粉", "胡椒粉", "孜然", "咖喱",
    "香油", "麻油", "豆瓣酱", "甜面酱", "番茄酱", "沙拉酱", "芝士", "黄油", "奶油",
)

# 烹饪方式：图谱里有 FotileCookingMethod 概念，这里给出用户会说的口语别名
METHOD_WORDS: dict[str, str] = {
    "蒸": "蒸", "清蒸": "蒸", "蒸煮": "蒸",
    "炒": "炒", "爆炒": "炒", "小炒": "炒", "翻炒": "炒",
    "煮": "煮", "水煮": "煮", "汆": "煮", "炖": "炖", "焖": "焖", "煨": "炖",
    "煎": "煎", "炸": "炸", "油炸": "炸", "烤": "烤", "烘烤": "烤", "焗": "焗",
    "凉拌": "凉拌", "拌": "凉拌", "卤": "卤", "酱": "酱", "烧": "烧", "红烧": "烧",
    "涮": "涮", "煲": "煲", "熬": "熬",
}

# 餐次
MEAL_WORDS: dict[str, str] = {
    "早餐": "早餐", "早饭": "早餐", "早上": "早餐", "早点": "早餐",
    "午餐": "午餐", "午饭": "午餐", "中午": "午餐", "中饭": "午餐",
    "晚餐": "晚餐", "晚饭": "晚餐", "今晚": "晚餐", "晚上": "晚餐", "夜里": "晚餐",
    "夜宵": "夜宵", "宵夜": "夜宵", "加餐": "夜宵",
    "下午茶": "下午茶", "茶点": "下午茶",
}

# 人群 / 慢性病：图谱里对应 FotileTag / FotileHealthStatus
POPULATION_WORDS: dict[str, str] = {
    "老人": "老人", "老年人": "老人", "长辈": "老人", "爸妈": "老人", "父母": "老人",
    "孩子": "儿童", "小孩": "儿童", "儿童": "儿童", "宝宝": "儿童", "小朋友": "儿童",
    "孕妇": "孕妇", "怀孕": "孕妇", "孕期": "孕妇", "产妇": "孕妇",
    "哺乳": "哺乳", "哺乳期": "哺乳", "喂奶": "哺乳",
    "上班族": "上班族", "更年期": "更年期",
    "糖尿病": "糖尿病", "血糖高": "糖尿病", "高血糖": "糖尿病", "糖尿病人": "糖尿病",
    "高血压": "高血压", "血压高": "高血压",
    "高血脂": "高血脂", "血脂高": "高血脂",
    "痛风": "痛风", "尿酸高": "痛风",
    "肾病": "肾病", "肾不好": "肾病",
}

# 健康目标：对应 FotileHealthGoal
GOAL_WORDS: dict[str, str] = {
    "减脂": "减脂", "减肥": "减脂", "瘦身": "减脂", "控制体重": "减脂", "掉秤": "减脂",
    "增肌": "增肌", "长肌肉": "增肌", "健身": "增肌",
    "补钙": "补钙", "补铁": "补铁", "补血": "补血", "补气血": "补气血",
    "养胃": "养胃", "健胃": "养胃", "护胃": "养胃",
    "助眠": "助眠", "睡眠": "助眠", "失眠": "助眠",
    "通便": "通便", "便秘": "通便",
    "降脂": "降脂", "控糖": "控糖", "低盐": "低钠", "低钠": "低钠",
    "清淡": "清淡", "营养均衡": "营养均衡", "均衡": "营养均衡",
}

# 否定词：判定 EXCLUDE_* 与 REMOVE_CONSTRAINT 的核心
NEGATION_WORDS: tuple[str, ...] = (
    "不要", "不吃", "不用", "不加", "不放", "别", "去掉", "去掉", "去除", "删掉",
    "取消", "作废", "取消掉", "不想", "不能", "避免", "忌口", "不吃",
)


# 食物大类：用户说「不要海鲜」「多来点蔬菜」时，指向的是类目而不是某样食材。
# 单独建一层是因为「海鲜」里含「鲜」，若不先登记会被切成口味词。
FOOD_GROUP_WORDS: dict[str, str] = {
    "海鲜": "海鲜", "河鲜": "海鲜", "水产": "海鲜", "贝类": "海鲜", "鱼类": "海鲜",
    "肉类": "肉类", "荤菜": "肉类", "红肉": "肉类", "禽类": "肉类",
    "蔬菜": "蔬菜", "青菜": "蔬菜", "素菜": "蔬菜", "绿叶菜": "蔬菜", "瓜果": "蔬菜",
    "菌菇": "菌菇", "菌类": "菌菇", "蘑菇": "菌菇",
    "豆制品": "豆制品", "豆类": "豆制品",
    "蛋类": "蛋类", "蛋": "蛋类",
    "奶制品": "奶制品", "乳制品": "奶制品",
    "主食": "主食", "米面": "主食", "面食": "主食", "杂粮": "主食",
    "甜品": "甜品", "点心": "甜品", "糕点": "甜品",
    "凉菜": "凉菜", "热菜": "热菜", "汤": "汤", "汤羹": "汤",
}


@dataclass(frozen=True)
class Entity:
    """一次实体命中。``start``/``end`` 用于最长匹配时的占位判断。"""

    type: str
    value: str
    raw: str
    start: int
    end: int

    def as_dict(self) -> dict[str, Any]:
        return {"type": self.type, "value": self.value, "raw": self.raw}


@dataclass
class EntityDictionary:
    """编译好的实体词表。构建一次约 0.2s，建议进程内单例复用。"""

    lexicon: dict[str, Entity] = field(default_factory=dict)
    max_length: int = 0

    @classmethod
    def build(
        cls,
        recipe_names: Iterable[str] = (),
        tastes: Iterable[str] = (),
        methods: Iterable[str] = (),
        ingredients: Iterable[str] = (),
    ) -> EntityDictionary:
        lexicon: dict[str, Entity] = {}

        def register(word: str, entity_type: str, value: str) -> None:
            word = (word or "").strip()
            if len(word) < 1 or word in lexicon:
                return
            lexicon[word] = Entity(entity_type, value, word, 0, len(word))

        # 菜名最长，优先登记，避免被食材名切碎
        for name in recipe_names:
            register(name, "RECIPE", name)
        for raw, canonical in FoodCategoryOntology.labels.items():
            register(canonical, "CATEGORY", raw)
        # 餐次要抢在真实食材前面：「午餐」这个词在语料里确实被当成过食材名，但用户说
        # 「把餐次改成午餐」时指的永远是餐次。
        for raw, canonical in MEAL_WORDS.items():
            register(raw, "MEAL", canonical)
        # 真实食材必须先于「食物大类」登记：「青菜」既是类目词也是具体食材，用户说
        # 「多做点青菜」时应该按食材处理；「海鲜」「菌菇」这类没有具体食材对应的词
        # 才落到 FOOD_GROUP。同时 FOOD_GROUP 必须早于 TASTE，否则「海鲜」会被切成「鲜」。
        for ingredient in ingredients:
            register(ingredient, "INGREDIENT", ingredient)
        for pantry in PANTRY_WORDS:
            register(pantry, "INGREDIENT", pantry)
        for raw, canonical in FOOD_GROUP_WORDS.items():
            register(raw, "FOOD_GROUP", canonical)
        for raw, canonical in TASTE_WORDS.items():
            register(raw, "TASTE", canonical)
        for raw, canonical in METHOD_WORDS.items():
            register(raw, "METHOD", canonical)
        for raw, canonical in POPULATION_WORDS.items():
            register(raw, "POPULATION", canonical)
        for raw, canonical in GOAL_WORDS.items():
            register(raw, "GOAL", canonical)
        for nature in ("寒凉", "平性", "温热"):
            register(nature, "NATURE", nature)
        for efficacy in EFFICACIES:
            register(efficacy, "EFFICACY", efficacy)
        for symptom in SYMPTOM_EFFICACY:
            register(symptom, "SYMPTOM", symptom)
        for category in FOOD_CATEGORIES:
            register(category, "FOOD_CATEGORY", category)

        return cls(lexicon=lexicon, max_length=max((len(w) for w in lexicon), default=1))

    def link(self, text: str) -> list[Entity]:
        """最长匹配实体链接：按长度倒序，命中即占位。"""
        if not text:
            return []
        taken = [False] * len(text)
        hits: list[Entity] = []
        for size in range(min(self.max_length, len(text)), 0, -1):
            for start in range(0, len(text) - size + 1):
                if any(taken[start:start + size]):
                    continue
                word = text[start:start + size]
                entity = self.lexicon.get(word)
                if entity is None:
                    continue
                hits.append(Entity(entity.type, entity.value, word, start, start + size))
                for index in range(start, start + size):
                    taken[index] = True
        hits.sort(key=lambda item: item.start)
        return hits


_NUM_CN = {"零": 0, "一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5,
           "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def parse_chinese_number(token: str) -> int | None:
    """解析「三」「十二」「二十」这类中文数字，够用即可，不做通用大数解析。"""
    token = (token or "").strip()
    if not token:
        return None
    if token.isdigit():
        return int(token)
    if token in _NUM_CN:
        return _NUM_CN[token]
    if "十" in token:
        head, _, tail = token.partition("十")
        tens = _NUM_CN.get(head, 1) if head else 1
        ones = _NUM_CN.get(tail, 0) if tail else 0
        return tens * 10 + ones
    return None


COUNT_PATTERN = re.compile(r"(\d+|[零一两二三四五六七八九十]+)\s*(?:个人|口人|人|位)")
DISH_COUNT_PATTERN = re.compile(r"(\d+|[零一两二三四五六七八九十]+)\s*(?:个菜|道菜|菜|样)")
MINUTES_PATTERN = re.compile(r"(\d+|[零一两二三四五六七八九十]+)\s*(?:分钟|分|min|mins)", re.IGNORECASE)
HOUR_PATTERN = re.compile(r"(\d+(?:\.\d+)?|[零一两二三四五六七八九十]+)\s*(?:个)?\s*(?:小时|钟头)")
HALF_HOUR_PATTERN = re.compile(r"半\s*(?:个)?\s*小时")
NUMERAL_PATTERN = re.compile(r"\d+|[零一两二三四五六七八九十]+")
