# 老源图像网关（Laoyuan Image）

基于 FastAPI 的账号制图像生成网关：通过 MCP 连接上游生图服务，提供登录、配额、生成队列、我的创作、在线画廊和管理后台。

## 启动

```bash
cd /opt/laoyuan-image
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 7866 \
  --proxy-headers --forwarded-allow-ips=127.0.0.1
```

首次启动时会在 `data/` 下创建数据库并生成管理员凭据：

- 数据库：`data/app.db`（SQLite，WAL 模式）
- 管理员凭据：`data/admin-credentials.txt`（权限 `0600`，包含用户名 `admin`、随机初始密码和生成时间）
- 管理员首次登录后必须修改密码

健康检查：

```bash
curl http://127.0.0.1:7866/healthz
# {"status":"ok","mcp":"ok"} 或 {"status":"ok","mcp":"disconnected"}
```

`mcp` 字段表示上游 MCP 端点是否响应 `initialize`，探测结果缓存 30 秒。

## 生产部署（systemd + nginx + HTTPS）

部署文件在 `deploy/`：

- `deploy/laoyuan-image.service`：systemd 服务，服务名 `laoyuan-image`，以 `ubuntu` 用户运行，监听 `127.0.0.1:7866`。
- `deploy/nginx.conf`：nginx 站点，`server_name image.example.com`，反代到 `127.0.0.1:7866`，`client_max_body_size 20m`。
- `deploy/deploy.sh`：幂等部署脚本，覆盖 venv、systemd、DNS 检查、nginx、certbot 与健康检查。

以下步骤会修改系统状态，**执行前必须获得用户明确批准**：

```bash
cd /opt/laoyuan-image

# 1. 依赖
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 2. systemd（服务名 laoyuan-image）
sudo cp deploy/laoyuan-image.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now laoyuan-image

# 3. nginx（需先有 DNS A 记录：image.example.com -> YOUR_SERVER_IP）
sudo cp deploy/nginx.conf /etc/nginx/sites-available/image
sudo ln -sfn /etc/nginx/sites-available/image /etc/nginx/sites-enabled/image
sudo nginx -t && sudo systemctl reload nginx

# 4. 证书
sudo certbot --nginx -d image.example.com
```

也可以直接执行 `bash deploy/deploy.sh`（幂等，仍需批准；`SKIP_CERTBOT=1` 可跳过证书步骤，`DNS_ONLY_CHECK=1` 只检查 DNS）。

验证：

```bash
curl -s https://image.example.com/healthz
# {"status":"ok","mcp":"ok"} 或 {"status":"ok","mcp":"disconnected"}
```

管理员初始凭据在 `data/admin-credentials.txt`（权限 `0600`），首次登录后必须改密。数据备份与恢复见下文「备份与恢复」。

## 环境变量

本服务没有必需的密钥类环境变量，敏感配置通过文件引用：

| 变量 | 说明 |
| --- | --- |
| `FAKE_MCP=1` | 开发/测试用，使用内置假 MCP，不访问真实上游 |

运行时参数存放在 `data/config.json`（不存在时使用内置默认值；首次在管理后台保存模型设置时会自动创建，权限 `600`）。可用键及默认值：

| 键 | 默认值 | 说明 |
| --- | --- | --- |
| `port` | `7866` | 服务端口（实际监听端口以 uvicorn 参数为准） |
| `mcp_url` | `http://127.0.0.1:3425/mcp/magpie/image` | 上游 MCP 端点 |
| `default_model` | `workbuddy-ai/hy-image-3.5` | 默认模型（须在 `allowed_models` 中） |
| `allowed_models` | 见 `app/config.py` | 对普通用户开放的模型列表 |
| `retention_days` | `7` | 「我的创作」保留天数 |
| `default_daily_limit` | `50` | 新用户每日生成张数 |
| `generation_concurrency` | `2` | 生成任务并发数 |
| `max_reference_images` | `4` | 单次请求参考图上限 |
| `max_upload_mb` | `10` | 单张参考图大小上限（MB） |
| `session_days` | `7` | 登录会话有效期 |

### 模型管理

`allowed_models` 与 `default_model` 建议通过管理后台调整，不必手改文件：

- `GET /api/admin/models`（管理员）：从 MCP `tools/list` 读取 `generate_image` 的 `model.enum` 得到 `available`，同时返回当前 `enabled` 与 `default_model`。MCP 不可用时 `available` 为空、`error` 给出原因，`enabled`/`default_model` 仍返回已保存配置。
- `PATCH /api/admin/models`（管理员，需 CSRF）：body 为 `{"enabled_models": [...], "default_model": "..."}`。模型必须在 `available` 中；MCP 不可用时只接受当前已启用的模型。保存后写入 `data/config.json`，重启仍生效。
- `GET /api/models`（登录用户）：返回 `{"models": [{"id", "label"}], "default_model"}`，只包含管理员启用的模型；提交生成时后端同样按该列表校验，未启用的模型返回 400 `model not allowed`。


### 取消生成

`POST /api/generations/{id}/cancel`（需登录 + CSRF，仅任务 owner 或管理员）：

- `queued` 任务：立即置为 `failed`（`error` 为 `cancelled by user`），退回预扣额度。
- `running` 任务：尽力中断进行中的 MCP 调用并置为 `failed`、退回额度；worker 本身继续消费后续队列。
- 已结束（`succeeded`/`failed`）或不存在：返回 `409 generation not active` / `404`，不会重复退款。
- 成功返回 `{"ok": true, "status": "failed"}`。

## 安全说明

- 除 `/api/auth/login` 外，所有 `/api/*` 请求要求登录；写操作（POST/PUT/PATCH/DELETE）要求 `X-CSRF-Token` 请求头，值与 `ly_csrf` cookie 一致。
- 强制改密：用户处于 `must_change_password` 状态时，仅可访问 `/api/auth/me`、`/api/auth/logout`、`/api/auth/change-password`，其他 API 返回 403 `password_change_required`。该 gate 只覆盖 `/api/*`；`/media/*` 仍要求登录且按资源 owner/admin 权限校验。
- 生成媒体仅本人或管理员可访问；画廊媒体仅登录用户可见。
- 上传文件校验文件名（拒绝路径穿越）与图片 MIME，并用 Pillow 实际解码。
- 统一安全响应头：`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: no-referrer`、CSP。

## 备份与恢复

数据都在 `data/` 目录：`app.db`、`app.db-wal`、`app.db-shm`、`images/`、`uploads/`、`creations/`、`gallery/`、`thumbs/` 和 `config.json`。

手动备份（推荐停服后打包，确保 SQLite WAL 已落盘）：

```bash
# 1. 停止服务（需要用户批准）
sudo systemctl stop laoyuan-image

# 2. 打包整个 data 目录
tar -czf /opt/laoyuan-image-backup-$(date +%F).tar.gz \
  -C /opt/laoyuan-image data

# 3. 启动服务（需要用户批准）
sudo systemctl start laoyuan-image
```

在线备份也可使用 SQLite 备份命令，并单独复制媒体目录：

```bash
sqlite3 data/app.db ".backup 'data/app-backup.db'"
tar -czf images-backup-$(date +%F).tar.gz -C data images uploads creations gallery thumbs
```

恢复时停服，将备份内容还原到 `data/` 对应位置后再启动，并确认文件权限（`admin-credentials.txt` 保持 `0600`）。

## 测试

```bash
.venv/bin/pytest -q
```
