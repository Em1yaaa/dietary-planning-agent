"""菜品角色标注：只读原始菜谱，另存一份可解释的分类画像。

原始 CSV 不改动。每道菜在 `data/recipe_profiles.json` 里得到一份画像：
菜品在餐桌上的角色（course/form）、适合的餐次（meal_fit）、场合（scene）、
以及可引用的功能属性（functions）。每条判定都留下命中理由，便于答辩核验。

规则来源：菜名、食材清单、原始 label 三处，不引入任何外部知识或模型猜测。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from app.core import ROOT, Recipe, RecipeRepository

PROFILE_PATH = ROOT / "data" / "recipe_profiles.json"

# ---------------------------------------------------------------- 词表
# 顺序即优先级：先判特异性强的形态，再判一般形态。
BEVERAGE_TERMS = (
    "果汁", "果蔬汁", "蔬菜汁", "奶昔", "拿铁", "咖啡", "奶茶", "茶饮", "豆浆", "米浆",
    "柠檬水", "气泡水", "苏打水", "酸梅汤", "凉茶", "果茶", "花茶", "蜂蜜水", "果醋饮",
    "冰沙", "果蔬露",
)
BEVERAGE_NAME_SUFFIX = ("饮", "汁")
BEVERAGE_EXCLUDE = ("茄汁", "酱汁", "浇汁", "汁肉", "卤汁", "汤汁", "橙汁排骨", "果汁牛肉")

PASTRY_TERMS = (
    "蛋糕", "饼干", "曲奇", "蛋挞", "挞", "派", "酥饼", "马芬", "玛芬", "司康", "磅蛋糕",
    "雪媚娘", "泡芙", "舒芙蕾", "布朗尼", "提拉米苏", "慕斯", "布丁", "奶冻", "果冻",
    "玛格丽特", "贝果", "可颂", "丹麦酥", "吐司", "面包", "欧包", "列巴", "恰巴塔",
)
BREAD_TERMS = ("吐司", "面包", "欧包", "列巴", "贝果", "可颂", "恰巴塔", "法棍")
DESSERT_TERMS = (
    "雪糕", "冰淇淋", "冰激凌", "甜汤", "糖水", "汤圆", "糖桂花", "蜜汁", "拔丝",
    "杨枝甘露", "双皮奶", "龟苓膏", "豆花", "糯米糍", "驴打滚", "糖不甩", "甜酒酿",
    "绿豆糕", "桂花糕", "拉糕", "钵仔糕", "叶儿粑", "糍粑", "艾窝窝", "豌豆黄",
    "马卡龙", "玛德琳", "罐头", "果酱", "红豆沙", "冰沙", "酸奶泥", "薯泥",
    "糖霜", "芝麻糖", "银耳盅", "烤梨", "蒸橙", "烤橙", "糖葫芦", "果脯", "蜜饯",
    # 青团、艾草团是糯米点心；"肉松青团"里的肉松只是馅，不能把整只青团算成荤菜。
    "青团", "艾团", "草头饼",
)
# 蒸蛋/炖蛋是早餐的蛋白位，不是汤。原先把"鸡蛋羹、芙蓉蒸蛋"判成 SOUP，
# 导致早餐蛋白槽里没有蛋，用户说"只剩鸡蛋"却配不出蛋菜。
STEAMED_EGG_TERMS = ("鸡蛋羹", "蛋羹", "蒸蛋", "蒸鸡蛋", "炖蛋", "水蒸蛋", "芙蓉蛋", "冰花炖蛋")
# 蜜饯、果干、冰棍这类是零食，正餐桌上一道都不该出现
# （六味山楂条曾被当成素菜端进"四菜一汤"）。
SNACK_TERMS = (
    "山楂条", "山楂片", "山楂糕", "果丹皮", "果脯", "蜜饯", "话梅", "红枣片", "枣片",
    "肉干", "牛肉干", "猪肉脯", "薯片", "冰棍", "棒冰", "雪糕", "牛轧糖", "芝麻糖",
    "酥糖", "奶糖", "软糖", "棉花糖",
)
# 西式主食/套餐：能吃，但不是"热乎夜宵"和家常晚餐的形态。
WESTERN_TERMS = ("意大利", "披萨", "比萨", "汉堡", "牛排", "焗饭", "烩饭", "三明治", "吐司", "意面")
PORRIDGE_TERMS = ("粥", "米糊", "糊糊", "燕麦糊")
BUN_TERMS = ("包子", "蒸包", "小笼", "灌汤包", "花卷", "馒头", "馍", "烧麦", "烧卖", "窝头", "发糕", "马拉糕")
DUMPLING_TERMS = ("饺子", "水饺", "蒸饺", "煎饺", "馄饨", "云吞", "抄手", "锅贴")
RICE_TERMS = ("米饭", "炒饭", "焖饭", "盖饭", "盖浇饭", "煲仔饭", "拌饭", "饭团", "寿司", "抓饭", "烩饭", "焗饭")
NOODLE_TERMS = ("面条", "拉面", "拌面", "汤面", "炒面", "焖面", "凉面", "刀削面", "意面", "通心粉",
                "米线", "米粉", "河粉", "凉皮", "叻沙", "乌冬", "粉丝汤", "粉丝煲", "炒粉丝", "拌粉丝", "馄饨面")
FLATBREAD_TERMS = ("饼", "春饼", "煎饼", "手抓饼", "葱油饼", "馅饼", "肉夹馍", "卷饼", "锅盔", "馕")
SOUP_TERMS = ("汤", "羹", "炖汤", "煲")
SOUP_EXCLUDE_NAME = ("汤圆", "煲仔", "饭", "粥", "汤面", "汤包", "汤种")
COLD_TERMS = ("凉拌", "拌菜", "沙拉", "冷盘", "凉菜", "口水鸡", "白切", "蒜泥", "拍黄瓜", "冰镇")
BREAKFAST_NAME_TERMS = ("早餐", "早点", "晨间", "元气早餐")

ANIMAL_TERMS = (
    "猪", "牛", "羊", "鸡", "鸭", "鹅", "鸽", "兔", "肉", "排骨", "火腿", "培根", "香肠",
    "腊肉", "腊肠", "鱼", "虾", "蟹", "鱿鱼", "章鱼", "墨鱼", "贝类", "蛤", "蚝", "花甲",
    "扇贝", "海参", "鲍鱼", "蛏", "螺", "沙虫", "鳕鱼", "三文鱼", "午餐肉", "叉烧",
    "龙虾", "泥鳅", "鳝", "牛蛙", "蛙", "鹌鹑蛋", "鸭蛋", "鹅蛋", "鸡蛋", "蛋液", "蛋清",
    "燕窝", "官燕", "花胶", "鱼翅", "鸡胸", "鸡腿", "鸡翅", "鸭腿", "猪蹄", "蹄", "肚",
    "猪肝", "鸡肝", "牛腩", "里脊", "瘦肉", "五花", "狮子头", "肉末", "肉馅", "鱼滑", "虾滑",
    "鲈鱼", "带鱼", "黄鱼", "草鱼", "鲫鱼", "鲳鱼", "石斑", "鳜鱼", "蛏子", "青口",
    "凤爪", "鸡爪", "鸭掌", "鸭脖", "掌中宝", "仔鸡", "小青龙", "青龙", "肥肠", "牛肚",
    "牛百叶", "鸡胗", "鸭胗", "小龙虾", "波龙", "蟹柳", "鱼丸", "牛肉丸", "猪耳", "猪舌",
    # 只写物种名、不带"鱼/虾"字的菜：东星斑、石斑、瑶柱、干贝、大连鲍。
    "东星斑", "石斑", "瑶柱", "干贝", "淡菜", "鲍", "鲽鱼", "多宝鱼", "龙利鱼", "巴沙鱼",
    "海蛎", "蛎", "牡蛎", "生蚝", "毛蚶", "血蛤", "海瓜子",
    # "河鳗"不带"鱼"字，曾让"烤鳗鱼"因为配料里有洋葱被判成素菜。
    "鳗", "鲑", "鲷", "鮰", "鲮", "鳊", "鲶", "鲅", "鳕",
)
ANIMAL_EXCLUDE = (
    "鸡精", "鸡腿菇", "鸡粉", "鱼露", "鱼腥草", "蒸鱼豉油", "牛蒡", "素鸡", "素肉",
    "鱼香", "蚂蚁上树", "老婆饼", "牛油果", "鸡枞", "蟹味菇", "蚝油", "鲍汁", "耗油", "虾皮",
    # 名字带动物字、其实是菌菇和青菜。
    "羊肚菌", "牛肝菌", "鸡毛菜", "鸡腿菇", "猴头菇", "鸡枞菌", "鱼腥草",
    # "鲍"进了荤词表之后，杏鲍菇不能跟着变成荤菜。
    "杏鲍菇", "鲍鱼菇", "鲍菇", "肉桂", "肉豆蔻",
    "梨肉", "枣肉", "果肉", "椰肉", "桃肉", "杏肉", "梅肉", "橙肉", "柚肉", "瓜肉", "枣泥", "豆沙",
    # 油脂只提供香味，不构成荤菜证据：清炒菜心用一勺猪油仍是素菜。
    "猪油", "鸡油", "牛油", "荤油", "大油", "清油",
    # 蛋奶也不是"肉"：芙蓉蒸蛋、奶黄包、班戟被算成荤主菜，会让素食用户拿到
    # 标着"荤主菜"的蛋挞，也让纯素判定和画像互相打架。蛋奶由类别本体单独判定。
    "鸡蛋", "鸭蛋", "鹅蛋", "鹌鹑蛋", "皮蛋", "咸蛋", "蛋清", "蛋黄", "蛋液", "全蛋",
    "牛奶", "纯牛奶", "鲜牛奶", "冰牛奶", "奶粉", "奶油", "淡奶油", "黄油", "炼乳",
    "酸奶", "芝士", "奶酪", "奶黄", "椰浆", "淡奶",
)
# 但“油渣”本身就是肉，不能被上一条油脂规则带走。
ANIMAL_STRONG = ("油渣", "猪油渣", "鸡油渣", "脂渣")
VEGETABLE_TERMS = (
    "白菜", "青菜", "生菜", "菠菜", "油菜", "菜心", "芹菜", "韭菜", "苋菜", "茼蒿", "空心菜",
    "西兰花", "花菜", "菜花", "卷心菜", "包菜", "娃娃菜", "芥蓝", "莴笋", "莴苣", "竹笋", "冬笋",
    "萝卜", "胡萝卜", "番茄", "西红柿", "茄子", "黄瓜", "冬瓜", "南瓜", "丝瓜", "苦瓜",
    "西葫芦", "青椒", "彩椒", "甜椒", "洋葱", "香菇", "蘑菇", "金针菇", "木耳", "莲藕", "藕",
    "芦笋", "秋葵", "豆角", "四季豆", "荷兰豆", "豌豆苗", "豆芽", "蒜薹", "茭白", "荸荠",
    "紫甘蓝", "海带", "紫菜", "山药", "土豆", "芋头", "玉米", "豆腐", "豆干", "腐竹", "豆皮",
    "菌菇", "杏鲍菇", "平菇", "口蘑", "茶树菇", "海鲜菇", "蟹味菇", "鸡腿菇", "草菇", "竹荪",
    "油麦菜", "芥菜", "上海青", "菜薹", "豆苗", "丝瓜尖", "西芹", "芦蒿", "马兰头",
    "苕尖", "塔菜", "慈菇", "雪菜", "蚕豆", "毛豆", "香干", "笋丁", "素鸡", "菜干",
    "塌菜", "芥兰", "芜菁", "甜豆", "豌豆", "青笋", "番茄", "洋白菜", "紫背菜",
)
FESTIVE_TERMS = (
    "龙虾", "牛排", "佛跳墙", "鲍鱼", "海参", "烤全鸡", "惠灵顿", "和牛", "羊排", "帝王蟹",
    "大虾", "松鼠桂鱼", "东坡肉", "狮子头", "八宝鸭", "叫花鸡", "花胶", "官燕", "燕窝",
    "火腿", "肘子", "整鱼", "清蒸石斑", "蟹粉",
)
FUNCTION_TERMS: dict[str, tuple[str, ...]] = {
    "高蛋白": ("鸡蛋", "牛奶", "酸奶", "鸡胸", "牛肉", "虾", "鱼", "豆腐", "豆干", "瘦", "里脊", "鳕鱼"),
    "低脂": ("清蒸", "白灼", "凉拌", "水煮", "烤时蔬", "蔬菜", "魔芋", "菌菇"),
    "补气血": ("红枣", "红豆", "牛肉", "瘦肉", "猪肝", "菠菜", "木耳", "桂圆", "当归", "黄芪", "乌鸡"),
    "清淡": ("清淡", "清蒸", "白灼", "凉拌", "水煮", "蒸"),
    "暖胃": ("粥", "汤", "羹", "炖", "小米", "南瓜", "山药"),
    "控糖": ("杂粮", "糙米", "燕麦", "荞麦", "藜麦", "全麦", "无糖"),
}

COURSE_LABELS: ClassVar[dict[str, str]] = {
    "RICE": "米饭类主食", "NOODLE": "面食类主食", "PORRIDGE": "粥品",
    "BUN": "包子馒头类", "DUMPLING": "饺类点心", "FLATBREAD": "饼类",
    "PASTRY": "烘焙点心", "BREAD": "面包", "DESSERT": "甜品",
    "SOUP": "汤羹", "COLD": "凉菜", "MEAT_MAIN": "荤主菜", "VEG_SIDE": "素菜",
    "BEVERAGE": "饮品", "OTHER": "其他",
}
STAPLE_COURSES = frozenset({"RICE", "NOODLE", "PORRIDGE", "BUN", "DUMPLING", "FLATBREAD", "PASTRY", "BREAD"})
# 只适合早餐、正餐不该出现的形态（用户点名或汤菜除外）
BREAKFAST_FORM_COURSES = frozenset({"PORRIDGE", "BUN", "FLATBREAD", "PASTRY", "BREAD"})


@dataclass(slots=True)
class DishProfile:
    recipe_id: str
    name: str
    course: str
    form: str
    meal_fit: dict[str, float]
    scene: list[str] = field(default_factory=list)
    occasion: list[str] = field(default_factory=list)
    functions: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    @property
    def is_staple(self) -> bool:
        return self.course in STAPLE_COURSES

    @property
    def is_breakfast_only(self) -> bool:
        return self.course in BREAKFAST_FORM_COURSES or self.form == "BREAKFAST"

    def dump(self) -> dict[str, Any]:
        return {"course": self.course, "form": self.form, "meal_fit": self.meal_fit,
                "scene": self.scene, "occasion": self.occasion, "functions": self.functions,
                "reasons": self.reasons}


def _contains_any(text: str, terms: tuple[str, ...]) -> str | None:
    for term in terms:
        if term in text:
            return term
    return None


def _animal_evidence(recipe: Recipe) -> list[str]:
    hits: list[str] = []
    for ingredient in recipe.ingredients:
        name = ingredient.canonical_name or ingredient.raw_name
        if not name:
            continue
        strong = _contains_any(name, ANIMAL_STRONG)
        text = name
        if not strong:
            # 不能因为名字里有"芝士/鸡蛋"就把整条食材丢掉：
            # "芝士牛肉卷"摘掉"芝士"之后仍然是牛肉。
            for term in ANIMAL_EXCLUDE:
                if term in text:
                    text = text.replace(term, "")
        if strong or _contains_any(text, ANIMAL_TERMS):
            hits.append(name)
    return list(dict.fromkeys(hits))


def _vegetable_evidence(recipe: Recipe) -> list[str]:
    hits: list[str] = []
    for ingredient in recipe.ingredients:
        name = ingredient.canonical_name or ingredient.raw_name
        if name and _contains_any(name, VEGETABLE_TERMS):
            hits.append(name)
    return list(dict.fromkeys(hits))


EGG_TERMS = ("鸡蛋", "鸭蛋", "鹅蛋", "鹌鹑蛋", "皮蛋", "咸蛋", "实蛋")
# 主料是豆腐/豆干的，算素菜而不是"未见明确主料"
SOY_TERMS = ("豆腐", "豆干", "香干", "腐竹", "豆皮", "千张", "油豆腐", "豆腐皮", "米豆腐")
# 以这些字结尾、又没有荤食材的，是烘焙点心而不是菜
PASTRY_SUFFIX = ("球", "棒", "卷", "酥", "塔", "挞", "派")


def _egg_evidence(recipe: Recipe) -> list[str]:
    """蛋本身不进 ANIMAL_TERMS（蛋奶不算荤），但卤蛋、炒蛋确实是早餐的蛋白菜。"""
    hits: list[str] = []
    for ingredient in recipe.ingredients:
        name = ingredient.canonical_name or ingredient.raw_name
        if name and _contains_any(name, EGG_TERMS):
            hits.append(name)
    return list(dict.fromkeys(hits))


DOUGH_FLOUR_TERMS: tuple[str, ...] = (
    "面粉", "中筋粉", "低筋粉", "高筋粉", "全麦粉", "糯米粉", "粘米粉", "玉米面", "澄面",
)
DOUGH_LEAVEN_TERMS: tuple[str, ...] = (
    "酵母", "泡打粉", "小苏打", "发面", "面团", "老面", "面种", "醒发",
)


def _dough_evidence(recipe: Recipe) -> bool:
    """面粉＋膨松剂/酵母 ⇒ 发面面点（包子、馒头、豆沙包、发糕）。"""
    raw = recipe.ingredients_raw or ""
    return (_contains_any(raw, DOUGH_FLOUR_TERMS)
            and _contains_any(raw, DOUGH_LEAVEN_TERMS))


def classify(recipe: Recipe) -> DishProfile:
    """Deterministic, explainable classification. Order matters."""
    name = re.sub(r"\s+", "", recipe.name)
    raw = recipe.ingredients_raw or ""
    label = recipe.labels_raw or ""
    reasons: list[str] = []
    course, form = "OTHER", "OTHER"

    def set_course(value: str, why: str) -> None:
        nonlocal course, form
        course, form = value, value
        reasons.append(why)

    # 0) 调味料：题库里有"千岛沙拉酱""烧烤酱"这类酱汁条目，它们是配料不是一道菜，
    #    否则会出现"凉菜：千岛沙拉酱"这种菜单。
    #    例外只留给"以面收尾"的正经面食（炸酱面）；"炸酱面酱"仍是酱，不是面。
    if (re.search(r"(?:酱|沙司|蘸料|凉拌汁)$", name) and "配" not in name
            and not name.endswith("面")):
        set_course("OTHER", "菜名为酱/汁/沙司（调味料，不计为一道菜）")
    # 1) 饮品
    elif (hit := _contains_any(name, BEVERAGE_TERMS)) and not _contains_any(name, BEVERAGE_EXCLUDE):
        set_course("BEVERAGE", f"菜名含“{hit}”")
    elif name.endswith(BEVERAGE_NAME_SUFFIX) and not _contains_any(name, BEVERAGE_EXCLUDE):
        set_course("BEVERAGE", "菜名以饮/汁结尾")
    elif name.endswith("茶") and not _contains_any(name, ("茶香", "茶油", "茶叶蛋", "茶树菇", "油菜", "茶干")):
        set_course("BEVERAGE", "菜名以茶结尾")
    # 1.5) 蒸蛋/蛋羹：早餐蛋白位的主力，不能因为名字带"羹"就归成汤
    elif _contains_any(name, STEAMED_EGG_TERMS) and "汤" not in name:
        set_course("MEAT_MAIN", "菜名为蒸蛋/蛋羹（按蛋白菜处理）")
    # 1.6) 零食蜜饯：正餐桌上一道都不该出现
    elif hit := _contains_any(name, SNACK_TERMS):
        set_course("DESSERT", f"菜名含“{hit}”（零食，不进正餐）")
    # 1.7) 果膏/膏方（秋梨膏、枇杷膏）：当甜品处理，别当菜
    elif name.endswith("膏") and not _contains_any(name, ("膏蟹", "蟹膏", "虾膏")):
        set_course("DESSERT", "菜名以膏结尾（果膏/膏方）")
    # 2) 烘焙与甜点
    elif hit := _contains_any(name, PASTRY_TERMS):
        course = "BREAD" if _contains_any(name, BREAD_TERMS) else "PASTRY"
        form = course
        reasons.append(f"菜名含“{hit}”")
    elif hit := _contains_any(name, DESSERT_TERMS):
        set_course("DESSERT", f"菜名含“{hit}”")
    elif ("红酒" in name and name.endswith(("梨", "苹果", "桃", "无花果"))
          and not _animal_evidence(recipe)):
        set_course("DESSERT", "水果以红酒煮制")
    # 3) 粥
    elif hit := _contains_any(name, PORRIDGE_TERMS):
        set_course("PORRIDGE", f"菜名含“{hit}”")
    # 4) 包点
    elif hit := _contains_any(name, BUN_TERMS):
        set_course("BUN", f"菜名含“{hit}”")
    # 5) 饺类
    elif hit := _contains_any(name, DUMPLING_TERMS):
        set_course("DUMPLING", f"菜名含“{hit}”")
    # 6) 米饭
    elif (hit := _contains_any(name, RICE_TERMS)) or name.endswith("饭"):
        set_course("RICE", f"菜名含“{hit or '饭'}”")
    # 7) 面条（含“×面”结尾，面包类已在前一步截获）
    elif (hit := _contains_any(name, NOODLE_TERMS)) or name.endswith("面"):
        set_course("NOODLE", f"菜名含“{hit or '面'}”")
    # 8) 饼
    elif hit := _contains_any(name, FLATBREAD_TERMS):
        set_course("FLATBREAD", f"菜名含“{hit}”")
    # 9) 汤羹
    elif (hit := _contains_any(name, SOUP_TERMS)) and not _contains_any(name, SOUP_EXCLUDE_NAME):
        set_course("SOUP", f"菜名含“{hit}”")
    # 10) 荤素判定
    else:
        animals = _animal_evidence(recipe)
        if animals:
            set_course("MEAT_MAIN", "食材含" + "、".join(animals[:3]))
        elif eggs := _egg_evidence(recipe):
            # 卤蛋、枸杞蒸鸡蛋、炒蛋：蛋不算荤食材，但它们是早餐蛋白位要的那道。
            # 麻薯包、蛋挞这类点心食材里也有鸡蛋，不能因此被当成一道荤菜。
            if name.endswith(("包", "饼", "糕", "酥", "球", "条", "卷", "塔", "挞", "派")):
                set_course("PASTRY", "菜名为点心形态（含蛋，但仍按点心处理）")
            else:
                set_course("MEAT_MAIN", "主料为" + "、".join(eggs[:2]) + "（蛋白菜）")
        elif _dough_evidence(recipe):
            # 面粉＋酵母/泡打粉就是发面面点。它算主食形态，不能因为馅里是南瓜泥
            # 就被当成一道素菜端上晚餐桌（“小金猪”＝豆沙包，曾作为素菜出现）。
            set_course("BUN", "食材为面粉＋酵母（发面面点，按面点处理）")
        else:
            veggies = _vegetable_evidence(recipe)
            if veggies:
                set_course("VEG_SIDE", "食材含" + "、".join(veggies[:3]))
            elif any(term in name for term in SOY_TERMS):
                set_course("VEG_SIDE", "菜名含豆制品（按素菜处理）")
            elif name.endswith(PASTRY_SUFFIX):
                set_course("PASTRY", "菜名以球/棒/卷/酥/挞结尾（无荤食材，按点心处理）")
            elif name.endswith("糕"):
                set_course("BUN", "菜名以糕结尾（无荤食材，按面点处理）")
            else:
                set_course("OTHER", "未见明确主料")
    if course == "MEAT_MAIN" and _contains_any(name, COLD_TERMS):
        course, form = "COLD", "COLD"
        reasons.append("菜名为凉拌/冷盘做法")
    elif course == "VEG_SIDE" and _contains_any(name, COLD_TERMS):
        course, form = "COLD", "COLD"
        reasons.append("菜名为凉拌/冷盘做法")

    # 场合与功能
    scene: list[str] = []
    if _contains_any(name, FESTIVE_TERMS):
        scene.append("宴客")
    if any(term in label for term in ("春节", "中秋", "除夕", "元宵", "端午", "冬至", "感恩节", "圣诞", "情人节", "七夕", "重阳", "清明")):
        scene.append("节庆")
    if not scene:
        scene.append("家常")

    functions = [key for key, terms in FUNCTION_TERMS.items() if _contains_any(name + raw + label, terms)]

    # 餐次适配：形态决定基线，菜名里的“早餐/早点”直接锁定
    base_fit = {
        "RICE": {"早餐": .25, "午餐": 1.0, "晚餐": .95, "夜宵": .3},
        "NOODLE": {"早餐": .55, "午餐": 1.0, "晚餐": .9, "夜宵": .8},
        "PORRIDGE": {"早餐": 1.0, "午餐": .2, "晚餐": .2, "夜宵": .5},
        "BUN": {"早餐": 1.0, "午餐": .12, "晚餐": .1, "夜宵": .35},
        "DUMPLING": {"早餐": .8, "午餐": .75, "晚餐": .7, "夜宵": .8},
        "FLATBREAD": {"早餐": .95, "午餐": .3, "晚餐": .25, "夜宵": .4},
        "PASTRY": {"早餐": .7, "午餐": .05, "晚餐": .05, "夜宵": .1},
        "BREAD": {"早餐": .9, "午餐": .15, "晚餐": .1, "夜宵": .2},
        "DESSERT": {"早餐": .4, "午餐": .05, "晚餐": .05, "夜宵": .2},
        "BEVERAGE": {"早餐": .6, "午餐": .05, "晚餐": .05, "夜宵": .2},
        "SOUP": {"早餐": .45, "午餐": .85, "晚餐": 1.0, "夜宵": .6},
        "COLD": {"早餐": .25, "午餐": .85, "晚餐": .8, "夜宵": .3},
        "MEAT_MAIN": {"早餐": .2, "午餐": 1.0, "晚餐": 1.0, "夜宵": .5},
        "VEG_SIDE": {"早餐": .35, "午餐": 1.0, "晚餐": 1.0, "夜宵": .4},
        "OTHER": {"早餐": .4, "午餐": .6, "晚餐": .6, "夜宵": .3},
    }[course]
    meal_fit = dict(base_fit)
    if _contains_any(name, BREAKFAST_NAME_TERMS):
        meal_fit = {"早餐": 1.0, "午餐": .05, "晚餐": .05, "夜宵": .1}
        reasons.append("菜名自带早餐定位")
    # 蒸蛋/蛋羹是早餐蛋白位最常用的那道，四餐都能上，早餐优先。
    if _contains_any(name, STEAMED_EGG_TERMS) and "汤" not in name:
        meal_fit = {"早餐": 1.0, "午餐": .85, "晚餐": .8, "夜宵": .55}
        reasons.append("蒸蛋/蛋羹适配早餐蛋白位")
    # 西式主食/套餐不当夜宵：用户说"热乎夜宵"时，意大利饭、汉堡、披萨都不合适。
    if _contains_any(name, WESTERN_TERMS):
        meal_fit["夜宵"] = min(meal_fit["夜宵"], .15)
        reasons.append("西式菜品，不适合作夜宵")
    # 咸口蒸点（烧麦/小笼）和甜点区分：甜口点心正餐几乎不出现
    if course in {"PASTRY", "DESSERT"} and _contains_any(name, ("甜", "糖", "蜜", "奶", "芝士")):
        meal_fit["午餐"] = meal_fit["晚餐"] = .03
        reasons.append("甜味烘焙点心")

    return DishProfile(recipe.recipe_id, recipe.name, course, form, meal_fit, scene, [], functions, reasons)


class DishProfileBook:
    """菜品画像册：优先读 sidecar，缺失时现场分类。"""

    _cache: ClassVar[dict[tuple[int, str], DishProfileBook]] = {}

    def __init__(self, profiles: dict[str, DishProfile],
                 recipes: list[Recipe] | None = None) -> None:
        self.profiles = profiles
        self.recipes = list(recipes or [])
        self._staples: list[Recipe] | None = None
        self._role_pools: dict[str, list[Recipe]] | None = None

    @classmethod
    def from_repository(cls, repository: RecipeRepository, path: Path | None = None) -> DishProfileBook:
        path = path or PROFILE_PATH
        key = (id(repository), str(path))
        cached = cls._cache.get(key)
        if cached is not None:
            return cached
        profiles: dict[str, DishProfile] = {}
        if path.exists():
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                for recipe_id, raw in (payload.get("roles") or {}).items():
                    profiles[recipe_id] = DishProfile(
                        recipe_id, raw.get("name", ""), raw["course"], raw.get("form", raw["course"]),
                        {str(k): float(v) for k, v in raw["meal_fit"].items()},
                        raw.get("scene", []), raw.get("occasion", []),
                        raw.get("functions", []), raw.get("reasons", []),
                    )
            except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                profiles = {}
        for recipe in repository.recipes:
            if recipe.recipe_id not in profiles:
                profiles[recipe.recipe_id] = classify(recipe)
        book = cls(profiles, repository.recipes)
        cls._cache[key] = book
        return book

    @property
    def staples(self) -> list[Recipe]:
        """全库"能顶一顿饭"的谷薯主食，检索池没命中时用它兜底。

        甜品、饮品、烘焙点心不占主食位：芝麻汤圆的糯米粉也是谷薯，
        但把它当"这餐的饭"补进四菜一汤，端上来就是一道甜品冒充主食。
        """
        if self._staples is None:
            from app.conversation.nutrition import is_primary_staple
            from app.recommendation import RecommendationEligibilityPolicy

            def usable(recipe: Recipe) -> bool:
                if not is_primary_staple(recipe):
                    return False
                if not RecommendationEligibilityPolicy.is_recommendable(recipe):
                    return False
                return self.of(recipe).course not in {"DESSERT", "BEVERAGE", "PASTRY"}

            self._staples = [recipe for recipe in self.recipes if usable(recipe)]
        return self._staples

    def role_pools(self, nutrition: Any) -> dict[str, list[Recipe]]:
        """全库蛋白菜/素菜池，用来保证一餐不缺蛋白质和蔬菜。"""
        if self._role_pools is None:
            from app.conversation.nutrition import is_primary_staple
            from app.recommendation import RecommendationEligibilityPolicy
            pools: dict[str, list[Recipe]] = {"PROTEIN": [], "VEGETABLE": []}
            for recipe in self.recipes:
                if is_primary_staple(recipe) or not RecommendationEligibilityPolicy.is_recommendable(recipe):
                    continue
                categories = nutrition.categories(recipe)
                for role in pools:
                    if role in categories:
                        pools[role].append(recipe)
            self._role_pools = pools
        return self._role_pools

    def get(self, recipe_id: str) -> DishProfile | None:
        return self.profiles.get(recipe_id)

    def of(self, recipe: Recipe) -> DishProfile:
        profile = self.profiles.get(recipe.recipe_id)
        if profile is None:
            profile = classify(recipe)
            self.profiles[recipe.recipe_id] = profile
        return profile

    def fit(self, recipe: Recipe, meal: str | None) -> float:
        if not meal:
            return .6
        return self.of(recipe).meal_fit.get(meal, .5)
