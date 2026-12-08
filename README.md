# 方太家庭健康膳食与智慧厨房 Agent

面向真实家庭用餐场景的膳食规划系统。系统保留原始 2000 道菜谱和 50 份健康档案，以确定性规则守住过敏、忌口和真实性边界，由所选文本模型解析需求，规划器检索并组合菜单，程序依据校验结果回复。

## 一键运行（Windows）

根目录提供四个模型切换按钮，双击对应的 `.cmd` 即可选用百炼或 DeepSeek 官方平台。已通过一键启动器运行的后端会自动重启并核对模型；项目关闭时，选择会保存到下次启动。密钥填写位置见下方「模型配置」。

首次运行前：

1. 安装 Python 3.11+；需要知识图谱时安装 Neo4j 5.x。只有缺少 `frontend/build`、需要重新构建前端时才要求 Node.js 20+。
2. 将 `.env.example` 复制为 `.env.local`，配置百炼密钥、初始密码、CORS 和 Neo4j。生产环境务必更换示例密码，且不要提交配置文件。
3. 双击 `一键启动.cmd`。脚本会按当前文件夹位置自动创建本机专用 `.venv`、安装缺失依赖，检查或启动 Neo4j、FastAPI 与前端生产服务，并打开 `http://localhost:5173`。已在运行的服务会直接复用，重复双击不会重启。
4. 使用结束后双击 `一键停止.cmd`。运行日志位于 `.runtime/logs/`。改了配置或前端后想立即生效，双击 `一键重启.cmd`；只想看当前状态，执行 `powershell -ExecutionPolicy Bypass -File scripts/launcher.ps1 status`。

三个双击入口都指向 `scripts/launcher.ps1`（动作参数 `start` / `stop` / `restart` / `status`），启停逻辑只在这一处维护。

服务器首次部署或版本覆盖升级请双击 `一键部署.cmd`：它会保留 `.env`、业务数据库、上传图片和 Neo4j 数据，停止旧前后端，重建不属于当前服务器的 `.venv`，安装并验证依赖，最后启动 Neo4j、后端和前端。日常启动仍使用 `一键启动.cmd`。

手动初始化可执行 `powershell -ExecutionPolicy Bypass -File scripts/bootstrap.ps1`。后端执行 `powershell -ExecutionPolicy Bypass -File scripts/start.ps1`；前端执行 `powershell -ExecutionPolicy Bypass -File scripts/start_frontend.ps1`。接口文档位于 `http://localhost:8000/docs`。

## 整目录复制部署

项目已支持复制到任意 Windows 目录后直接启动，不依赖原电脑盘符。推荐运行 `powershell -ExecutionPolicy Bypass -File scripts/build_portable_package.ps1`，它会先完成生产构建，再在 `dist` 中生成部署文件夹和 ZIP。部署包不包含 `.env`、`.env.local`、SQLite 数据库、`.venv`、`node_modules`、运行日志和密钥。

服务器更新时保留原服务器的 `.env.local`（推荐）或 `.env`、`data/fotile_product.db` 和上传图片目录。将便携包解压到任意目录，恢复上述服务器数据后双击 `一键启动.cmd`。首次启动自动创建与服务器路径绑定的虚拟环境；前端由 Python 提供生产静态文件，不再依赖 Vite 开发服务或服务器上的 `node_modules`。

如果直接复制当前完整开发文件夹，启动器也会识别复制自其他路径的 `.venv` 和 `.runtime` 状态并在目标机器重建或忽略，不会反向修改原电脑上的项目。

## 账号与权限

- 普通用户仅通过 `/api/v1/me/*`、冰箱、计划、购物清单和收藏接口访问自己的数据。
- 管理员可以查看家庭总分排行榜、规划趋势和菜谱统计，管理账号状态、菜谱、健康规则与场景，并查看操作日志和评测结果。家庭成员、健康档案、个人报告及会话内容仅供所属家庭账号访问。
- 密码使用 PBKDF2-SHA256 加盐保存；登录返回有有效期的随机会话令牌。用户停用后现有令牌立即失效。
- 首次建库会根据 `.env` 中的 `ADMIN_INITIAL_*` 和 `USER_INITIAL_PASSWORD` 初始化账号。之后修改环境变量不会覆盖已有密码。

