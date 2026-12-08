#!/bin/bash
# V3 前端标准构建流程（固化，避免每次手工补路径）
set -e
cd "$(dirname "$0")/frontend" || exit 1
export PATH=/usr/local/bin:$PATH

echo "=== 1/4 构建 ==="
VITE_API_BASE_URL="http://127.0.0.1:8200/v3" npx vite build --base=/v3/ 2>&1 | tail -5

echo "=== 2/4 后处理 home.html ==="
python3 - <<'PY'
import io, re
p = "build/home.html"
s = io.open(p, encoding="utf-8").read()
s = re.sub(r'(src|href)="/(?!v3/)', lambda m: m.group(1) + '="/v3/', s)
io.open(p, "w", encoding="utf-8").write(s)
print("home.html 完成")
PY

echo "=== 3/4 后处理 JS/CSS 里的绝对路径 ==="
python3 - <<'PY'
import glob, io, re
n = 0
for path in glob.glob("build/assets/*.js") + glob.glob("build/assets/**/*.js", recursive=True):
    s = io.open(path, encoding="utf-8", errors="ignore").read()
    if "/assets/" not in s:
        continue
    new = re.sub(r'(?<!v3)/assets/', '/v3/assets/', s)
    if new != s:
        io.open(path, "w", encoding="utf-8").write(new)
        n += 1
print("处理 JS 文件:", n)
PY

echo "=== 4/4 校验 ==="
python3 - <<'PY'
import glob, io, re
bad = []
for path in glob.glob("build/**/*.html", recursive=True) + glob.glob("build/**/*.js", recursive=True):
    s = io.open(path, encoding="utf-8", errors="ignore").read()
    if re.search(r'(?<!v3)/assets/', s):
        bad.append(path)
print("残留裸路径文件:", bad if bad else "无")
PY
du -sh build
