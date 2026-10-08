from app.constraint import ConstraintCompiler, ConstraintConflictDetector
from evaluation.harness.run import evaluate_conflict_detection


def test_negated_wants_do_not_create_false_conflicts() -> None:
    constraints = ConstraintCompiler().compile(None, "不想吃虾，一点辣都不要")

    assert not ConstraintConflictDetector().detect(constraints)


def test_seafood_allergy_conflicts_with_requested_fish() -> None:
    profile = {"id": "seafood", "过敏食材": ["海鲜"], "特殊人群": [], "健康需求": []}
    constraints = ConstraintCompiler().compile(profile, "主菜考虑鱼")

    conflicts = ConstraintConflictDetector().detect(constraints)
    assert conflicts and conflicts[0]["target"] == "鱼"


def test_conflict_truth_set_reports_precision_and_recall() -> None:
    metrics, records = evaluate_conflict_detection()

    assert len(records) == 36
    assert metrics["positive_cases"] == 18
    assert metrics["negative_cases"] == 18
    assert metrics["accuracy"] == 1.0
    assert metrics["precision"] == 1.0
    assert metrics["recall"] == 1.0
