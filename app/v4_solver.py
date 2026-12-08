# -*- coding: utf-8 -*-
"""v4_solver.py —— 把 CP-SAT 接进主链路（默认关闭，需 V4_SOLVER=1）

现有组菜是"逐槽位贪心"，遇到多个约束叠加时不一定最优。
这里用 OR-Tools 做一次全局选菜：在候选池里挑 n 道，满足结构/时长，最大化偏好分。
"""
from __future__ import annotations

import os
from typing import Any

from ortools.sat.python import cp_model


def enabled() -> bool:
    return os.getenv("V4_SOLVER", "0").strip() in {"1", "true", "yes", "on"}


def solve(recipes: list[Any], dish_count: int, time_limit: int | None = None,
          need_soup: bool = False) -> tuple[list[Any], dict[str, Any]]:
    """return (selected, meta)。无解返回 ([], meta)。"""
    if not recipes:
        return [], {"solver": "OR-Tools CP-SAT", "status": "EMPTY_POOL"}

    model = cp_model.CpModel()
    xs = [model.new_bool_var("d%d" % i) for i in range(len(recipes))]
    model.add(sum(xs) == min(dish_count, len(recipes)))

    for i, r in enumerate(recipes):
        if time_limit and int(getattr(r, "estimated_cooking_time", 0) or 0) > time_limit:
            model.add(xs[i] == 0)

    # 结构约束：至少一份主食；要汤时至少一道汤
    staple = [xs[i] for i, r in enumerate(recipes)
              if "STAPLE" in (getattr(r, "tags", {}) or {}).get("MEAL", []) or
              "米饭" in str(getattr(r, "name", "")) or "饭" in str(getattr(r, "name", ""))]
    if staple:
        model.add(sum(staple) >= 1)
    if need_soup:
        soups = [xs[i] for i, r in enumerate(recipes)
                 if "汤" in str(getattr(r, "name", "")) or "羹" in str(getattr(r, "name", ""))]
        if soups:
            model.add(sum(soups) >= 1)

    objective = []
    for i, r in enumerate(recipes):
        score = 0.0
        score += min(len(getattr(r, "cooking_methods", []) or []), 3) * 10      # 做法多样
        score += min(len((getattr(r, "tags", {}) or {}).get("TASTE", [])), 3) * 5
        score -= float(getattr(r, "estimated_cooking_time", 0) or 0) / 30.0     # 越慢越扣
        objective.append(int(score * 100) * xs[i])
    model.maximize(sum(objective))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 2.0
    solver.parameters.num_search_workers = 1
    status = solver.solve(model)
    ok = status in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    chosen = [r for x, r in zip(xs, recipes) if ok and solver.value(x)]
    return chosen, {"solver": "OR-Tools CP-SAT",
                    "status": "OPTIMAL" if status == cp_model.OPTIMAL else ("FEASIBLE" if ok else "INFEASIBLE"),
                    "candidates": len(recipes), "selected": len(chosen)}
