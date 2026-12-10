# Laoyuan Image / 老源图像网关

一个基于 **FastAPI + SQLite** 的账号制 AI 图像生成网关。它通过 MCP 连接上游生图服务，把“模型调用、配额、队列、图片存储、分享”收拢到一个轻量 Web 应用里，适合小团队内部使用。

> 这是公开版本仓库。部署时请把文中的 `example.com`、`/opt/laoyuan-image` 等示例值替换成你自己的域名和路径。

## 功能

- **账号制登录**：首次启动自动生成管理员账号与随机密码；普通用户只能由管理员创建，不开放注册。
- **每日配额**：按用户设置每日生成张数，生成失败或主动取消会自动退回额度。
- **在线画图**：提示词、模型、尺寸、分辨率、质量、生成张数；支持最多 4 张参考图。
- **取消生成**：生成中的主按钮会切换为“取消生成”，可中断排队中或运行中的任务。
- **我的创作**：生成结果可保存到个人创作，默认保留 7 天，支持下载和删除。
- **在线画廊**：用户可把作品和提示词发布到画廊；其他登录用户可查看大图、复制提示词、同款生成，或把图片加入参考图。
- **管理后台**：用户管理、每日额度、使用统计、画廊审核、MCP 模型发现与启用/禁用。
- **安全基线**：scrypt 密码哈希、HttpOnly 会话、CSRF 校验、登录限流、强制首次改密、媒体访问控制、统一安全响应头。

## 技术栈

| 层 | 选型 |
| --- | --- |
| Web 框架 | FastAPI + Uvicorn |
| 数据库 | SQLite（WAL） |
| 上游协议 | MCP（JSON-RPC / Streamable HTTP） |
| 图片处理 | Pillow（缩略图、格式校验） |
| 前端 | 原生 HTML / CSS / JavaScript，无构建步骤 |
| 部署 | systemd + nginx + HTTPS（可选） |

## 快速开始

环境要求：Python 3.11+。

```bash
git clone https://github.com/rran1g/laoyuan-image.git
cd laoyuan-image

python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 本地开发：使用内置假 MCP，不访问真实上游
FAKE_MCP=1 .venv/bin/uvicorn app.main:app \
  --host 127.0.0.1 --port 7866 --reload
```

打开 <http://127.0.0.1:7866>。

首次启动会在 `data/` 下创建数据库和管理员凭据：

- `data/app.db`：SQLite 数据库
- `data/admin-credentials.txt`：管理员用户名、随机初始密码和生成时间，权限 `0600`

管理员首次登录后必须修改密码。普通用户由管理员在后台创建，创建时会显示一次性初始密码。

### 连接真实 MCP

默认配置指向本机 MCP 端点。要连接自己的生图服务，创建 `data/config.json`：

```json
{
  "mcp_url": "http://127.0.0.1:9000/mcp/image"
}
```

然后重启服务。管理员登录后进入「管理后台 → 生图模型」，点击「从 MCP 刷新」，勾选允许普通用户使用的模型并设置默认模型。

> MCP 返回的图片 URL 通常有时效（例如 1 小时）。本项目在“保存到我的创作”和“发布到画廊”时会复制一份独立文件，因此不会依赖上游临时 URL 长期可用。

## 配置

配置文件为 `data/config.json`，不存在时使用内置默认值；首次在管理后台保存模型设置时会自动创建，权限 `0600`。

| 键 | 默认值 | 说明 |
| --- | --- | --- |
| `port` | `7866` | 记录用端口；实际监听端口以 Uvicorn 启动参数为准 |
| `mcp_url` | 本机 MCP 端点 | 上游 MCP 服务地址 |
| `default_model` | 由内置配置决定 | 默认模型，必须包含在 `allowed_models` 中 |
| `allowed_models` | 由内置配置决定 | 普通用户可见、可用的模型列表 |
| `retention_days` | `7` | 「我的创作」保留天数 |
| `default_daily_limit` | `50` | 新用户默认每日生成张数 |
| `generation_concurrency` | `2` | 后台生成任务并发数 |
| `max_reference_images` | `4` | 单次请求参考图上限 |
| `max_upload_mb` | `10` | 单张参考图大小上限（MB） |
| `session_days` | `7` | 登录会话有效期 |

环境变量：

| 变量 | 说明 |
| --- | --- |
| `FAKE_MCP=1` | 开发/测试用，使用内置假 MCP，不访问真实上游 |

## 目录结构

```text
app/
  main.py          # FastAPI 应用、静态资源、安全头、健康检查
  auth.py          # 登录、会话、CSRF、改密 gate、登录限流
  users.py         # 用户管理
  generation.py    # 生成任务、队列、配额、取消、模型目录
  mcp_client.py    # MCP JSON-RPC 客户端
  storage.py       # 图片落盘、缩略图、清理
  creations.py     # 我的创作
  gallery.py       # 画廊发布、列表、下架/删除
  admin.py         # 管理后台 API
  db.py            # SQLite schema 与连接
  config.py        # 运行配置、模型标签、原子写入
  static/          # 原生前端
deploy/            # systemd / nginx / 部署脚本示例
tests/             # pytest
data/              # 运行时数据（已被 .gitignore 忽略）
```

## 主要 API

