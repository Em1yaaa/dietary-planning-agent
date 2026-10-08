# 本地图片来源说明

## 用户头像

50 张头像均在开发阶段从中文社交平台豆瓣的公开头像分享帖下载，并保存为本地文件。前端运行时只读取 `avatars` 目录，不会请求外部图片地址。

- https://www.douban.com/group/topic/250130144/
- https://www.douban.com/group/topic/248176784/
- https://www.douban.com/group/topic/227306803/
- https://www.douban.com/group/topic/217155764/

`avatars/source-map.txt` 记录了每个本地文件对应的原始公开图片地址，便于后续审查或替换。

## 菜品图片

第一页 12 道菜品图片为项目专用视觉素材，保存在 `recipes` 目录。菜谱名称、食材、来源行与推荐逻辑仍以原始菜谱数据为准，图片仅用于界面展示。
