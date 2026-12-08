"""家庭健康预警的单元测试：指标异常分级与菜单营养缺口。"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.household_health.alerts import (
    DEFAULT_RANGES,
    HouseholdAlertService,
    MetricAlertEngine,
    NutritionAlertEngine,
)


@dataclass
class FakeRecipe:
    name: str
    ontology: dict = field(default_factory=dict)


def metric(code: str, value: float, flag: str, low=None, high=None) -> dict:
    return {
        "metric_code": code,
        "metric_name": DEFAULT_RANGES.get(code, ("", "", "", code))[3],
        "value_numeric": value,
        "unit": DEFAULT_RANGES.get(code, ("", "", "", ""))[2],
        "reference_low": low,
        "reference_high": high,
        "abnormal_flag": flag,
        "confirmed_by_user": True,
        "ignored": False,
    }


def test_metric_alert_uses_printed_reference_range():
    alerts = MetricAlertEngine().evaluate([metric("SBP", 158, "HIGH", 90, 139)])
    assert len(alerts) == 1
    alert = alerts[0]
    assert alert.level == "WARNING"          # 超出 13.7%，落在 10%~20% 区间
    assert "报告区间" in alert.detail
    assert alert.code == "METRIC_SBP_HIGH"


def test_metric_alert_falls_back_to_default_range_and_says_so():
    alerts = MetricAlertEngine().evaluate([metric("FPG", 11.0, "HIGH")])
    assert len(alerts) == 1
    assert "系统默认区间" in alerts[0].detail
    assert alerts[0].level == "CRITICAL"     # 11.0 vs 6.1，超出 80%


def test_unconfirmed_or_ignored_metrics_are_skipped():
    unconfirmed = {**metric("SBP", 170, "HIGH"), "confirmed_by_user": False}
    ignored = {**metric("SBP", 170, "HIGH"), "ignored": True}
    assert MetricAlertEngine().evaluate([unconfirmed, ignored]) == []


def test_nutrition_missing_when_goal_related_nutrient_absent():
    menu = [FakeRecipe("清炒时蔬", {"nutrients": ["膳食纤维", "维生素C"]})]
    alerts = NutritionAlertEngine().evaluate(menu, ["补钙"])
    assert [alert.code for alert in alerts] == ["NUTRIENT_LOW_钙"]


def test_nutrition_not_flagged_when_no_related_goal():
    # 养胃不在任何营养素关联表里，不应该凭空提示
    menu = [FakeRecipe("清炒时蔬", {"nutrients": ["膳食纤维"]})]
    assert NutritionAlertEngine().evaluate(menu, ["养胃"]) == []


def test_nutrition_excess_for_hypertension():
    menu = [FakeRecipe(f"菜{i}", {"nutrients": ["钠"]}) for i in range(4)]
    menu.append(FakeRecipe("白粥", {"nutrients": ["碳水化合物"]}))
    alerts = NutritionAlertEngine().evaluate(menu, ["高血压"])
    codes = {alert.code for alert in alerts}
    # 高血压既关心钠超标，也关心钾不足，两条都应出现
    assert codes == {"NUTRIENT_HIGH_钠", "NUTRIENT_LOW_钾"}


def test_service_merges_and_sorts_by_severity():
    members = [
        {"id": "m1", "display_name": "父亲", "goals": ["补钙", "高血压"],
         "diagnosed_conditions": ["高血压"],
         "confirmed_metrics": [metric("SBP", 175, "HIGH", 90, 139)]},
    ]
    menu = [FakeRecipe(f"菜{i}", {"nutrients": ["钠"]}) for i in range(5)]
    result = HouseholdAlertService().evaluate(members, menu)
    levels = [alert["level"] for alert in result["alerts"]]
    assert levels == sorted(levels, key=lambda value: {"CRITICAL": 0, "WARNING": 1, "INFO": 2}[value])
    assert result["summary"]["CRITICAL"] >= 1
    assert result["members"] == 1
    assert result["dishes"] == 5
    assert "高血压" in result["focus_terms"]
