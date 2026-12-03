"""Verified ingredient quantities per original recipe batch."""
from __future__ import annotations

import csv
import re
import unicodedata
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

KEYS = ("kcal", "protein_g", "fat_g", "carb_g")
SOURCE = "USDA FoodData Central SR Legacy 2018-04"
QUANTITY = re.compile(r"(.+?)(\d+\s*/\s*[1-9]\d*|\d+(?:\.\d+)?)\s*(公斤|千克|kg|克|g|毫升|ml|升|公升|汤匙|茶匙|大匙|小匙|大勺|小勺|勺|个|颗|粒|瓣|只|根)$", re.I)


@lru_cache(maxsize=1)
def catalog():
    with Path(__file__).with_name("sr_legacy.csv").open(encoding="utf-8", newline="") as stream:
        return {name: row for row in csv.DictReader(stream) for name in row["names"].split("|")}


def lookup(name):
    rows = catalog()
    if name in rows:
        return rows[name]
    return rows.get(re.sub(r"(?:切片|切丝|切丁|切块|末|丝|片|丁|段|碎)$", "", name))


@lru_cache(maxsize=24000)
def ingredient_amount(raw):
    text = unicodedata.normalize("NFKC", raw).strip().strip("()").strip()
    match = QUANTITY.fullmatch(text)
    name = match[1].strip() if match else re.sub(r"(?:适量|少许|若干)$", "", text).strip()
    row = lookup(name)
    info = {"ingredient": raw}
    if not row:
        return {**info, "missing": "无可核实的成分或用量"}, None
    info["fdc_id"] = int(row["fdc_id"])
    values = [float(row[key]) for key in KEYS]
    if not match and not any(values):
        return {**info, "basis": "四项指标均为零，用量未知"}, tuple(values)
    if not match:
        return {**info, "missing": "用量未知"}, None
    amount, unit = float(Fraction(match[2].replace(" ", ""))), match[3].lower()
    if unit in ("克", "g", "千克", "公斤", "kg"):
        grams = amount * (1000 if unit in ("千克", "公斤", "kg") else 1)
        basis = "原方称重"
    else:
        field = {"毫升": "g_per_ml", "ml": "g_per_ml", "升": "g_per_ml", "公升": "g_per_ml",
                 "茶匙": "tsp_g", "小匙": "tsp_g", "汤匙": "tbsp_g", "大匙": "tbsp_g"}.get(unit)
        if unit in row["piece_unit"].split("|"):
            field = "piece_g"
        if not field or not row[field]:
            if not any(values):
                return {**info, "basis": "四项指标均为零"}, tuple(values)
            return {**info, "missing": "缺少该食材对应单位的可食部重量"}, None
        grams = amount * float(row[field]) * (1000 if unit in ("升", "公升") else 1)
        basis = "FDC " + (row["piece_basis"] if field == "piece_g" else field)
    return {**info, "grams": round(grams, 3), "basis": basis}, tuple(x * grams / 100 for x in values)


def measured_amounts(recipe):
    steps = recipe.steps_raw or ""
    drains_oil = ("炸" in steps or "过油" in steps) and any(k in steps for k in ("控油", "沥油", "滤油", "吸油", "沥干油"))
    for ingredient in recipe.ingredients:
        info, values = ingredient_amount(ingredient.raw)
        prep = ingredient.preparation or ""
        if (values and ingredient.unit in ("个", "只") and (ingredient.amount or 0) > 1
                and re.search(r"\d+\s*(?:克|g)", prep, re.I)):
            yield {"ingredient": ingredient.raw, "fdc_id": info.get("fdc_id"), "source_note": prep,
                   "missing": "原方同时列出个数和重量，需确认可食部总重"}, None
        elif drains_oil and values and values[0] and values[2] * 9 >= .95 * values[0]:
            yield {**info, "missing": "炸后沥油，实际留存油量未知"}, None
        else:
            yield info, values


def has_complete_batch(recipe):
    return bool(recipe.ingredients) and all(values is not None for _, values in measured_amounts(recipe))


def batch(recipe):
    evidence, known = [], []
    for info, values in measured_amounts(recipe):
        evidence.append(info)
        if values is not None:
            known.append(values)
    return {"recipe_id": recipe.recipe_id, "name": recipe.name, "ingredients": evidence,
            "resolved": len(known), "total": len(evidence),
            "complete": bool(evidence) and len(known) == len(evidence),
            "known_per_batch": {k: sum(row[i] for row in known) for i, k in enumerate(KEYS)}
            if known and (len(known) == len(evidence) or any(any(row) for row in known)) else {}}
