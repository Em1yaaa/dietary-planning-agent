from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import re
import time
import urllib.request
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, ClassVar

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "参考资料"
REPORTS = ROOT / "evaluation" / "reports"


class CSVEncodingDetector:
    candidates = ("utf-8", "utf-8-sig", "gb18030", "gbk", "cp936")

    @classmethod
    def detect(cls, path: Path) -> str:
        raw = path.read_bytes()
        for encoding in cls.candidates:
            try:
                text = raw.decode(encoding)
                header = next(csv.reader(text.splitlines()))
                if len(header) == 4 and "label" in header:
                    return encoding
            except (UnicodeDecodeError, StopIteration):
                continue
        raise ValueError(f"无法识别 CSV 编码: {path}")


ALIASES = {
    "鸡蛋液": "鸡蛋", "全蛋液": "鸡蛋", "蛋液": "鸡蛋", "纯牛奶": "牛奶",
    "虾仁": "虾", "虾皮": "虾", "蟹": "螃蟹", "蟹肉": "螃蟹", "花生米": "花生",
    "花生碎": "花生", "豆干": "豆制品", "豆浆": "豆制品", "豆腐": "豆制品",
}


class IngredientNormalizer:
    @staticmethod
    def normalize(name: str) -> str:
        clean = re.sub(r"\s+", "", name.strip(" ：:，,;；。"))
        return ALIASES.get(clean, clean)


@dataclass(slots=True)
class Ingredient:
    raw: str
    raw_name: str
    canonical_name: str
    amount: float | None = None
    unit: str | None = None
    preparation: str | None = None
    aliases: list[str] = field(default_factory=list)


class IngredientParser:
    separators = re.compile(r"[，,;；、\n]+")
    headings = re.compile(r"^(主料|辅料|[A-Za-z]料)\s*[：:]\s*")
    pattern = re.compile(r"^(?P<name>.*?)(?P<amount>\d+(?:\.\d+)?)\s*(?P<unit>克|g|千克|kg|毫升|ml|个|只|勺|片|根|块)?$")

    def parse(self, value: str) -> list[Ingredient]:
        result: list[Ingredient] = []
        for part in self.separators.split(value or ""):
            part = self.headings.sub("", part).strip()
            if not part:
                continue
            preparation = None
            match_prep = re.search(r"[（(]([^）)]+)[）)]", part)
            if match_prep:
                preparation = match_prep.group(1)
                part = re.sub(r"[（(][^）)]+[）)]", "", part).strip()
            match = self.pattern.match(part)
            name = (match.group("name") if match else part).strip()
            amount = float(match.group("amount")) if match and match.group("amount") else None
            unit = match.group("unit") if match else None
            canonical = IngredientNormalizer.normalize(name)
            result.append(Ingredient(part, name, canonical, amount, unit, preparation,
                                     [key for key, val in ALIASES.items() if val == canonical]))
        return result


class TagClassifier:
    groups: ClassVar[dict[str, set[str]]] = {
        "MEAL": {"早餐", "午餐", "晚餐", "下午茶", "夜宵"},
        "TASTE": {"清淡", "辣", "甜", "酸", "咸", "酸甜"},
        "POPULATION": {"儿童", "老人", "上班族", "孕妇", "哺乳"},
        "HEALTH_GOAL": {"减脂", "养胃", "健胃消食", "控糖", "降压"},
    }

    @classmethod
    def classify(cls, value: str) -> dict[str, list[str]]:
        tags = list(dict.fromkeys(x.strip() for x in re.split(r"[、,，;；]", value or "") if x.strip()))
        out: dict[str, list[str]] = {key: [] for key in [*cls.groups, "CUISINE", "SCENE", "OTHER"]}
        for tag in tags:
            group = next((key for key, values in cls.groups.items() if tag in values), "OTHER")
            out[group].append(tag)
        return out


class CookingStepParser:
    @staticmethod
    def parse(value: str) -> list[dict[str, Any]]:
        output = []
        for index, text in enumerate(filter(None, re.split(r"(?:\d+[.、]|[；;\n])", value or "")), 1):
            temp = re.search(r"(\d{2,3})\s*℃", text)
            minutes = re.search(r"(\d+)\s*分钟", text)
            method = next((x for x in ("烤", "蒸", "煮", "炒", "煎", "炖", "焖", "炸") if x in text), None)
            output.append({"number": index, "text": text.strip(), "method": method,
                           "temperature": int(temp.group(1)) if temp else None,
                           "minutes": int(minutes.group(1)) if minutes else None})
        return output


