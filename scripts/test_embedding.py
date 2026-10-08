import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

if not os.getenv("DASHSCOPE_API_KEY"):
    print("SKIPPED: API key not configured")
else:
    print({"provider": "Qwen", "model": os.getenv("EMBEDDING_MODEL", "text-embedding-v4"), "configured": True})
