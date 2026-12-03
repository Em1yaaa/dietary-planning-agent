# 家庭健康膳食与智慧厨房升级


家庭总分和成员周/月趋势位于家庭健康页；个人、全家或指定成员可生成独立营养报告并导出 PDF。管理员查看按户汇总的榜单和趋势。

## 原阶段记录

## 1. 产品定位

系统由个人菜谱推荐升级为家庭健康膳食与智慧厨房辅助系统。核心闭环为：家庭成员健康信息 → 家庭共餐决策 → 真实菜谱 → 家庭食材 → 购物准备 → 厨电适配建议 → 实际烹饪。

系统提供饮食与生活方式辅助信息，不用于疾病诊断或替代医生诊疗；当前没有接入真实方太 IoT 控制协议，因此只提供设备适配建议。

## 2. 总体架构

```text
体检报告 / 家庭成员 / 健康目标
              ↓
Health Document Pipeline
              ↓
用户确认的 HealthMetricRecord
              ↓
HealthDietRuleEngine（已审核规则）
              ↓
HouseholdHealthAggregator
              ↓
共享菜 + 成员差异说明
              ↓
冰箱准备度 + 厨电适配建议
```

新增代码集中在 `app/household_health/`，并复用现有 SQLAlchemy 数据库、推荐服务、Conversation V2、安全校验和真实菜谱仓库，没有另建一套聊天系统。

## 3. 体检报告处理

流程为：文件类型与签名校验 → 随机文件名存储 → PDF 文本提取或视觉模型只做可见文字转写 → 通用中文指标解析 → 指标本体标准化 → 展示识别结果 → 用户确认 → 写入正式健康记录。

支持 PDF、JPG、JPEG、PNG 和 WebP，单文件最大 8MB。PDF 优先读取原生文字；扫描件或图片在配置千问视觉模型时进行转写。视觉模型只能转写报告中清晰可见的指标、数值、单位与参考区间，不能补全缺失信息或生成诊断。

如启用云端视觉模型，扫描件内容会发送到项目所配置的模型服务商，部署方必须在隐私政策中告知用户；不配置视觉模型时，系统只进行本地 PDF 文字提取，不会为了“识别成功”而猜测数据。用户可删除报告，删除操作会同时移除私有原文件和派生指标记录。

当前通用指标包括：收缩压、舒张压、空腹血糖、糖化血红蛋白、尿酸、总胆固醇、甘油三酯、低密度脂蛋白、高密度脂蛋白、BMI、ALT、AST 和肌酐。系统保留原始指标名、原始单位和报告自身参考区间。

## 4. 医疗安全

- `diagnosed_conditions` 仅保存用户明确录入的医生诊断。
- `HealthMetricRecord` 保存观察到的检验结果；单次异常不会自动转化为疾病诊断。
- 自动识别结果默认 `NEEDS_CONFIRMATION`，确认前不进入推荐。
- 参考范围优先使用报告打印值；缺失时保持 `UNKNOWN`，不伪造医院参考范围。
- 明显异常仅显示“指标需要关注”，并建议结合报告和医生意见。
- 原始报告不进入 Neo4j，不写前端 `localStorage`，日志不记录报告全文。

## 5. 健康规则与证据

`HealthDietRuleEngine` 只执行 `APPROVED` 且启用的规则。规则包含触发条件、膳食策略、优先级、适用人群、发布机构、文件名、年份和链接。初始规则来源于世界卫生组织健康饮食/钠摄入指南及国家卫生健康委员会公开食养指南。

大模型可以解释已命中的规则，但不能现场生成医疗规则并将其作为事实。

## 6. 家庭健康聚合

`HouseholdHealthAggregator` 将家庭需求分为共同硬约束、成员个体约束、共享偏好和冲突。优先级为：过敏安全 > 明确诊断相关限制 > 明确忌口 > 儿童与特殊阶段安全 > 健康目标 > 个体偏好 > 食材利用 > 口味。

