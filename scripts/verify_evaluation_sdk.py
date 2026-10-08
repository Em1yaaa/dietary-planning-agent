"""Real OpenAI SDK round-trip, downstream SSE timing, and recipe-ID verification."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from openai import OpenAI

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.core import RecipeRepository
from app.llm import load_local_env


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:5173/v1")
    args = parser.parse_args()
    load_local_env()
    client = OpenAI(base_url=args.base_url, api_key=os.getenv("EVALUATION_API_KEY") or "not-needed",
                    timeout=120, max_retries=0)
    assert client.models.list().data[0].id == "fotile-diet-agent"
    repository = RecipeRepository.load()
    session_id = None
    rows = []
    for query in ("今晚清淡家常饭，高蛋白低脂", "不想吃虾", "回到上一版"):
        started = time.perf_counter()
        first_role = first_content = None
        content = []
        finish = None
        extra = {"userid": "user13", "session_id": session_id}
        for event in client.chat.completions.create(
            model="fotile-diet-agent", messages=[{"role": "user", "content": query}],
            stream=True, extra_body=extra,
        ):
            if event.choices:
                choice = event.choices[0]
                if choice.delta.role and first_role is None:
                    first_role = round((time.perf_counter() - started) * 1000, 2)
                if choice.delta.content:
                    if first_content is None:
                        first_content = round((time.perf_counter() - started) * 1000, 2)
                    content.append(choice.delta.content)
                if choice.finish_reason:
                    finish = choice.finish_reason
        result = json.loads("".join(content))
        session_id = result["session_id"]
        assert finish == "stop" and result["llm_used"] and result["llm_calls"] == 1
        assert all(repository.get(item["id"]).name == item["name"] for item in result["recipes"])
        rows.append({"query": query, "status": result["status"], "first_role_ms": first_role,
                     "first_content_ms": first_content,
                     "end_to_end_ms": round((time.perf_counter() - started) * 1000, 2),
                     "upstream_timing": result["timing"], "result": result})
        print(json.dumps({key: value for key, value in rows[-1].items() if key != "result"}, ensure_ascii=False), flush=True)
    path = ROOT / "evaluation/reports/competition-sdk.json"
    path.write_text(json.dumps({"type": "REAL_MODEL_OPENAI_SDK_SSE", "turns": rows},
                               ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
