# 方太家庭健康膳食与智慧厨房 Agent

面向真实家庭用餐场景的膳食规划系统。系统保留原始 2000 道菜谱和 50 份健康档案，以确定性规则守住过敏、忌口和真实性边界，再由检索、优化算法与千问完成多轮需求理解、菜单调整和自然语言说明。

## 一键运行（Windows）

首次运行前：

1. 安装 Python 3.11+；需要知识图谱时安装 Neo4j 5.x。只有缺少 `frontend/build`、需要重新构建前端时才要求 Node.js 20+。
2. 将 `.env.example` 复制为 `.env.local`，配置千问密钥、初始密码、CORS 和 Neo4j。生产环境务必更换示例密码，且不要提交配置文件。
3. 双击 `一键启动.cmd`。脚本会按当前文件夹位置自动创建本机专用 `.venv`、安装缺失依赖，检查或启动 Neo4j、FastAPI 与前端生产服务，并打开 `http://localhost:5173`。
4. 使用结束后双击 `一键停止.cmd`。运行日志位于 `.runtime/logs/`。

服务器首次部署或版本覆盖升级请双击 `一键部署.cmd`：它会保留 `.env`、业务数据库、上传图片和 Neo4j 数据，停止旧前后端，重建不属于当前服务器的 `.venv`，安装并验证依赖，最后启动 Neo4j、后端和前端。日常启动仍使用 `一键启动.cmd`。

手动初始化可执行 `powershell -ExecutionPolicy Bypass -File scripts/bootstrap.ps1`。后端执行 `powershell -ExecutionPolicy Bypass -File scripts/start.ps1`；前端执行 `powershell -ExecutionPolicy Bypass -File scripts/start_frontend.ps1`。接口文档位于 `http://localhost:8000/docs`。

## 整目录复制部署

项目已支持复制到任意 Windows 目录后直接启动，不依赖原电脑盘符。推荐双击 `生成便携部署包.cmd`，它会先完成生产构建，再在 `dist` 中生成部署文件夹和 ZIP。部署包不包含 `.env`、`.env.local`、SQLite 数据库、`.venv`、`node_modules`、运行日志和密钥。

服务器更新时保留原服务器的 `.env.local`（推荐）或 `.env`、`data/fotile_product.db` 和上传图片目录。将便携包解压到任意目录，恢复上述服务器数据后双击 `一键启动.cmd`。首次启动自动创建与服务器路径绑定的虚拟环境；前端由 Python 提供生产静态文件，不再依赖 Vite 开发服务或服务器上的 `node_modules`。

如果直接复制当前完整开发文件夹，启动器也会识别复制自其他路径的 `.venv` 和 `.runtime` 状态并在目标机器重建或忽略，不会反向修改原电脑上的项目。

## 账号与权限

- 普通用户仅通过 `/api/v1/me/*`、冰箱、计划、购物清单和收藏接口访问自己的数据。
- 管理员拥有仪表盘、用户/档案/菜谱管理、外部导入、索引刷新、图谱同步、操作日志和评测中心。
- 密码使用 PBKDF2-SHA256 加盐保存；登录返回有有效期的随机会话令牌。用户停用后现有令牌立即失效。
- 首次建库会根据 `.env` 中的 `ADMIN_INITIAL_*` 和 `USER_INITIAL_PASSWORD` 初始化账号。之后修改环境变量不会覆盖已有密码。

需要把数据库中全部现有普通用户重置为 `USER_INITIAL_PASSWORD` 时，执行 `\.venv\Scripts\python.exe scripts\reset_user_passwords.py`。该操作不修改管理员密码，并会使普通用户已有登录令牌立即失效。

产品数据默认写入 `data/fotile_product.db`，原始 CSV/JSON/DOCX 均保持只读。SQLite 表采用兼容式增量创建，已有部署无需删除原库。

## 主要能力

- 单人及多人宴请多轮规划：追加约束、局部替换、否定、追问、冲突协调、回滚和菜品问答。
- 家庭健康：维护家庭成员、健康目标、已诊断信息与观察指标；自动解析 PDF/图片体检报告，用户确认后才进入膳食决策。
- 家庭共餐：采用“一桌共享菜 + 成员差异说明”，过敏安全高于健康目标、库存和口味偏好。
- 家庭食材中心：食材增删改、保鲜日期、菜谱食材齐备度、缺失项与过敏提示。
- 我的厨房：维护冰箱、蒸箱、烤箱、蒸烤一体机和灶具，按真实菜谱烹饪方式提供设备适配建议。
- 三日/七日计划：早餐、午餐、晚餐统一规划，跨餐去重、食材适度复用、烹饪方式与蛋白来源轮换，提供定性营养结构说明。
- 购物清单：从计划聚合食材、标记冰箱已有、勾选、改数量、增加临时项目。
- 菜谱详情与收藏：本地图片、默认占位图、食材、步骤、难度、来源和适配理由。
- 我的方案：查看账号自己的多日计划与对话历史，复制或重新生成既有计划。
- 管理后台：真实运营指标、角色与状态、健康档案、菜谱扩展字段、手工新增、本地图片上传、CSV/JSON 导入审核、操作日志。

