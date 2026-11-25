"""规则置信阈值校准：在不牺牲准确率的前提下，最大化"规则直通率"。

问题背景
--------
``LangDiet-Qwen`` 的混合路由逻辑是：

    模板链给出结论 → 置信度 ≥ RULE_TRUST_THRESHOLD 就直通，否则升级到模型

原阈值取 0.96。但实测留出集上 144 条里有 136 条被升级——**规则链几乎从不"免检"**，
混合路由退化成"全走模型 + 多花几次批处理重试"，省不下一分钱。

这个脚本用**开发集**（``intent_eval.jsonl``，306 条）扫描阈值：

* 直通率：置信度 ≥ t 的样本占比，这些样本不打模型
* 直通准确率：这些样本里判对的比例
* 选阈值：直通准确率 ≥ 目标（默认 0.95）的最低 t，即在保证质量下最大化省下的调用

再用**留出集**（``intent_holdout.jsonl``，144 条）验证，避免阈值只在开发集上好使。

全程零模型调用——只跑 ``recognize_many_offline``。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))

from evaluation.intent_recognition import load_cases  # noqa: E402

DEV = ROOT / "evaluation" / "data" / "intent_eval.jsonl"
HOLDOUT = ROOT / "evaluation" / "data" / "intent_holdout.jsonl"
OUT = ROOT / "evaluation" / "reports" / "threshold_calibration.json"


def sweep(dataset: Path, thresholds: list[float]) -> dict[str, object]:
    from app.core import RecipeRepository
    from app.langdiet import LangDietQwen

    cases = load_cases(dataset)
    model = LangDietQwen.from_repository(RecipeRepository.load(), enable_llm=False)
    outputs = model.recognize_many_offline([case.text for case in cases])

    rows: list[dict[str, float]] = []
    for threshold in thresholds:
        passed = [i for i, out in enumerate(outputs) if out.confidence >= threshold]
        if not passed:
            rows.append({"threshold": threshold, "pass_ratio": 0.0,
                         "pass_accuracy": 0.0, "escalated": len(cases),
                         "overall_accuracy": 0.0})
            continue
        correct = sum(1 for i in passed if outputs[i].intent.value == cases[i].intent)
        # 整体准确率 = 直通部分判对的 + 升级部分（假设模型全对，作为上限）
        overall = (correct + (len(cases) - len(passed))) / len(cases)
        rows.append({
            "threshold": threshold,
            "pass_ratio": round(len(passed) / len(cases), 4),
            "pass_accuracy": round(correct / len(passed), 4),
            "escalated": len(cases) - len(passed),
            "overall_accuracy": round(overall, 4),
        })

    confidences = sorted(out.confidence for out in outputs)
    return {
        "dataset": dataset.name,
        "samples": len(cases),
        "confidence": {
            "min": round(confidences[0], 4) if confidences else 0.0,
            "p25": round(confidences[len(confidences) // 4], 4) if confidences else 0.0,
            "median": round(confidences[len(confidences) // 2], 4) if confidences else 0.0,
            "p75": round(confidences[len(confidences) * 3 // 4], 4) if confidences else 0.0,
            "max": round(confidences[-1], 4) if confidences else 0.0,
        },
        "rows": rows,
    }


def choose(rows: list[dict[str, float]], target: float) -> dict[str, float] | None:
    """在直通准确率达标的前提下，取直通率最高的阈值。"""
    eligible = [row for row in rows if row["pass_accuracy"] >= target and row["pass_ratio"] > 0]
    if not eligible:
        return None
    return max(eligible, key=lambda row: (row["pass_ratio"], -row["threshold"]))


def main() -> int:
    parser = argparse.ArgumentParser(description="规则置信阈值校准")
    parser.add_argument("--target", type=float, default=0.95, help="直通部分的准确率下限")
    args = parser.parse_args()

    thresholds = [round(0.50 + i * 0.02, 2) for i in range(26)]  # 0.50 ~ 1.00
    dev = sweep(DEV, thresholds)
    holdout = sweep(HOLDOUT, thresholds)
    best = choose(dev["rows"], args.target)  # type: ignore[arg-type]

    print(f"开发集 {dev['samples']} 条，置信度分布 {dev['confidence']}")
    print(f"留出集 {holdout['samples']} 条，置信度分布 {holdout['confidence']}")
    print()
    print("| 阈值 | 直通率 | 直通准确率 | 升级条数 | 整体准确率上限 |")
    print("|---|---|---|---|---|")
    for row in dev["rows"]:  # type: ignore[union-attr]
        if row["threshold"] in {0.5, 0.6, 0.7, 0.8, 0.86, 0.9, 0.92, 0.94, 0.96, 1.0}:
            mark = " ←选中" if best and row["threshold"] == best["threshold"] else ""
            print(f"| {row['threshold']:.2f} | {row['pass_ratio']:.1%} | {row['pass_accuracy']:.1%} | "
                  f"{row['escalated']} | {row['overall_accuracy']:.1%}{mark}")

    if best is None:
        print(f"\n没有阈值满足直通准确率 ≥ {args.target:.0%}，建议保持全量升级。")
        return 0

    verified = next(
        (row for row in holdout["rows"] if row["threshold"] == best["threshold"]), None)  # type: ignore[union-attr]
    print(f"\n推荐阈值 RULE_TRUST_THRESHOLD = {best['threshold']:.2f}")
    print(f"  开发集：直通 {best['pass_ratio']:.1%}，直通准确率 {best['pass_accuracy']:.1%}，"
          f"升级 {best['escalated']} 条")
    if verified:
        print(f"  留出集：直通 {verified['pass_ratio']:.1%}，直通准确率 {verified['pass_accuracy']:.1%}，"
              f"升级 {verified['escalated']} 条")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "target": args.target,
        "recommended": best,
        "holdout_verification": verified,
        "dev": dev,
        "holdout": holdout,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nreport -> {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
