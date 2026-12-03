from __future__ import annotations

import base64
import io
import os
import re
from abc import ABC, abstractmethod
from datetime import date
from pathlib import Path
from typing import Any, ClassVar

import httpx

from app.core import Recipe, RecipeRepository
from app.recommendation import (
    HouseholdMenuRecommender,
    SingleMealRecommendationService,
    scenario_exclusions,
)

MEDICAL_NOTICE = "本系统提供饮食与生活方式辅助信息，不用于疾病诊断或替代医生诊疗。"

GOAL_DEFINITIONS: dict[str, dict[str, Any]] = {
    "GENERAL_HEALTH": {"label": "保持健康", "focus": ["主食、蛋白质来源和蔬菜结构", "食物多样性"]},
    "FAT_LOSS": {"label": "减脂", "focus": ["整体膳食结构", "少油少糖", "蔬菜和蛋白质来源"]},
    "MUSCLE_GAIN": {"label": "增肌", "focus": ["每餐蛋白质来源", "主食与蔬菜搭配", "训练后用餐便利性"]},
    "GLUCOSE_CONTROL": {"label": "控糖", "focus": ["减少明显高糖甜品", "主食结构", "蔬菜覆盖"]},
    "SALT_CONTROL": {"label": "少盐饮食", "focus": ["清淡烹饪", "减少明显高盐调味", "天然食材风味"]},
    "LIPID_CONTROL": {"label": "控制血脂", "focus": ["少油炸", "脂肪来源", "蔬菜与豆类"]},
    "URIC_ACID_AWARE": {"label": "关注尿酸", "focus": ["依据已审核食养规则调整食材优先级", "清淡少酒"]},
    "CHILD_GROWTH": {"label": "儿童成长", "focus": ["蛋白质来源多样性", "蔬菜", "主食", "过敏安全"]},
    "ELDERLY_FRIENDLY": {"label": "老年友好", "focus": ["清淡", "软嫩易处理", "食物多样性"]},
}


class HealthMetricOntology:
    """Canonical metric names without inferring a diagnosis from a measurement."""

    definitions: ClassVar[dict[str, tuple[str, tuple[str, ...]]]] = {
        "SBP": ("收缩压", ("收缩压", "高压", "SBP")),
        "DBP": ("舒张压", ("舒张压", "低压", "DBP")),
        "FPG": ("空腹血糖", ("空腹血糖", "血糖", "GLU", "FPG")),
        "HBA1C": ("糖化血红蛋白", ("糖化血红蛋白", "HbA1c", "HBA1C")),
        "UA": ("尿酸", ("尿酸", "UA")),
        "TC": ("总胆固醇", ("总胆固醇", "TC")),
        "TG": ("甘油三酯", ("甘油三酯", "TG")),
        "LDL_C": ("低密度脂蛋白胆固醇", ("低密度脂蛋白胆固醇", "低密度脂蛋白", "LDL-C", "LDL_C", "LDL")),
        "HDL_C": ("高密度脂蛋白胆固醇", ("高密度脂蛋白胆固醇", "高密度脂蛋白", "HDL-C", "HDL_C", "HDL")),
        "BMI": ("体质指数", ("体质指数", "BMI")),
        "ALT": ("丙氨酸氨基转移酶", ("丙氨酸氨基转移酶", "谷丙转氨酶", "ALT")),
        "AST": ("天门冬氨酸氨基转移酶", ("天门冬氨酸氨基转移酶", "谷草转氨酶", "AST")),
        "CREATININE": ("肌酐", ("肌酐", "CREA", "CREATININE")),
    }

    def __init__(self) -> None:
        self.aliases = sorted(
            ((alias.lower(), code, name) for code, (name, aliases) in self.definitions.items() for alias in aliases),
            key=lambda item: len(item[0]), reverse=True,
        )

    def find(self, text: str) -> tuple[str, str, str] | None:
        lowered = text.lower()
        for alias, code, name in self.aliases:
            if re.search(rf"(?<![a-z]){re.escape(alias)}(?![a-z])", lowered, re.IGNORECASE):
                return code, name, alias
        return None


class HealthUnitNormalizer:
    aliases: ClassVar[dict[str, str]] = {
        "mmol/l": "mmol/L", "mmol／l": "mmol/L", "mmoll": "mmol/L",
        "mg/dl": "mg/dL", "mg／dl": "mg/dL", "μmol/l": "μmol/L",
        "umol/l": "μmol/L", "µmol/l": "μmol/L", "mmhg": "mmHg",
        "%": "%", "kg/m2": "kg/m²", "kg/m²": "kg/m²", "u/l": "U/L",
    }

    @classmethod
    def normalize(cls, unit: str | None) -> str | None:
        if not unit:
            return None
        compact = re.sub(r"\s+", "", unit).strip("，,;；")
        return cls.aliases.get(compact.lower(), compact)


