# 数据设计

`RecipeDataAdapter` 读取正式四字段 CSV；稳定 ID 由名称、食材、步骤的规范内容 SHA-256 生成。每条记录保存 source_file、source_row、content_hash。允许空步骤、空 label 和同名不同菜谱。

