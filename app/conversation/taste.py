"""Ground flavour preferences in recipe evidence; levels describe evidence, not measured taste."""
from __future__ import annotations

import re
from functools import lru_cache


# Ordinary pantry salt, sugar and a splash of soy sauce do not establish a
# characteristic flavour. The positive evidence used here is deliberately narrower
# than the exclusion checks used for someone who cannot eat a seasoning.
FLAVOURS = {
    "辣": (("特辣", "重辣", "爆辣", "麻辣", "香辣", "酸辣", "辣子", "辣炒", "辣烤", "剁椒", "泡椒", "红油", "辣味", "辣椒"),
          ("辣椒粉", "辣椒油", "辣椒酱", "剁辣椒", "干辣椒", "小米椒", "小米辣", "干红椒", "朝天椒", "剁椒", "泡椒", "红油", "郫县豆瓣酱", "郫县豆瓣", "老干妈", "杭椒", "二荆条", "线椒", "辣椒")),
    "酸": (("酸辣", "酸汤", "酸菜", "酸甜", "醋溜", "糖醋", "酸梅", "酸汁", "醋拌"),
          ("酸菜", "酸豆角", "酸笋", "酸梅", "柠檬汁", "泡菜")),
    "甜": (("糖醋", "蜜汁", "蜜糖", "拔丝", "糖水", "甜汤", "甜烧", "糖渍", "挂霜"),
          ("蜂蜜", "麦芽糖", "枫糖浆", "炼乳", "糖浆")),
    "咸": (("椒盐", "盐焗", "咸香", "盐烤", "咸肉", "咸蛋黄", "盐水鸭"),
          ("咸肉", "咸菜", "咸蛋黄", "梅干菜", "榨菜")),
    "酱香": (("酱香", "酱爆", "酱烧", "酱焖", "酱卤", "京酱", "炸酱", "酱烤"),
            ("黄豆酱", "甜面酱", "柱侯酱", "海鲜酱", "豆瓣酱")),
    "蒜香": (("蒜香", "蒜蓉", "蒜泥", "蒜烧"), ("蒜蓉", "蒜泥")),
    "麻": (("麻辣", "椒麻", "藤椒"), ("花椒", "麻椒", "藤椒")),
}
SUPPORTING = {"酸": ("醋", "柠檬"), "蒜香": ("蒜",)}
TASTE_WORDS = r"酱香|蒜香|酸辣|酸甜|麻辣|辣|酸|甜|咸|(?<!芝)麻"
COMBINATIONS = {"酸辣": ("酸", "辣"), "酸甜": ("酸", "甜"), "麻辣": ("麻", "辣")}
DEGREE = r"(?:一点点|一?点儿?|一?些|几分)"
UP = re.compile(rf"(?:({TASTE_WORDS})(?:味(?:道)?|度)?(?:再|更|稍微|略微|稍)?(?:重|浓|足|多|高|明显)?{DEGREE}|(?:更|再|加点|加一点|来点)({TASTE_WORDS})(?:味)?)")
DOWN = re.compile(rf"(?:(?:少(?:放|加|吃|来)?|减)(?:{DEGREE})?({TASTE_WORDS}|盐|糖)|(?:没那么|不那么)({TASTE_WORDS})|太({TASTE_WORDS})了|({TASTE_WORDS})(?:味(?:道)?|度)?(?:再|稍微|稍|更)?(?:轻|淡|少|弱|低|降低|减低|调低){DEGREE})")
VAGUE = re.compile(r"(?:口味|味道|味儿|口感)(?:能不能|想要?|要)?(?:再|更|稍微|偏)?(?:重|浓|足)|(?:再|更)(?:重口|有味)|太淡了|吃着太淡|偏重口|重口(?:味)?|浓郁一?[点些]")
QUESTION = "你想要香辣、酸香，还是酱香？选一个方向，我先帮你调一道菜。"
ANSWERS = {"香辣": "辣", "麻辣": "辣", "辣味": "辣", "酸香": "酸", "酸味": "酸", "甜味": "甜",
           "咸香": "咸", "酱香": "酱香", "蒜香": "蒜香"}


