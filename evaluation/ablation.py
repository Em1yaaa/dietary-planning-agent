"""三组消融：纯规则 / 纯模型 / 混合路由。

答辩要回答的不是"用了什么框架"，而是"**框架帮你省了什么、换来了什么**"。
这个脚本给出可直接对照的三行数字。

两个引擎：

* ``langdiet``（默认）：评 ``LangDiet-Qwen`` 的意图识别。三组分别是
  纯模板链（0 次调用）、纯模型链、混合路由（模板优先 + 低置信批量兜底）。
  数据集用 ``evaluation/data/intent_holdout.jsonl``（144 条留出集）。
* ``conversation``：评主链路的 ``ConversationIntentParser``。注意这份数据集的标签是
  细粒度语义（``EXCLUDE_TASTE`` 等），而主链路的设计是把口味、食材细节放进
  ``exclude_tastes`` / ``exclude_ingredients`` 字段、action 统一为 ``ADD_CONSTRAINT``。
  两者口径不同，这里的数字只作参考，报告里以 ``langdiet`` 为准。

用法：

    # 只跑规则组，零成本，随时可跑
    python evaluation/ablation.py --arms rule

    # 三组全跑（混合组约 18 次请求，纯模型组约 12 次）
    python evaluation/ablation.py --arms all

结果落 ``evaluation/reports/ablation_<engine>_<dataset>_<timestamp>.json``，同时打印 Markdown 表。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))

from evaluation.intent_recognition import Case, Metrics, evaluate, load_cases  # noqa: E402

ARMS = ("rule", "llm", "hybrid")

ARM_LABELS = {
    "rule": "纯规则链",
    "llm": "纯模型链",
    "hybrid": "混合路由",
}

#: 模拟"桌上已经有菜"的场景（仅 conversation 引擎用）。规则解析器在有菜单时才能
#: 理解「换掉那道汤」这类指代；空菜单下它只能给 INITIAL_PLAN，评测会失真。
CONTEXT_MENU = ["豆皮香菜卷", "麻辣对虾", "海带筒骨汤", "清炒西兰花"]
FIRST_TURN_INTENTS = {"INITIAL_PLAN", "REPLAN_ALL"}


@dataclass
class ArmResult:
    arm: str
    label: str
    metrics: Metrics
    model_calls: int = 0
    avg_latency_ms: float = 0.0
    errors: int = 0
    detail: dict[str, Any] = field(default_factory=dict)
    predictions: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "arm": self.arm,
            "label": self.label,
            "accuracy": round(self.metrics.accuracy, 4),
            "precision": round(self.metrics.precision, 4),
            "recall": round(self.metrics.recall, 4),
            "f1": round(self.metrics.f1, 4),
            "macro_f1": round(self.metrics.macro_f1, 4),
            "total": self.metrics.total,
            "model_calls": self.model_calls,
            "avg_latency_ms": round(self.avg_latency_ms, 2),
            "errors": self.errors,
            "detail": self.detail,
            "predictions": self.predictions,
        }


# ---------------------------------------------------------------------------
# 引擎一：LangDiet-Qwen
# ---------------------------------------------------------------------------


def run_langdiet(arm: str, cases: list[Case], chunk: int) -> ArmResult:
    import app.langdiet.chain as chain_module
    from app.core import RecipeRepository
    from app.langdiet import LangDietQwen

    repository = RecipeRepository.load()
    texts = [case.text for case in cases]
    started = time.perf_counter()
    detail: dict[str, Any] = {}

    if arm == "rule":
        model = LangDietQwen.from_repository(repository, enable_llm=False)
        outputs = model.recognize_many_offline(texts)
        calls = 0
    else:
        model = LangDietQwen.from_repository(repository, enable_llm=True)
        original = chain_module.RULE_TRUST_THRESHOLD
        if arm == "llm":
            # 阈值 > 1 表示任何模板结论都不够可信，全部升级到模型。
            chain_module.RULE_TRUST_THRESHOLD = 2.0
        try:
            outputs, stats = model.recognize_batch(texts, chunk=chunk)
        finally:
            chain_module.RULE_TRUST_THRESHOLD = original
        calls = int(stats.get("requests", 0))
        detail = {
            "requests": calls,
            "covered": stats.get("covered"),
            "hinted": stats.get("hinted"),
            "chunk": chunk,
        }

    elapsed_ms = (time.perf_counter() - started) * 1000
    predicted: list[Case] = []
    details: list[dict[str, Any]] = []
    for case, output in zip(cases, outputs):
        label = output.intent.value
        predicted.append(Case(text=case.text, intent=case.intent,
                              predicted=label, source=output.source,
                              confidence=output.confidence))
        details.append({
            "text": case.text, "expected": case.intent, "predicted": label,
            "source": output.source, "confidence": round(output.confidence, 3),
            "correct": label == case.intent,
        })

    return ArmResult(
        arm=arm,
        label=ARM_LABELS[arm],
        metrics=evaluate(predicted),
        model_calls=calls,
        avg_latency_ms=elapsed_ms / len(cases) if cases else 0.0,
        detail={**detail, "escalated": sum(1 for d in details if d["source"] == "LLM")},
        predictions=details,
    )


# ---------------------------------------------------------------------------
# 引擎二：主链路 ConversationIntentParser（口径参考，非报告主表）
# ---------------------------------------------------------------------------


def _menu_for(case: Case) -> list[str]:
    return [] if case.intent in FIRST_TURN_INTENTS else list(CONTEXT_MENU)


def run_conversation(arm: str, cases: list[Case], threshold: float) -> ArmResult:
    from app.api import conversation_service as service
    from app.chain.intent import IntentChain

    index = {recipe.name: recipe for recipe in service.repository.recipes}

    def lookup(names: list[str]) -> list[Any]:
        return [index[name] for name in names if name in index]

    recognizer = None
    effective = threshold
    if arm == "llm":
        recognizer = service._llm_recognize  # noqa: SLF001 - 消融专用入口
        effective = 2.0
    elif arm == "hybrid":
        recognizer = service._llm_recognize  # noqa: SLF001

    chain = IntentChain(service.parser, recipe_lookup=lookup,
                        llm_recognizer=recognizer, threshold=effective)

    predicted: list[Case] = []
    details: list[dict[str, Any]] = []
    errors = 0
    total_ms = 0.0
    for case in cases:
        menu_names = _menu_for(case)
        started = time.perf_counter()
        try:
            output = chain.invoke(case.text, menu_names, has_plan=bool(menu_names))
            label, origin, confidence = output.intent.action.value, output.source, output.rule_confidence
        except Exception as exc:  # noqa: BLE001
            errors += 1
            details.append({"text": case.text, "expected": case.intent,
                            "predicted": "__ERROR__", "error": type(exc).__name__})
            continue
        elapsed = (time.perf_counter() - started) * 1000
        total_ms += elapsed
        predicted.append(Case(text=case.text, intent=case.intent,
                              predicted=label, source=origin, confidence=confidence))
        details.append({
            "text": case.text, "expected": case.intent, "predicted": label,
            "source": origin, "latency_ms": round(elapsed, 2),
            "correct": label == case.intent,
        })

    calls = 0 if arm == "rule" else int(round(chain.escalation_rate * len(predicted)))
    return ArmResult(
        arm=arm, label=ARM_LABELS[arm], metrics=evaluate(predicted),
        model_calls=calls,
        avg_latency_ms=total_ms / len(predicted) if predicted else 0.0,
        errors=errors, predictions=details,
    )


# ---------------------------------------------------------------------------
# 输出
# ---------------------------------------------------------------------------


def render_table(results: list[ArmResult], dataset: str, total: int, engine: str) -> str:
    lines = [
        f"引擎：`{engine}`　数据集：`{dataset}`　样本 {total} 条",
        "",
        "| 组别 | 准确率 | weighted F1 | macro F1 | 模型调用 | 平均延迟 |",
        "|---|---|---|---|---|---|",
    ]
    for item in results:
        lines.append(
            f"| {item.label} | {item.metrics.accuracy:.2%} | {item.metrics.f1:.2%} | "
            f"{item.metrics.macro_f1:.2%} | {item.model_calls} | {item.avg_latency_ms:.0f} ms |"
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="意图识别三组消融")
    parser.add_argument("--engine", default="langdiet", choices=("langdiet", "conversation"))
    parser.add_argument("--dataset", default=str(ROOT / "evaluation" / "data" / "intent_holdout.jsonl"))
    parser.add_argument("--arms", default="rule", help="rule / llm / hybrid / all")
    parser.add_argument("--limit", type=int, default=0, help="只跑前 N 条，0 表示全部")
    parser.add_argument("--threshold", type=float, default=0.75, help="conversation 引擎的升级阈值")
    parser.add_argument("--chunk", type=int, default=12, help="批量兜底时每批样本数")
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    dataset = Path(args.dataset)
    if not dataset.is_absolute():
        dataset = ROOT / dataset
    cases = load_cases(dataset)
    if args.limit:
        cases = cases[: args.limit]

    selected = ARMS if args.arms.strip().lower() == "all" else tuple(
        x.strip() for x in args.arms.split(",") if x.strip()
    )
    unknown = [x for x in selected if x not in ARMS]
    if unknown:
        print(f"未知组别: {unknown}", file=sys.stderr)
        return 2

    if any(x in {"llm", "hybrid"} for x in selected):
        os.environ.setdefault("LLM_CONVERSATION_REQUIRED", "false")
        from app.chain.llm import model_available
        if not model_available():
            print("当前环境没有可用模型，只能跑 rule 组。", file=sys.stderr)
            return 2

    results: list[ArmResult] = []
    for arm in selected:
        started = time.perf_counter()
        if args.engine == "langdiet":
            result = run_langdiet(arm, cases, args.chunk)
        else:
            result = run_conversation(arm, cases, args.threshold)
        results.append(result)
        print(f"[{arm}] acc={result.metrics.accuracy:.2%} calls={result.model_calls} "
              f"用时={time.perf_counter() - started:.1f}s", file=sys.stderr)

    table = render_table(results, dataset.name, len(cases), args.engine)
    print()
    print(table)

    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = Path(args.out) if args.out else (
        ROOT / "evaluation" / "reports" / f"ablation_{args.engine}_{dataset.stem}_{stamp}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "engine": args.engine,
        "dataset": str(dataset.relative_to(ROOT)) if dataset.is_relative_to(ROOT) else str(dataset),
        "samples": len(cases),
        "threshold": args.threshold,
        "chunk": args.chunk,
        "arms": [item.as_dict() for item in results],
        "markdown": table,
        "generated_at": stamp,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print()
    print(f"report -> {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
