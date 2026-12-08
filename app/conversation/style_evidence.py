"""Evidence for a food preference describes the dish as served."""

import re

from app.core import Recipe
from app.recommendation import RecommendationEligibilityPolicy


STYLE_LABELS = {
    "HOME_STYLE": "家常做法", "LIGHT": "清淡口味", "LIGHT_FRESH": "清爽口味",
    "WARM_STOMACH": "暖胃偏好", "HOT_SERVING": "热菜", "PRESENTABLE": "适合精致摆盘",
    "HOSTING": "适合待客", "WESTERN_STYLE": "西式风味", "CHINESE_STYLE": "中式风味",
    "SOFT_TEXTURE": "软烂口感", "BLOOD_QI_SUPPORT": "补气血食材偏好",
    "FAT_LOSS": "减脂选菜偏好", "SUMMER_FRIENDLY": "夏日清爽",
}

HOT_METHODS = ("蒸", "煮", "炒", "炖", "焖", "烤", "煎", "炸", "烧", "焗", "汆", "烫", "煲", "白灼")
COLD_FORMS = ("凉拌", "冷盘", "冷菜", "沙拉", "刺身", "生腌", "冰镇", "冰淇淋", "凉粉", "冷面", "凉面",
              "冰沙", "雪糕", "拍黄瓜", "冷汤")
COLD_FINISH = re.compile(r"(?:冷藏|冰镇|放凉|晾凉|冷却)[^。；]{0,18}(?:食用|享用|上桌|装盘)")
BROTH_FINISH = re.compile(r"(?:浇入|浇上|倒入|舀入|盛入|加入)(?:碗中(?:的)?|适量)?(?:高汤|热汤|汤底|汤汁)|(?:连汤|带汤)(?:一起)?(?:盛|倒|装)")
HEAVY_FORMS = ("油炸", "酥炸", "干炸", "香酥", "油酥", "干锅", "干煸", "五花", "肥肠", "拔丝", "糖醋", "焦糖", "奶油", "芝士")
SOFT_FORMS = ("蒸蛋", "蒸鸡蛋", "蛋羹", "炖蛋", "水蛋", "芙蓉蛋")

WESTERN_DISH_FORMS = ("西式", "意式", "法式", "意大利", "西冷", "牛排", "菲力", "意面", "通心粉",
                      "油醋", "沙拉", "迷迭香", "普罗旺斯", "奶油浓汤", "芝士焗", "焗烤", "烩饭", "披萨")
CHINESE_METHODS = ("清蒸", "白灼", "红烧", "清炒", "鱼香", "葱烧", "豉香", "粉蒸", "糖醋", "蒸蛋",
                   "凉拌", "焖饭", "酿豆腐", "上汤")
PLATING = re.compile(r"摆成[^，。；]{0,8}(?:花|扇|圆|环|孔雀)|扇形摆|叠放|错落摆|分装入盅|卷起塑形|切[片块]摆盘|放入[^，。；]{1,6}摆盘|以[^，。；]{1,12}点缀")
LONG_PREP = re.compile(r"隔夜|提前一晚|(?:腌制?|冷藏|解冻|浸泡|发酵)[^。；，]{0,8}(?:小时|过夜)")


def simple_preparation(recipe: Recipe) -> bool:
    return (recipe.cooking_time_confidence > 0 and recipe.estimated_cooking_time <= 30 and 0 < len(recipe.steps) <= 7
            and not LONG_PREP.search(recipe.steps_raw or ""))


def preferred_cuisine(styles: set[str]) -> str:
    if "CHINESE_STYLE" in styles:
        return "CHINESE_STYLE"
    if "WESTERN_STYLE" in styles or ("PRESENTABLE" in styles and not styles & {"HOSTING", "HOME_STYLE", "NO_WESTERN"}):
        return "WESTERN_STYLE"
    return ""


def temperature(recipe: Recipe) -> tuple[str, list[str]]:
    cold = [word for word in COLD_FORMS if word in recipe.name]
    last_step = (recipe.steps_raw or "").split("；第")[-1]
    finish = COLD_FINISH.search(last_step)
    if cold or finish:
        return "COLD", cold or [finish.group()]
    if any(word in recipe.name for word in ("饼干", "蛋糕", "面包", "果干", "肉脯", "曲奇", "果酱")):
        return "UNKNOWN", []
    hot = [m for m in HOT_METHODS if m in recipe.cooking_methods or m in recipe.name]
    if not hot and recipe.name.endswith(("粥", "汤", "羹", "馒头", "包子", "饺", "饺子")):
        hot = ["热食菜名"]
    return ("HOT", hot) if hot else ("UNKNOWN", [])


