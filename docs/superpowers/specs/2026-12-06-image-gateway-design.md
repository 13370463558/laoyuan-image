# 生图网关（laoyuan-image）设计文档

- 日期：2026-12-06
- 状态：待审批
- 仓库：`/opt/laoyuan-image`

## 1. 意图与背景

为内部小团队做一个私有的「生图门户」。所有生成统一调用本机 Magpie image MCP：

`http://127.0.0.1:3425/mcp/magpie/image`

MCP 提供 `generate_image`、`generate_video`、`generation_result` 三个工具。首版只使用 `generate_image` 和 `generation_result`。

本机已有一个独立项目 `image-board`（`board.example.com`），但它走的是 agentscope-gateway 的 OpenAI 兼容接口，不是 Magpie MCP；且只有匿名邀请码，没有账号体系、画廊和管理后台。新项目 `laoyuan-image` 是空仓库，将独立建设，不替换现有 `image-board`。

## 2. 目标

1. 管理员账号由系统首次启动时随机生成，凭据写入仅本机用户可读的文件；其他用户只能由管理员创建。
2. 登录、退出、修改密码；首次登录强制改密；管理员可重置密码、禁用、启用、删除用户。
3. 在线画图：提示词 + 最多 4 张参考图 + 模型/尺寸/分辨率/质量/张数参数；异步生成，页面显示排队、生成中、成功、失败状态。
4. 生成结果支持：下载原图、保存到「我的创作」、分享到「在线画廊」、删除。
5. 在线画廊：登录用户可浏览所有人分享的图片和提示词；点开可复制提示词、可一键「同款生成」；作者可取消分享，管理员可隐藏/删除。
6. 我的创作：显示用户主动保存的图片，保存后保留 7 天，自动清理；支持查看、下载、删除。
7. 每用户每日生成额度默认 50 张（按生成张数 n 累计），管理员可按用户调整；全局生成并发默认 2。
8. 部署到新子域 `image.example.com`，应用监听 `127.0.0.1:7866`，systemd 管理，nginx + certbot 提供 HTTPS。

## 3. 非目标

- 不做公开注册，不做匿名使用。
- 不做手绘画布、局部重绘（inpaint）、蒙版编辑。
- 首版不做视频生成（MCP 的 `generate_video` 不接入）。
- 首版不做公开匿名分享链接；画廊仅登录可见。
- 首版不做计费、支付、套餐。
- 不替换或修改现有 `image-board`。
- 首版不提供 OpenAI 兼容 API（如后续要给脚本调用，再加用户 API key 层）。

## 4. 约束与已知事实

- MCP 的图片 URL 只保留约 1 小时，且生成超过约 20 秒会先返回任务 id，需要轮询 `generation_result`。网关必须在生成成功后立即下载图片并落盘，不能保存 Magpie URL 作为长期地址。
- MCP `generate_image` 的模型枚举：`workbuddy-ai/hy-image-3.5`（当前 Magpie 默认）、`workbuddy/hunyuan-image-alpha`、`hhj/agnes-image-2.5-flash`、`qwen/qwen-image-3.0`。
- `reference_images` 支持 http(s) URL 或 data URL；网关统一转成 data URL 传入，避免依赖 Magpie 本机路径。
- 已通过 live `tools/list` 与 `magpie tools generate_image` 确认入参 schema（见 6.6.1）；MCP 工具结果统一是 `{"content":[...], "isError":bool}` 结构。
- 服务器：Ubuntu 24.04，aarch64，2 核 / 11 GiB / 96 GiB；Python 3.12、Node 24、Docker 可用。
- 现有 nginx 已服务 `board.example.com` 等站点；新子域目前没有 DNS 记录，需要新增 A 记录并单独申请证书。
- 图片生成是付费调用，必须有配额和并发保护。

## 5. 实现方案比较

### 方案 A：Python FastAPI + SQLite + 原生 JS/CSS（已选）

- 后端用 FastAPI + uvicorn；SQLite（WAL）做业务数据；MCP 用轻量 JSON-RPC over HTTP 客户端；`asyncio` 后台任务队列；Pillow 做图片校验和缩略图。
- 前端是单页应用，原生 HTML/CSS/JS，无构建步骤；沿用现有 `image-board` 的暗色工作室风格和交互习惯。
- 部署：Python venv + systemd + nginx + certbot。
- 优点：与现有服务器环境最匹配，依赖少，2 核机器上开销低，部署简单，图片落盘/清理模式已有成熟参考。
- 缺点：前端需要手写，组件生态不如 React。

