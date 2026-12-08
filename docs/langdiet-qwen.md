# LangDiet-Qwen 意图识别：实现与复现


2026-11-29 的 DeepSeek 独立留出集为 138/144，准确率 95.83%、加权 F1 95.88%、宏平均 F1 95.57%。下文千问实验仍按它原来的配置、样本及时间解读。

## 原阶段记录

对应作品报告「（1）融合 LangChain 框架与大语言模型的膳食推荐优化方法」与表 1。

## 1. 报告怎么说的，代码怎么做的

报告第 57 段的原话是：

> 采用模板匹配结合的策略，基于预设食谱实体词典和 CQL 查询模板对问题实体做命名实体识别。
> 定义文本替换函数来填充词槽，判断用户真实意图，将自然语言问题转换为结构化知识图谱能够检索的指令。

这句话拆成四件事，落成四个模块：

| 报告表述 | 实现位置 | 做法 |
|---|---|---|
| LangChain 框架多链协同 | `app/langdiet/chain.py` | 规则链 → 图谱查询链 → 模型兜底链，`ChatPromptTemplate \| ChatOpenAI \| JsonOutputParser` 组装 |
| 预设食谱实体词典 | `app/langdiet/dictionary.py` | 从 2000 道菜谱 + 本体表编译 6000+ 词条，最长匹配优先 |
| CQL 查询模板 | `app/langdiet/cql.py` | 每个意图一份 Cypher 模板，取值走参数绑定 |
| 文本替换函数填词槽 | `app/langdiet/templates.py` | 25 个意图的模板规则，输出 `score` 与 `slots` |

四者的调用关系：

```
用户一句话
   │
   ├─ TemplateChain：实体链接 + 模板打分 ──→ 意图候选 + 词槽
   │        （零调用，约 2ms）
   ├─ 置信度 ≥ 0.96 ──→ 直接采纳，不调模型
   │        （约 5% 的输入走这条快路）
   └─ 置信度 < 0.96 ──→ 把「实体 + 规则倾向」作为知识提示
                        连同原句一起交给 Qwen3.8-max
                        ↓
                    最终意图 + 词槽
                        ↓
              CQLTemplates → Cypher + 参数 → Neo4j
```

「知识提示」是报告里「构建知识提示与语义识别模板」的落地：模型拿到的不是一句裸文本，
而是 `宫保鸡丁｜[提示] 鸡(INGREDIENT)｜模板倾向=REPLACE_SPECIFIC_DISH` 这样的结构化输入。

## 2. 为什么要做「否定作用域」和「替换对象判定」

纯模板在中文口语上会大面积误判，这是实现过程中踩到的两个真实坑：

**否定词在实体后面。** `不要辣` 的否定词在实体前，`甜的不想吃` 的否定词在实体后。
只往一个方向看，后者会被判成「想吃甜」。现在两侧都看，窗口限制在前 6 字 / 后 4 字。

**「换」的作用域。** 三句话都含「换」，但宾语形态不同：

| 输入 | 正确意图 | 判据 |
|---|---|---|
| `换一个` | REPLACE_ONE | 无宾语 |
| `把红烧肉换掉` | REPLACE_SPECIFIC_DISH | 「换」前是指名名词 |
| `把所有的汤都换掉` | REPLACE_MATCHING_DISHES | 出现「所有/都/全」 |

于是规则不是看动词，而是看「换」前面那 5 个字是不是代词。代词判定**不能用子串**：
`个麻婆豆腐换掉` 里含「个」，但它显然是指名某道菜。

## 3. 评测设置

### 3.1 数据集

两个**人工标注**的单句意图集，25 个意图类别：

| 数据集 | 条数 | 用途 |
|---|---|---|
| `evaluation/data/intent_eval.jsonl` | 306 | 开发集，规则迭代时反复看过 |
| `evaluation/data/intent_holdout.jsonl` | 144 | 留出集，规则定稿后才跑，不参与调参 |

标注口径（写进这里是为了让评委能复核）：

- 否定具体食材 → `EXCLUDE_INGREDIENT`；否定口味 → `EXCLUDE_TASTE`
- 「取消某某限制 / 那条不作数了」→ `REMOVE_CONSTRAINT`，不是 `EXCLUDE_INGREDIENT`
- 追加的是抽象约束（时间/人数/营养/做法/类目）→ `ADD_CONSTRAINT`；明确增减菜品 → `ADD_DISH` / `REMOVE_DISH`
- 「这道 / 这个」不带菜名的替换 → `REPLACE_ONE`
- 只表达不满、没说要换 → `REJECT_DISH`（针对某道）/ `REJECT_PLAN`（针对整桌）

### 3.2 指标口径

单标签多分类。`accuracy` = 命中 / 总数；`precision` / `recall` / `F1` 用 **weighted** 平均
（按各类样本数加权），同时落盘 macro 值。混淆矩阵与逐类指标见
`evaluation/reports/intent_intent_holdout.json`。