def taste_request(text, awaiting_direction=False):
    """Return explicit relative changes and whether the direction needs clarification."""
    directions = {}
    # Comparative language about one family member is owned by the member
    # constraint parser. Do not apply it to the table as a whole.
    if re.search(r"另一[位个]|有人|孩子|小孩|老人|爸爸|妈妈", text):
        return {}, False
    for clause in re.split(r"[，,。；;但]", text):
        for match in DOWN.finditer(clause):
            taste = next(x for x in match.groups() if x)
            taste = {"盐": "咸", "糖": "甜"}.get(taste, taste)
            directions.update(dict.fromkeys(COMBINATIONS.get(taste, (taste,)), -1))
        remaining = DOWN.sub("", clause)
        for match in UP.finditer(remaining):
            if re.search(r"(?:不想|不要|不能|不|别|不太能|一点也不)$", remaining[:match.start()]):
                continue
            taste = next(x for x in match.groups() if x)
            directions.update(dict.fromkeys(COMBINATIONS.get(taste, (taste,)), 1))
    answer = re.sub(r"^(?:就选|偏向|选|那就|想要)|[吧。！!\s]+$", "", text.strip())
    if (awaiting_direction or answer in ANSWERS) and answer in {*ANSWERS, *FLAVOURS}:
        taste = ANSWERS.get(answer, answer)
        directions.update(dict.fromkeys(COMBINATIONS.get(answer, (taste,)), 1))
    vague = not directions and any(
        VAGUE.search(clause) and not re.search(r"不要|别|不想|不能", clause)
        for clause in re.split(r"[，,。；;但]", text))
    return directions, vague


def evidence(recipe, taste):
    return _evidence(recipe.name, recipe.ingredients_raw or "", recipe.steps_raw or "",
                     tuple(recipe.taste_tags), taste)


def matches(recipe, taste):
    if taste in FLAVOURS:
        return evidence(recipe, taste)[0] > 0
    return taste in recipe.taste_tags or taste in (recipe.labels_raw or "")


def only_taste_request(text):
    remainder = UP.sub("", DOWN.sub("", text))
    remainder = re.sub(DEGREE, "", remainder)
    remainder = re.sub(r"可不可以|可以|能不能|能否|我?想[要吃]?|改成|换成|调成|口味|味道|整体|再|稍微|请|能|吗|吧|[。，、？！?,!\s]", "", remainder)
    return not remainder or remainder in ANSWERS


@lru_cache(maxsize=24000)
def _evidence(name, ingredients, steps, labels, taste):
    if taste not in FLAVOURS:
        return 0, ""
    titles, ingredients_for_taste = FLAVOURS[taste]
    name_hit = next((term for term in titles if term in name), "")
    if taste == "辣" and re.search(r"不辣|无辣|免辣", name):
        return 0, ""
    if taste == "辣":
        ingredients = re.sub(r"(?:不辣的?|甜|彩)辣椒", "", ingredients)
    components = [part for part in re.split(r"[，,；;、\n]", ingredients)
                  if not re.search("可选|可不|按喜好|按个人|蘸料|可省略", part)]
    ingredient = next((term for term in ingredients_for_taste if any(term in p for p in components)), "")
    if name_hit:
        return (3 if taste == "辣" and any(t in name for t in ("爆辣", "重辣", "特辣")) else 2,
                f"原方用到{ingredient}" if ingredient else f"菜名标明了“{name_hit}”")
    if ingredient:
        return (2 if any(taste in label for label in labels) else 1), f"原方用到{ingredient}"
    if any(taste in label for label in labels):
        corroboration = next((t for t in SUPPORTING.get(taste, ()) if any(t in p for p in components)), "")
        if corroboration:
            return 1, f"菜谱标了{taste}味，用料里也有{corroboration}"
    for step in re.split(r"[。；;\n]", steps):
        if re.search(r"可选|可不|可按|依个人|按喜好|喜欢|不吃|蘸料|可(?:以)?加|也可|可省略|不用放", step):
            continue
        hit = next((t for t in ingredients_for_taste if t in step), "")
        if hit and re.search(r"加入|放入|撒入|炒香|爆香|拌入|淋入", step):
            return 1, f"做法中用{hit}调味"
    return 0, ""
