# Harness

`python -m evaluation.harness.run` 真实加载 2000 菜谱、50 用户和 20 组对话，生成数据质量、用户安全扫描、逐轮对话和 latest 报告。性能数字均为实际执行。

管理端读 latest.json。扩展 256 条是本地意图字段断言。真实模型对话与分类留出集分别保存逐条记录。