### 方案 B：Node.js + Next.js + React

- 优点：组件生态丰富，前后端同语言。
- 缺点：需要前端 build，2 核服务器上内存和部署复杂度更高；与现有 Python 站点栈不一致。未选。

### 方案 C：改造现有 image-board

- 优点：复用最多。
- 缺点：旧代码把匿名 `sid` 当作 owner 写死，账号、画廊、分享、管理后台都需要大改；旧项目无 git、无测试且正在对外服务，回归风险高。未选。

## 6. 总体架构

```
浏览器（原生 JS SPA）
        │ HTTPS
        ▼
nginx（image.example.com）
        │ 127.0.0.1:7866
        ▼
FastAPI 应用
  ├─ auth / users / admin API
  ├─ generation API + asyncio worker 队列
  ├─ gallery / creations / media API
  ├─ SQLite（data/app.db）
  ├─ 本地图片存储（data/）
  └─ MCP JSON-RPC client ──► http://127.0.0.1:3425/mcp/magpie/image
```

### 6.1 后端模块

- `app/main.py`：FastAPI 启动、路由注册、生命周期、静态文件。
- `app/config.py`：读取 `data/config.json`，提供默认值和路径。
- `app/db.py`：SQLite 连接、schema 初始化、轻量迁移。
- `app/auth.py`：密码哈希、会话、登录限流、CSRF、权限依赖。
- `app/users.py`：用户 CRUD（管理员）和个人密码修改。
- `app/admin.py`：管理后台 API、统计、画廊审核。
- `app/mcp_client.py`：MCP Streamable HTTP JSON-RPC 客户端。
- `app/generation.py`：生成任务队列、MCP 调用、结果下载与落盘。
- `app/storage.py`：图片保存、缩略图、路径安全、清理。
- `app/gallery.py`：画廊发布、列表、详情、取消分享。
- `app/creations.py`：我的创作保存、列表、删除、过期。
- `app/static/`：`index.html`、`app.js`、`style.css`。

### 6.2 数据模型（SQLite）

`users`
- `id` TEXT PK
- `username` TEXT UNIQUE NOT NULL
- `password_hash` TEXT NOT NULL（scrypt 格式）
- `role` TEXT NOT NULL（`admin` / `user`）
- `status` TEXT NOT NULL（`active` / `disabled`）
- `must_change_password` INTEGER NOT NULL DEFAULT 1
- `daily_image_limit` INTEGER NOT NULL DEFAULT 50
- `created_at` INTEGER NOT NULL
- `last_login_at` INTEGER

`sessions`
- `token_hash` TEXT PK（cookie token 的 SHA-256）
- `user_id` TEXT NOT NULL
- `created_at` INTEGER NOT NULL
- `expires_at` INTEGER NOT NULL
- `ip` TEXT
- `user_agent` TEXT

`generations`
- `id` TEXT PK
- `user_id` TEXT NOT NULL
- `prompt` TEXT NOT NULL
- `model` TEXT NOT NULL
- `size` TEXT
- `resolution` TEXT
- `quality` TEXT
- `n` INTEGER NOT NULL
- `reference_files` TEXT（JSON 数组，保存上传参考图的临时路径）
- `status` TEXT NOT NULL（`queued` / `running` / `succeeded` / `failed`）
- `error` TEXT
- `result_files` TEXT（JSON 数组，站内相对路径）
- `magpie_job_id` TEXT
- `created_at` INTEGER NOT NULL
- `started_at` INTEGER
- `finished_at` INTEGER

`creations`
- `id` TEXT PK
- `user_id` TEXT NOT NULL
- `generation_id` TEXT
- `file_path` TEXT NOT NULL
- `thumb_path` TEXT
- `prompt` TEXT NOT NULL
- `model` TEXT
- `params` TEXT（JSON）
- `saved_at` INTEGER NOT NULL
- `expires_at` INTEGER NOT NULL

`gallery_posts`
- `id` TEXT PK
- `user_id` TEXT NOT NULL
- `creation_id` TEXT
- `file_path` TEXT NOT NULL（独立保存的画廊副本）
- `thumb_path` TEXT
- `prompt` TEXT NOT NULL
- `model` TEXT
- `params` TEXT（JSON）
- `status` TEXT NOT NULL（`published` / `hidden` / `deleted`）
- `share_token` TEXT UNIQUE（预留）
- `created_at` INTEGER NOT NULL
- `updated_at` INTEGER NOT NULL

`usage`
- `user_id` TEXT NOT NULL
- `day` TEXT NOT NULL（UTC `YYYY-MM-DD`）
- `images` INTEGER NOT NULL DEFAULT 0
- PK (`user_id`, `day`)

