from __future__ import annotations

import re
from collections import deque
from typing import Any
from ortools.linear_solver import pywraplp

from app.core import AllergenValidator
from app.health import partially_cooked_egg, requires_cooked_eggs
from app.nutrition.ingredients import KEYS, SOURCE, batch, has_complete_batch
from app.nutrition.reference import MEAL_SHARES, reference


def meal_from_query(query: str) -> str | None:
    matches = re.findall("早餐|早饭|午餐|午饭|晚餐|晚饭|夜宵|下午茶", query)
    return {"早饭": "早餐", "午饭": "午餐", "晚饭": "晚餐"}.get(matches[0], matches[0]) if len(set(matches)) == 1 else None


def wants_nutrition_planning(query):
    if re.search(r"(?:不必|无需|不用|不要)(?:考虑|追求|讲究|强调)?(?:营养|均衡)", query):
        return False
    return any(term in query for term in ("均衡", "营养搭配",
                                         "营养摄入", "营养偏差", "宏量营养", "各吃多少", "按人分量"))


def plan_nutrition_for(query, meal):
    if re.search(r"(?:不必|无需|不用|不要)(?:考虑|追求|讲究|强调)?(?:营养|均衡)", query):
        return False
    return meal in MEAL_SHARES or wants_nutrition_planning(query)


def general_meal_request(query):
    # Widen retrieval only for an open-ended meal. Any residual ingredient,
    # flavour, occasion or technique keeps the existing query-ranked pool.
    generic = r"(?:推荐|安排|准备|适合|帮忙|今天|今晚|明天|早上|中午|晚上|家常|家庭|全家|一起|在家|我们|大家|本人|早餐|午餐|晚餐|早饭|午饭|晚饭|一顿|一餐|一道|菜单|方案|膳食|家人|一家|[一二两三四五六七八九十\d]+[人口位]|[我想要请给帮做吃点些的个菜饭吧了来餐，。！？、\s])+"
    return bool(re.fullmatch(generic, query))


def diners(profile: dict, count: int, contexts=()) -> list[dict]:
    people = [dict(item) for item in profile.get("_participant_profiles") or [profile]][:count]
    people.extend({} for _ in range(count - len(people)))
    contexts = list(contexts)
    # A named model constraint and a numbered local constraint may describe the
    # same diner. Resolve a unique match before assigning individual portions.
    resolved_contexts = []
    for context in contexts:
        if context.get("label") and not (context.get("participant") or context.get("group") or
                any(p.get("display_name") == context["label"] for p in people)):
            anchors = {(other.get("participant"), other.get("group")) for other in contexts
                       if (other.get("participant") or other.get("group")) and any(
                           set(context.get(key) or []) & set(other.get(alias) or [])
                           for key, alias in (("exclude_tastes", "exclude_tastes"), ("styles", "styles"),
                                              ("include_tastes", "prefer_tastes")))}
            if len(anchors) == 1:
                participant, group = anchors.pop()
                context = {**context, "participant": participant, "group": group}
        resolved_contexts.append(context)
    for i, person in enumerate(people, 1):
        person.setdefault("id", f"participant_{i}")
        for context in resolved_contexts:
            identity = str(context.get("member_id") or context.get("participant") or context.get("name") or "")
            guest = re.fullmatch(r"guest[_-]?(\d+)", identity, re.I)
            if guest:
                identity = f"participant_{int(guest[1]) + 1}"
            group = context.get("group")
            age = person.get("年龄", person.get("age"))
            unknown_age = not str(age).isdigit()
            group_match = ((group == "children" and (unknown_age or int(age) < 18))
                           or (group == "elderly" and (unknown_age or int(age) >= 60)))
            if any(p.get("dining_group") == group for p in people) and group:
                group_match = person.get("dining_group") == group
            label = context.get("label")
            if not identity and label and any(p.get("display_name") == label for p in people):
                identity = label
            identities = {str(v) for v in (person["id"], person.get("display_name"), person.get("昵称"),
                                           f"participant_{i}") if v}
            # If a guest cannot be identified, apply their exclusions conservatively.
            unresolved = identity and not any(identity in {
                str(p.get("id", "")), str(p.get("display_name", "")), str(p.get("昵称", "")), f"participant_{n}"}
                for n, p in enumerate(people, 1))
            if identity in identities or group_match or unresolved or (not identity and not group):
                for key in ("allergens", "exclude_ingredients", "exclude_tastes", "styles"):
                    person[key] = sorted(set(person.get(key) or []) | set(context.get(key) or []))
    return people


