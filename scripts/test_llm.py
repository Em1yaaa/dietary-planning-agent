import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from app.llm import load_local_env

load_local_env()
api_key = os.getenv("DASHSCOPE_API_KEY")
if not api_key:
    print("SKIPPED: API key not configured")
    raise SystemExit(0)

model = os.getenv("QWEN_MODEL", "qwen3.7-plus")
base_url = os.getenv("QWEN_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")
payload = {"model": model, "messages": [{"role": "user", "content": "Return JSON with intent UNKNOWN and empty constraints/preferences."}], "temperature": 0}
request = urllib.request.Request(base_url + "/chat/completions", json.dumps(payload).encode(),
                                 {"Authorization": "Bearer " + api_key, "Content-Type": "application/json"})
started = time.perf_counter()
try:
    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.load(response)
    elapsed = round((time.perf_counter() - started) * 1000, 2)
    print(json.dumps({"provider": "Qwen", "model": data.get("model", model), "success": True,
                      "ttft_ms": elapsed, "total_latency_ms": elapsed}, ensure_ascii=False))
except urllib.error.HTTPError as exc:
    detail = exc.read().decode("utf-8", errors="replace")[:500]
    print(json.dumps({"provider": "Qwen", "model": model, "success": False,
                      "status": exc.code, "detail": detail}, ensure_ascii=False))
    raise SystemExit(1)
except (urllib.error.URLError, TimeoutError) as exc:
    print(json.dumps({"provider": "Qwen", "model": model, "success": False,
                      "error": type(exc).__name__}, ensure_ascii=False))
    raise SystemExit(1)