`audit_log`
- `id` TEXT PK
- `actor_id` TEXT
- `action` TEXT
- `target` TEXT
- `detail` TEXT
- `created_at` INTEGER

### 6.3 存储与保留

- 生成原图：`data/images/{user_id}/{generation_id}/{index}.png`
- 缩略图：`data/thumbs/{generation_id}_{index}.webp`（长边 512，WebP 质量 80）
- 参考图临时文件：`data/uploads/{user_id}/{uuid}.{ext}`，生成完成后保留 24 小时供重试/查看，随后清理。
- 画廊副本：`data/gallery/{post_id}.png` + 缩略图。发布时从生成结果复制，独立于「我的创作」的 7 天生命周期。
- 清理任务每小时运行：
  - `generations` 中未保存且创建超过 24 小时的结果文件删除。
  - `creations` 中 `expires_at < now` 的记录及文件删除。
  - `uploads` 中超过 24 小时的文件删除。
  - 空目录顺手清理。
- 我的创作保留期由 `retention_days=7` 配置；管理员可在后台修改，默认 7 天。
- 画廊内容不自动过期，直到作者取消分享或管理员删除。

### 6.4 认证与权限

- 密码使用 `hashlib.scrypt`（n=2^14, r=8, p=1，16 字节随机 salt）哈希，存储格式 `scrypt$n$r$p$salt_hex$hash_hex`。
- 登录成功生成 32 字节随机 token，cookie 名 `ly_session`；数据库只存 token 的 SHA-256。
- Cookie：`HttpOnly`、`SameSite=Lax`、`Secure`（HTTPS 下）、有效期 7 天。
- 登录失败按「IP + 用户名」滑动窗口限流：15 分钟内最多 5 次失败，超过返回 429。
- 修改密码、禁用用户、删除用户时撤销该用户所有会话。
- 所有写操作 API 要求 `X-CSRF-Token` 请求头，值与 `ly_csrf` cookie（非 HttpOnly，SameSite=Lax）一致。
- 权限模型：`admin` 可访问全部；`user` 只能访问自己的生成/创作/配额信息，画廊只读和发布自己的作品。
- 媒体文件不直接暴露静态目录；统一走 `/media/...` 路由做权限判断。

### 6.5 管理员初始化与用户管理

- 首次启动检测 `users` 表无管理员时：
  - 用户名 `admin`。
  - 随机生成 16 位密码（大小写字母 + 数字 + 符号中的安全子集）。
  - 写入 `data/admin-credentials.txt`，权限 `0600`，内容包含用户名、密码、生成时间。
  - 不在日志中打印密码，不在 API 返回密码。
- 管理员可在后台创建用户：输入用户名 + 初始密码（或让系统随机生成并只显示一次）；新用户首次登录必须改密。
- 管理员可调整每个用户的每日额度、禁用/启用、重置密码（重置后强制改密）、删除用户（保留其画廊内容或一并删除需二次确认，默认保留画廊、删除个人创作）。
- 管理员不能删除/禁用自己；至少保留一个可用管理员。

### 6.6 MCP 客户端与生成流程

1. 用户 `POST /api/generations`，提交 prompt、模型、尺寸、分辨率、质量、n、参考图。
2. 服务端校验参数、检查每日配额和并发队列长度；写入 `generations`（`queued`），并在同一事务内 `usage.images += n`（预扣）。
3. Worker 从 `asyncio.Queue` 取任务：
   - 参考图转 data URL（每张压缩到最长边 ≤2048、≤4MB）。
   - 每个生成任务 new 一个 `MCPClient` 并 `initialize` 建立独立会话，避免并发共享 session 串话；任务结束 `aclose()`。
   - `tools/call` → `generate_image`，参数：`prompt`、`model`、`size`、`resolution`、`quality`、`n`、`reference_images`。
   - 解析标准 MCP 结果 `{"content":[...], "isError":bool}`：优先取 content 里的 `type=image` base64；否则从 `type=text` 中提取图片 URL 并用 httpx 下载。
   - 若文本返回任务 id（`generation_result with id "..."` 或类似格式），则每 3 秒 `tools/call` → `generation_result`（参数 `{"id": "..."}`），最长 5 分钟。
   - 下载/解码后用 Pillow 校验图片格式（PNG/JPEG/WebP），统一转 PNG 保存，生成缩略图。
   - 更新 `generations` 为 `succeeded` 并写入结果路径；失败写 `failed` 和错误信息。