class GenericHealthReportAdapter:
    """Conservative parser for common Chinese lab-report rows.

    The parser only extracts values physically present in the supplied text.  It
    never supplies a reference interval when the report did not print one.
    """

    number = r"-?\d+(?:\.\d+)?"
    unit_pattern = r"(?:mmol\s*/\s*L|mg\s*/\s*dL|[μµu]?mol\s*/\s*L|mmHg|kg\s*/\s*m(?:²|2)|U\s*/\s*L|%)"
    range_pattern = re.compile(rf"({number})\s*(?:-|–|—|~|～|至)\s*({number})")

    def __init__(self) -> None:
        self.ontology = HealthMetricOntology()

    def parse(self, text: str, sample_date: date | None = None) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        seen: set[tuple[str, float | None, str | None]] = set()
        for raw_line in re.split(r"[\r\n]+", text):
            line = " ".join(raw_line.split())
            if not line:
                continue
            metric = self.ontology.find(line)
            if metric is None:
                continue
            code, canonical_name, matched_alias = metric
            after_name = line.lower().split(matched_alias, 1)[-1]
            values = [float(value) for value in re.findall(self.number, after_name)]
            if not values:
                continue
            value = values[0]
            unit_match = re.search(self.unit_pattern, line, re.IGNORECASE)
            raw_unit = unit_match.group(0) if unit_match else None
            range_match = self.range_pattern.search(after_name)
            low = float(range_match.group(1)) if range_match else None
            high = float(range_match.group(2)) if range_match else None
            reference_text = range_match.group(0) if range_match else None
            abnormal = "UNKNOWN"
            if low is not None and high is not None:
                abnormal = "LOW" if value < low else "HIGH" if value > high else "NORMAL"
            elif re.search(r"(?:↑|偏高|高于|\bH\b)", line, re.IGNORECASE):
                abnormal = "HIGH"
            elif re.search(r"(?:↓|偏低|低于|\bL\b)", line, re.IGNORECASE):
                abnormal = "LOW"
            key = (code, value, raw_unit)
            if key in seen:
                continue
            seen.add(key)
            results.append({
                "metric_code": code,
                "metric_name": canonical_name,
                "raw_name": matched_alias,
                "value_numeric": value,
                "value_text": None,
                "unit": HealthUnitNormalizer.normalize(raw_unit),
                "raw_unit": raw_unit,
                "reference_low": low,
                "reference_high": high,
                "reference_text": reference_text,
                "reference_source": "REPORT" if reference_text else "UNKNOWN",
                "abnormal_flag": abnormal,
                "sample_date": sample_date,
                "confidence": 0.96 if reference_text and raw_unit else 0.82 if raw_unit else 0.65,
                "confirmed_by_user": False,
            })
        return results