class CookingTimeEstimator:
    @staticmethod
    def estimate(steps: list[dict[str, Any]], methods: list[str]) -> tuple[int, float]:
        explicit = [x["minutes"] for x in steps if x["minutes"]]
        if explicit:
            return max(explicit), 0.9
        base = {"炖": 45, "蒸": 25, "烤": 30, "煮": 20, "炒": 15, "煎": 15, "炸": 25}
        return max([base.get(x, 20) for x in methods] or [20]), 0.45


@dataclass(slots=True)
class Recipe:
    recipe_id: str
    name: str
    ingredients_raw: str
    ingredients: list[Ingredient]
    steps_raw: str | None
    steps: list[dict[str, Any]]
    labels_raw: str | None
    tags: dict[str, list[str]]
    estimated_cooking_time: int
    cooking_time_confidence: float
    cooking_methods: list[str]
    taste_tags: list[str]
    meal_tags: list[str]
    population_tags: list[str]
    health_tags: list[str]
    source_file: str
    source_row: int
    content_hash: str
    # 由 app/ontology 生成的多维标签（食物种类/营养素/食性/功效/症状），
    # 与原始 CSV 分离存放，不参与 content_hash，菜谱真实性校验不受影响。
    ontology: dict[str, Any] | None = None

    @property
    def document(self) -> str:
        return " ".join([self.name, self.ingredients_raw, self.labels_raw or "", self.steps_raw or ""])


class RecipeDataAdapter:
    required = ("名称", "食材清单", "烹饪步骤", "label")

    def __init__(self) -> None:
        self.ingredients = IngredientParser()

    def adapt(self, row: dict[str, str], source: str, source_row: int, suffix: int = 0) -> Recipe:
        normalized = "|".join((row.get(x) or "").strip() for x in self.required[:3])
        content_hash = hashlib.sha256(normalized.encode()).hexdigest()
        recipe_id = content_hash[:20] + (f"-{suffix}" if suffix else "")
        parsed_ingredients = self.ingredients.parse(row["食材清单"])
        steps = CookingStepParser.parse(row.get("烹饪步骤", ""))
        groups = TagClassifier.classify(row.get("label", ""))
        methods = list(dict.fromkeys(x["method"] for x in steps if x["method"]))
        minutes, confidence = CookingTimeEstimator.estimate(steps, methods)
        return Recipe(recipe_id, row["名称"].strip(), row["食材清单"], parsed_ingredients,
                      row.get("烹饪步骤") or None, steps, row.get("label") or None, groups,
                      minutes, confidence, methods, groups["TASTE"], groups["MEAL"],
                      groups["POPULATION"], groups["HEALTH_GOAL"], source, source_row, content_hash)


class RecipeRepository:
    def __init__(self, recipes: list[Recipe], encoding: str) -> None:
        self.recipes, self.encoding = recipes, encoding
        self._by_id = {x.recipe_id: x for x in recipes}

    @classmethod
    def load(cls, path: Path | None = None) -> RecipeRepository:
        path = path or REFERENCE / "recipes_sample_2000.csv"
        encoding = CSVEncodingDetector.detect(path)
        adapter, duplicates, recipes = RecipeDataAdapter(), Counter[str](), []
        with path.open(encoding=encoding, newline="") as stream:
            reader = csv.DictReader(stream)
            if tuple(reader.fieldnames or ()) != adapter.required:
                raise ValueError(f"CSV 字段不匹配: {reader.fieldnames}")
            for source_row, row in enumerate(reader, 2):
                key = hashlib.sha256("|".join((row.get(x) or "").strip() for x in adapter.required[:3]).encode()).hexdigest()
                recipe = adapter.adapt(row, path.name, source_row, duplicates[key])
                duplicates[key] += 1
                recipes.append(recipe)
        cls.attach_ontology(recipes)
        return cls(recipes, encoding)

    @staticmethod
    def attach_ontology(recipes: list[Recipe], path: Path | None = None) -> int:
        """挂载 data/recipe_ontology.json 中的多维标签，返回成功挂载条数。

        侧车文件与 CSV 同序生成，按位置对齐；长度不一致时不挂载，避免错配。
        """
        sidecar = path or (REFERENCE.parent / "data" / "recipe_ontology.json")
        if not sidecar.exists():
            return 0
        try:
            payload = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 0
        records = payload.get("recipes") or []
        if len(records) != len(recipes):
            return 0
        for recipe, record in zip(recipes, records):
            recipe.ontology = {
                "food_categories": record.get("food_categories", []),
                "nutrients": record.get("nutrients", []),
                "natures": record.get("natures", []),
                "efficacies": record.get("efficacies", []),
                "suitable_symptoms": record.get("suitable_symptoms", []),
                "taboo_symptoms": record.get("taboo_symptoms", []),
                "ingredients": record.get("ingredients", []),
            }
        return len(records)

    def get(self, recipe_id: str) -> Recipe | None:
        return self._by_id.get(recipe_id)