需要把数据库中全部现有普通用户重置为 `USER_INITIAL_PASSWORD` 时，执行 `\.venv\Scripts\python.exe scripts\reset_user_passwords.py`。该操作不修改管理员密码，并会使普通用户已有登录令牌立即失效。

产品数据默认写入 `data/fotile_product.db`，原始 CSV/JSON/DOCX 均保持只读。SQLite 表采用兼容式增量创建，已有部署无需删除原库。

## 主要能力

- 个人与家庭共餐多轮规划：追加约束、局部替换、否定、追问、冲突协调、回滚和菜品问答。
- 家庭健康：维护家庭成员、健康目标、已诊断信息与观察指标；自动解析 PDF/图片体检报告，用户确认后才进入膳食决策。
- 家庭共餐：采用“一桌共享菜 + 成员差异说明”，过敏安全高于健康目标、库存和口味偏好。
- 家庭食材中心：食材增删改、保鲜日期、菜谱食材齐备度、缺失项与过敏提示。
- 我的厨房：维护冰箱、蒸箱、烤箱、蒸烤一体机和灶具，按真实菜谱烹饪方式提供设备适配建议。
- 三日/七日计划：早餐、午餐、晚餐统一规划，跨餐去重、食材适度复用、烹饪方式与蛋白来源轮换，提供定性营养结构说明。
- 购物清单：从计划聚合食材、标记冰箱已有、勾选、改数量、增加临时项目。
- 菜谱详情与收藏：本地来源照片、带标识的成品示意图或文字封面、食材、步骤、难度、来源和适配理由。
- 营养报告可选本人、整个家庭或指定成员，按可用记录汇总身体情况、膳食计划及执行情况，支持保存版本和导出 PDF。
- 我的方案：查看账号自己的多日计划与对话历史，复制或重新生成既有计划。
- 管理后台：真实运营指标、账号角色与状态、家庭总分榜、菜谱扩展字段、手工新增、本地图片上传、CSV/JSON 导入审核、操作日志。

## 模型配置

| 双击根目录文件 | 推荐对话使用的模型 | 本机密钥 |
| --- | --- | --- |
| `切换-百炼-deepseek-v4.1-flash-1017.cmd` | `deepseek-v4.1-flash-1017` | `DASHSCOPE_API_KEY` |
| `切换-百炼-deepseek-v4.1-flash.cmd` | `deepseek-v4.1-flash` | `DASHSCOPE_API_KEY` |
| `切换-百炼-qwen4-max.cmd` | `qwen4-max` | `DASHSCOPE_API_KEY` |
| `切换-DeepSeek官方.cmd` | `deepseek-flash` | `DEEPSEEK_API_KEY` |

启用官方兜底时，在项目根目录 `.env.local` 的 `DEEPSEEK_API_KEY=` 后填写 DeepSeek 开放平台密钥，保存后双击官方入口。四个入口各自固定一个模型，切换平台由操作者手动完成。双击后会先用一条真实请求自检目标模型，自检不通过（例如密钥无效、额度耗尽、返回的 JSON 解析不了）时切换被取消、原模型保留，不会把项目切到不可用的状态。运行中的配置可在 `/health` 查看 `llm_platform`、`llm_intent_model` 和 `llm_reply_model`。体检报告识图使用单独的 `QWEN_VISION_MODEL`。[详细配置](docs/llm-integration.md)

## 正式接口

可用入口包括

- `POST /v1/recommendations/single`
- `POST /v1/conversations/{conversation_id}/turns`
- `POST /v1/chat/completions`（非流式与 SSE 流式）
- `POST /api/v1/household-conversations/{conversation_id}/turns`

产品页面的 conversation_id 按既有页面协议复用；正式评测 `/v1/chat/completions` 的 session_id 则必须由服务端生成并返回，评测方下一轮原样传回。两类会话存储相互独立，不要混用。

