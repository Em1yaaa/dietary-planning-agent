from pathlib import Path
from typing import Any

import yaml


def requires_cooked_eggs(profile: dict[str, Any]) -> bool:
    age = profile.get("年龄", profile.get("age"))
    labels = [str(v) for key in ("特殊人群", "diagnosed_conditions", "健康需求", "health_goals")
              for v in profile.get(key) or []]
    return (str(age).isdigit() and int(age) < 5) or any(
        term in label for label in labels for term in ("孕妇", "孕期", "妊娠", "怀孕"))


def partially_cooked_egg(recipe) -> bool:
    if "蛋" not in recipe.ingredients_raw:
        return False
    return any(word in recipe.name for word in ("温泉蛋", "溏心蛋", "糖心蛋", "半熟蛋", "生蛋拌")) or any(
        word in (recipe.steps_raw or "") for word in ("蛋黄呈流心", "保持蛋黄半熟", "蛋黄仍呈液态", "蛋黄呈溏心"))


class HealthRuleRegistry:
    def __init__(self, path: Path | None = None) -> None:
        source = path or Path(__file__).with_name("health_rules.yaml")
        self.rules: dict[str, dict[str, Any]] = yaml.safe_load(source.read_text(encoding="utf-8"))
        self.aliases = {alias: key for key, rule in self.rules.items() for alias in rule.get("aliases", [])}

    def for_profile(self, profile: dict[str, Any]) -> list[dict[str, Any]]:
        results = []
        for label in profile.get("特殊人群", []):
            key = self.aliases.get(label)
            if key:
                results.append({"rule_id": key, **self.rules[key], "source_label": label})
        return results

    @staticmethod
    def indicator_notices(profile: dict[str, Any]) -> list[str]:
        indicators = profile.get("体检指标") or {}
        notices = []
        glucose = indicators.get("空腹血糖_mmol/L")
        uric = indicators.get("尿酸_umol/L")
        if isinstance(glucose, (int, float)) and glucose >= 6.1:
            notices.append("空腹血糖指标偏高，请咨询专业医疗人员；系统不会据此诊断疾病。")
        if isinstance(uric, (int, float)) and uric > 420:
            notices.append("尿酸指标偏高，请咨询专业医疗人员；系统不会据此诊断疾病。")
        return notices
