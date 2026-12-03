# LangChain 落地状态（2026-11-24）



## 原阶段记录

> 回答一个问题：作品报告写「融合 LangChain 框架多链技术」，代码里到底落实了多少。
> 结论先说：**LangChain 已在运行期真实使用，但不是"全项目换框架"。主链路的意图识别与回复生成仍是自研链，LangChain 承担的是语义兜底链与检索适配。**

## 一、版本与环境

| 项 | 值 |
|---|---|
| langchain-core | 1.8.4 |
| langchain-openai | 1.8.5 |
| faiss-cpu | 1.16.0 |
| 模型 | `qwen3.8-max-0902`（DashScope 兼容模式） |

`requirements.txt` 已声明 `langchain-core` / `langchain-openai` / `faiss-cpu`。
此前未声明，`Dockerfile` 走 `pip install -r requirements.txt` 构建的镜像里这三个包都不存在，
导致所有 LangChain 代码**静默降级**——这是 2026-11-24 修掉的一个真缺陷。

## 二、三个落点的真实状态

| # | 落点 | 文件 | LangChain 用法 | 运行期是否真的执行 |
|---|---|---|---|---|
| 1 | LangDiet-Qwen 语义兜底链 | `app/langdiet/chain.py:194` | `ChatPromptTemplate \| ChatOpenAI \| JsonOutputParser` | ✅ 触发即执行（受 `LANGDIET_LLM_FALLBACK` 控制，默认关） |
| 2 | 菜谱检索 Retriever | `app/rag/__init__.py:467` `build_langchain_retriever` | 继承 `langchain_core.retrievers.BaseRetriever`，产出 `Document` | ✅ `GET /api/v1/rag/retrieve` 每次调用都执行 |
| 3 | 批量语义识别链 | `app/langdiet/chain.py:204` | `ChatPromptTemplate \| ChatOpenAI \| JsonOutputParser`（批量少数样本） | ✅ 与落点 1 同开关 |

### 落点 1：LangDiet-Qwen 的两级链

```python
prompt = ChatPromptTemplate.from_messages(messages)
return prompt | llm | JsonOutputParser()
```

链路位置：`app/conversation/service.py` → `_arbitrate_with_langdiet()`。
**只在本地规则判定为 `CLARIFY` 时介入**，本地规则已有结论的轮次一律不动。

开关：

```bash
LANGDIET_ENABLED=1          # 默认开，只跑规则链 + 实体词典（零模型调用）
LANGDIET_LLM_FALLBACK=0     # 默认关，置 1 才挂 LangChain 兜底
LANGDIET_RULE_TRUST=0.96    # 规则置信达到此值完全信任，不问模型
```

> 为什么默认关：云端额度受限，且规则链在开发集已达 98.04%。

### 落点 2：LangChain Retriever

```python
class LangChainRecipeRetriever(BaseRetriever):
    def _get_relevant_documents(self, query, *, run_manager=None):
        recipes, _ = self.hybrid.search(query, self.repository.recipes, k=self.top_k)
        return [Document(page_content=RAGDocument.from_recipe(r), metadata={...}) for r in recipes]
```

**复用主链路同一个 `HybridRetriever`（BM25 + FAISS）实例**，不重复加载向量。
调用入口：

```bash
GET /api/v1/rag/retrieve?q=清淡的蒸菜&top_k=5
→ {"framework": "langchain_core.retrievers.BaseRetriever", "total": 5, "items": [...]}
```

实测返回 200，`framework` 字段直接证明实际类型。

## 三、明确没有换的部分（不要误答）

| 模块 | 实现 | 说明 |
|---|---|---|
| 意图识别主链 | `app/conversation/intent.py` 自研规则 + 实体词典 | 确定性、可复现、不吃模型额度 |
| LLM 调用层 | `app/llm/__init__.py` `QwenProvider` 用 httpx 直连 `/chat/completions` | 自带模型降级、冷却、流式 TTFT 统计 |
| 对话编排 | `app/conversation/service.py` 手写状态机 + 补丁归约 | 六阶链：意图 → 约束 → 检索 → 组菜 → 校验 → 表达 |
| 检索融合 | `app/rag` 自研 RRF 融合 | BM25 + FAISS + Chroma(HTTP)，非 LangChain `EnsembleRetriever` |

**为什么主链路 LLM 不套 LangChain**：现有 `QwenProvider` 具备模型级 failover、配额冷却、
流式 TTFT 统计；换成 `ChatOpenAI` 需要重写这一层，且额度紧张无法充分回归验证。
不是能力缺口。

## 四、被追问时的标准答法

**问：你们用的 LangChain 哪个版本？Chain 怎么串的？**

> langchain-core 1.8.4。两处链路：
> ① LangDiet-Qwen 的语义兜底链，`ChatPromptTemplate | ChatOpenAI | JsonOutputParser`，
> 只在本地规则判成"要澄清"时介入；
> ② 菜谱召回用 `BaseRetriever` 适配，底层复用我们自己的 BM25 + FAISS 混合召回。
> 主链路的意图识别和组菜校验我们**没有**用 LangChain——硬约束不能让模型自由生成，
> 这部分必须是确定性代码。LangChain 解决的是"模型怎么被编排进来"，不是"业务逻辑长什么样"。

**问：为什么不用 LangChain 的 Agent / Tool？**

> Agent 的自由度与膳食安全的硬约束冲突。过敏、忌口、慢性病禁忌必须由程序判定并拦截，
> 不能交给模型决定调哪个工具。我们把 LangChain 收敛在"语义理解"这一层，是可解释性的选择。

## 五、待办

- [ ] `LANGDIET_LLM_FALLBACK=1` 下做一次完整留出集评测（当前 144 条留出集为规则链 + 批量兜底结果）
- [ ] 菜谱库存在脏数据（`气电灶测试菜谱`、`颠勺`、`68℃慢煮`、`蔬菜碎`），会污染召回，需清理
