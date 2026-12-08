"""下载方太官网真实厨电产品图，压缩为本地 webp，并生成前端型号/图片映射。

用法：.venv/Scripts/python.exe scripts/fetch_fotile_appliances.py
数据源：https://www.fotile.com/channelGoods/queryByProperty（官网品类页使用的同一接口）
输出：frontend/public/assets/kitchen/*.webp 与 frontend/src/data/fotile-appliances.generated.json
"""

from __future__ import annotations

import gzip
import io
import json
import ssl
import urllib.request
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "frontend" / "public" / "assets" / "kitchen"
META_PATH = ROOT / "frontend" / "src" / "data" / "fotile-appliances.generated.ts"
API = "https://www.fotile.com/channelGoods/queryByProperty"
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"

# 前端分类码 -> (官网品类 id, 该品类热门真实型号)
PLAN = {
    "STEAM_OVEN": (568, ["ZK72-02-H1", "ZK50-Y3", "ZK50-K1", "ZK50-03-TS1"]),
    "OVEN": (555, ["KQD62F-02-M1A", "KQD65F-03-X20.i", "KQD62F-C3T.i", "KQD60F-EX1.i"]),
    "STEAMER": (554, ["SCD52-03-Z2.i", "SCD52-03-X20.i", "SCD48-C3T.i", "SCD48-M1A.i"]),
    "STOVE": (486, ["JZT-03-TK7BS-12T", "JZT-TK12-12T", "JZT-TK11-12T", "JZT-Y1-12T"]),
    "FRIDGE": (3668, ["BCD-550W-S5E-YH", "BCD-550W-S5E-YB", "BCD-550W-S3E-YH", "BCD-550W-S1E-YB"]),
    # 其他设备：洗碗机 / 消毒柜 / 微波炉，取各品类热销型号
    "OTHER": (1661, ["JBCD7E-04-W1Max", "JBCD7E-04-J1S"]),
}
EXTRA_OTHER = [(548, ["ZTD160H-02-JP10Pro"]), (556, ["W20800SP-02-X20"])]


def post_json(category_id: int) -> list[dict]:
    body = json.dumps(
        {"categoryId": category_id, "propertyDtos": [], "seriesChannelCategoryIdList": []}
    ).encode()
    request = urllib.request.Request(
        API,
        data=body,
        headers={"User-Agent": UA, "Content-Type": "application/json;charset=UTF-8", "Accept-Encoding": "gzip"},
    )
    with urllib.request.urlopen(request, timeout=30, context=CTX) as response:
        payload = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            payload = gzip.decompress(payload)
    data = json.loads(payload.decode("utf-8", "ignore"))
    if data.get("code") != 0:
        raise RuntimeError(f"接口返回异常：{data.get('code')} {data.get('message')}")
    return data.get("data") or []


def fetch_bytes(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(request, timeout=30, context=CTX) as response:
        return response.read()


def to_webp(raw: bytes, target: Path, max_side: int = 560) -> None:
    image = Image.open(io.BytesIO(raw)).convert("RGBA")
    box = image.getbbox()  # 去掉透明留白，让产品在卡片里更饱满
    if box:
        pad = 6
        image = image.crop(
            (
                max(box[0] - pad, 0),
                max(box[1] - pad, 0),
                min(box[2] + pad, image.width),
                min(box[3] + pad, image.height),
            )
        )
    image.thumbnail((max_side, max_side), Image.LANCZOS)
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, "WEBP", quality=86, method=6)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    result: dict[str, dict] = {}
    for code, (category_id, models) in PLAN.items():
        rows = post_json(category_id)
        by_model = {str(row.get("modelNum")): row for row in rows}
        picked = []
        for model in models:
            row = by_model.get(model)
            if not row or not row.get("url"):
                print(f"跳过（未在官网列表中找到）：{code} {model}")
                continue
            file_name = f"{code.lower()}-{len(picked) + 1}.webp"
            to_webp(fetch_bytes(row["url"]), OUT_DIR / file_name)
            picked.append(
                {
                    "model": model,
                    "description": (row.get("introduction") or "").strip(),
                    "image": f"/assets/kitchen/{file_name}",
                }
            )
        result[code] = {"source": f"https://www.fotile.com/chanpin/{category_id}/", "items": picked}
        print(f"{code}: {len(picked)} 张")

    for extra_id, extra_models in EXTRA_OTHER:
        rows = {str(row.get("modelNum")): row for row in post_json(extra_id)}
        for model in extra_models:
            row = rows.get(model)
            if not row or not row.get("url"):
                print(f"跳过（其他设备）：{model}")
                continue
            file_name = f"other-{len(result['OTHER']['items']) + 1}.webp"
            to_webp(fetch_bytes(row["url"]), OUT_DIR / file_name)
            result["OTHER"]["items"].append(
                {
                    "model": model,
                    "description": (row.get("introduction") or "").strip(),
                    "image": f"/assets/kitchen/{file_name}",
                }
            )

    META_PATH.parent.mkdir(parents=True, exist_ok=True)
    header = (
        "// 由 scripts/fetch_fotile_appliances.py 自动生成，请勿手改。\n"
        "// 图片来自方太官网产品页（hsimage.fotile.com），已本地化为 webp。\n"
        "export type FotileApplianceModel = { model: string; description: string; image: string };\n\n"
        "export const FOTILE_APPLIANCE_MODELS: Record<string, FotileApplianceModel[]> = "
    )
    body = json.dumps(
        {code: entry["items"] for code, entry in result.items()},
        ensure_ascii=False,
        indent=2,
    )
    META_PATH.write_text(header + body + ";\n", encoding="utf-8")
    total = sum(len(item["items"]) for item in result.values())
    print(f"完成：{total} 张图片 -> {OUT_DIR}")
    print(f"型号映射 -> {META_PATH}")


if __name__ == "__main__":
    main()