class AllergenOntology:
    descendants: ClassVar[dict[str, set[str]]] = {
        "海鲜": {"虾", "虾仁", "虾皮", "螃蟹", "蟹", "蟹肉", "贝类", "鱼", "花甲", "蛤蜊",
                  "蛤", "生蚝", "牡蛎", "扇贝", "鱿鱼", "章鱼", "墨鱼", "海参", "鲍鱼"},
        "虾": {"虾", "虾仁", "虾皮"}, "螃蟹": {"螃蟹", "蟹", "蟹肉"},
        "花生": {"花生", "花生米", "花生碎", "花生酱"},
        "坚果": {"核桃", "杏仁", "腰果", "榛子", "开心果", "松子"},
        "牛奶": {"牛奶", "纯牛奶", "奶粉", "奶油", "炼乳", "芝士", "奶酪"},
        "鸡蛋": {"鸡蛋", "鸡蛋液", "全蛋液", "蛋液", "蛋黄", "蛋白"},
        "豆类": {"黄豆", "黑豆", "红豆", "绿豆", "豆制品", "豆腐", "豆浆", "豆干"},
        "贝类": {"贝", "花甲", "蛤蜊", "蛤", "生蚝", "牡蛎", "扇贝", "鲍鱼"},
        "豆制品": {"豆制品", "豆腐", "豆浆", "豆干", "腐竹"}, "芒果": {"芒果"}, "啤酒": {"啤酒"},
        # "肉"是用户档案里最常见的写法，要能覆盖到具体肉类，否则填了也等于没填。
        # 宁可多挡：档案写着"肉"却端上鱼虾，属于安全问题，不是口味问题。
        "肉": {"猪", "牛", "羊", "鸡", "鸭", "鹅", "兔", "肉", "猪肉", "牛肉", "牛腩", "牛柳",
               "羊肉", "鸡肉", "鸡胸", "鸡腿", "鸡翅", "鸭肉", "鹅肉", "肉末", "肉馅", "肉丝",
               "肉片", "五花", "里脊", "排骨", "培根", "火腿", "香肠", "腊肉", "腊肠", "猪蹄",
               "牛蛙", "叉烧", "午餐肉", "鱼", "虾", "蟹", "贝", "生蚝", "鱿鱼", "海参", "鲍鱼",
               "花甲", "蛤", "蛏", "扇贝", "田螺", "螺", "蚬", "青口", "牡蛎", "海蛎", "沙虫",
               "鸽", "乳鸽", "鹌鹑", "野味", "泥鳅", "鳝", "黄鳝", "甲鱼", "田鸡", "牛蛙"},
        "荤": {"猪", "牛", "羊", "鸡", "鸭", "鹅", "肉", "牛肉", "羊肉", "鸡肉", "鸭肉", "鹅肉",
               "鱼", "虾", "蟹", "贝", "排骨", "培根", "火腿", "香肠", "腊肉", "腊肠", "花甲",
               "蛤", "蛏", "扇贝", "螺", "生蚝", "鱿鱼"},
    }
    # 这些食材名字里带动物字，其实是植物/调味料，过敏原匹配前先摘掉。
    plant_confounders: ClassVar[tuple[str, ...]] = (
        "牛油果", "牛蒡", "牛肝菌", "羊肚菌", "鸡毛菜", "鸡枞菌", "鸡枞", "鸡腿菇", "猴头菇",
        "鱼腥草", "鱼香", "素鸡", "素肉", "素排骨", "蟹味菇", "蚝油", "鲍汁", "鱼露",
        "蒸鱼豉油", "鱼豉油", "鸡精", "鸡粉", "椰浆", "鱼肉松饼",
    )

    @classmethod
    def violates(cls, allergen: str, ingredients: Iterable[Ingredient]) -> bool:
        blocked = cls.descendants.get(allergen, {allergen})
        names = {x.raw_name for x in ingredients} | {x.canonical_name for x in ingredients}
        for name in names:
            if not name:
                continue
            clean = name
            for bad in cls.plant_confounders:
                if bad in clean:
                    clean = clean.replace(bad, "")
            if not clean:
                # "蚝油"整条被摘掉后是空串，空串对任何词都成立，必须跳过。
                continue
            if any(term and (term in clean or clean in term) for term in blocked):
                return True
        return False


