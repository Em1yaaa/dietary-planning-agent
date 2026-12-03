# 一键回滚 Scheme-A 前端视觉改造脚本
# 用法：在项目根目录运行  powershell -ExecutionPolicy Bypass -File scripts\rollback_scheme_a_frontend.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$bak  = Join-Path $root "frontend\.rollback-pre-scheme-a"

if (-not (Test-Path $bak)) {
  Write-Error "未找到备份目录：$bak"
}

Copy-Item (Join-Path $bak "src\main.tsx") (Join-Path $root "frontend\src\main.tsx") -Force
Copy-Item (Join-Path $bak "src\reporting\HealthOverviewPage.tsx") (Join-Path $root "frontend\src\reporting\HealthOverviewPage.tsx") -Force
$bakHome = Join-Path $bak "public\home.html"
if (Test-Path $bakHome) {
  Copy-Item $bakHome (Join-Path $root "frontend\public\home.html") -Force
  Write-Host "已恢复原版首页：frontend/public/home.html"
}

$bakBuild = Join-Path $bak "build"
$dstBuild = Join-Path $root "frontend\build"
if (Test-Path $bakBuild) {
  if (Test-Path $dstBuild) { Remove-Item -Recurse -Force $dstBuild }
  Copy-Item -Recurse -Force $bakBuild $dstBuild
  Write-Host "已恢复构建产物：frontend/build"
}

$added = @(
  (Join-Path $root "frontend\src\scheme-a.css"),
  (Join-Path $root "frontend\src\utils\schemeAMotion.ts"),
  (Join-Path $root "frontend\public\assets\shanbao\hero-ribbon-hd.jpg"),
  (Join-Path $root "frontend\public\assets\shanbao\character-pro.js")
)
foreach ($f in $added) {
  if (Test-Path $f) {
    Remove-Item $f -Force
    Write-Host "已移除新增文件：$f"
  }
}

Write-Host "回滚完成：frontend/src 与 frontend/build 均已恢复至改造前原样。" -ForegroundColor Green
