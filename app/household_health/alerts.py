"""家庭健康预警：把体检指标异常与菜单营养结构缺口，变成可解释的告警列表。

报告第 50 行承诺「实时追踪每位家庭成员的健康指标变化，异常自动预警……营养缺失/超标智能预警」。
实现上有两条硬约束，都来自系统既有设计：

1. **不编造数值。** 菜谱库没有可验证的成分表，所以营养侧只用本体里的「富含某营养素」
   标签做**定性覆盖度**判断，不生成克数或百分比。菜单缺膳食纤维可以判，说缺 3.2g 不行。
2. **不越权下诊断。** 指标异常只复述「报告上印的参考区间 + 本次测量值」这一事实，
   告警文案不出现疾病结论。

两类告警：

- ``METRIC``：体检指标落在参考区间之外（依赖报告里打印的区间，或内置常用区间）
- ``NUTRIENT``：菜单对某营养素的覆盖不足/过量，且与成员健康目标或慢病相关
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

# 内置常用参考区间。只在报告本身没印区间时兜底，且会在告警里注明来源，
# 避免把「系统默认值」说成「医院给的区间」。
DEFAULT_RANGES: dict[str, tuple[float, float, str, str]] = {
    "SBP": (90, 139, "mmHg", "收缩压"),
    "DBP": (60, 89, "mmHg", "舒张压"),
    "FPG": (3.9, 6.1, "mmol/L", "空腹血糖"),
    "HBA1C": (4.0, 6.0, "%", "糖化血红蛋白"),
    "UA": (150, 420, "μmol/L", "尿酸"),
    "TC": (2.8, 5.2, "mmol/L", "总胆固醇"),
    "TG": (0.4, 1.7, "mmol/L", "甘油三酯"),
    "LDL_C": (0, 3.4, "mmol/L", "低密度脂蛋白胆固醇"),
    "HDL_C": (1.0, 2.0, "mmol/L", "高密度脂蛋白胆固醇"),
    "BMI": (18.5, 23.9, "kg/m²", "体质指数"),
    "ALT": (7, 40, "U/L", "丙氨酸氨基转移酶"),
    "AST": (13, 35, "U/L", "天门冬氨酸氨基转移酶"),
    "CREATININE": (44, 106, "μmol/L", "肌酐"),
}

# 营养素 <-> 相关健康目标/慢病。只在这条关联成立时才提示「缺失」，否则一份菜单
# 不可能同时满足 13 种营养素，全量提示等于没有提示。
NUTRIENT_FOCUS: dict[str, tuple[str, ...]] = {
    "钙": ("补钙", "骨质疏松", "老人", "孕妇"),
    "铁": ("补铁", "补血", "贫血", "孕妇"),
    "膳食纤维": ("通便", "控糖", "降脂", "减脂"),
    "蛋白质": ("增肌", "补充蛋白质", "老人"),
    "维生素C": ("清热", "免疫"),
    "钾": ("高血压", "低钠"),
}

# 「过量」判据：某营养素为「富含」的菜品占比超过这个比例，且成员有对应限制。
NUTRIENT_OVERUSE: dict[str, tuple[float, tuple[str, ...]]] = {
    "钠": (0.6, ("高血压", "低钠")),
    "脂肪": (0.6, ("减脂", "降脂", "高血脂")),
    "碳水化合物": (0.7, ("糖尿病", "控糖")),
}

LEVEL_ORDER = {"CRITICAL": 0, "WARNING": 1, "INFO": 2}


@dataclass
class Alert:
    kind: str                      # METRIC | NUTRIENT
    level: str                     # CRITICAL | WARNING | INFO
    code: str
    title: str
    detail: str
    member_id: str | None = None
    member_name: str | None = None
    evidence: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "level": self.level,
            "code": self.code,
            "title": self.title,
            "detail": self.detail,
            "member_id": self.member_id,
            "member_name": self.member_name,
            "evidence": self.evidence,
        }


def _flag_level(flag: str, value: float, low: float, high: float) -> str:
    """偏离参考区间越远，级别越高。10% 以内算提示，20% 以内算警告，再多算严重。"""
    if flag == "HIGH":
        excess = (value - high) / high if high else 0.0
    elif flag == "LOW":
        excess = (low - value) / low if low else 0.0
    else:
        return "INFO"
    if excess >= 0.2:
        return "CRITICAL"
    if excess >= 0.1:
        return "WARNING"
    return "INFO"


class MetricAlertEngine:
    """把已确认的体检指标转成告警。"""

    def evaluate(self, metrics: Iterable[dict[str, Any]]) -> list[Alert]:
        alerts: list[Alert] = []
        for metric in metrics:
            # 只看用户确认过、且没被忽略的指标，避免把 OCR 误读当结论
            if metric.get("confirmed_by_user") is False or metric.get("ignored"):
                continue
            code = str(metric.get("metric_code") or "")
            flag = str(metric.get("abnormal_flag") or "").upper()
            if flag not in {"HIGH", "LOW"}:
                continue
            try:
                value = float(metric.get("value_numeric"))
            except (TypeError, ValueError):
                continue
            default = DEFAULT_RANGES.get(code)
            low = metric.get("reference_low")
            high = metric.get("reference_high")
            source = "报告区间"
            if low is None or high is None:
                if default is None:
                    continue
                low, high, _unit, _name = default
                source = "系统默认区间"
            try:
                low_value, high_value = float(low), float(high)
            except (TypeError, ValueError):
                continue
            level = _flag_level(flag, value, low_value, high_value)
            name = metric.get("metric_name") or (default[3] if default else code)
            unit = metric.get("unit") or (default[2] if default else "")
            direction = "高于" if flag == "HIGH" else "低于"
            alerts.append(Alert(
                kind="METRIC",
                level=level,
                code=f"METRIC_{code}_{flag}",
                title=f"{name}{direction}参考区间",
                detail=(f"本次 {value:g}{unit}，参考区间 {low_value:g}–{high_value:g}{unit}"
                        f"（{source}）。仅作指标提示，不构成诊断。"),
                member_id=metric.get("member_id"),
                member_name=metric.get("member_name"),
                evidence=[f"{name} {value:g}{unit}"],
            ))
        return alerts


class NutritionAlertEngine:
    """菜单营养结构预警，基于本体的「富含某营养素」标签做定性覆盖度。"""

    def evaluate(self, menu: Iterable[Any], focus_terms: Iterable[str]) -> list[Alert]:
        menu = list(menu)
        terms = {str(term) for term in focus_terms if term}
        if not menu:
            return []
        coverage: dict[str, int] = {}
        dish_hits: dict[str, list[str]] = {}
        for recipe in menu:
            nutrients = set((getattr(recipe, "ontology", None) or {}).get("nutrients", []))
            for nutrient in nutrients:
                coverage[nutrient] = coverage.get(nutrient, 0) + 1
                dish_hits.setdefault(nutrient, []).append(getattr(recipe, "name", ""))

        alerts: list[Alert] = []
        total = len(menu)

        for nutrient, related in NUTRIENT_FOCUS.items():
            if not terms & set(related):
                continue
            if coverage.get(nutrient, 0) > 0:
                continue
            alerts.append(Alert(
                kind="NUTRIENT",
                level="WARNING",
                code=f"NUTRIENT_LOW_{nutrient}",
                title=f"菜单缺少富含{nutrient}的菜品",
                detail=(f"当前 {total} 道菜里没有一道被标注为富含{nutrient}，"
                        f"而成员健康目标涉及该营养素。可考虑补一道对应食材的菜。"),
                evidence=[f"关注项：{'、'.join(sorted(terms & set(related)))}"],
            ))

        for nutrient, (ratio, related) in NUTRIENT_OVERUSE.items():
            if not terms & set(related):
                continue
            hit = coverage.get(nutrient, 0)
            if total and hit / total > ratio:
                alerts.append(Alert(
                    kind="NUTRIENT",
                    level="WARNING",
                    code=f"NUTRIENT_HIGH_{nutrient}",
                    title=f"富含{nutrient}的菜品占比偏高",
                    detail=(f"{hit}/{total} 道菜富含{nutrient}，占比 {hit / total:.0%}，"
                            f"超过建议上限 {ratio:.0%}。"),
                    evidence=dish_hits.get(nutrient, [])[:5],
                ))
        return alerts


class HouseholdAlertService:
    """把两类告警合并、排序、按成员归并。"""

    def __init__(self) -> None:
        self.metrics = MetricAlertEngine()
        self.nutrition = NutritionAlertEngine()

    def evaluate(
        self,
        members: Iterable[dict[str, Any]],
        menu: Iterable[Any] = (),
    ) -> dict[str, Any]:
        members = list(members)
        alerts: list[Alert] = []
        for member in members:
            metrics = member.get("confirmed_metrics") or []
            for alert in self.metrics.evaluate(metrics):
                alert.member_name = alert.member_name or member.get("display_name")
                alert.member_id = alert.member_id or member.get("id")
                alerts.append(alert)

        focus: set[str] = set()
        for member in members:
            focus.update(member.get("goals") or [])
            focus.update(member.get("diagnosed_conditions") or [])
            focus.update(member.get("allergies") or [])
            focus.update(member.get("preferences") or [])
        alerts.extend(self.nutrition.evaluate(menu, focus))

        alerts.sort(key=lambda item: (LEVEL_ORDER.get(item.level, 9), item.kind, item.code))
        summary = {"CRITICAL": 0, "WARNING": 0, "INFO": 0}
        for alert in alerts:
            summary[alert.level] = summary.get(alert.level, 0) + 1
        return {
            "alerts": [alert.as_dict() for alert in alerts],
            "summary": summary,
            "members": len(members),
            "dishes": len(list(menu)),
            "focus_terms": sorted(focus),
        }
