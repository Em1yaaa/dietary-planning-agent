# -*- coding: utf-8 -*-
"""V3 外层应用：把整个 app.api 挂到 /v3 前缀下。

这样 Caddy 只需纯 reverse_proxy /v3/* -> :18200，不需要 rewrite/strip，
避免代理层改写路径导致的 403/404。
"""
import os, sys
from pathlib import Path
_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(_ROOT))
os.chdir(str(_ROOT))

from fastapi import FastAPI
from app.api import app as inner_app

outer = FastAPI(title="V3 (mounted)", docs_url=None, redoc_url=None, openapi_url=None)
outer.mount("/v3", inner_app)
