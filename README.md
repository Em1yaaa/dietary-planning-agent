# 家庭健康膳食智能规划系统（Dietary Planning Agent）

结合家庭健康档案、食材库存与真实菜谱库的个性化膳食智能决策系统。系统采用**“确定性规则约束 + 求解器组合 + 可选大模型语义理解/流式话术”**架构：所有过敏原、忌口、饮食禁忌、烹饪时长及结构规则均由程序确定性把关，大语言模型仅负责自然语言意图解析与回复润色，绝不虚构菜名或营养数据。

> 本仓库已按时间线整理项目演进历史，并完成开源脱敏处理。具体脱敏项与本地配置恢复方式请参阅 [SANITIZATION.md](SANITIZATION.md)。

---

## 核心特性

- **安全优先的多层校验（V4 出口终检）**：过敏原与忌口硬过滤高于一切健康目标与口味偏好；通过 `app/v4_gate.py` 与 `app/v4_health.py` 实现成分级嘌呤/糖脂规则与出口终检，防止违规菜品流出。
- **多轮对话状态机（Patch / Reducer）**：支持单轮与多轮对话规划（追加约束、撤销/否定、局部换菜、多人数与分餐辣度协调、回溯与菜品问答），支持简洁模式与 SSE 流式输出。
- **混合检索与组合规划**：结合 BM25 + FAISS 向量召回、OR-Tools 约束求解及食材复用优化，支持 2,000 道菜谱与家庭多成员（50 组画像）共餐及三日/七日规划。
- **LangChain 多阶段编排**：通过 `RunnableBranch` / `EnsembleRetriever` 实现意图识别降级、检索与回复生成；无外部 LLM 时可自动退化为本地纯规则引擎离线运行。
- **家庭健康与厨房管理**：家庭成员档案、PDF/图片体检报告解析、冰箱库存与菜谱齐备度计算、厨房厨电适配、购物清单汇总、个人/家庭营养报告与 PDF 导出。
- **可选 Neo4j 知识图谱**：支持导入菜谱-食材-健康标签图谱；未配置 Neo4j 时自动降级为本地检索。

---

## 目录结构

```text
.
├── app/                      # FastAPI 后端业务代码
│   ├── api.py                # 主 API 入口与 SPA 挂载
│   ├── core.py               # 菜谱仓库、档案加载与基础校验
│   ├── v4_gate.py            # V4 出口终检安全门
│   ├── v4_health.py          # V4 成分级健康/嘌呤规则
│   ├── v4_conflicts.py       # 约束冲突结构化记录
│   ├── v4_solver.py          # V4 组合求解增强
│   ├── chain/                # LangChain 编排链路（意图/检索/状态/回复）
│   ├── conversation/         # 多轮意图解析、状态机、营养与校验
│   ├── household_health/     # 家庭健康档案与体检报告解析
│   ├── llm/                  # LLM 适配（百炼/DeepSeek/OpenAI兼容/本地规则降级）
│   ├── nutrition/            # 营养素计算与参考数据
│   ├── optimization/         # 食材共享与组合优化
│   ├── planner/              # 菜单槽位结构与组合器
│   ├── product/              # 账号鉴权、库存、购物清单与管理后台
│   └── reporting/            # 营养趋势图表与 PDF 报告导出
├── frontend/                 # React + TypeScript + Vite 前端源码与静态资源
├── data/                     # 本体、画像索引与知识相关性 JSON（运行时 DB 见 .gitignore）
├── 参考资料/                  # 运行必需的 2,000 道菜谱 CSV、50 份模拟档案及对话用例 JSON
├── docs/                     # 系统架构、API、检索与约束引擎技术文档
├── evaluation/               # 意图/营养/消融评测脚本与数据
├── scripts/                  # 启动、部署、数据构建与校验脚本
├── tests/                    # 单元、集成与端到端测试
├── docker-compose.yml        # 容器化编排（Neo4j / Backend / Nginx，可选 MySQL / Chroma）
├── pyproject.toml            # Python 项目配置
├── requirements.txt          # Python 依赖清单
├── .env.example              # 环境变量配置模板（已脱敏）
└── SANITIZATION.md           # 开源脱敏与文件剔除说明
```

---

## 本地快速启动

### 1. 准备配置

复制环境变量模板并根据需要填写（不填写 LLM Key 也可切换为纯规则离线模式）：

```bash
cp .env.example .env.local
```

若需要纯离线运行（不依赖外部大模型与 Neo4j），可在 `.env.local` 中设置：

```ini
NEO4J_URI=
LLM_PROVIDER=local
LLM_CONVERSATION_REQUIRED=false
LLM_GENERATE_REPLY=false
```

若需接入大模型（阿里云百炼、DeepSeek 官方或本地 vLLM / OpenAI 兼容网关），请参考 `docs/llm-integration.md` 与 `docs/本地模型接入.md`。

### 2. 启动后端（Python 3.11+）

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.api:app --host 0.0.0.0 --port 8000
```

后端健康检查与接口文档：
- `http://127.0.0.1:8000/health`
- `http://127.0.0.1:8000/docs`

### 3. 启动前端（Node.js 20+）

```bash
cd frontend
corepack pnpm install   # 或 npm install
corepack pnpm dev       # 或 npm run dev
```

打开浏览器访问：`http://127.0.0.1:5173/`（Vite 开发服务器已默认将 `/api`、`/v1`、`/health`、`/readyz` 代理至本机 `8000` 端口）。

### 4. 运行测试

```bash
pytest
```

---

## 版本演进（Git 历史标签）

| Tag | 日期 | 阶段说明 |
| --- | --- | --- |
| `v0.1.0-prototype` | 2026-10-08 | 初版膳食推荐引擎、评测接口与 React UI |
| `v0.2.0-baseline` | 2026-11-06 | 完整工程基线（家庭膳食规划与智能厨房） |
| `v0.3.0-household-health` | 2026-11-24 | 家庭健康管理、营养报告与产品数据库升级 |
| `v0.4.0-langchain` | 2026-11-25 | 引入 LangChain 多阶段编排链路 |
| `v0.5.0-ontology-db` | 2026-11-26 | 食材本体扩展与 SQLAlchemy 持久化 |
| `v1.0.0-product-polish` | 2026-12-03 | PDF 营养报告导出、管理看板与界面打磨 |
| `v3.0.0-anchor` | 2026-12-06 | V3 规则求解器、多轮 Patch/Reducer 状态机 |
| `v4.0.0` | 2026-12-08 | V4 最终版：`v4_gate` 出口终检、成分级嘌呤/健康规则与 SSE 流式 |
| `v4.0.1-opensource` | 2026-12-09 | 开源整理、历史脱敏校验与文档完善 |