10月8日正式评测入口：服务器更新后使用 `http://127.0.0.1:5173/v1/chat/completions`。
传入 userid（1到50或user01到user50）和 query；支持 OpenAI messages、JSON与SSE，结果包含真实菜谱id/name。
家庭共餐人数及成员要求从 query 解析。系统同时检查餐盘结构，按菜谱投料估算每位用餐人的能量、蛋白质、脂肪和碳水化合物。食材成分或用量不全时只返回已知小计。详见[营养计算口径](docs/nutrition-design.md)。
详细接口、错误、调用与服务器验收见 [正式评测接口说明](docs/competition-api.md)、[技术方案](docs/competition-technical-plan.md) 和 [验证记录](docs/competition-verification.md)。
网页登录密码不用于评测接口；如需鉴权，配置独立 EVALUATION_API_KEY。
旧版 `demo` 模式支持按 `QWEN_FALLBACK_MODEL` 配置备用模型和冷却时间。使用上面的四个固定入口时，额度用尽后可手动双击另一个入口。

## Neo4j 知识图谱

菜谱库可按菜名或食材查阅 2000 道菜谱之间的关联。公开图谱展示菜谱、食材、标签、烹饪方式等节点，以及它们之间的关系。图谱构建通过本地维护脚本运行。

```env
NEO4J_URI=bolt://localhost:7687
NEO4J_USERNAME=neo4j
NEO4J_PASSWORD=你的密码
NEO4J_DATABASE=neo4j
```

## 校园服务器部署

后端监听 `0.0.0.0:8000`，前端监听 `0.0.0.0:5173`。默认 CORS 正则允许 localhost 和 RFC1918 校园内网地址，也可通过 `CORS_ORIGINS` 或 `CORS_ORIGIN_REGEX` 收紧。前端未显式配置 `VITE_API_BASE_URL` 时使用当前页面同源地址，由生产网页服务将 `/v1/*`、`/api/v1/*` 转发至本机8000；Vite开发模式也提供对应转发。因此公网只需映射5173，不必公开8000或Neo4j端口。

上传目录、索引目录和前端地址可分别通过 `RECIPE_UPLOAD_DIR`、`RAG_INDEX_DIR` 与 `frontend/.env` 中的 `VITE_API_BASE_URL` 配置。默认值适合当前项目目录结构，服务器迁移时无需把密钥或图数据库密码放入前端环境。

生产部署应限制 8000、7474、7687 的网络访问范围，Neo4j 密码与百炼密钥只放在服务器 `.env`，并定期备份 `data/fotile_product.db`。

体检报告原文件使用随机文件名保存到 `data/health_reports/`，不会写入前端本地存储，也不会在日志中记录报告全文。服务器迁移和备份时应将该目录与数据库一并按敏感健康数据进行访问控制。图片和扫描报告可使用 `QWEN_VISION_MODEL` 配置的视觉模型转写；启用云端视觉模型意味着报告图片会发送至所配置的模型服务商，部署方应向用户明确告知。所有自动识别结果仍需用户确认，用户删除报告时原文件与派生指标一并删除。

## 检查与评测

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\ruff.exe check app tests evaluation scripts
.\.venv\Scripts\mypy.exe app evaluation
cd frontend
npm run build
```

正式评测脚本为 `powershell -ExecutionPolicy Bypass -File scripts/evaluate.ps1`。逐人营养专项的复测命令与数据来源见[营养设计](docs/nutrition-design.md)。本系统用于膳食规划辅助。

## 当前验收版本

截至 2026-11-29，赛题原题实跑 20/20 组合理应答，严格出餐 19/20 组。独立意图留出集准确率 95.83%、加权 F1 95.88%。测试配置、分母与遗留问题见[项目验收报告](FINAL_REPORT.md)。

## 家庭用户与管理员

家庭成员页面显示家庭总分、个人得分和周/月趋势。点击“添加家庭成员”后填写详情；示例账号 user01 可直接查看多代家庭。分数适合演示与趋势展示，健康建议仍以用户确认的实际档案和体检资料为依据。

用户可从同一页面创建多日计划并查看已保存方案，生成后直接进入详情。在家庭食材页核对库存与购物清单，在菜谱页切换知识库与收藏。桌面列表每页 20 道，按四列五行排布。菜谱图片按稳定 ID 关联，示意图有独立标识。我的厨房可登记及移除设备。营养报告可选本人、全家或指定成员，汇总身体情况、计划和执行记录，保存版本并导出 PDF。

管理员仪表盘提供规划请求趋势、菜谱统计与家庭总分排行。排行按账号展示总分与名次，成员姓名、分项得分、体检指标、报告和会话正文仅供所属家庭查看。后台可管理账号、菜谱、审核与评测。家中的厨具由家庭账号维护。