class AllergenValidator:
    @staticmethod
    def validate(recipe: Recipe, allergens: list[str]) -> list[str]:
        return [x for x in allergens if AllergenOntology.violates(x, recipe.ingredients)]


@dataclass(slots=True)
class Constraint:
    constraint_id: str
    type: str
    target: str | int
    operator: str
    level: str
    source: str
    user_id: str | None = None


class ConstraintCompiler:
    @staticmethod
    def compile(profile: dict[str, Any], query: str) -> list[Constraint]:
        constraints = [Constraint(f"allergen-{i}", "ALLERGEN", value, "EXCLUDE", "HARD", "PROFILE", str(profile.get("id")))
                       for i, value in enumerate(profile.get("过敏食材", []))]
        match = re.search(r"(\d+)\s*分钟", query)
        if match:
            constraints.append(Constraint("time-limit", "TIME_LIMIT", int(match.group(1)), "LTE", "SOFT", "CURRENT_QUERY"))
        if "不辣" in query or "别做辣" in query:
            constraints.append(Constraint("no-spicy", "SPICY", "辣", "EXCLUDE", "HARD", "CURRENT_QUERY"))
        if "清淡" in query:
            constraints.append(Constraint("light", "TASTE", "清淡", "PREFER", "PREFERENCE", "CURRENT_QUERY"))
        return constraints


class ConstraintConflictDetector:
    @staticmethod
    def detect(constraints: list[Constraint]) -> list[dict[str, Any]]:
        excludes = {str(x.target) for x in constraints if x.operator == "EXCLUDE"}
        requires = {str(x.target) for x in constraints if x.operator in {"INCLUDE", "REQUIRE"}}
        return [{"target": x, "reason": "同一目标同时要求包含与排除", "resolution": "保留安全排除"}
                for x in sorted(excludes & requires)]


class HybridRetriever:
    def __init__(self, repository: RecipeRepository) -> None:
        self.repository = repository
        self.docs = [set(self._tokens(x.document)) for x in repository.recipes]
        counts = Counter(token for doc in self.docs for token in doc)
        self.idf = {token: math.log((len(self.docs) + 1) / (count + 1)) + 1 for token, count in counts.items()}

    @staticmethod
    def _tokens(text: str) -> list[str]:
        chars = re.sub(r"\s+", "", text.lower())
        return [chars[i:i + 2] for i in range(max(1, len(chars) - 1))] or [chars]

    def search(self, query: str, allowed: list[Recipe], k: int = 20) -> list[Recipe]:
        query_tokens = set(self._tokens(query))
        allowed_ids = {x.recipe_id for x in allowed}
        scored = []
        for recipe, doc in zip(self.repository.recipes, self.docs):
            if recipe.recipe_id in allowed_ids:
                lexical = sum(self.idf.get(x, 0) for x in query_tokens & doc)
                dense_fallback = len(query_tokens & doc) / max(1, len(query_tokens | doc))
                scored.append((lexical + dense_fallback, recipe))
        return [x[1] for x in sorted(scored, key=lambda item: (-item[0], item[1].recipe_id))[:k]]