## 千问与正式接口

多轮对话默认要求每轮真实调用千问进行语义解析；模型失败时不会伪装成模型成功。配置：

```env
DASHSCOPE_API_KEY=你的密钥
LLM_PROVIDER=qwen
LLM_CONVERSATION_REQUIRED=true
QWEN_MODEL=qwen3.7-flash
QWEN_FALLBACK_MODEL=qwen3.7-flash-2026-07-15
QWEN_FAILOVER_COOLDOWN_SECONDS=600
QWEN_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
```

保留的正式接口包括：

- `POST /v1/recommendations/single`
- `POST /v1/recommendations/group`
- `POST /v1/conversations/{conversation_id}/turns`
- `POST /v1/group-conversations/{conversation_id}/turns`
- `POST /v1/chat/completions`（非流式与 SSE 流式）
- `POST /api/v1/household-conversations/{conversation_id}/turns`

产品页面的 conversation_id 按既有页面协议复用；正式评测 `/v1/chat/completions` 的 session_id 则必须由服务端生成并返回，评测方下一轮原样传回。两类会话存储相互独立，不要混用。

10月8日正式评测入口：服务器更新后使用 `http://127.0.0.1:5173/v1/chat/completions`。
传入 userid（1到50或user01到user50）和 query；支持 OpenAI messages、JSON与SSE，结果包含真实菜谱id/name。
多人及成员要求从query解析，营养按定性食材与做法判断，时间不作为无来源的硬筛选字段。
详细接口、错误、调用与服务器验收见 [正式评测接口说明](docs/competition-api.md)、[技术方案](docs/competition-technical-plan.md) 和 [验证记录](docs/competition-verification.md)。
网页登录密码不用于评测接口；如需鉴权，配置独立 EVALUATION_API_KEY。
主模型失败后会真实调用备用模型；额度或模型不可用时冷却主模型，两个模型均失败仍返回错误。修改示例文件不会覆盖服务器既有配置，请确认服务器备用模型有权限及额度。

## Neo4j 知识图谱

Neo4j 是只读源数据的独立投影，不会反向改写 2000 道菜谱或 50 份档案。全量同步包含菜谱、食材、标签、烹饪方式、来源、餐次、口味、适宜人群和营养角色；用户图谱包含健康状态、过敏食材、健康目标、口味、体检指标和档案属性。管理员批准外部菜谱或更新档案时会尝试增量同步，连接不可用不会破坏主业务。

```env
NEO4J_URI=bolt://localhost:7687
NEO4J_USERNAME=neo4j
NEO4J_PASSWORD=你的密码
NEO4J_DATABASE=neo4j
```

## 校园服务器部署

后端监听 `0.0.0.0:8000`，前端监听 `0.0.0.0:5173`。默认 CORS 正则允许 localhost 和 RFC1918 校园内网地址，也可通过 `CORS_ORIGINS` 或 `CORS_ORIGIN_REGEX` 收紧。前端未显式配置 `VITE_API_BASE_URL` 时使用当前页面同源地址，由生产网页服务将 `/v1/*`、`/api/v1/*` 转发至本机8000；Vite开发模式也提供对应转发。因此公网只需映射5173，不必公开8000或Neo4j端口。

上传目录、索引目录和前端地址可分别通过 `RECIPE_UPLOAD_DIR`、`RAG_INDEX_DIR` 与 `frontend/.env` 中的 `VITE_API_BASE_URL` 配置。默认值适合当前项目目录结构，服务器迁移时无需把密钥或图数据库密码放入前端环境。

生产部署应限制 8000、7474、7687 的网络访问范围，Neo4j 密码与千问密钥只放在服务器 `.env`，并定期备份 `data/fotile_product.db`。

体检报告原文件使用随机文件名保存到 `data/health_reports/`，不会写入前端本地存储，也不会在日志中记录报告全文。服务器迁移和备份时应将该目录与数据库一并按敏感健康数据进行访问控制。图片和扫描报告可使用 `QWEN_VISION_MODEL` 配置的视觉模型转写；启用云端视觉模型意味着报告图片会发送至所配置的模型服务商，部署方应向用户明确告知。所有自动识别结果仍需用户确认，用户删除报告时原文件与派生指标一并删除。

## 检查与评测

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\ruff.exe check app tests evaluation scripts
.\.venv\Scripts\mypy.exe app evaluation
cd frontend
npm run build
```

正式评测脚本：`powershell -ExecutionPolicy Bypass -File scripts/evaluate.ps1`。营养结论只在原始资料有可靠数值来源时给出数值，否则明确采用主食、蛋白质、蔬菜等定性结构评价。本系统用于膳食规划辅助，不替代医生或营养师诊断。