共餐算法不把全部需求做简单交集，而是先生成满足全员硬约束的一桌共享菜，再为儿童成长、控糖、控盐、减脂、增肌、老年友好等目标给出成员差异说明。没有权威营养数据、食材克重和份量时，`numeric_nutrition` 保持 `null`。

## 7. Conversation V2 融合

家庭对话接口为 `POST /api/v1/household-conversations/{conversation_id}/turns`。参与成员、昵称、关系、健康目标、过敏信息和已确认关注指标会进入现有 Conversation State。既有结构化语义、指代解析、约束归并、最小修改、硬约束校验、原子提交与事实化回复机制继续生效。用户明确提到冰箱或厨电时，系统会读取当前账号的真实家庭食材和已登记设备上下文；菜品响应同时返回已有/缺失食材和设备适配建议。

## 8. 智慧厨房

`Appliance` 支持冰箱、烤箱、蒸箱、蒸烤一体机、灶具和其他设备。`ApplianceMatcher` 依据真实菜谱的烹饪方式匹配已登记设备：蒸制匹配蒸箱/蒸烤一体机，烤制匹配烤箱/蒸烤一体机，炒煎煮炖匹配灶具。

只有菜谱或审核数据已有可靠参数时才展示时间/温度。接口明确返回 `ADVICE_ONLY`，不会显示“设备已启动”等虚假执行状态。

## 9. 权限与隐私

普通用户只能访问自己创建的家庭、成员、报告、指标与设备。跨账号访问统一返回 404，避免泄露资源标识。管理员仪表盘只提供聚合、脱敏的报告数量、解析成功率、待确认数量与关注项分布；原报告没有管理后台直出接口。

管理员“健康知识规则”页面只管理规则审核状态、启停和证据元数据，不展示个人报告。规则变更写入管理员审计日志。

## 10. 新增接口

- `GET/POST /api/v1/households`
- `GET /api/v1/households/{id}`
- `POST /api/v1/households/{id}/members`
- `GET /api/v1/household-members/{id}`
- `PUT /api/v1/household-members/{id}/goals`
- `POST /api/v1/health-reports`
- `GET /api/v1/health-reports/{id}`
- `POST /api/v1/health-reports/{id}/confirm`
- `DELETE /api/v1/health-reports/{id}`
- `GET/POST /api/v1/households/{id}/appliances`
- `GET /api/v1/households/{id}/recipes/{recipe_id}/appliance-suggestions`
- `POST /api/v1/household-plans`
- `POST /api/v1/household-conversations/{conversation_id}/turns`
- `GET/PATCH /api/v1/admin/health-rules`
- `GET /api/v1/admin/health-dashboard`

## 11. 数据库变化

新增 `households`、`household_members`、`member_health_goals`、`health_reports`、`health_metric_records`、`health_knowledge_rules`、`appliances`、`recipe_appliance_profiles` 和 `household_meal_plans`。当前继续通过 SQLAlchemy `create_all` 做向前兼容增量建表，不删除、不覆盖既有 SQLite 数据。后续多人协作和频繁结构升级时建议引入 Alembic。

## 12. 环境变量

```env
# 图片/扫描报告的可选视觉转写模型
QWEN_VISION_MODEL=qwen-vl-plus
```

未配置视觉模型或调用失败时，报告保持待确认状态，不猜测指标。

## 13. 已知边界

- 未获得某一家医院的私有字段规范，因此当前只称为“通用中文体检报告兼容层”。
- 暂无完整权威营养数据库和食材克重，营养评价保持定性模式。
- 暂无方太开放 IoT API，设备能力为建议模式。
- 自动 OCR/视觉转写质量受扫描清晰度影响，所有数据必须由用户确认。

## 14. 验证结果

- 后端全量回归：`270 passed`。
- 家庭健康专项：报告保守解析、家庭冲突协调、跨账号隔离、建议模式厨电、报告级联删除均通过。
- 静态检查：Ruff 通过；新增后端模块 MyPy 通过。
- 前端：TypeScript 与 Vite 生产构建通过。
