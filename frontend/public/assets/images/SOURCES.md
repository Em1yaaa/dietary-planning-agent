# 本地图片来源说明

## 用户头像

50 张头像均在开发阶段从中文社交平台豆瓣的公开头像分享帖下载，并保存为本地文件。前端运行时只读取 `avatars` 目录，不会请求外部图片地址。

- https://www.douban.com/group/topic/250130144/
- https://www.douban.com/group/topic/248176784/
- https://www.douban.com/group/topic/227306803/
- https://www.douban.com/group/topic/217155764/

`avatars/source-map.txt` 记录了每个本地文件对应的原始公开图片地址，便于后续审查或替换。

## 菜品图片

最初的 12 张图片来自项目已有的四列三行拼图 `recipes/recipe-page-1.png`，按从左至右、从上至下的顺序切成 `recipes/recipe-01.jpg` 至 `recipe-12.jpg`。每张为 362 × 362 像素。原项目将它们记为“项目专用视觉素材”，未记录具体作者与原始发表链接。

每道菜使用稳定的菜谱 ID 在 `app/product/recipe_images.json` 中查找配图，并核对菜名。管理员上传的图片优先。豆果美食照片记录了来源菜谱标题、原页、原图及与本菜谱相符的食材。详情页提供来源链接。来源索引包括[豆果美食](https://www.douguo.com/)和[公开菜谱索引](https://gitcode.com/Universal-Tool/b95dc)。

按原配方生成的成品示意图使用独立的 `illustration` 类型，展示时标明“成品示意图”。操作或测试条目沿用原有文字封面。新增图片使用本地 WebP。来源照片按原图尺寸等比缩小，详情图长边最多 768 像素，列表图最多 432 像素，小图复用同一个文件。
