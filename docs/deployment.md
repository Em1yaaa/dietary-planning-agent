# Windows 便携部署

## 推荐方式

1. 在开发电脑运行 `powershell -ExecutionPolicy Bypass -File scripts/build_portable_package.ps1`。
2. 将 `dist` 中最新的 `Fotile-Dietary-Portable-*.zip` 复制到服务器并完整解压。
3. 服务器已有系统时，复制回原服务器的 `.env.local`（推荐）或 `.env`、`data/fotile_product.db` 和上传图片目录。
4. 新服务器把 `.env.example` 复制为 `.env.local`，填写千问 API Key、Neo4j 密码以及初始账号密码。
5. 确保已安装 Python 3.11+ 和 Neo4j 5.x。部署包已包含前端生产构建，服务器运行时不要求 Node.js 或 `node_modules`。
6. 首次部署或覆盖升级时双击 `一键部署.cmd`。它会停止旧前后端但保留 Neo4j，重建从其他电脑复制来的 `.venv`，安装 `requirements.txt` 与当前项目，检查 OR-Tools/Neo4j Driver，并启动全部服务。
7. 日常使用只需双击 `一键启动.cmd`；访问 `http://服务器IP:5173`，停止时双击 `一键停止.cmd`。

## 可保留的数据

- `.env.local` 或 `.env`：机器专属配置与密钥。
- `data/fotile_product.db`：账号、冰箱、计划、清单、收藏和管理数据。
- `frontend/public/assets/images/recipes/uploads`：管理员上传的菜谱图片。
- Neo4j 安装目录和数据库目录：不随应用代码覆盖。

启动器、数据路径和前端 API 地址均根据当前项目位置或浏览器主机动态计算，不依赖开发电脑盘符。复制自其他位置的 `.runtime` 状态会被忽略，复制来的虚拟环境会在目标机器重新建立。

如果 Neo4j 采用 ZIP 解压安装且没有注册 Windows 服务，可在 `.env` 中增加 `NEO4J_HOME=Neo4j安装目录`。部署日志和启动日志位于 `.runtime/logs`，部署结果记录在 `.runtime/deployment.json`。

默认 CORS 策略允许 localhost 与 RFC1918 私有网络地址。需要进一步限制时，在 `.env.local` 中设置 `CORS_ORIGINS` 或 `CORS_ORIGIN_REGEX`。

