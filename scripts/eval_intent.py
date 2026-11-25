"""跑意图识别评测，输出表 1 四项指标 + 逐类指标 + 混淆矩阵。

用法：
  .venv/Scripts/python.exe scripts/eval_intent.py                 # 纯规则链，零云端消耗
  .venv/Scripts/python.exe scripts/eval_intent.py --llm           # 低置信度走 Qwen 兜底（批量省额度）
  .venv/Scripts/python.exe scripts/eval_intent.py --llm --max-calls 40
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from app.langdiet import LangDietQwen  # noqa: E402
from evaluation.intent_recognition import attach_predictions, evaluate, load_cases  # noqa: E402

DEFAULT_OUT = ROOT / "evaluation" / "reports" / "intent_recognition.json"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--llm", action="store_true", help="低置信度样本走 Qwen 兜底")
    parser.add_argument("--max-calls", type=int, default=40, help="兜底链最多发起的请求数")
    parser.add_argument("--batch", type=int, default=12, help="每批合并多少条样本")
    parser.add_argument("--dataset", default="evaluation/data/intent_eval.jsonl",
                        help="评测集路径（默认开发集；留出集用 intent_holdout.jsonl）")
    parser.add_argument("--out", default="", help="报告输出路径，默认按数据集名生成")
    args = parser.parse_args()

    dataset_path = ROOT / args.dataset
    cases = load_cases(dataset_path)
    started = time.perf_counter()
    model = LangDietQwen.from_repository(enable_llm=False)

    rule_results = model.recognize_many_offline([case.text for case in cases])
    attach_predictions(cases, rule_results)
    rule_metrics = evaluate(cases)
    print(f"规则链：acc={rule_metrics.accuracy:.4f}  P={rule_metrics.precision:.4f}  "
          f"R={rule_metrics.recall:.4f}  F1={rule_metrics.f1:.4f}  "
          f"({rule_metrics.correct}/{rule_metrics.total})  "
          f"{time.perf_counter() - started:.1f}s")

    llm_metrics = None
    llm_stats: dict[str, object] = {"enabled": False}
    if args.llm:
        from app.langdiet.chain import LangChainLLM

        if not LangChainLLM().available:
            print("兜底链不可用：缺少 DASHSCOPE_API_KEY")
        else:
            # 只把规则链没把握的样本送去模型，且合并成少数几次请求——这是省额度的关键
            hybrid = LangDietQwen(dictionary=model.dictionary, llm=LangChainLLM())
            started = time.perf_counter()
            results, stats = hybrid.recognize_batch(
                [case.text for case in cases], chunk=args.batch, max_calls=args.max_calls,
            )
            attach_predictions(cases, results)
            llm_metrics = evaluate(cases)
            llm_stats = {"enabled": True, **stats,
                         "elapsed_s": round(time.perf_counter() - started, 1)}
            print(f"LangDiet-Qwen：acc={llm_metrics.accuracy:.4f}  P={llm_metrics.precision:.4f}  "
                  f"R={llm_metrics.recall:.4f}  F1={llm_metrics.f1:.4f}  "
                  f"({llm_metrics.correct}/{llm_metrics.total})  请求 {stats['requests']} 次 "
                  f"/ {llm_stats['elapsed_s']}s")

    final = llm_metrics or rule_metrics
    out_path = Path(args.out) if args.out else (
        DEFAULT_OUT if dataset_path.name == "intent_eval.jsonl"
        else ROOT / "evaluation" / "reports" / f"intent_{dataset_path.stem}.json"
    )
    payload = {
        "dataset": str(dataset_path.relative_to(ROOT)),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "rule_chain": rule_metrics.as_dict(),
        "langdiet_qwen": final.as_dict(),
        "llm": llm_stats,
        "failures": [
            {"text": case.text, "gold": case.intent, "pred": case.predicted,
             "confidence": round(case.confidence, 3)}
            for case in cases if case.predicted != case.intent
        ],
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n写入 {out_path.relative_to(ROOT)}")

    print("\n-- 逐类指标 --")
    for label, values in final.per_class.items():
        mark = "  " if values["f1"] >= 0.9 else "!!"
        print(f"{mark} {label:<24} P={values['precision']:.3f} R={values['recall']:.3f} "
              f"F1={values['f1']:.3f} n={values['support']}")

    failures = payload["failures"]
    if failures:
        print(f"\n-- 误判 {len(failures)} 条 --")
        for item in failures[:40]:
            print(f"  {item['text']:<24} gold={item['gold']:<24} pred={item['pred']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
