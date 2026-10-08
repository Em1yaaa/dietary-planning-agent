from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.api import app

ROOT = Path(__file__).parents[1]


def run() -> dict[str, Any]:
    cases = json.loads((ROOT / "参考资料" / "对话用例.json").read_text(encoding="utf-8"))
    client = TestClient(app)
    lines = ["# 正式对话用例执行报告", "", "数据源：`参考资料/对话用例.json`", ""]
    passed_cases = 0
    total_turns = 0
    for case in cases:
        lines.extend([f"## Case {case['id']}", ""])
        case_passed = True
        path = f"/v1/conversations/report-case-{case['id']}/turns"
        for index, message in enumerate(case["user_messages"], 1):
            response = client.post(path, json={"user_id": "13", "query": message, "dish_count": 3})
            data = response.json()
            case_passed &= (response.status_code == 200 and bool(data.get("current_menu"))
                            and bool(data.get("constraint_validation", {}).get("all_passed")))
            total_turns += 1
            intent = data.get("intent", {})
            diff = data.get("plan_diff", {})
            validation = data.get("constraint_validation", {})
            lines.extend([
                f"### Turn {index}", "", f"- User Message：{message}",
                f"- Parsed Intent：`{intent.get('action')}` / `{intent.get('target_scope')}`",
                f"- Constraint Patch：`{json.dumps(intent.get('patches', []), ensure_ascii=False)}`",
                f"- Effective Constraints：`{json.dumps(data.get('effective_constraints', []), ensure_ascii=False)}`",
                f"- Old Menu：`{json.dumps(data.get('state_before', {}).get('current_menu', []), ensure_ascii=False)}`",
                f"- Kept：`{json.dumps(diff.get('kept', []), ensure_ascii=False)}`",
                f"- Removed：`{json.dumps(diff.get('removed', []), ensure_ascii=False)}`",
                f"- Added：`{json.dumps(diff.get('added', []), ensure_ascii=False)}`",
                f"- New Menu：{'、'.join(x['name'] for x in data.get('current_menu', []))}",
                f"- Validation：`all_passed={validation.get('all_passed')}`",
                "",
            ])
        passed_cases += int(case_passed)
        lines.extend([f"**Case {case['id']}：{'PASS' if case_passed else 'FAIL'}**", ""])
    output = ROOT / "evaluation" / "reports" / "official_dialog_cases.md"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(lines), encoding="utf-8")
    return {"cases_passed": passed_cases, "cases_total": len(cases), "turns_passed": total_turns,
            "turns_total": sum(x["turn_count"] for x in cases), "report": str(output)}


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
