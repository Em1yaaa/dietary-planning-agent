from __future__ import annotations

from app.conversation.models import MenuEditDistance


def calculate_menu_edit_distance(
    before: list[str],
    after: list[str],
    minimal_required: int = 0,
    reason_codes: list[str] | None = None,
) -> MenuEditDistance:
    kept = [item for item in before if item in after]
    removed = [item for item in before if item not in after]
    added = [item for item in after if item not in before]
    common_after = [item for item in after if item in before]
    reordered = int(common_after != kept)
    actual = max(len(removed), len(added)) + reordered
    unnecessary = max(0, actual - minimal_required)
    denominator = max(1, actual)
    return MenuEditDistance(
        kept=kept,
        removed=removed,
        added=added,
        reordered=reordered,
        minimal_edit_required=minimal_required,
        actual_edit_count=actual,
        unnecessary_edit_count=unnecessary,
        minimal_change_score=max(0.0, 1.0 - unnecessary / denominator),
        reason_codes=reason_codes or [],
    )