class RecipeAuthenticityGuard:
    def __init__(self, repository: RecipeRepository) -> None:
        self.repository = repository

    def validate(self, recipes: Iterable[Recipe]) -> bool:
        return all(self.repository.get(x.recipe_id) is not None and self.repository.get(x.recipe_id).content_hash == x.content_hash for x in recipes)  # type: ignore[union-attr]


class DietaryAgent:
    def __init__(self, repository: RecipeRepository | None = None) -> None:
        self.repository = repository or RecipeRepository.load()
        self.retriever = HybridRetriever(self.repository)
        self.guard = RecipeAuthenticityGuard(self.repository)

    def recommend(self, profile: dict[str, Any], query: str, dish_count: int = 3) -> dict[str, Any]:
        started = time.perf_counter()
        constraints = ConstraintCompiler.compile(profile, query)
        allergens = [str(x.target) for x in constraints if x.type == "ALLERGEN"]
        allowed = [x for x in self.repository.recipes if not AllergenValidator.validate(x, allergens)]
        candidates = self.retriever.search(query + " " + str(profile.get("口味偏好", "")), allowed, max(20, dish_count * 5))
        max_time = next((int(x.target) for x in constraints if x.type == "TIME_LIMIT"), None)
        if max_time:
            timed = [x for x in candidates if x.estimated_cooking_time <= max_time]
            candidates = timed or candidates
        menu = candidates[:dish_count]
        if not self.guard.validate(menu):
            raise RuntimeError("菜谱真实性校验失败")
        return {"menu": [self._public(x) for x in menu], "constraints": [asdict(x) for x in constraints],
                "conflicts": ConstraintConflictDetector.detect(constraints), "validation": {
                    "allergen_violations": sum(bool(AllergenValidator.validate(x, allergens)) for x in menu),
                    "recipe_authenticity": self.guard.validate(menu)},
                "medical_notice": "仅作膳食辅助，不构成诊断或医疗建议。",
                "latency_ms": round((time.perf_counter() - started) * 1000, 3)}

    @staticmethod
    def _public(recipe: Recipe) -> dict[str, Any]:
        return {"recipe_id": recipe.recipe_id, "name": recipe.name,
                "ingredients": [asdict(x) for x in recipe.ingredients], "estimated_minutes": recipe.estimated_cooking_time,
                "provenance": {"recipe_id": recipe.recipe_id, "source_file": recipe.source_file,
                               "source_row": recipe.source_row, "content_hash": recipe.content_hash, "authentic": True}}


class QwenProvider:
    def __init__(self) -> None:
        self.api_key = os.getenv("DASHSCOPE_API_KEY")
        self.base_url = os.getenv("QWEN_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")
        self.model = os.getenv("QWEN_MODEL", "qwen-plus")

    def chat(self, messages: list[dict[str, str]]) -> str:
        if not self.api_key:
            raise RuntimeError("DASHSCOPE_API_KEY 未配置")
        body = json.dumps({"model": self.model, "messages": messages}).encode()
        request = urllib.request.Request(self.base_url + "/chat/completions", body,
                                         {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)["choices"][0]["message"]["content"]


def load_profiles() -> list[dict[str, Any]]:
    return json.loads((REFERENCE / "50个用户健康档案_详细版7.13.json").read_text(encoding="utf-8-sig"))


def data_quality(repository: RecipeRepository) -> dict[str, Any]:
    recipes = repository.recipes
    names = Counter(x.name for x in recipes)
    report = {"total_recipes": len(recipes), "unique_names": len(names),
              "duplicate_name_groups": sum(x > 1 for x in names.values()),
              "duplicate_name_records": sum(x for x in names.values() if x > 1),
              "missing_ingredients": sum(not x.ingredients_raw for x in recipes),
              "missing_steps": sum(not x.steps_raw for x in recipes),
              "missing_label": sum(not x.labels_raw for x in recipes),
              "duplicate_complete_records": len(recipes) - len({x.content_hash for x in recipes}),
              "encoding": repository.encoding,
              "validity_rate": round(sum(bool(x.name and x.ingredients_raw and x.recipe_id) for x in recipes) / len(recipes), 6)}
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "data_quality.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (REPORTS / "data_quality.md").write_text("# 数据质量报告\n\n" + "\n".join(f"- {k}: {v}" for k, v in report.items()), encoding="utf-8")
    return report