class HealthDocumentExtractor:
    allowed_types: ClassVar[set[str]] = {"application/pdf", "image/jpeg", "image/png", "image/webp"}
    max_bytes = 8 * 1024 * 1024

    def validate(self, filename: str, content_type: str, content: bytes) -> None:
        suffix = Path(filename).suffix.lower()
        expected = {".pdf", ".jpg", ".jpeg", ".png", ".webp"}
        if content_type not in self.allowed_types or suffix not in expected:
            raise ValueError("仅支持 PDF、JPG、JPEG、PNG 或 WebP 体检报告")
        if not content or len(content) > self.max_bytes:
            raise ValueError("报告文件不能为空且大小不能超过 8MB")
        if any(part in filename for part in ("/", "\\", "..")):
            raise ValueError("文件名不安全")
        signatures = {
            "application/pdf": (b"%PDF",), "image/jpeg": (b"\xff\xd8\xff",),
            "image/png": (b"\x89PNG\r\n\x1a\n",), "image/webp": (b"RIFF",),
        }
        if not any(content.startswith(signature) for signature in signatures[content_type]):
            raise ValueError("文件内容与声明类型不一致")
        if content_type == "image/webp" and content[8:12] != b"WEBP":
            raise ValueError("WebP 文件签名无效")

    @staticmethod
    def pdf_text(content: bytes) -> str:
        try:
            from pypdf import PdfReader  # type: ignore[import-not-found]
        except ImportError:
            return ""
        reader = PdfReader(io.BytesIO(content))
        return "\n".join((page.extract_text() or "") for page in reader.pages[:20])

    @staticmethod
    def vision_text(content: bytes, content_type: str) -> str:
        api_key = os.getenv("DASHSCOPE_API_KEY", "").strip()
        if not api_key:
            return ""
        base_url = os.getenv("QWEN_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1").rstrip("/")
        model = os.getenv("QWEN_VISION_MODEL", "qwen-vl-plus").strip() or "qwen-vl-plus"
        data_url = f"data:{content_type};base64,{base64.b64encode(content).decode('ascii')}"
        payload = {
            "model": model,
            "temperature": 0,
            "max_tokens": 1800,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": (
                        "只转写图片中清晰可见的体检/检验指标行，保留指标名、结果、单位和报告打印的"
                        "参考区间。禁止推断、补全或诊断；看不清的内容不要输出。"
                    )},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }],
        }
        with httpx.Client(timeout=httpx.Timeout(45.0, connect=5.0)) as client:
            response = client.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"}, json=payload,
            )
            response.raise_for_status()
            return str(response.json()["choices"][0]["message"]["content"])

    @classmethod
    def scanned_pdf_text(cls, content: bytes) -> str:
        try:
            import pymupdf  # type: ignore[import-not-found]
        except ImportError:
            return ""
        document = pymupdf.open(stream=content, filetype="pdf")
        pages: list[str] = []
        for page_index in range(min(3, int(document.page_count))):
            page = document.load_page(page_index)
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), alpha=False)
            text = cls.vision_text(pixmap.tobytes("png"), "image/png")
            if text.strip(): pages.append(text)
        return "\n".join(pages)

    def extract(self, content: bytes, content_type: str) -> tuple[str, str]:
        text = self.pdf_text(content) if content_type == "application/pdf" else ""
        if len(text.strip()) >= 20:
            return text, "PDF_TEXT"
        if content_type == "application/pdf":
            text = self.scanned_pdf_text(content)
            if text.strip():
                return text, "QWEN_VISION_SCANNED_PDF"
        else:
            text = self.vision_text(content, content_type)
            if text.strip():
                return text, "QWEN_VISION_TRANSCRIPTION"
        return "", "UNAVAILABLE"


class NutritionProvider(ABC):
    @abstractmethod
    def get_recipe_nutrients(self, recipe_id: str, serving: float | None = None) -> dict[str, Any] | None:
        raise NotImplementedError


class UnavailableNutritionProvider(NutritionProvider):
    def get_recipe_nutrients(self, recipe_id: str, serving: float | None = None) -> dict[str, Any] | None:
        _ = recipe_id, serving
        return None


