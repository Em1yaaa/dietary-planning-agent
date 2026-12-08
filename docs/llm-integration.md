# 推荐对话模型与平台切换

## 模型配置

根目录有三个以「切换-百炼」开头的按钮，分别选用 `deepseek-v4.1-flash-1017`、`deepseek-v4.1-flash` 和 `qwen4-max`，共用百炼兼容接口和已有的 `DASHSCOPE_API_KEY`。每个按钮固定推荐对话的意图解析和文本回复模型。启动器会重启项目后端，规划页保存在内存中的当前对话上下文随之清空。需要留存的菜单可先保存为方案，再在两次对话之间切换。

第四个按钮 `切换-DeepSeek官方.cmd` 使用 `https://api.deepseek.com` 上的 `deepseek-flash`。在根目录 `.env.local` 的 `DEEPSEEK_API_KEY=` 后填入官方平台密钥并保存，然后双击此按钮。密钥为空时，启动器会保留当前选项。官方平台的调用使用该平台账户余额，需手动切入。[DeepSeek 官方 API 文档](https://api-docs.deepseek.com/zh-cn/)

每次切换前都会用一条真实请求自检目标模型：能连通但返回了解析不了的 JSON 时，切换会被取消、原模型保留，避免切过去之后每轮对话都提示「本轮未修改菜单」。自检消耗一次调用；需要跳过时给 `switch_model.py` 加 `--skip-check`。`qwen4-max` 在百炼兼容模式下不遵守 `response_format: json_object`（会改回 JSON 数组），因此结构化请求改为用提示词约束输出骨架，解析侧同时兼容单元素数组和正文夹杂 JSON。

如果百炼只用于免费测试，可在百炼控制台的「免费额度」页面逐个检查剩余额度，提前为有额度的模型开启「免费额度用完即停」。关闭该开关时，百炼会在免费额度用完后按量计费。[百炼免费额度说明](https://help.aliyun.com/zh/model-studio/new-free-quota)

服务关闭时可以预选模型，下次一键启动时生效。运行 `切换推荐模型.cmd status` 查看保存的选择，访问后端 `/health` 查看运行中的平台和模型。使用终端时可运行 `.venv\Scripts\python.exe scripts\switch_model.py qwen4-max --apply`，将模型名换为另外两个百炼 ID 或 `deepseek-official` 即可选择其他入口。

已有脚本仍可传入 `test` 选择百炼 `deepseek-v4.1-flash`，或传入 `demo` 使用旧版 `QWEN_MODEL`、`QWEN_INTENT_MODEL`、`QWEN_REPLY_MODEL` 和备用模型配置。显式设置的 `BAILIAN_TEXT_MODE` 优先于磁盘预选项，使用双击入口前应移除该覆盖。体检报告识图使用独立的百炼视觉模型 `QWEN_VISION_MODEL`。

[配置与启动](../README.md)
