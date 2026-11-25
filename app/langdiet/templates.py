"""LangDiet-Qwen 模板链：自然语言 -> 意图 + 词槽。

报告第 57 段描述的方法就是这一步：**预设模板 + 实体词典 + 文本替换函数填词槽**。
实现在「模板」之外多做了三件事，因为纯模板在中文口语上会大面积误判：

1. **否定作用域**：``不要辣`` 的否定词在实体**前面**，``甜的不想吃`` 的否定词在**后面**，
   所以两侧都要看，且窗口限制在 6/4 字以内，避免整句取反。
2. **替换对象判定**：``换一个`` / ``把红烧肉换掉`` / ``把所有的汤都换掉`` 都是「换」，
   但作用域分别是单菜、指名菜、同类菜，模板必须看宾语形态而不是看动词。
3. **数字归一**：``四十分钟`` / ``一小时`` / ``五个人`` / ``六个`` 都要能落成数值，
   否则「时间改成四十分钟」这种改约束的话会被判成无效输入。

每条规则给出 ``score``，取最高分；分数相同时按调用顺序决出，避免正则先后顺序变成隐式规则。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.conversation.intent import IntentAction
from app.langdiet.dictionary import (
    COUNT_PATTERN,
    DISH_COUNT_PATTERN,
    HALF_HOUR_PATTERN,
    HOUR_PATTERN,
    MINUTES_PATTERN,
    Entity,
    EntityDictionary,
    parse_chinese_number,
)

_PUNCT = re.compile(r"[\s，,。.！!？?、；;：:~～·\-—_（）()\[\]【】\"'“”‘’]+")

# 强否定：出现在实体前 6 字内时，把「加」翻成「不加」
_NEG_BEFORE = ("不要", "不吃", "不加", "不放", "别放", "别加", "别用", "别做", "别", "不用",
               "不能有", "去掉", "去除", "不想吃", "不想", "忌", "避免", "不许", "没有")
# 后置否定：「甜的不想吃」
_NEG_AFTER = ("不想", "不要", "不吃", "不行", "算了", "作废", "免了", "去掉")
# 弱否定：只表达「减少」而非「排除」
_SOFT_NEG = ("少放", "少来", "少点", "少一", "别太", "不要太", "不要那么", "别那么", "不想要太")

_ALL_SCOPE = ("所有", "全部", "全都", "每一个", "每个", "所有带", "都", "全")
_SINGLE_SCOPE = ("一个", "一道", "一份", "一样", "这道", "这个", "这盘", "这份", "其中")

_ADD_VERBS = ("加", "添", "多来", "多做", "多配", "再来", "来点", "放点", "放", "用", "增加", "补充",
              "想吃", "要有", "来一")
_REMOVE_VERBS = ("去掉", "删掉", "删除", "不要了", "减", "少一个", "少一道", "撤", "拿掉", "取消")
_REPLACE_VERBS = ("换", "替换", "更换", "另换", "改一个")

_UPDATE_VERBS = ("改成", "改为", "调整到", "调整为", "变成", "改到", "调成", "调到",
                 "放宽到", "收紧到", "增加到", "减少到", "更新为", "调低", "调高", "提高", "降低",
                 "缩到", "压到")

# 「太油」「别那么咸」这类程度表达，字面是食材词（油/盐/糖），语义是口味。
# 单独抽出来，否则 `_ingredient` 会把「菜不要太油」判成排除食用油。
_DEGREE_TASTE: dict[str, str] = {
    "油": "油腻", "腻": "油腻", "咸": "咸", "甜": "甜", "酸": "酸",
    "辣": "辣", "苦": "苦", "麻": "麻", "鲜": "鲜",
}
_DEGREE_MARKERS = ("太", "很", "有点", "有些", "那么", "这么", "够", "偏", "过", "稍")
_SEASONINGS = ("盐", "糖", "油", "醋")
# 这些单字只会是口味，不会是具体食材；语料里却有把它们登记成食材的情况
_BARE_TASTE = frozenset({"咸", "甜", "酸", "苦", "辣", "麻", "鲜", "腻"})

_QUESTION_TAIL = ("吗", "呢", "？", "?", "多少", "多久", "怎么", "是否", "有没有", "能不能",
                  "还是", "是不是", "算不算", "里有",
                  "辣不辣", "甜不甜", "咸不咸", "高不高", "够不够", "合不合适")

# 「换」前面这些词是代词/量词，不构成「指名某道菜」
_PRONOUN_OBJECTS = ("一个", "一道", "一份", "一样", "这个", "这道", "这盘", "这份", "其中",
                    "别的", "其他", "点", "个", "道")


@dataclass
class Candidate:
    intent: IntentAction
    score: float
    slots: dict[str, Any] = field(default_factory=dict)
    reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"intent": self.intent.value, "score": round(self.score, 3),
                "reason": self.reason, "slots": self.slots}


def normalize(text: str) -> str:
    return _PUNCT.sub("", text or "")


def _has(text: str, *words: str) -> bool:
    return any(word in text for word in words)


def _number(pattern: re.Pattern[str], text: str) -> int | None:
    match = pattern.search(text)
    if not match:
        return None
    token = match.group(1)
    return parse_chinese_number(token) if token else None


def _is_question(text: str) -> bool:
    return _has(text, *_QUESTION_TAIL)


def extract_time_slots(text: str) -> dict[str, Any]:
    slots: dict[str, Any] = {}
    if HALF_HOUR_PATTERN.search(text):
        slots["minutes"] = 30
    elif hours := HOUR_PATTERN.search(text):
        token = hours.group(1)
        value = float(token) if token.replace(".", "", 1).isdigit() else parse_chinese_number(token)
        if value:
            slots["minutes"] = int(value * 60)
    elif minutes := MINUTES_PATTERN.search(text):
        value = parse_chinese_number(minutes.group(1))
        if value:
            slots["minutes"] = value
    return slots


def extract_count_slots(text: str) -> dict[str, Any]:
    slots: dict[str, Any] = {}
    if "人数" in text:
        # 「人数从三个变成五个」取最后一个数字，因为口语里改后的值在后半句
        found = [parse_chinese_number(token) for token in re.findall(r"\d+|[零一两二三四五六七八九十]+", text)]
        values = [value for value in found if value]
        if values:
            slots["people_count"] = values[-1]
    elif value := _number(COUNT_PATTERN, text):
        slots["people_count"] = value

    if _has(text, "菜数", "菜的数量", "几个菜", "多少道"):
        found = [parse_chinese_number(token) for token in re.findall(r"\d+|[零一两二三四五六七八九十]+", text)]
        values = [value for value in found if value]
        if values:
            slots["dish_count"] = values[-1]
    elif value := _number(DISH_COUNT_PATTERN, text):
        slots["dish_count"] = value
    return slots


class TemplateChain:
    """报告所称「CQL 查询模板 + 词槽填充」的规则侧实现。"""

    def __init__(self, dictionary: EntityDictionary) -> None:
        self.dictionary = dictionary

    # ------------------------------------------------------------------ 主体
    def run(self, message: str) -> list[Candidate]:
        text = normalize(message)
        if not text:
            return [Candidate(IntentAction.CLARIFY, 0.5, {}, "空输入")]
        entities = self.dictionary.link(text)
        by_type = self._group(entities)
        candidates = [
            self._history(text, by_type),
            self._constraint_removal(text, by_type),
            self._constraint_update(text, by_type),
            self._replace(text, by_type),
            self._degree_taste(text, by_type),
            self._ingredient(text, by_type),
            self._taste(text, by_type),
            self._dish_count(text, by_type),
            self._reject(text, by_type),
            self._replan(text, by_type),
            self._query(text, by_type),
            self._social(text, by_type),
            self._initial(text, by_type),
            self._add_constraint(text, by_type),
        ]
        return [item for item in candidates if item is not None and item.score > 0]

    # ------------------------------------------------------------------ 工具
    @staticmethod
    def _group(entities: list[Entity]) -> dict[str, list[Entity]]:
        grouped: dict[str, list[Entity]] = {}
        for entity in entities:
            grouped.setdefault(entity.type, []).append(entity)
        return grouped

    @staticmethod
    def _values(by_type: dict[str, list[Entity]], key: str) -> list[str]:
        seen: list[str] = []
        for entity in by_type.get(key, []):
            if entity.value not in seen:
                seen.append(entity.value)
        return seen

    @staticmethod
    def _negated(text: str, entity: Entity) -> bool:
        """否定作用域：向前看 6 字，向后看 4 字。"""
        before = text[max(0, entity.start - 6):entity.start]
        after = text[entity.end:entity.end + 4]
        return _has(before, *_NEG_BEFORE) or _has(after, *_NEG_AFTER)

    @staticmethod
    def _soft_negated(text: str, entity: Entity) -> bool:
        before = text[max(0, entity.start - 4):entity.start]
        return _has(before, *_SOFT_NEG)

    @staticmethod
    def _seasoning_as_taste(text: str, entity: Entity, by_type: dict[str, list[Entity]]) -> bool:
        """「少放盐」「别放糖」调的是口味，不是「排除盐这一食材」。"""
        if entity.value not in _SEASONINGS:
            return False
        return bool(by_type.get("TASTE")) or _has(text, "少放", "少来", "别放", "少一点")

    @staticmethod
    def _degree_taste_usage(text: str, entity: Entity) -> bool:
        """「太油」「别那么咸」里的 油/盐/甜 是口味用法，不是食材诉求。"""
        if entity.value not in _DEGREE_TASTE:
            return False
        before = text[max(0, entity.start - 3):entity.start]
        return _has(before, *_DEGREE_MARKERS)

    def _degree_taste(self, text: str, by_type: dict[str, list[Entity]]) -> Candidate | None:
        hits: list[tuple[str, int]] = []
        for word, taste in _DEGREE_TASTE.items():
            start = 0
            while (index := text.find(word, start)) >= 0:
                hits.append((taste, index))
                start = index + 1
        if not hits:
            return None
        candidates = [(taste, index) for taste, index in hits
                      if _has(text[max(0, index - 3):index], *_DEGREE_MARKERS)]
        if not candidates:
            return None
        tastes: list[str] = []
        for taste, _ in candidates:
            if taste not in tastes:
                tastes.append(taste)
        slots = self._base_slots(text, by_type)
        negative = _has(text, "别", "不要", "少", "不", "过")
        if negative:
            return Candidate(IntentAction.EXCLUDE_TASTE, 0.92,
                             {**slots, "exclude_tastes": tastes, "tastes": []}, "程度副词 + 口味词")
        return Candidate(IntentAction.INCLUDE_TASTE, 0.88,
                         {**slots, "include_tastes": tastes, "tastes": []}, "程度副词 + 口味词")

    def _base_slots(self, text: str, by_type: dict[str, list[Entity]]) -> dict[str, Any]:
        slots: dict[str, Any] = {}
        for key, field_name in (
            ("MEAL", "meal_type"), ("METHOD", "cooking_methods"),
            ("POPULATION", "populations"), ("GOAL", "health_goals"),
            ("RECIPE", "recipe_names"), ("CATEGORY", "categories"),
            ("FOOD_GROUP", "food_groups"), ("INGREDIENT", "ingredients"),
            ("SYMPTOM", "symptoms"), ("EFFICACY", "efficacies"),
        ):
            values = self._values(by_type, key)
            if values:
                slots[field_name] = values
        slots.update(extract_time_slots(text))
        slots.update(extract_count_slots(text))
        return slots

    # ------------------------------------------------------------------ 各意图
    def _constraint_removal(self, text: str, by_type: dict[str, list[Entity]]) -> Candidate | None:
        domain = ("时间", "时长", "人数", "菜数", "个数", "口味", "辣", "清淡", "低盐", "低钠",
                  "盐", "糖", "限制", "条件", "要求", "那条", "这条", "规则", "约束", "过敏",
                  "忌口", "菜量", "海鲜", "牛肉")
        revoke = ("取消", "作废", "不用管", "不用考虑", "不用了", "不限", "删掉", "去掉",
                  "撤回", "撤销", "不限了", "不算了", "不算", "不生效")
        if not _has(text, *revoke) or not _has(text, *domain):
            return None
        slots = self._base_slots(text, by_type)
        # 「取消不吃香菜」是撤销约束；「去掉香菜」是排除食材，后者交给 _ingredient 竞争
        if by_type.get("INGREDIENT") and not _has(text, "限制", "条件", "要求", "那条", "这条",
                                                  "规则", "约束", "过敏", "忌口"):
            return None
        return Candidate(IntentAction.REMOVE_CONSTRAINT, 0.96, slots, "否定整条约束")

    def _constraint_update(self, text: str, by_type: dict[str, list[Entity]]) -> Candidate | None:
        if not _has(text, *_UPDATE_VERBS):
            return None
        slots = self._base_slots(text, by_type)
        # 口味/辣度被改写时没有数值，靠实体本身判定
        if by_type.get("TASTE") and _has(text, "辣度", "甜度", "口味", "咸度"):
            slots["tastes"] = [entity.value for entity in by_type["TASTE"]]
            slots["update_target"] = "taste"
            return Candidate(IntentAction.UPDATE_CONSTRAINT, 0.96, slots, "口味枚举被改写")
        present = [key for key in ("people_count", "minutes", "dish_count", "meal_type") if key in slots]
        if not present:
            return None
        slots["update_target"] = present[0]
        return Candidate(IntentAction.UPDATE_CONSTRAINT, 0.96, slots, "数值/枚举被改写")

    def _ingredient(self, text: str, by_type: dict[str, list[Entity]]) -> Candidate | None:
        items = by_type.get("INGREDIENT", [])
        if not items:
            return None
        # 「宫保鸡丁换掉」里的「鸡」是食材实体，但整句是替换诉求，替换优先
        if _has(text, *_REPLACE_VERBS) or _has(text, "再来一个", "再来个", "重新给我一个"):
            return None
        slots = self._base_slots(text, by_type)
        items = [item for item in items
                 if item.value not in _BARE_TASTE
                 and not self._degree_taste_usage(text, item)
                 and not self._seasoning_as_taste(text, item, by_type)]
        if not items:
            return None
        excluded = [item.value for item in items if self._negated(text, item)]
        included = [item.value for item in items if item.value not in excluded]
        if excluded and not included:
            return Candidate(IntentAction.EXCLUDE_INGREDIENT, 0.93,
                             {**slots, "exclude_ingredients": excluded, "ingredients": []},
                             "否定词作用于食材")
        if excluded and included:
            return Candidate(IntentAction.EXCLUDE_INGREDIENT, 0.82,
                             {**slots, "exclude_ingredients": excluded,
                              "include_ingredients": included, "ingredients": []},
                             "混合食材诉求，以排除为主")
        # 提问里出现食材不等于「我要加它」
        if _is_question(text):
            return None
        return Candidate(IntentAction.INCLUDE_INGREDIENT, 0.9,
                         {**slots, "include_ingredients": included, "ingredients": []},
                         "正向食材诉求")

    def _taste(self, text: str, by_type: dict[str, list[Entity]]) -> Candidate | None:
        items = by_type.get("TASTE", [])
        if not items:
            return None
        slots = self._base_slots(text, by_type)
        excluded = [item.value for item in items
                    if self._negated(text, item) or self._soft_negated(text, item)]
        included = [item.value for item in items if item.value not in excluded]
        if excluded and not included:
            return Candidate(IntentAction.EXCLUDE_TASTE, 0.91,
                             {**slots, "exclude_tastes": excluded, "tastes": []}, "否定口味")
        if excluded and included:
            return Candidate(IntentAction.EXCLUDE_TASTE, 0.82,
                             {**slots, "exclude_tastes": excluded, "include_tastes": included,
                              "tastes": []}, "混合口味，以排除为主")
        if _is_question(text):
            return None
        return Candidate(IntentAction.INCLUDE_TASTE, 0.86,
                         {**slots, "include_tastes": included, "tastes": []}, "正向口味诉求")

    def _replace(self, text: str, by_type: dict[str, list[Entity]]) -> Candidate | None:
        slots = self._base_slots(text, by_type)
        # 「再来一个别的」「重新给我一个」没有「换」字，但语义是替换
        implicit = _has(text, "再来一个", "再来个", "再来一道", "另来一个", "重新给我一个",
                        "再给一个", "重新来一个")
        if not _has(text, *_REPLACE_VERBS) and not implicit:
            return None
        recipes = by_type.get("RECIPE", [])
        if _has(text, *_ALL_SCOPE):
            slots["recipe_names"] = []
            return Candidate(IntentAction.REPLACE_MATCHING_DISHES, 0.93, slots, "全量作用域")
        if recipes:
            slots["recipe_names"] = [item.value for item in recipes]
            return Candidate(IntentAction.REPLACE_SPECIFIC_DISH, 0.93, slots, "指名菜谱")
        # 「换」前面有名词短语（且不是代词）时，视为指名某道菜，即使菜名不在库里
        for verb in ("换", "改一个"):
            index = text.find(verb)
            if index <= 0:
                continue
            head = text[max(0, index - 5):index]
            head = re.sub(r"^(?:把|将|给|帮我把|帮我)", "", head)
            is_pronoun = head in _PRONOUN_OBJECTS or head[:2] in _PRONOUN_OBJECTS \
                or head[:3] in _PRONOUN_OBJECTS
            if len(head) >= 2 and not is_pronoun:
                slots["recipe_names"] = [head]
                return Candidate(IntentAction.REPLACE_SPECIFIC_DISH, 0.86, slots, "换字前有名词宾语")
        if by_type.get("TASTE") or by_type.get("METHOD") or by_type.get("FOOD_GROUP"):
            return Candidate(IntentAction.REPLACE_MATCHING_DISHES, 0.8, slots, "按口味/做法/类目换")
        return Candidate(IntentAction.REPLACE_ONE, 0.9, slots, "无宾语，换一道")

    def _dish_count(self, text: str, by_type: dict[str, list[Entity]]) -> Candidate | None:
        slots = self._base_slots(text, by_type)
        # 「菜别太多」是对总量的上限约束，不是「删掉一道菜」，交给 _add_constraint
        if _has(text, "别太多", "别太少", "不要太多", "不要太少", "别那么多"):
            return None
        # 「不要香菜」里的「菜」是食材名的一部分，不能算「减一道菜」
        if any(self._negated(text, item) for item in by_type.get("INGREDIENT", [])):
            return None
        # 「此外不要凉菜」是追加约束（排除某类），不是「减掉当前菜单里的凉菜」
        if _has(text, "此外", "另外", "还有", "补充", "追加") and not _has(
                text, "再加", "加个", "加一", "多来", "多配", "添加"):
            return None
        dish_words = ("菜", "汤", "主食", "凉菜", "素菜", "甜品", "下饭菜", "海鲜")
        if _has(text, "不够", "太少", "有点少", "多来", "再加", "加个", "加一道", "加一个", "加两道",
                "增加", "多配", "再配", "添个", "再来个", "再来两个", "加三道") and _has(text, *dish_words):
            slots.setdefault("delta", 1)
            return Candidate(IntentAction.ADD_DISH, 0.88, slots, "菜量不足 + 添加")
        if _has(text, "太多", "有点多", "减少", "减两个", "减一道", "少一个", "少一道",
                "去掉一个", "去掉一道", "不要汤", "减到", "五个太多", "不用了", "不要",
                "去掉", "少点") and _has(text, *dish_words):
            return Candidate(IntentAction.REMOVE_DISH, 0.9, slots, "菜量过多 + 削减")
        # 没提「菜」但说了减量动作：「少一个」「多来一道」
        if _has(text, "少一个", "少一道", "减一个", "减一道", "多来一道", "再来一道",
                "加一道", "加一个", "加两个", "多一个", "去掉一个", "去掉一道", "减两个"):
            intent = IntentAction.ADD_DISH if _has(text, "多来", "再来", "加") else IntentAction.REMOVE_DISH
            return Candidate(intent, 0.86, slots, "只给了增减量")
        return None

    def _reject(self, text: str, by_type: dict[str, list[Entity]]) -> Candidate | None:
        negative = _has(text, "不行", "不好", "不喜欢", "不想吃", "不想", "不满意", "没食欲",
                        "没胃口", "不爱吃", "不爱", "不合适", "不太合适", "不想要", "不太行",
                        "感觉不对", "不靠谱", "不理解", "腻", "不要", "勉强",
                        "了这", "这个搭", "没什么食欲", "不太想", "不太喜欢", "不太爱")
        # 「太油了这个」是抱怨句，不是「想吃油」
        if re.search(r"太[\u4e00-\u9fa5]{1,2}了", text):
            negative = True
        if not negative or _has(text, *_REPLACE_VERBS):
            return None
        slots = self._base_slots(text, by_type)
        if re.search(r"太[\u4e00-\u9fa5]{1,2}了", text):
            return Candidate(IntentAction.REJECT_DISH, 0.94, slots, "程度抱怨句")
        if _has(text, "整个", "全部", "全都", "这份", "这套", "整桌", "整体", "规划", "方案",
                "菜单", "这些菜", "都不"):
            return Candidate(IntentAction.REJECT_PLAN, 0.93, slots, "整体否定")
        if _has(text, "这个", "这道", "这盘", "这菜", "那个", "太油了"):
            return Candidate(IntentAction.REJECT_DISH, 0.86, slots, "单菜否定")
        return Candidate(IntentAction.REJECT_DISH, 0.74, slots, "泛化否定")

    def _replan(self, text: str, by_type: dict[str, list[Entity]]) -> Candidate | None:
        if _has(text, "重新规划", "重新生成", "重新配", "重新排", "重新做", "重新安排", "重来",
                "再来一次", "再来一版", "换一批", "换个方案", "换个思路", "全部重排", "换一种搭配",
                "重排", "再规划", "换一版"):
            return Candidate(IntentAction.REPLAN_ALL, 0.91, self._base_slots(text, by_type), "重建规划")
        return None

    def _history(self, text: str, by_type: dict[str, list[Entity]]) -> Candidate | None:
        slots = self._base_slots(text, by_type)
        if _has(text, "回到最开始", "回到最初", "恢复初始", "恢复原样", "恢复到之前", "回到第一版",
                "回到之前", "回到原来", "重置到", "恢复成一开始", "退回最初", "恢复到最初",
                "恢复到没有改动", "第一次看到", "回到初始", "恢复到初始"):
            return Candidate(IntentAction.ROLLBACK, 0.93, slots, "指向历史版本")
        if _has(text, "撤销", "撤回", "退回上一步", "回到上一步", "上一步", "撤了", "undo", "退回去",
                "退回之前", "回到刚才", "回到上一版", "刚才那步"):
            return Candidate(IntentAction.UNDO, 0.93, slots, "指向上一步")
        return None

    def _query(self, text: str, by_type: dict[str, list[Entity]]) -> Candidate | None:
        slots = self._base_slots(text, by_type)
        menu_markers = ("整桌", "整体", "全桌", "这顿饭", "这套", "搭配", "一共", "总共", "这桌")
        nutrition = ("营养", "热量", "卡路里", "均衡", "盐分", "脂肪", "碳水", "蛋白质", "健康",
                     "符合", "够不够", "怎么样", "有问题", "合理")
        dish_attributes = ("辣不辣", "甜不甜", "咸不咸", "热量", "多久", "几分钟", "怎么做",
                           "适合", "有刺", "多少", "荤的", "素的", "脂肪", "蛋白质", "油不油",
                           "健康吗", "会不会", "里有", "含", "有吗", "是不是")

        # 1) 整桌口径优先：「这桌菜营养均衡吗」不能被判成问某道菜
        if _has(text, *menu_markers) and (_has(text, *nutrition) or _is_question(text)):
            return Candidate(IntentAction.ASK_ABOUT_MENU, 0.92, slots, "整桌营养/合理性提问")
        # 2) 指名菜谱 + 疑问
        if by_type.get("RECIPE") and _is_question(text):
            return Candidate(IntentAction.ASK_ABOUT_DISH, 0.9, slots, "指名菜谱提问")
        # 3) 指示代词 + 菜品属性
        if _has(text, "这道菜", "这个菜", "这盘", "那个菜", "这菜") and _is_question(text):
            return Candidate(IntentAction.ASK_ABOUT_DISH, 0.9, slots, "指示代词 + 菜品属性")
        # 4) 只说了菜品属性、没点名（「麻婆豆腐辣不辣」这种菜名不在库里的情况）
        if _is_question(text) and _has(text, *dish_attributes):
            if _has(text, *nutrition) and not _has(text, "辣不辣", "甜不甜", "咸不咸", "怎么做", "有刺"):
                return Candidate(IntentAction.ASK_ABOUT_MENU, 0.84, slots, "泛化营养提问")
            return Candidate(IntentAction.ASK_ABOUT_DISH, 0.86, slots, "泛化菜品属性提问")
        # 5) 询问当前菜单
        if _has(text, "现在有哪些菜", "有哪些菜", "菜单是", "现在吃什么", "配了什么", "现在这", "当前菜",
                "菜单列", "都什么菜", "几个菜", "方案是什么", "看看现在", "现在的方案", "菜单给我",
                "一共几个"):
            return Candidate(IntentAction.QUERY_PLAN, 0.92, slots, "询问当前菜单")
        return None

    def _social(self, text: str, by_type: dict[str, list[Entity]]) -> Candidate | None:
        slots = self._base_slots(text, by_type)
        if _has(text, "什么意思", "没听懂", "没懂", "不明白", "不太理解", "再说一遍", "重新说",
                "你说啥", "能解释", "具体点", "怎么操作", "是让我选"):
            return Candidate(IntentAction.CLARIFY, 0.93, slots, "用户请求澄清")
        if _has(text, "你好", "您好", "谢谢", "多谢", "你是谁", "你能做什么", "你会什么", "再见",
                "辛苦了", "哈哈", "早上好", "晚上好", "你叫什么", "介绍一下你自己", "你真", "太好了谢"):
            return Candidate(IntentAction.GENERAL_CHAT, 0.91, slots, "社交语句")
        if text in ("嗯嗯", "嗯", "哦", "噢", "额", "呃"):
            return Candidate(IntentAction.GENERAL_CHAT, 0.6, slots, "短语气词")
        # 「不行」「不太好」里的「行/好」不是确认，必须排除
        if _has(text, "不行", "不太好", "不好", "不合适", "不满意", "不太行", "都不"):
            return None
        if _has(text, "好的", "可以", "就这样", "没问题", "确定", "满意", "不错", "挺好", "行吧",
                "好就它", "就这个", "就它", "可以了", "ok", "OK", "行") and len(text) <= 12:
            return Candidate(IntentAction.CONFIRM, 0.91, slots, "确认语")
        return None

    def _initial(self, text: str, by_type: dict[str, list[Entity]]) -> Candidate | None:
        if _has(text, "不行", "不好", "不满意", "不合适", "不靠谱", "都不", "全都不要", "不想要"):
            return None
        slots = self._base_slots(text, by_type)
        planning = ("吃啥", "吃什么", "吃点什么", "安排", "规划", "配一顿", "配几个", "菜谱",
                    "帮我定", "做个饭", "做顿饭", "怎么吃", "来一份", "来一桌", "想吃点", "推荐几道",
                    "推荐", "随便配", "随便弄", "配一桌", "出个主意", "设计", "你看着办", "你定",
                    "没想法", "做饭", "菜你定")
        if _has(text, *planning):
            return Candidate(IntentAction.INITIAL_PLAN, 0.9, slots, "发起配餐请求")
        if by_type.get("MEAL") and _has(text, "什么", "啥", "安排", "推荐", "想要", "好呢"):
            return Candidate(IntentAction.INITIAL_PLAN, 0.86, slots, "餐次 + 求推荐")
        # 「来三个菜」「五个人吃饭」这类只给了规模没给动词的，也是发起配餐
        if slots.get("dish_count") or slots.get("people_count"):
            if not _has(text, *_UPDATE_VERBS) and not _has(text, "加", "减", "换", "去"):
                return Candidate(IntentAction.INITIAL_PLAN, 0.84, slots, "只给规模")
        return None

    def _add_constraint(self, text: str, by_type: dict[str, list[Entity]]) -> Candidate | None:
        if not _has(text, "再加", "另外", "还有", "补充", "加一条", "加个要求", "还有个", "再增加",
                    "顺便", "此外", "再限制", "追加", "还得"):
            return None
        slots = self._base_slots(text, by_type)
        quantity = _has(text, "别太多", "别太少", "不要太多", "不要太多", "控制", "限量", "少一些",
                        "多一点", "适量")
        if not any(key in slots for key in ("populations", "health_goals", "meal_type", "minutes",
                                           "people_count", "dish_count", "cooking_methods",
                                           "symptoms", "efficacies", "food_groups", "categories")) and not quantity:
            return None
        return Candidate(IntentAction.ADD_CONSTRAINT, 0.88, slots, "追加约束")