4. 任何失败（MCP 错误、超时、下载/解码失败、内容审核拒绝、应用重启导致 running 中断）都把该任务预扣的 `n` 张额度退回 `usage`，并记录退款原因；成功不退回。退款与状态更新在同一事务中完成。
5. 前端每 2 秒轮询 `GET /api/generations/{id}` 直到终态。

#### 6.6.1 MCP 入参契约（已核实）

`generate_image` 参数：
- `prompt`（必填，string）
- `model`（可选，enum）：`workbuddy-ai/hy-image-3.5`、`workbuddy/hunyuan-image-alpha`、`hhj/agnes-image-2.5-flash`、`qwen/qwen-image-3.0`
- `n`（可选，integer 1–4，默认 1）
- `size`（可选，string）：`WIDTHxHEIGHT`（如 `1024x1024`、`1536x1024`、`1024x1536`）或宽高比（如 `16:9`）
- `resolution`（可选，enum）：`1K`、`2K`、`4K`、`auto`
- `quality`（可选，string）：`low`、`medium`、`high`、`xhigh`、`max`、`auto`
- `reference_images`（可选，string 数组）：http(s) URL 或 data URL
- `background`（可选，string）：`transparent`、`opaque`、`auto`
- `complexity`（可选，string）：`low`、`medium`、`high`（仅部分模型支持，首版不暴露）

`generation_result` 参数：`id`（必填，string）。

工具返回统一为 MCP 的 `content` 数组；实探错误示例为 `{"content":[{"text":"...","type":"text"}],"isError":true}`。成功时按 image content 或 text 中的 URL 两种形式兼容解析；上线前用 1 张真实图片做一次联调确认成功 payload。

### 6.7 API 草案

认证：
- `POST /api/auth/login`
- `POST /api/auth/logout`
- `GET /api/auth/me`
- `POST /api/auth/change-password`

生成：
- `POST /api/generations`（multipart：prompt + 参数 + reference_images）
- `GET /api/generations`（我的生成记录，分页）
- `GET /api/generations/{id}`
- `DELETE /api/generations/{id}`（仅未保存的临时结果）

我的创作：
- `POST /api/creations`（body：generation_id）保存
- `GET /api/creations`（分页，返回剩余天数）
- `DELETE /api/creations/{id}`

画廊：
- `POST /api/gallery`（body：generation_id 或 creation_id）
- `GET /api/gallery`（分页）
- `GET /api/gallery/{id}`
- `DELETE /api/gallery/{id}`（作者或管理员）

媒体：
- `GET /media/creations/{id}`（本人或管理员）
- `GET /media/gallery/{id}`（登录用户）
- `GET /media/thumbs/{id}`

管理：
- `GET /api/admin/users`
- `POST /api/admin/users`
- `PATCH /api/admin/users/{id}`（状态、额度、重置密码、角色）
- `DELETE /api/admin/users/{id}`
- `GET /api/admin/stats`
- `GET /api/admin/gallery`
- `PATCH /api/admin/gallery/{id}`（隐藏/恢复）
- `GET /api/admin/settings`
- `PATCH /api/admin/settings`（默认额度、保留天数、默认模型、并发数）

健康：
- `GET /healthz`

### 6.8 前端设计

- 单页应用，无前端构建；服务端只提供 `index.html`、`app.js`、`style.css`。
- 登录页：品牌、用户名、密码、错误提示。
- 主界面左侧导航：画图、画廊、我的创作、管理（仅管理员）、退出。
- 画图页：
  - 左栏 composer：提示词 textarea、模型选择、尺寸/分辨率/质量/张数、参考图拖拽上传（最多 4 张，缩略预览、移除）、生成按钮、剩余额度。
  - 右栏结果区：当前任务状态、结果网格；每个结果卡片有下载、保存到我的创作、分享到画廊、删除。
- 画廊页：瀑布流/网格；每张卡片显示缩略图、作者、提示词摘要；点开 lightbox 显示原图、完整提示词、复制提示词按钮、「同款生成」按钮。「同款生成」只把 prompt、model、size、resolution、quality、n 回填到画图页 composer，不自动提交，也不把画廊图片作为参考图。
- 我的创作页：网格卡片，显示保存时间和剩余天数；支持下载、删除。
- 管理页：用户表格（用户名、角色、状态、今日用量、额度、操作）、新建用户弹窗、全局统计卡片、画廊审核列表。
- 视觉风格沿用 `image-board` 的暗色工作室风格：背景 `#0b0c0c`，金色强调 `#c6ab7c`，细边框、低饱和。移动端响应式，左栏折叠为顶部抽屉。
- 交互细节：生成按钮显示进度动画；失败卡片显示错误和重试；复制提示词有 toast；下载保留原图文件名（含 prompt 摘要）。