class HealthDietRuleEngine:
    def evaluate(self, metrics: list[dict[str, Any]], goals: list[str],
                 rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
        confirmed = {item["metric_code"]: item for item in metrics if item.get("confirmed_by_user")}
        matches: list[dict[str, Any]] = []
        for rule in rules:
            if rule.get("review_status") != "APPROVED" or not rule.get("active", True):
                continue
            metric = confirmed.get(rule.get("metric_code")) if rule.get("metric_code") else None
            goal_hit = bool(rule.get("goal_code") and rule.get("goal_code") in goals)
            trigger = rule.get("trigger") or {}
            metric_hit = bool(metric and (
                not trigger.get("abnormal_flags")
                or metric.get("abnormal_flag") in trigger.get("abnormal_flags", [])
            ))
            if not metric_hit and not goal_hit:
                continue
            matches.append({
                "rule_id": rule["id"], "title": rule["title"],
                "metric": metric, "strategy": rule.get("dietary_strategy") or {},
                "priority": rule.get("priority", 50),
                "evidence": {
                    "organization": rule.get("source_organization"),
                    "document": rule.get("source_document"),
                    "year": rule.get("publication_year"),
                    "url": rule.get("source_url"),
                },
            })
        return sorted(matches, key=lambda item: int(item["priority"]), reverse=True)


class HouseholdHealthAggregator:
    priority = ("ALLERGY", "DIAGNOSIS", "DISLIKE", "SPECIAL_POPULATION", "HEALTH_GOAL", "PREFERENCE")

    def aggregate(self, members: list[dict[str, Any]]) -> dict[str, Any]:
        allergies = sorted({value for member in members for value in member.get("allergies", [])})
        individual: list[dict[str, Any]] = []
        goal_counts: dict[str, int] = {}
        for member in members:
            goals = list(member.get("goals", []))
            for goal in goals:
                goal_counts[goal] = goal_counts.get(goal, 0) + 1
            individual.append({
                "member_id": member["id"], "display_name": member["display_name"],
                "allergies": list(member.get("allergies", [])),
                "diagnosed_conditions": list(member.get("diagnosed_conditions", [])),
                "dislikes": list(member.get("dislikes", [])), "preferences": list(member.get("preferences", [])),
                "goals": goals, "health_attention": list(member.get("health_attention", [])),
            })
        shared_goals = sorted(goal for goal, count in goal_counts.items() if count == len(members) and members)
        conflicts: list[dict[str, Any]] = []
        spicy_lovers = [m["display_name"] for m in members if any("辣" in p for p in m.get("preferences", []))]
        non_spicy = [m["display_name"] for m in members if any("辣" in p for p in m.get("dislikes", []))]
        if spicy_lovers and non_spicy:
            conflicts.append({
                "type": "TASTE_CONFLICT", "members": spicy_lovers + non_spicy,
                "resolution": "共享菜保持不辣；如真实菜谱允许，可将辣味作为独立蘸料或个别补充菜。",
            })
        return {
            "common_constraints": {"excluded_ingredients": allergies, "goals": shared_goals},
            "individual_constraints": individual, "conflicts": conflicts,
            "safety_priority": list(self.priority),
        }


class GoalPlanningService:
    def member_guidance(self, member: dict[str, Any]) -> dict[str, Any]:
        goals = [GOAL_DEFINITIONS[goal] for goal in member.get("goals", []) if goal in GOAL_DEFINITIONS]
        return {
            "member_id": member["id"], "display_name": member["display_name"],
            "goals": [{"code": code, **GOAL_DEFINITIONS[code]} for code in member.get("goals", []) if code in GOAL_DEFINITIONS],
            "portion_guidance": "根据个人饥饿程度和医生/营养师建议调整份量，不提供无数据依据的精确克重。",
            "focus": list(dict.fromkeys(item for goal in goals for item in goal["focus"])),
            "numeric_nutrition": None,
        }


class ApplianceMatcher:
    method_categories: ClassVar[dict[str, tuple[str, ...]]] = {
        "蒸": ("STEAMER", "STEAM_OVEN"), "烤": ("OVEN", "STEAM_OVEN"),
        "焗": ("OVEN", "STEAM_OVEN"), "炒": ("STOVE",), "煎": ("STOVE",),
        "煮": ("STOVE",), "炖": ("STOVE",), "焖": ("STOVE",), "烧": ("STOVE",),
    }
    labels: ClassVar[dict[str, str]] = {
        "FRIDGE": "冰箱", "OVEN": "烤箱", "STEAMER": "蒸箱", "STEAM_OVEN": "蒸烤一体机", "STOVE": "灶具",
    }

    def match(self, recipe: Recipe, appliances: list[dict[str, Any]]) -> list[dict[str, Any]]:
        available = {str(item["category"]): item for item in appliances if item.get("status") == "AVAILABLE"}
        matches: list[dict[str, Any]] = []
        for method in recipe.cooking_methods:
            for token, categories in self.method_categories.items():
                if token not in method:
                    continue
                for category in categories:
                    if category not in available:
                        continue
                    matches.append({
                        "appliance_id": available[category]["id"],
                        "display_name": available[category]["display_name"],
                        "category": category, "category_label": self.labels.get(category, category),
                        "mode": method, "temperature_c": None,
                        "duration_minutes": recipe.estimated_cooking_time or None,
                        "source": "ORIGINAL_RECIPE_METHOD", "confidence": 0.9,
                        "action_capability": "ADVICE_ONLY",
                    })
        unique = {(item["appliance_id"], item["mode"]): item for item in matches}
        return list(unique.values())


class HouseholdMealPlanner:
    def __init__(self, repository: RecipeRepository, recommender: SingleMealRecommendationService) -> None:
        self.repository = repository
        self.recommender = recommender
        self.aggregator = HouseholdHealthAggregator()
        self.goal_planner = GoalPlanningService()

    def plan(self, members: list[dict[str, Any]], query: str, dish_count: int = 4,
             scenario: dict[str, Any] | None = None) -> dict[str, Any]:
        if not members:
            raise ValueError("请至少选择一位参与用餐的家庭成员")
        aggregate = self.aggregator.aggregate(members)
        goal_codes = list(dict.fromkeys(item for member in members for item in member.get("goals", [])))
        goal_labels = [GOAL_DEFINITIONS[code]["label"] for code in goal_codes if code in GOAL_DEFINITIONS]
        matched_rules = [rule for member in members for rule in member.get("dietary_guidance", [])]
        prefer = list(dict.fromkeys(value for rule in matched_rules for value in rule.get("strategy", {}).get("prefer", [])))
        reduce = list(dict.fromkeys(value for rule in matched_rules for value in rule.get("strategy", {}).get("reduce", [])))
        if scenario:
            # 场景模板只追加"倾向"，真正的过敏与忌口仍由硬约束校验负责。
            prefer = list(dict.fromkeys([*scenario.get("prefer", []), *prefer]))
            reduce = list(dict.fromkeys([*scenario.get("reduce", []), *(scenario.get("avoid", [])), *reduce]))
        profile = {
            "id": "household-plan",
            "过敏食材": aggregate["common_constraints"]["excluded_ingredients"],
            "特殊人群": list(dict.fromkeys(
                item for member in members for item in member.get("diagnosed_conditions", [])
            )),
            "健康需求": goal_labels,
            "口味偏好": "家常",
            "_planning_mode": "HOUSEHOLD_SHARED_MEAL",
            "participant_count": len(members),
            "_participant_profiles": members,
        }
        if scenario:
            profile["膳食场景"] = scenario.get("name", "")
        strategy_text = " ".join(filter(None, [
            f"优先考虑{'、'.join(prefer)}" if prefer else "",
            f"减少{'、'.join(reduce)}" if reduce else "",
        ]))
        scenario_text = ""
        if scenario:
            scenario_text = " ".join(filter(None, [
                f"当前场景为{scenario.get('name', '')}",
                f"侧重{'、'.join(scenario.get('focus', []))}" if scenario.get("focus") else "",
            ]))
        contextual_query = " ".join(filter(None, [
            query, "家庭共享菜", "营养结构包含主食蛋白质来源和蔬菜", "、".join(goal_labels),
            strategy_text, scenario_text,
        ]))
        scenario_terms, scenario_tags = scenario_exclusions(scenario)
        recommendation = self.recommender.recommend(
            profile, contextual_query, dish_count=dish_count,
            exclude_terms=scenario_terms or None,
            exclude_tags=scenario_tags or None,
        )
        adjustments = [self.goal_planner.member_guidance(member) for member in members]
        return {
            "participants": [{"id": m["id"], "display_name": m["display_name"], "relationship": m["relationship"]} for m in members],
            "shared_dishes": recommendation.get("menu", []),
            "member_adjustments": adjustments,
            "conflict_explanations": aggregate["conflicts"],
            "household_constraints": aggregate,
            "scenario": scenario,
            "scenario_filter": recommendation.get("scenario_filter"),
            "numeric_nutrition": recommendation["nutrition"],
            "nutrition_mode": recommendation["nutrition"]["mode"],
            "explanation": "优先生成一桌共享菜，再按成员健康目标补充个体化食用与搭配说明。",
            "evidence": matched_rules,
            "medical_notice": MEDICAL_NOTICE,
        }


def household_conversation_key(household_id: str, conversation_id: str) -> str:
    return f"{household_id}/{conversation_id}"


class HouseholdConversationRecommendationAdapter:
    """Connect family member profiles to the conversation planner."""

    def __init__(self, menu: HouseholdMenuRecommender) -> None:
        self.menu = menu
        self.single = menu.single
        self.repository = menu.repository
        self.authenticity = self.single.authenticity

    def recommend(self, profile: dict[str, Any], query: str, meal_type: str | None = None,
                  dish_count: int = 6, previous_ids: list[str] | None = None) -> dict[str, Any]:
        _ = meal_type, previous_ids
        participants = list(profile.get("_participant_profiles") or [])
        if not participants:
            participants = [{"id": "family", "过敏食材": profile.get("过敏食材", []),
                             "特殊人群": profile.get("特殊人群", []),
                             "健康需求": profile.get("健康需求", []), "口味偏好": ""}]
        return self.menu.recommend(participants, query, dish_count)

    def _has_ingredient(self, recipe: Recipe, target: str) -> bool:
        return self.single._has_ingredient(recipe, target)

    def _is_recommendable(self, recipe: Recipe) -> bool:
        return self.single._is_recommendable(recipe)

    def _menu_item(self, recipe: Recipe, profile: dict[str, Any], query: str,
                   allergens: list[str], available: list[str],
                   requested: list[str] | None = None) -> dict[str, Any]:
        return self.single._menu_item(recipe, profile, query, allergens, available, requested)
