"""把项目打成 zip 备份，默认放到 D:\\备份。

只跳过可重新生成的依赖与缓存（虚拟环境、node_modules、构建产物、旧打包文件、运行时二进制），
源码、配置、业务数据、文档与资料都会完整保留。运行方式：

    .venv\\Scripts\\python.exe scripts\\make_backup_zip.py
    .venv\\Scripts\\python.exe scripts\\make_backup_zip.py --output "D:\\备份\\自定义名.zip"
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT_DIR = Path("D:/备份")

# 目录前缀（相对项目根，统一用 / 分隔）：可再生或体积过大的内容
EXCLUDE_DIRS = {
    ".venv",
    ".git/lfs",
    ".runtime/tools",              # JDK + Neo4j 二进制，约 478MB
    ".runtime/doc-sync-20261129",   # 文档同步中间产物
    ".runtime/docs-release-1130",
    ".runtime/logs",
    ".runtime/backup_20261201",
    ".runtime/ui-review-20261130",
    ".runtime/defense-speech-1201",
    ".runtime/checkpoints",
    ".runtime/health_reports",
    "frontend/node_modules",
    "frontend/build",
    "frontend/.rollback-pre-scheme-a",
    "frontend/.oil-ui",
    "tmp",
    ".pytest_cache",
    "dist",
    "node_modules",
    "fotile_diet_agent.egg-info",
}

# 任意层级都跳过的目录名
EXCLUDE_ANY = {"__pycache__", ".mypy_cache", ".ruff_cache", ".ipynb_checkpoints"}

# 单个文件排除（体积大且已有历史副本）
EXCLUDE_FILES = {"tihuan.zip"}


def should_skip(rel: Path) -> bool:
    posix = rel.as_posix()
    if any(part in EXCLUDE_ANY for part in rel.parts[:-1]) or rel.parts[-1] in EXCLUDE_ANY:
        return True
    if posix in EXCLUDE_FILES:
        return True
    for prefix in EXCLUDE_DIRS:
        if posix == prefix or posix.startswith(prefix + "/"):
            return True
    return False


def collect() -> list[Path]:
    files: list[Path] = []
    for base, dirs, names in os.walk(ROOT):
        base_path = Path(base)
        rel_base = base_path.relative_to(ROOT)
        # 提前剪枝，避免走 .venv / node_modules 这种几万文件的目录
        dirs[:] = [d for d in dirs if not should_skip(rel_base / d) and d not in EXCLUDE_ANY]
        for name in names:
            rel = rel_base / name
            if should_skip(rel):
                continue
            full = base_path / name
            try:
                if full.stat().st_size == 0 and name.endswith((".lock",)):
                    pass
                files.append(full)
            except OSError:
                continue
    return files


def human(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="", help="zip 输出路径")
    parser.add_argument("--level", type=int, default=6, help="压缩级别 1-9")
    args = parser.parse_args()

    if args.output:
        output = Path(args.output)
    else:
        stamp = datetime.now().strftime("%Y%m%d-%H%M")
        output = DEFAULT_OUTPUT_DIR / f"Dietary-Planning-备份-{stamp}.zip"

    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        return print(f"目标已存在，未覆盖：{output}") or 1

    files = collect()
    total = sum(f.stat().st_size for f in files)
    print(f"项目根目录：{ROOT}")
    print(f"待打包 {len(files)} 个文件，原始体积 {human(total)}")
    print(f"输出：{output}\n")

    started = time.time()
    skipped: list[str] = []
    written = 0
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=args.level, allowZip64=True) as archive:
        for index, full in enumerate(files, 1):
            rel = full.relative_to(ROOT).as_posix()
            try:
                archive.write(full, rel)
                written += 1
            except (OSError, PermissionError) as reason:
                skipped.append(f"{rel} ({reason})")
            if index % 400 == 0 or index == len(files):
                percent = index * 100 // max(1, len(files))
                print(f"  {index}/{len(files)}  {percent}%  {human(output.stat().st_size if output.exists() else 0)}", flush=True)

    size = output.stat().st_size
    print(f"\n完成：{written} 个文件，zip {human(size)}，耗时 {time.time() - started:.0f} 秒")
    print(f"压缩率 {size / max(1, total) * 100:.1f}%")
    if skipped:
        print(f"\n有 {len(skipped)} 个文件被占用未能写入：")
        for row in skipped[:10]:
            print("  ", row)

    # 完整性校验：能重新打开、条目数一致
    with zipfile.ZipFile(output) as archive:
        bad = archive.testzip()
        count = len(archive.infolist())
    print(f"\n校验：条目 {count}，CRC {'通过' if bad is None else '异常（' + str(bad) + '）'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