### 6.9 安全

- 上传只接受图片 MIME，Pillow 实际解码校验；单张 ≤10MB；参考图最多 4 张。
- 所有文件路径经过白名单/相对路径校验，禁止 `..` 和绝对路径。
- 媒体路由检查用户身份和资源归属；画廊仅登录可见。
- 管理 API 强制 `role=admin`。
- CSP：`default-src 'self'`；`script-src 'self'`；`img-src 'self' data: blob:`；`frame-ancestors 'none'`。
- 安全响应头：`X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer`、`X-Frame-Options: DENY`。
- 登录、改密、管理员操作写审计日志。
- 不在日志、API 响应、页面中输出密码或密钥。

### 6.10 配置与部署

`data/config.json` 默认值：
- `port`: 7866
- `mcp_url`: `http://127.0.0.1:3425/mcp/magpie/image`
- `default_model`: `workbuddy-ai/hy-image-3.5`
- `allowed_models`: 四个 MCP 模型
- `retention_days`: 7
- `default_daily_limit`: 50
- `generation_concurrency`: 2
- `max_reference_images`: 4
- `max_upload_mb`: 10
- `session_days`: 7

部署：
- 代码：`/opt/laoyuan-image`
- venv：`/opt/laoyuan-image/.venv`
- systemd：`laoyuan-image.service`，`ExecStart=.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 7866 --proxy-headers --forwarded-allow-ips=127.0.0.1`
- nginx：`image.example.com` → `127.0.0.1:7866`，`client_max_body_size 20m`，`proxy_read_timeout 120s`（生成是异步的，请求本身很快）。
- DNS：新增 `image.example.com` A 记录指向 `YOUR_SERVER_IP`（与 `board.example.com` 相同）。
- 证书：certbot 单独签发 `image.example.com`。
- 上述 systemd/nginx/DNS/证书改动需要用户明确批准后执行。

### 6.11 可观测性与运维

- 应用日志：`data/logs/app.log`，RotatingFileHandler（5MB × 3）。
- `GET /healthz` 返回应用状态、MCP 连通性、队列长度。
- 管理后台显示：用户数、今日生成张数、存储占用、失败任务数。
- 数据备份：首版提供手动备份说明（打包 `data/`）；不自动备份。
- 崩溃恢复：queued/running 任务在应用重启后置为 failed，并提示用户重试；已保存文件和画廊不受影响。

### 6.12 测试与验收

自动化：
- 单元测试：密码哈希、会话签名/过期、CSRF、配额计算、路径穿越、清理过期逻辑、MCP 返回解析（mock）。
- API 测试：未登录 401、普通用户访问管理 API 403、管理员创建用户、额度耗尽 429。
- 集成测试：用 fake MCP 返回一张小图，跑通生成 → 保存 → 画廊 → 下载。

手工验收（真实 MCP，会产生费用）：
1. 首次启动生成管理员凭据文件，能登录并强制改密。
2. 管理员创建普通用户；普通用户登录、改密。
3. 普通用户输入提示词生成 1 张图，生成结果可预览。
4. 上传 1 张参考图再生成，结果与参考图相关。
5. 保存到我的创作，显示剩余 7 天；下载原图。
6. 分享到画廊；另一个用户登录后能看到图片、复制提示词、同款生成。
7. 管理员调整用户额度、禁用用户后该用户无法登录。
8. 手动把 creations 的 expires_at 改到过去，运行清理，文件被删除。
9. 重启应用后数据仍然存在，MCP 会话自动重建。

## 7. 需要用户确认/决定的点

1. 设计文档是否批准。
2. 部署阶段是否批准：新增 DNS 记录、创建 systemd 服务、修改 nginx、申请证书。
3. 真实 MCP 联调会产生少量生图费用，是否同意用 1–2 张图做验收。

## 8. 已由实现者决定的细节（可改）

- 用户名规则：3–32 位字母/数字/下划线/汉字，唯一；密码至少 8 位。
- 管理员初始用户名固定 `admin`，密码随机 16 位写入 `data/admin-credentials.txt`（0600）。
- 生成结果默认保存为 PNG；缩略图 WebP。
- 未保存的生成结果保留 24 小时；保存到我的创作后 7 天。
- 画廊发布时复制独立文件，确保我的创作过期后画廊图片不失效。
- 首版不提供公开匿名分享链接，画廊仅登录可见。