所有 `/api/*` 接口默认要求登录；写操作还要求请求头 `X-CSRF-Token` 与 `ly_csrf` cookie 一致。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/auth/login` | 登录 |
| `POST` | `/api/auth/logout` | 退出 |
| `GET` | `/api/auth/me` | 当前用户 |
| `POST` | `/api/auth/change-password` | 修改密码 |
| `GET` | `/api/models` | 当前用户可用的模型目录 |
| `POST` | `/api/generations` | 创建生成任务（multipart，支持参考图） |
| `GET` | `/api/generations/{id}` | 查询任务状态与结果 |
| `POST` | `/api/generations/{id}/cancel` | 取消生成并退回额度 |
| `GET` | `/api/generations/quota` | 今日配额摘要 |
| `GET` | `/api/creations` | 我的创作列表 |
| `POST` | `/api/creations` | 保存生成结果到我的创作 |
| `DELETE` | `/api/creations/{id}` | 删除创作 |
| `GET` | `/api/gallery` | 画廊列表 |
| `POST` | `/api/gallery` | 发布作品到画廊 |
| `DELETE` | `/api/gallery/{id}` | 作者删除自己的画廊作品 |
| `GET/PATCH` | `/api/admin/models` | 管理员查看/更新模型目录 |
| `GET/PATCH` | `/api/admin/gallery/{id}` | 管理员隐藏/恢复画廊作品 |

健康检查：

```bash
curl http://127.0.0.1:7866/healthz
# {"status":"ok","mcp":"ok"}
# {"status":"ok","mcp":"disconnected"}
```

`mcp` 字段表示上游 MCP 是否响应 `initialize`，结果会短暂缓存。

## 安全说明

- 密码使用 `hashlib.scrypt` 加盐哈希，不保存明文。
- 会话 cookie 为 `HttpOnly`、`SameSite=Lax`，生产环境启用 `Secure`。
- 所有写请求校验 CSRF token。
- 登录按 IP + 用户名限流；失败会写入审计日志。
- 处于 `must_change_password` 状态的用户只能访问改密相关接口。
- 生成媒体仅本人或管理员可访问；画廊媒体仅登录用户可见。
- 上传文件校验文件名、MIME，并用 Pillow 实际解码，拒绝路径穿越。
- 统一响应头：`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: no-referrer` 和 CSP。
- `data/` 被 `.gitignore` 忽略，不会把数据库、图片、管理员凭据或运行配置提交到仓库。

## 部署示例

以下步骤会修改系统状态，执行前请确认服务器环境并做好备份。

```bash
# 1. 准备代码和依赖
sudo mkdir -p /opt/laoyuan-image
sudo chown "$USER":"$USER" /opt/laoyuan-image
# 将项目放到 /opt/laoyuan-image，然后：
cd /opt/laoyuan-image
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 服务默认以 www-data 运行，需要可写 data/ 目录
sudo mkdir -p /opt/laoyuan-image/data
sudo chown -R www-data:www-data /opt/laoyuan-image/data

# 2. 调整 deploy/ 中的路径和域名
#    - deploy/laoyuan-image.service（如不用 www-data，请同步修改 User/Group）
#    - deploy/nginx.conf（server_name 改成你的域名）

# 3. systemd
sudo cp deploy/laoyuan-image.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now laoyuan-image

# 4. nginx
sudo cp deploy/nginx.conf /etc/nginx/sites-available/laoyuan-image
sudo ln -sfn /etc/nginx/sites-available/laoyuan-image /etc/nginx/sites-enabled/laoyuan-image
sudo nginx -t && sudo systemctl reload nginx

# 5. HTTPS（可选）
sudo certbot --nginx -d image.example.com
```

也可以参考 `deploy/deploy.sh` 的幂等部署流程。脚本中的域名、路径、证书邮箱都是示例值，使用前请替换。

验证：

```bash
curl -s https://image.example.com/healthz
```

## 测试

```bash
.venv/bin/pytest -q
```

当前测试覆盖认证、限流、CSRF、用户管理、生成队列与取消、配额退款、MCP 解析、存储清理、创作保留期、画廊权限和管理员模型配置。

## 备份与恢复

运行时数据都在 `data/`：

```text
data/
  app.db
  app.db-wal
  app.db-shm
  images/        # 生成原图
  thumbs/        # 缩略图
  creations/     # 我的创作副本
  gallery/       # 画廊副本
  uploads/       # 参考图临时文件
  config.json    # 运行配置
```

推荐停服后打包，确保 SQLite WAL 已落盘：

```bash
sudo systemctl stop laoyuan-image
tar -czf laoyuan-image-backup-$(date +%F).tar.gz -C /opt/laoyuan-image data
sudo systemctl start laoyuan-image
```

恢复时停服，把备份内容还原到 `data/` 对应位置，并确认 `data/admin-credentials.txt` 权限为 `0600`。

## 说明与限制

- 「我的创作」默认 7 天后过期；画廊作品在发布时会复制独立文件，不随创作过期。
- 生成结果依赖上游 MCP 的可用性和模型列表；MCP 离线时管理员无法刷新模型，但已保存的启用列表仍可使用。
- 画廊和创作图片占用磁盘空间，生产环境建议定期备份并监控 `data/` 容量。
- 前端无构建步骤，修改 `app/static/` 后刷新页面即可生效。
- 本项目未附带开源许可证；如需复用、分发或商用，请先联系仓库作者。