def eligible(recipe, profile):
    if requires_cooked_eggs(profile) and partially_cooked_egg(recipe):
        return False
    excluded = [v for key in ("allergens", "过敏食材", "exclude_ingredients", "dislikes") for v in profile.get(key) or []]
    if excluded and (AllergenValidator.validate(recipe, excluded) or any(v in recipe.ingredients_raw for v in excluded)):
        return False
    for taste in profile.get("exclude_tastes") or []:
        if "辣" in taste:
            from app.conversation.validation import SpicyConstraintEvaluator
            if not SpicyConstraintEvaluator().evaluate(recipe)[0]:
                return False
        elif taste in recipe.taste_tags:
            return False
    if "SOFT_TEXTURE" in (profile.get("styles") or []):
        from app.conversation.style_evidence import dish_style_evidence
        if not dish_style_evidence(recipe, "SOFT_TEXTURE", mild=True):
            return False
    return True


def subtotal(batches, portions):
    if not any(p and dish["known_per_batch"] for dish, p in zip(batches, portions)):
        return {}
    return {key: sum(p * dish["known_per_batch"].get(key, 0) for dish, p in zip(batches, portions)) for key in KEYS}


def deviation(values, ranges):
    # Signed distance to the closest boundary, relative to that boundary.
    return {k: (v - low) / low if v < low else (v - high) / high if v > high else 0.0
            for k, (low, high) in ranges.items() for v in [values[k]]}


def choose_portions(batches, initial, ranges, complete):
    # First minimize nutrient error. Among equally good solutions, change the
    # planned serving sizes as little as possible. No dish is added or dropped.
    offsets = deviation(subtotal(batches, initial), ranges)
    if all(abs(v) < 1e-9 if complete else v <= 0 for v in offsets.values()):
        return initial
    solver = pywraplp.Solver.CreateSolver("GLOP")
    variables, changes, errors = {}, [], []
    for i, original in enumerate(initial):
        if not original or not batches[i]["known_per_batch"]:
            continue
        mass = sum(v.get("grams", 0) for v in batches[i]["ingredients"]
                   if not v.get("missing") and v.get("fdc_id") not in {174158, 173468})  # water, salt
        # Prevent an otherwise convenient numerical fit from shrinking a
        # substantial dish to a garnish or forcing a full multi-serving recipe.
        minimum = min(original, .25, 50 / mass if mass else .25)
        portion = solver.NumVar(minimum, 3 if complete else original, f"portion_{i}")
        variables[i] = portion
        change = solver.NumVar(0, solver.infinity(), f"change_{i}")
        solver.Add(change >= portion - original)
        solver.Add(change >= original - portion)
        changes.append(change)
    for key, (low, high) in ranges.items():
        value = solver.Sum(portion * batches[i]["known_per_batch"][key] for i, portion in variables.items())
        error = solver.NumVar(0, solver.infinity(), key)
        solver.Add(value <= high * (1 + error))
        if complete:
            solver.Add(value >= low * (1 - error))
        errors.append(error * (1 if key == "kcal" else .35))
    loss = solver.Sum(errors)
    solver.Minimize(loss)
    if solver.Solve() != pywraplp.Solver.OPTIMAL:
        return initial
    optimum = solver.Objective().Value()
    solver.Add(loss <= optimum + 1e-8)
    solver.Minimize(solver.Sum(changes))
    if solver.Solve() != pywraplp.Solver.OPTIMAL:
        return initial
    return [round(variables[i].solution_value(), 8) if i in variables else base for i, base in enumerate(initial)]


