# -*- coding: utf-8 -*-
"""v4_conflicts.py —— 冲突识别 + 落库

之前冲突只写在人话里（conflicts: []），系统自己记不住。
这里把冲突变成结构化字段并写库，用于统计、回放、评估。
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

_DB = Path(__file__).resolve().parent.parent / "data" / "fotile_product.db"


def _num(text: str) -> int | None:
    m = re.search(r"(\d+)\s*分钟", text or "")
    if m:
        return int(m.group(1))
    if re.search(r"半个?小时|半小时", text or ""):
        return 30
    if re.search(r"一(个)?小时", text or ""):
        return 60
    return None


def detect(query: str, response: dict[str, Any]) -> list[dict[str, Any]]:
    """按句面识别硬冲突（确定性规则，不依赖模型）"""
    q = query or ""
    out: list[dict[str, Any]] = []

    # 1) 限时 vs 慢菜
    cap = _num(q)
    if cap:
        slow = [x for x in (response.get("menu") or [])
                if isinstance(x.get("estimated_minutes"), int) and x["estimated_minutes"] > cap]
        if slow:
            out.append({
                "type": "TIME_VS_COOKING_TIME",
                "a": {"constraint": "限时", "value": cap},
                "b": {"dish": slow[0].get("name"), "minutes": slow[0].get("estimated_minutes")},
                "suggestion": "放宽时间，或换一道更快的同类菜",
            })

    # 2) 又辣又清淡
    if re.search(r"辣", q) and re.search(r"清淡|少油|不腻", q) and not re.search(r"一半|有的|部分", q):
        out.append({
            "type": "TASTE_CONFLICT",
            "a": {"taste": "辣"}, "b": {"taste": "清淡"},
            "suggestion": "可以出一道微辣、其余清淡；或分成两顿",
        })

    # 3) 减脂/控糖 vs 重口
    if re.search(r"减脂|减肥|控糖|低脂", q) and re.search(r"重口|油腻|重味|红烧|油炸", q):
        out.append({
            "type": "HEALTH_VS_TASTE",
            "a": {"goal": "减脂/控糖"}, "b": {"taste": "重口"},
            "suggestion": "重口改成少油重香（少放油、用香料提味）",
        })

    # 4) 素食/清真 vs 要肉
    if re.search(r"素|清真|不吃肉", q) and re.search(r"要有肉|来点肉|荤", q):
        out.append({
            "type": "DIET_CONFLICT",
            "a": {"diet": "素食/清真"}, "b": {"request": "要肉"},
            "suggestion": "用菌菇/豆制品做出肉感，或放宽素食范围",
        })

    # 5) 时间 vs 炖汤
    if cap and re.search(r"炖|老火|慢煨", q) and cap < 90:
        out.append({
            "type": "TIME_VS_METHOD",
            "a": {"constraint": "限时", "value": cap}, "b": {"method": "炖/老火"},
            "suggestion": "改用高压锅缩短时间，或换快手汤",
        })
    return out


def ensure_table() -> None:
    try:
        con = sqlite3.connect(str(_DB), timeout=5)
        con.execute("""CREATE TABLE IF NOT EXISTS constraint_conflicts (
            id TEXT PRIMARY KEY, conversation_id TEXT, user_id TEXT, turn_id INTEGER,
            type TEXT, a TEXT, b TEXT, suggestion TEXT, created_at TEXT)""")
        con.commit()
        con.close()
    except Exception:
        pass


def record(conversation_id: str, user_id: str, turn_id: Any, conflicts: list[dict]) -> int:
    if not conflicts:
        return 0
    ensure_table()
    n = 0
    try:
        con = sqlite3.connect(str(_DB), timeout=5)
        for c in conflicts:
            con.execute(
                "INSERT OR REPLACE INTO constraint_conflicts (id, conversation_id, user_id, turn_id, type, a, b, suggestion, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (uuid.uuid4().hex[:16], str(conversation_id), str(user_id),
                 int(turn_id or 0), c.get("type"),
                 json.dumps(c.get("a"), ensure_ascii=False),
                 json.dumps(c.get("b"), ensure_ascii=False),
                 c.get("suggestion"),
                 time.strftime("%Y-%m-%d %H:%M:%S")))
            n += 1
        con.commit()
        con.close()
    except Exception:
        pass
    return n
