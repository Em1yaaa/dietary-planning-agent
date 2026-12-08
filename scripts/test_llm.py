import json
import pathlib
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from app.llm import bailian_models, text_endpoint

endpoint = text_endpoint()
api_key = endpoint.api_key
if not api_key:
    print("SKIPPED: API key not configured")
    raise SystemExit(0)

model = bailian_models().intent
provider = endpoint.platform
base_url = endpoint.base_url
payload = {"model": model, "messages": [{"role": "user", "content": "Return JSON with intent UNKNOWN and empty constraints/preferences."}], "temperature": 0, **endpoint.thinking_options(), "max_tokens": 80}
request = urllib.request.Request(base_url + "/chat/completions", json.dumps(payload).encode(),
                                 {"Authorization": "Bearer " + api_key, "Content-Type": "application/json"})
started = time.perf_counter()
try:
    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.load(response)
    elapsed = round((time.perf_counter() - started) * 1000, 2)
    print(json.dumps({"provider": provider, "model": data.get("model", model), "success": True,
                      "ttft_ms": elapsed, "total_latency_ms": elapsed}, ensure_ascii=False))
except urllib.error.HTTPError as exc:
    print(json.dumps({"provider": provider, "model": model, "success": False,
                      "status": exc.code}, ensure_ascii=False))
    raise SystemExit(1)
except (urllib.error.URLError, TimeoutError) as exc:
    print(json.dumps({"provider": provider, "model": model, "success": False,
                      "error": type(exc).__name__}, ensure_ascii=False))
    raise SystemExit(1)
