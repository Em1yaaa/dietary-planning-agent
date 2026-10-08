from pathlib import Path
from typing import Any

import yaml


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