def warm_form(recipe: Recipe) -> str:
    name = recipe.name
    if (temperature(recipe)[0] != "HOT" or any(term in name for term in HEAVY_FORMS)
            or RecommendationEligibilityPolicy.is_dessert(recipe) or RecommendationEligibilityPolicy.is_beverage(recipe)):
        return ""
    if name.endswith(("粥", "米糊", "面糊糊")):
        return "热粥" if name.endswith("粥") else "热米糊"
    if name.endswith(SOFT_FORMS):
        return "蒸炖蛋羹"
    if name.endswith(("汤", "羹")):
        return "热汤羹"
    if (name.endswith(("面", "粉", "米线", "馄饨", "云吞", "水饺"))
            and ("汤面" in name or BROTH_FINISH.search((recipe.steps_raw or "")[-200:]))):
        return "带汤主食"
    return ""


def dish_style_evidence(recipe: Recipe, style: str, *, mild: bool = True) -> str:
    """Return a positive witness, or an empty string when the record is inconclusive."""
    name = recipe.name
    if style in {"WESTERN_STYLE", "CHINESE_STYLE", "PRESENTABLE", "HOSTING"}:
        western = next((t for t in WESTERN_DISH_FORMS if t in name), "")
        if style == "WESTERN_STYLE":
            return western
        if style == "CHINESE_STYLE":
            if western:
                return ""
            regional = {"川湘菜", "江浙菜", "粤菜", "东北菜", "闽菜", "鲁菜", "徽菜", "京菜"}
            return next((t for t in CHINESE_METHODS if t in name), "") or next(
                (t for values in recipe.tags.values() for t in values if t in regional), "")
        if style == "HOSTING":
            occasion = next((t for t in ("宴客", "家宴", "宴请", "待客", "年夜饭")
                             if t in name or any(t in values for values in recipe.tags.values())), "")
            shared_main = next((t for t in ("开屏", "拼盘", "全鸡", "烤鸭", "五福", "狮子头", "清蒸鲈鱼", "烤羊排")
                                if t in name), "")
            return occasion or shared_main
        plating = PLATING.search((recipe.steps_raw or "")[-180:])
        return (plating.group() if plating else "") or next(
            (t for t in ("开屏", "绣球", "花盏", "如意", "蒸酿", "牛排", "法式羊排", "串烧", "彩椒串", "意面", "意大利面", "沙拉", "浓汤")
             if t in name), "")
    if style == "HOT_SERVING":
        kind, evidence = temperature(recipe)
        return "、".join(evidence) if kind == "HOT" else ""
    if style == "WARM_STOMACH":
        return warm_form(recipe) if mild else ""
    if style == "SOFT_TEXTURE":
        if any(term in name for term in ("酥", "脆", "炸", "锅巴", "坚果")):
            return ""
        if name.endswith(("粥", "羹", "泥", "糊", *SOFT_FORMS)):
            return "软质成品"
        match = re.search(r"(?:炖|煮|焖|蒸)(?:至|到|得)(?:软烂|酥烂|绵软)", (recipe.steps_raw or "")[-160:])
        return match.group() if match else ""
    if style == "BLOOD_QI_SUPPORT":
        return next((term for term in ("红枣", "红豆", "牛肉", "瘦肉", "猪肝", "菠菜", "木耳", "当归", "枸杞")
                     if any(term in i.raw_name and not any(t in i.raw_name for t in ("汤块", "调味", "肉酱", "浓汤宝"))
                            for i in recipe.ingredients)), "")
    tags = {tag for values in recipe.tags.values() for tag in values}
    if style == "HOME_STYLE":
        # 旧规则只认名字里带"家常"两个字，全库只有 11 道满足——等于把"家常菜"变成不可能。
        # 改成正向判定：家常做法 + 非宴席 + 非精致食材 + 时间可控。
        if "家常" in name or tags.intersection({"家常", "家常菜"}):
            return "家常"
        if any(term in name for term in ("鲍", "海参", "鱼翅", "燕窝", "松露", "鹅肝", "和牛",
                                          "鱼子酱", "龙虾", "帝王蟹", "佛跳墙", "花胶", "瑶柱",
                                          "干贝", "牛排", "法式", "意式", "西式", "意面", "焗")):
            return ""
        if tags.intersection({"宴客", "宴请", "家宴"}) or any(t in name for t in ("宴客", "家宴", "宴请")):
            return ""
        method = next((m for m in ("炒", "炖", "蒸", "烧", "焖", "煮", "煎", "凉拌", "拌", "汆", "白灼")
                       if m in name), "")
        if method and int(getattr(recipe, "estimated_cooking_time", 0) or 0) <= 90:
            return method + "(家常做法)"
        return ""
    if style in {"LIGHT", "LIGHT_FRESH", "SUMMER_FRIENDLY", "FAT_LOSS"}:
        if not mild or any(term in name for term in (*HEAVY_FORMS, "炸", "腊肉", "火腿", "咸蛋黄", "红烧")):
            return ""
        label = next((t for t in ("清淡", "清爽") if t in recipe.taste_tags), "")
        method = next((t for t in ("白灼", "清蒸", "清炒", "清炖") if t in name), "")
        if style == "FAT_LOSS":
            return method or ("低脂标签" if tags.intersection({"低脂", "减脂"}) else "")
        if style in {"LIGHT_FRESH", "SUMMER_FRIENDLY"} and "凉拌" in name:
            return "凉拌"
        return label or method
    return ""
