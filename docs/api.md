# API

`GET /health`，`POST /v1/recommendations/single`，`POST /api/v1/household-plans`，`POST /v1/conversations/{id}/turns`。响应包含 menu、constraints、conflicts、validation、provenance 与医疗声明。

## 管理员工作台

- `GET /api/v1/admin/family-rankings` 默认按当日家庭总分排序，传入 `sort_by=average` 可按人均分排序，同分并列。响应返回统计日期以及每户的账号、名次、人数、总分、人均分和名次变化。人均分四舍五入到一位小数，名次变化按当前家庭成员和同一排序口径与七天前比较，正值表示上升。家庭成员的身份和健康明细仅限所属家庭访问。
- `GET /api/v1/admin/dashboard?days=7` 提供运营统计，支持 7 天和 30 天。活动按北京时间归日。
- `GET /api/v1/evaluation/latest` 读取最近一次完整评测，`POST /api/v1/evaluation/run` 运行新评测。这两个入口均要求管理员登录。
- 家庭成员、体检数据、个人健康报告和家庭计划仅供所属家庭账号访问。管理员可以管理账号状态，家庭用户在自己的账号内修改密码。

