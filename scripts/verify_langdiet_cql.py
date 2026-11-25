"""验证 LangDiet-Qwen 生成的 CQL 能否真的在 Neo4j 上跑通。

用法：.venv/Scripts/python.exe scripts/verify_langdiet_cql.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from app.core import RecipeRepository  # noqa: E402
from app.knowledge_graph import Neo4jKnowledgeGraph, Neo4jSettings  # noqa: E402
from app.langdiet import LangDietQwen  # noqa: E402

CASES = [
    "不要香菜，半小时内的晚餐",
    "想加点虾",
    "把所有的汤都换掉",
    "这桌菜营养均衡吗",
    "宫保鸡丁辣不辣",
    "不吃香菇",
    "再来一道主食",
]


def main() -> int:
    repository = RecipeRepository.load()
    graph = Neo4jKnowledgeGraph(repository, Neo4jSettings.from_env())
    model = LangDietQwen.from_repository(repository, enable_llm=False)

    ok = 0
    for message in CASES:
        result = model.recognize(message)
        print(f"\n> {message}")
        print(f"  意图 {result.intent.value}（{result.confidence:.2f} / {result.source}）"
              f" 词槽 {result.slots}")
        query = result.cql
        if query is None:
            print("  CQL：该意图不需要图查询")
            ok += 1
            continue
        print(f"  CQL：{query.purpose}")
        print("  " + query.cypher.replace("\n", "\n  "))
        try:
            rows = graph._execute(query.cypher, query.params)
        except Exception as exc:  # noqa: BLE001
            print(f"  执行失败：{type(exc).__name__} {str(exc)[:160]}")
            continue
        ok += 1
        sample = []
        for record in rows[:3]:
            payload = dict(record)
            sample.append(payload.get("name") or next(iter(payload.values()), ""))
        print(f"  命中 {len(rows)} 行；示例 {sample}")

    print(f"\n{CASES.__len__()} 条里 {ok} 条跑通（含无需查询的意图）")
    graph.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