class NutritionCalculator:
    def refine_initial(self, menu, candidates, people, meal, compatible, accepts, protected=(), keep_variety=False):
        """Prefer measurable dishes within the same course and the existing acceptance gates."""
        if not menu:
            return menu
        ranked = [r for r in candidates if (not meal or meal in r.meal_tags) and has_complete_batch(r)]
        chosen = list(menu)
        from app.optimization import SharedIngredientOptimizer
        main_ingredients = {}
        def primary(recipe):
            if recipe.recipe_id not in main_ingredients:
                core = SharedIngredientOptimizer.core_ingredients(recipe)
                main_ingredients[recipe.recipe_id] = next((i.canonical_name for i in recipe.ingredients
                                                           if i.canonical_name in core), None)
            return main_ingredients[recipe.recipe_id]
        pending = deque(enumerate(menu))
        deferred = []
        while pending:
            i, original = pending.popleft()
            if original in protected or has_complete_batch(original):
                continue
            candidates_checked = 0
            best = None
            for option in ranked:
                if not compatible(original, option) or any(r.name == option.name for r in chosen):
                    continue
                if (keep_variety and primary(option) and primary(option) != primary(original)
                        and any(primary(r) == primary(option) for j, r in enumerate(chosen) if j != i)):
                    continue
                if not all(eligible(option, p) for p in people):
                    continue
                trial = chosen.copy()
                trial[i] = option
                if not accepts(trial):
                    continue
                if not all(has_complete_batch(r) for r in trial):
                    chosen = trial
                    break
                # Once the table is measurable, compare attainable portion plans.
                estimate = self.calculate(trial, people, meal)
                deltas = [abs(v) for p in estimate["participants"] for v in (p["deviation_pct"] or {}).values()]
                score = max(deltas, default=0)
                if best is None or score < best[0]:
                    best = score, trial
                candidates_checked += 1
                if score == 0 or candidates_checked == 5:
                    break
            if best is not None:
                chosen = best[1]
            if chosen[i] is original:
                deferred.append((i, original))
            elif deferred:
                # A new soup or side can supply a requirement formerly met only
                # by the main. Recheck earlier slots after that successful change.
                pending.extend(deferred)
                deferred.clear()
        return chosen

    def calculate(self, recipes: list[Any], participants=None, meal_type=None) -> dict[str, Any]:
        people = participants if participants is not None else [{}]
        dishes = [batch(recipe) for recipe in recipes]
        shares = []
        for recipe in recipes:
            allowed = [eligible(recipe, p) for p in people]
            n = sum(allowed)
            shares.append([1/n if value else 0 for value in allowed])
        rows, cooked = [], [0.0] * len(dishes)
        for idx, person in enumerate(people):
            initial = [s[idx] for s in shares]
            assigned = [dish for dish, part in zip(dishes, initial) if part]
            total = sum(d["total"] for d in assigned)
            resolved = sum(d["resolved"] for d in assigned)
            complete = bool(assigned) and all(d["complete"] for d in assigned)
            ref, reason = reference(person, meal_type)
            before = subtotal(dishes, initial)
            portions = choose_portions(dishes, initial, ref["ranges"], complete) if before and ref else initial
            after = subtotal(dishes, portions)
            for i, part in enumerate(portions):
                cooked[i] += part
            deviations = deviation(after, ref["ranges"]) if ref and after else {}
            measured = {k: round(v * 100, 2) for k, v in deviations.items() if complete or v > 0}
            rows.append({
                "participant": str(person.get("id") or f"participant_{idx+1}"),
                "name": person.get("display_name") or person.get("昵称") or ("本人" if len(people) == 1 else f"用餐人{idx+1}"),
                "status": "complete" if complete else "partial" if after else "unavailable",
                "quantitative_available": complete, "coverage": round(resolved / total, 4) if total else 0,
                "known_intake": {k: round(v, 2) for k, v in after.items()} or None,
                "reference": ref, "reference_note": reason, "deviation_pct": measured if ref and complete else None,
                "known_excess_pct": measured if ref and not complete else None,
                "portions": {d["recipe_id"]: round(p, 6) for d, p in zip(dishes, portions)},
                "portions_adjusted": initial != portions,
            })
        for dish, scale in zip(dishes, cooked):
            dish["planned_batches"] = round(scale, 6)
            dish["known_per_batch"] = {k: round(v, 3) for k, v in dish["known_per_batch"].items()}
        resolved = sum(d["resolved"] for d in dishes)
        total = sum(d["total"] for d in dishes)
        coverage = resolved / total if total else 0
        unassigned = [d["recipe_id"] for d in dishes if not d["planned_batches"]]
        complete = bool(rows) and not unassigned and all(p["quantitative_available"] for p in rows)
        result = {"mode": "INGREDIENT_PORTION_ESTIMATE", "source": SOURCE, "meal_type": meal_type,
                  "coverage": round(coverage, 4), "resolved_ingredients": resolved, "total_ingredients": total,
                  "quantitative_available": complete, "participants": rows, "dishes": dishes, "unassigned_recipe_ids": unassigned,
                  "basis": "按菜谱原方可食部投料量和计划份量估算。未知用量单列，未扣除烹饪损耗和剩餐。"}
        for key, name in (("protein_g", "protein"), ("fat_g", "fat"), ("carb_g", "carbohydrate")):
            result[name] = {"value": round(sum(p["known_intake"][key] for p in rows), 2) if complete else None,
                            "unit": "g", "source": SOURCE, "confidence": coverage}
        return result


class NutritionEvaluator:
    @staticmethod
    def evaluate(result: dict[str, Any]) -> dict[str, Any]:
        people = result["participants"]
        assessed = [p for p in people if p["deviation_pct"] is not None]
        return {"confidence": result["coverage"], "assessed_participants": len(assessed),
                "balanced": all(not any(p["deviation_pct"].values()) for p in assessed)
                if result["quantitative_available"] and len(assessed) == len(people) and assessed else None,
                "reason": "按成员计划摄入和有效参考范围逐项比较，缺少整餐用量或参考目标时保留空值"}
