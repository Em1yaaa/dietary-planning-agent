"""意图识别评测：表 1 的四项指标（准确率 / 精确率 / 召回率 / F1）。

口径说明（写进报告要对得上）：
- 单标签多分类，``accuracy`` = 命中数 / 总数
- ``precision`` / ``recall`` / ``F1`` 用 **weighted** 平均（按各类样本数加权），
  与报告表 1 的量级关系一致；同时给出 macro 值，避免被大类别稀释
- 混淆矩阵与逐类指标一并落盘，方便答辩时逐条追
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).parents[1]
DATASET = ROOT / "evaluation" / "data" / "intent_eval.jsonl"


@dataclass
class Case:
    text: str
    intent: str
    predicted: str = ""
    source: str = ""
    confidence: float = 0.0


@dataclass
class Metrics:
    accuracy: float = 0.0
    precision: float = 0.0
    recall: float = 0.0
    f1: float = 0.0
    macro_precision: float = 0.0
    macro_recall: float = 0.0
    macro_f1: float = 0.0
    total: int = 0
    correct: int = 0
    per_class: dict[str, dict[str, float]] = field(default_factory=dict)
    confusion: dict[str, dict[str, int]] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "accuracy": round(self.accuracy, 4),
            "precision": round(self.precision, 4),
            "recall": round(self.recall, 4),
            "f1": round(self.f1, 4),
            "macro_precision": round(self.macro_precision, 4),
            "macro_recall": round(self.macro_recall, 4),
            "macro_f1": round(self.macro_f1, 4),
            "total": self.total,
            "correct": self.correct,
            "per_class": self.per_class,
            "confusion": self.confusion,
        }


def load_cases(path: Path | None = None) -> list[Case]:
    path = path or DATASET
    cases: list[Case] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        payload = json.loads(line)
        cases.append(Case(text=payload["text"], intent=payload["intent"]))
    return cases


def evaluate(cases: Iterable[Case]) -> Metrics:
    cases = list(cases)
    total = len(cases)
    correct = sum(1 for case in cases if case.predicted == case.intent)

    tp: Counter[str] = Counter()
    fp: Counter[str] = Counter()
    fn: Counter[str] = Counter()
    support: Counter[str] = Counter()
    confusion: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))

    for case in cases:
        support[case.intent] += 1
        confusion[case.intent][case.predicted or "<none>"] += 1
        if case.predicted == case.intent:
            tp[case.intent] += 1
        else:
            fn[case.intent] += 1
            fp[case.predicted or "<none>"] += 1

    labels = sorted(support)
    per_class: dict[str, dict[str, float]] = {}
    weighted_p = weighted_r = weighted_f = 0.0
    macro_p = macro_r = macro_f = 0.0
    for label in labels:
        precision = tp[label] / (tp[label] + fp[label]) if tp[label] + fp[label] else 0.0
        recall = tp[label] / support[label] if support[label] else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        per_class[label] = {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "support": support[label],
        }
        weighted_p += precision * support[label]
        weighted_r += recall * support[label]
        weighted_f += f1 * support[label]
        macro_p += precision
        macro_r += recall
        macro_f += f1

    return Metrics(
        accuracy=correct / total if total else 0.0,
        precision=weighted_p / total if total else 0.0,
        recall=weighted_r / total if total else 0.0,
        f1=weighted_f / total if total else 0.0,
        macro_precision=macro_p / len(labels) if labels else 0.0,
        macro_recall=macro_r / len(labels) if labels else 0.0,
        macro_f1=macro_f / len(labels) if labels else 0.0,
        total=total,
        correct=correct,
        per_class=per_class,
        confusion={label: dict(values) for label, values in confusion.items()},
    )


def attach_predictions(cases: list[Case], results: Iterable[Any]) -> None:
    for case, result in zip(cases, results):
        case.predicted = result.intent.value
        case.source = result.source
        case.confidence = result.confidence
