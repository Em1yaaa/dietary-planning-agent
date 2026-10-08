from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
import uuid
from typing import Any

import httpx


def percentile(values: list[float], ratio: float) -> float:
    if not values: return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered)-1, round((len(ordered)-1)*ratio))]


async def one(client: httpx.AsyncClient, base_url: str, index: int) -> dict[str, float | bool]:
    started = time.perf_counter(); first = 0.0
    payload = {"model": "fotile-diet-agent", "messages": [{"role": "user", "content": "安排一顿30分钟内的清淡晚餐"}],
               "stream": True, "conversation_id": f"load-{index}-{uuid.uuid4().hex}"}
    try:
        async with client.stream("POST", base_url+"/v1/chat/completions", json=payload) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if line.startswith("data: ") and not first: first=time.perf_counter()
        ended=time.perf_counter()
        return {"ok": True, "ttft_ms": (first-started)*1000, "completion_ms": (ended-first)*1000,
                "total_ms": (ended-started)*1000}
    except (httpx.HTTPError, TimeoutError):
        return {"ok": False, "ttft_ms": 0.0, "completion_ms": 0.0, "total_ms": 0.0}


async def measure(base_url: str, concurrency: int) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=60, limits=httpx.Limits(max_connections=40, max_keepalive_connections=20)) as client:
        started=time.perf_counter(); results=await asyncio.gather(*(one(client,base_url,i) for i in range(concurrency))); elapsed=time.perf_counter()-started
    successes=[x for x in results if x["ok"]]
    ttft=[float(x["ttft_ms"]) for x in successes]; completion=[float(x["completion_ms"]) for x in successes]
    return {"concurrency":concurrency,"requests":len(results),"success_rate":len(successes)/len(results),
            "error_rate":1-len(successes)/len(results),"requests_per_second":len(successes)/elapsed,
            "ttft_p50_ms":statistics.median(ttft) if ttft else 0,"ttft_p95_ms":percentile(ttft,.95),
            "completion_p50_ms":statistics.median(completion) if completion else 0,"completion_p95_ms":percentile(completion,.95)}


async def main() -> None:
    parser=argparse.ArgumentParser();parser.add_argument("--base-url",default="http://127.0.0.1:8000")
    args=parser.parse_args()
    async with httpx.AsyncClient(timeout=10) as client:
        response=await client.get(args.base_url+"/readyz");response.raise_for_status()
    results=[await measure(args.base_url,value) for value in (1,5,10,20)]
    print(json.dumps(results,ensure_ascii=False,indent=2))


if __name__=="__main__": asyncio.run(main())
