"""路由策略仿真：用已有的规则结论 + 模型结论，离线扫遍所有阈值。

为什么能零成本做这件事：
--------
消融实验已经跑过两组全量结果——

* ``rule`` 组：每条样本的规则结论与置信度（零模型调用）
* ``llm`` 组：每条样本的模型结论（144 条全覆盖）

两者按文本对齐后，"阈值 t 下混合路由会怎么判"就是纯查表：
置信度 ≥ t 用规则结论，否则用模型结论。不需要再调一次模型。

这样可以在几十毫秒内扫完 0.50~1.00，选出**准确率/调用数**的帕累托前沿，
而不是凭感觉定一个阈值。

输出：
* 每个阈值的准确率、升级条数、相对纯模型的省调用比例
* 推荐阈值：在准确率不低于"纯模型 - 容差"的前提下，升级条数最少
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
REPORTS = ROOT / "evaluation" / "reports"
OUT = REPORTS / "routing_simulation.json"


def latest(pattern: str) -> Path | None:
    files = sorted(REPORTS.glob(pattern))
    return files[-1] if files else None


def load_arm(path: Path, arm: str) -> dict[str, dict[str, object]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    for item in payload["arms"]:
        if item["arm"] == arm:
            return {row["text"]: row for row in item["predictions"]}
    raise SystemExit(f"{path.name} 里没有 {arm} 组")


def main() -> int:
    parser = argparse.ArgumentParser(description="混合路由阈值仿真")
    parser.add_argument("--rule-report", default="")
    parser.add_argument("--llm-report", default="")
    parser.add_argument("--tolerance", type=float, default=0.01,
                        help="允许比纯模型低多少准确率")
    args = parser.parse_args()

    rule_path = Path(args.rule_report) if args.rule_report else latest("ablation_langdiet_intent_holdout_*.json")
    llm_path = Path(args.llm_report) if args.llm_report else latest("ablation_langdiet_intent_holdout_*.json")
    if rule_path is None or llm_path is None:
        print("找不到消融报告，先跑 evaluation/ablation.py", file=sys.stderr)
        return 2

    # 报告里可能只有一组。分别找含 rule 与含 llm 的最新文件。
    def find_report(arm: str) -> Path | None:
        for path in sorted(REPORTS.glob("ablation_langdiet_intent_holdout_*.json"), reverse=True):
            payload = json.loads(path.read_text(encoding="utf-8"))
            if any(item["arm"] == arm for item in payload["arms"]):
                return path
        return None

    rule_path, llm_path = find_report("rule"), find_report("llm")
    if rule_path is None or llm_path is None:
        print("需要 rule 与 llm 两份报告，先用 --arms rule,llm 跑一次", file=sys.stderr)
        return 2

    rule = load_arm(rule_path, "rule")
    llm = load_arm(llm_path, "llm")
    shared = [text for text in rule if text in llm]
    if not shared:
        print("两组样本没有交集，检查数据集是否一致", file=sys.stderr)
        return 2

    llm_accuracy = sum(1 for t in shared if llm[t]["predicted"] == llm[t]["expected"]) / len(shared)

    rows = []
    for threshold in [round(0.50 + i * 0.01, 2) for i in range(51)]:
        escalated = 0
        correct = 0
        for text in shared:
            rule_row, llm_row = rule[text], llm[text]
            if float(rule_row.get("confidence") or 0.0) >= threshold:
                label = rule_row["predicted"]
            else:
                label, escalated = llm_row["predicted"], escalated + 1
            if label == rule_row["expected"]:
                correct += 1
        rows.append({
            "threshold": threshold,
            "accuracy": round(correct / len(shared), 4),
            "escalated": escalated,
            "pass_ratio": round(1 - escalated / len(shared), 4),
            "saved_vs_pure_llm": round(1 - escalated / len(shared), 4),
        })

    # 在容差范围内选升级最少的阈值；同分取更保守（更高）的阈值。
    floor = llm_accuracy - args.tolerance
    eligible = [row for row in rows if row["accuracy"] >= floor]
    best = min(eligible, key=lambda row: (row["escalated"], -row["threshold"])) if eligible else None

    print(f"样本 {len(shared)} 条　纯模型准确率 {llm_accuracy:.2%}")
    print()
    print("| 阈值 | 准确率 | 升级条数 | 规则直通率 | 相对纯模型省调用 |")
    print("|---|---|---|---|---|")
    for row in rows:
        if abs(row["threshold"] * 100 % 2) < 1e-9:  # 每 0.02 打一行
            mark = " ←推荐" if best and row["threshold"] == best["threshold"] else ""
            print(f"| {row['threshold']:.2f} | {row['accuracy']:.2%} | {row['escalated']} | "
                  f"{row['pass_ratio']:.1%} | {row['saved_vs_pure_llm']:.1%}{mark}")

    if best:
        print()
        print(f"推荐阈值 = {best['threshold']:.2f}")
        print(f"  准确率 {best['accuracy']:.2%}（纯模型 {llm_accuracy:.2%}，"
              f"容差 {args.tolerance:.0%}）")
        print(f"  升级 {best['escalated']} 条，{best['pass_ratio']:.1%} 的请求不调用模型")

    OUT.write_text(json.dumps({
        "samples": len(shared),
        "pure_llm_accuracy": round(llm_accuracy, 4),
        "tolerance": args.tolerance,
        "recommended": best,
        "rows": rows,
        "sources": [rule_path.name, llm_path.name],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nreport -> {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
