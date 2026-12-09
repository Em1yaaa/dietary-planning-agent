# 开源脱敏说明文档（Sanitization Notes）

本仓库由历史开发备份按时间顺序整理并公开，在生成所有历史 Git 提交前已完成自动化脱敏与文件过滤，确保**仓库及完整 Git 历史中不包含真实 API 密钥、数据库密码、私网地址或竞赛/答辩材料**。

---

## 一、敏感凭据与密钥脱敏

所有历史快照中的以下凭据均已从版本历史中剔除或替换为安全占位符：

| 类型 | 原始字段 / 场景 | 处理方式 |
| --- | --- | --- |
| 大模型 API Key | `.env` / `.env.bak-*` / `tmp/codex_digest/` 中的 `DASHSCOPE_API_KEY`（`sk-...` 密钥及占位值） | 含密钥的 `.env*` 文件与 `tmp/` 全部未纳入版本库；文本中的硬编码 key 替换为 `your-api-key` |
| 网关密钥 | `.env.local` 中的 `DIET_GATEWAY_API_KEY` | `.env.local` 未纳入版本库；示例值替换为 `your-diet-gateway-api-key` |
| 数据库密码 | `.env*`、`docker-compose.yml` 中的 `NEO4J_PASSWORD`、`MYSQL_ROOT_PASSWORD` | 替换为 `change-me-neo4j-password` / `change-me-mysql-password` |
| 默认演示口令 | `.env.example`、`app/product/store.py`、`scripts/reset_*.py`、`tests/` 中的初始演示口令 | 统一替换为 `demo-admin-password` / `demo-user-password`（仅作本地默认演示值，生产部署请通过环境变量覆盖） |

---

## 二、网络地址与服务器路径脱敏

| 原始信息类型 | 涉及文件 | 处理方式 |
| --- | --- | --- |
| 私有网关域名 | `app/llm/diet_gateway.py`、`build_v3.sh`、`docs/本地模型接入.md` | 替换为本机示例地址 `http://127.0.0.1:...` 或 `your-gateway-host.example.com` |
| 内网 / 校园网 / 公网服务器 IP | `app/api.py`（CORS 列表）、`.env.example`、`docker-compose.yml`、`scripts/` | 替换为 `http://127.0.0.1:5173` 或 `your-server.example.com` |
| 服务器绝对路径 | `run_v3.py`、`build_v3.sh`（原硬编码部署目录绝对路径） | 改为基于 `Path(__file__).resolve().parent` 与 `$(dirname "$0")` 的相对路径 |

---

## 三、已排除的目录与文件

1. **竞赛、答辩与评测报告类文件**：
   - 排除全部 `.docx`、`.pptx`、`.pdf`、`.mp4`（含答辩 PPT、作品报告、赛题原件、演示视频等）。
   - 排除 `FINAL_REPORT.md`、`docs/competition-*.md`、`docs/evaluation-*.md`、`docs/final-defense-*.md`、`docs/handover-*.md`、`docs/server-sync-*.md`、`docs/答辩资料/`、`docs/progress/`、`docs/preview/`、`evaluation/reports/` 及答辩/提交生成脚本（如 `scripts/create_defense*.py`、`scripts/build_competition_pdfs.py`、`scripts/call_evaluation_api.*`、`scripts/audit_official_*`）。
   - 保留的 `docs/*.md` 纯技术文档中，已移除指向 `FINAL_REPORT.md` 或答辩/赛题流程的段落与链接。
2. **移动端封装目录**：
   - 排除 `mobile/`（Capacitor 安卓工程）及安卓打包脚本。
3. **运行环境、缓存与大体积数据库/归档文件**：
   - 排除 `.env`、`.env.local`、`.env.bak-*`、`.venv/`、`node_modules/`、`.runtime/`、`.backups/`、`tmp/`、`dist/`、`frontend/build/`、`*.db*`、`data/indexes/`、`data/chroma/`、`*.zip`、`*.rar`、`*.tar.gz`。

---

## 四、保留的运行基础数据

为保证仓库克隆后后端与测试可直接运行，`参考资料/` 下仅保留以下 3 个纯数据文件（均不含真实个人隐私或赛题文档）：

- `参考资料/recipes_sample_2000.csv`：2,000 道菜谱基础数据（`app/core.py` 启动必需）
- `参考资料/50个用户健康档案_详细版7.13.json`：50 份模拟家庭/个人健康档案（`app/core.py` 启动必需）
- `参考资料/对话用例.json`：20 组膳食对话示例输入（供测试与演示脚本读取）

---

## 五、本地恢复配置指南

如需在本地运行本项目：
1. 复制 `.env.example` 为 `.env.local`。
2. 如需连接真实的百炼、DeepSeek 或本地 vLLM 服务，请在 `.env.local` 中填入你自己的 API Key 与服务地址；若无外部模型，可按 `README.md` 配置 `LLM_PROVIDER=local` 离线运行。
3. 若启用 Neo4j 或 MySQL，请在 `.env.local` 中设置你自己的数据库地址与强密码。