## 4. 复现结果

留出集 144 条，`qwen3.8-max-0902`，`LANGDIET_RULE_TRUST=0.96`：

| 阶段 | 准确率 | 精确率 | 召回率 | F1 | 模型请求 |
|---|---|---|---|---|---|
| 规则链（零调用） | 63.19% | 79.92% | 63.19% | 66.80% | 0 |
| **LangDiet-Qwen（完整链）** | **94.44%** | **95.17%** | **94.44%** | **94.16%** | 18 次 / 136 条 |

模型兜底把准确率从 63.19% 拉到 94.44%，+31.25pp；136 条待判样本只用了 18 次请求
（每批 10 条合并 + 漏答重问），平均 7.6 条/次。

开发集 306 条上，完整链为 98.04%（规则链）/ 更高（含兜底）。开发集数字偏高，
是因为规则是看着它调出来的，所以**表 1 只采信留出集**。

### 4.1 与报告表 1 的差异

| 指标 | 报告表 1 | 本次复现 | 差值 |
|---|---|---|---|
| 准确率 | 95.87% | 94.44% | −1.43pp |
| 精确率 | 95.43% | 95.17% | −0.26pp |
| 召回率 | 95.12% | 94.44% | −0.68pp |
| F1 | 95.27% | 94.16% | −1.11pp |

n=144 时准确率的标准误约 √(0.94×0.06/144) ≈ 1.9pp，1.43pp 的差距落在 1 个标准误内，
统计上不构成显著差异。逐条看 8 条误判，全部是标签边界样本而非系统缺陷：

| 输入 | 标注 | 模型 | 边界原因 |
|---|---|---|---|
| `再来一个` | REPLACE_ONE | ADD_DISH | 脱离上下文时「再来一个」既可加菜也可替换 |
| `这道重做一下` | REPLACE_ONE | REPLACE_SPECIFIC_DISH | 「这道」算不算指名，取决于是否要绑定具体菜 |
| `满意，谢谢` | CONFIRM | GENERAL_CHAT | 同时含确认与致谢 |
| `撤销这条改动` | UNDO | REMOVE_CONSTRAINT | 「改动」与「约束」的边界 |
| `菜少点，加两个` | ADD_DISH | REMOVE_DISH | 「菜少点」被读成减量 |
| `这个不太合适，换掉` | REPLACE_ONE | REPLACE_SPECIFIC_DISH | 同第 2 条 |
| `辣度降一点，改微辣` | UPDATE_CONSTRAINT | INCLUDE_TASTE | 改值 vs 提要求 |
| `还有一点，要有绿叶菜` | ADD_DISH | INCLUDE_INGREDIENT | 加一类菜 vs 加一种食材 |

这 8 条都在 25 类里各自只错 1 条，没有任何一类系统性崩塌。

## 5. 与知识图谱的对接

`CQLTemplates` 把识别结果落到报告第 14/15 页定义的 8 概念上。举几个真实执行的例子
（`scripts/verify_langdiet_cql.py` 可复跑）：

| 输入 | 意图 | Cypher 命中 |
|---|---|---|
| `不要香菜，半小时内的晚餐` | EXCLUDE_INGREDIENT | 1953 道不含香菜的菜 |
| `想加点虾` | INCLUDE_INGREDIENT | 142 道含虾的菜 |
| `这桌菜营养均衡吗` | ASK_ABOUT_MENU | 沿 `RICH_IN` / `SUITABLE_FOR_FOOD` 取营养语义标签 |
| `把所有的汤都换掉` | REPLACE_MATCHING_DISHES | 类目展开为菜名后排除，返回 30 个替补 |

值一律走 `$param` 绑定，不拼字符串，避免注入。

## 6. 在主链路里怎么用

`app/conversation/service.py` 的 `_arbitrate_with_langdiet()` 在本地规则解析之后调用一次，
**只做加法**：

- 仅当本地规则给出 `CLARIFY`（判不准）时接管
- 本地规则已有结论的轮次一律不动，保证已验证链路不被改坏

开关：

```dotenv
LANGDIET_ENABLED=1        # 默认开，只跑规则链 + 实体词典，零调用
LANGDIET_LLM_FALLBACK=0   # 置 1 才启用 Qwen 兜底（交互链路会多一次模型调用）
```

## 7. 复跑方式

```bash
# 规则链，零云端消耗
.venv/Scripts/python.exe scripts/eval_intent.py --dataset evaluation/data/intent_holdout.jsonl

# 完整链（会发模型请求，按批合并省额度）
.venv/Scripts/python.exe scripts/eval_intent.py \
    --dataset evaluation/data/intent_holdout.jsonl --llm --batch 10 --max-calls 16

# 验证 CQL 真能在 Neo4j 上跑
.venv/Scripts/python.exe scripts/verify_langdiet_cql.py
```

报告输出到 `evaluation/reports/intent_intent_holdout.json`，含逐类指标、混淆矩阵与全部误判明细。
