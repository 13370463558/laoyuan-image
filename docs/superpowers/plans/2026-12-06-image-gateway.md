# 生图网关（laoyuan-image）实现计划

> **面向 AI 代理的工作者：** 必需子技能：使用 subagent-driven-development（推荐）或 executing-plans 逐任务实现此计划。步骤使用复选框（`- [ ]`）语法来跟踪进度。

**目标：** 为内部小团队构建一个基于 Magpie image MCP 的私有生图网关，包含账号登录、管理员建号、在线画图（含参考图）、在线画廊、我的创作（7 天）和下载。

**架构：** FastAPI + SQLite + 原生 JS/CSS 单页应用；后端通过轻量 MCP JSON-RPC 客户端调用 `http://127.0.0.1:3425/mcp/magpie/image`；`asyncio.Queue` 后台 worker 执行生成；图片落盘到本地 `data/`，画廊发布时复制独立副本。

**技术栈：** Python 3.12、FastAPI、uvicorn、httpx、Pillow、SQLite、pytest、原生 HTML/CSS/JS。

**规格：** `docs/superpowers/specs/2026-12-06-image-gateway-design.md`

## 全局约束

- 仅内部小团队使用；不开放公开注册，所有普通用户由管理员创建。
- 我的创作保存后保留 7 天；画廊内容长期保留，发布时复制独立文件。
- 每用户每日默认 50 张（按 n 累计），全局生成并发默认 2。
- 参考图最多 4 张，单张 ≤10MB；生成结果统一转 PNG，缩略图 WebP。
- 不接入视频生成；不做手绘画布/局部重绘。
- 不输出密码、token、密钥到日志、API 响应或页面。
- 部署到 `image.example.com`，应用监听 `127.0.0.1:7866`。
- 用户未要求 Git commit，所有任务完成后不自动提交；如需提交再单独确认。

## 审查重点（Review Focus）

1. **MCP 异步返回**：`generate_image` 超过约 20 秒返回任务 id 时，必须用 `generation_result` 轮询到终态；测试覆盖「先返回 id，再返回图片」。
2. **MCP 成功格式差异**：成功结果可能是 `content` 里的 image base64，也可能是 text 里的图片 URL；测试覆盖两种解析路径。
3. **配额退款**：提交时预扣 `n` 张，任何失败必须退回且只能退一次；测试覆盖失败退款、重复失败不重复退款。
4. **画廊独立副本**：我的创作 7 天过期清理后，画廊图片必须仍可访问；测试覆盖「删除 creation 后 gallery 文件仍存在」。
5. **媒体权限与路径穿越**：普通用户不能读取他人私有图；`..`/绝对路径上传必须被拒绝；测试覆盖 403 和路径穿越。

---

## 任务 1：项目骨架、配置、数据库与健康检查

**文件：**
- 创建：`requirements.txt`
- 创建：`.gitignore`
- 创建：`app/__init__.py`
- 创建：`app/config.py`
- 创建：`app/db.py`
- 创建：`app/main.py`
- 创建：`tests/conftest.py`
- 创建：`tests/test_db.py`

- [ ] **步骤 1：编写失败的测试**

`tests/test_db.py`：
```python
def test_init_db_creates_tables(tmp_path, monkeypatch):
    from app import db
    db_path = tmp_path / "test.db"
    db.init_db(db_path)
    tables = {r[0] for r in db.query(db_path, "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"users", "sessions", "generations", "creations", "gallery_posts", "usage", "audit_log"} <= tables
```
`tests/test_db.py` 还要有 `test_healthz`：用 FastAPI TestClient 调 `/healthz`，断言 200 且 `status == "ok"`。

- [ ] **步骤 2：运行测试验证失败**

运行：`pytest tests/test_db.py -v`
预期：FAIL，`ModuleNotFoundError: No module named 'app'` 或 `init_db` 未定义。

- [ ] **步骤 3：实现最小骨架**

`requirements.txt`：
```
fastapi==0.115.*
uvicorn[standard]==0.32.*
httpx==0.27.*
Pillow==11.*
pytest==8.*
pytest-asyncio==0.24.*
```
`app/config.py`：定义 `BASE_DIR`、`DATA_DIR`、`DEFAULTS`（按设计文档 §6.10）与 `load_config()`；缺失的 `data/config.json` 使用默认值，不自动创建。
`app/db.py`：`connect(path)` 开启 WAL 和 `busy_timeout=5000`；`init_db(path)` 建表（按设计文档 §6.2，所有列、主键、索引）；`query(path, sql, params=())` 与 `execute(path, sql, params=())` 辅助函数。
`app/main.py`：创建 FastAPI app；`lifespan` 中调用 `init_db`；`GET /healthz` 返回 `{"status":"ok","mcp":"unknown"}`（MCP 检查在任务 5 接入）；挂载 `app/static` 的静态文件（任务 10 再补页面）。
`tests/conftest.py`：提供 `data_dir`（tmp_path）、`db_path`、`app`、`client`（TestClient）、`sample_png_bytes` fixture；后续任务的测试自行添加用户/生成相关夹具。
`.gitignore`：`data/`、`.venv/`、`__pycache__/`、`.pytest_cache/`、`*.pyc`。

- [ ] **步骤 4：运行测试验证通过**

运行：`pytest tests/test_db.py -v`
预期：PASS。

- [ ] **步骤 5：检查**

运行：`python -m compileall app`
预期：无语法错误。

---

## 任务 2：图片存储、缩略图与清理

**文件：**
- 创建：`app/storage.py`
- 创建：`tests/test_storage.py`

- [ ] **步骤 1：编写失败的测试**

`tests/test_storage.py`：
```python
def test_safe_join_rejects_traversal(tmp_path):
    from app.storage import safe_join
    import pytest
    with pytest.raises(ValueError):
        safe_join(tmp_path, "..", "etc", "passwd")

def test_save_generation_image_writes_png_and_thumb(tmp_path, sample_png_bytes):
    from app.storage import save_generation_image
    saved = save_generation_image(tmp_path, "user1", "gen1", 0, sample_png_bytes, max_upload_mb=10)
    assert saved.file_path.exists() and saved.thumb_path.exists()
    assert saved.file_path.suffix == ".png"
    assert saved.thumb_path.suffix == ".webp"

def test_save_generation_image_rejects_non_image(tmp_path):
    from app.storage import save_generation_image
    import pytest
    with pytest.raises(ValueError):
        save_generation_image(tmp_path, "user1", "gen1", 0, b"not an image", max_upload_mb=10)
```
`tests/conftest.py` 提供 `sample_png_bytes` fixture：用 Pillow 生成 64×64 PNG 的 bytes。

- [ ] **步骤 2：运行测试验证失败**

运行：`pytest tests/test_storage.py -v`
预期：FAIL，`app.storage` 不存在。

- [ ] **步骤 3：实现 `app/storage.py`**

函数签名：
- `safe_join(base: Path, *parts: str) -> Path`：拒绝绝对路径与 `..`，解析后必须位于 base 内。
- `@dataclass SavedImage: file_path: Path, thumb_path: Path, width: int, height: int`
- `save_generation_image(data_dir: Path, user_id: str, generation_id: str, index: int, data: bytes, max_upload_mb: int) -> SavedImage`：
  - `PIL.Image.open(BytesIO(data))` 解码；捕获异常抛 `ValueError("not an image")`。
  - 超过 `max_upload_mb` 抛 `ValueError("image too large")`。
  - 转 RGBA/RGB，保存 `data/images/{user_id}/{generation_id}/{index}.png`；缩略图最长边 512，`data/thumbs/{generation_id}_{index}.webp`，quality 80。
- `copy_file(src: Path, dst: Path)`：原子写（tmp + `os.replace`）。
- `copy_to_creations(data_dir, creation_id, src) -> SavedImage`：复制到 `data/creations/{creation_id}.png` 并生成 `data/thumbs/creation_{creation_id}.webp`。
- `copy_to_gallery(data_dir, post_id, src) -> SavedImage`：复制到 `data/gallery/{post_id}.png` 并生成 `data/thumbs/gallery_{post_id}.webp`。
- `cleanup_files(db_path: Path, data_dir: Path, now: int | None = None) -> dict`：删除超过 24 小时的 `uploads` 文件、超过 24 小时且未被 creation/gallery 引用的 generation 文件、以及数据库中已不存在记录的孤儿文件；顺手删除空目录。返回删除数量统计。过期 `creations` 的记录与文件由任务 7 的 `cleanup_expired` 负责。

- [ ] **步骤 4：运行测试验证通过**

运行：`pytest tests/test_storage.py -v`
预期：PASS。

- [ ] **步骤 5：检查**

运行：`python -m compileall app/storage.py`
预期：无错误。

---

## 任务 3：认证、会话与改密

**文件：**
- 创建：`app/auth.py`
- 修改：`app/main.py`（注册 auth 路由）
- 创建：`tests/test_auth.py`

- [ ] **步骤 1：编写失败的测试**

`tests/test_auth.py`：
```python
def test_hash_and_verify_password():
    from app.auth import hash_password, verify_password
    h = hash_password("correct horse battery")
    assert h.startswith("scrypt$")
    assert verify_password("correct horse battery", h)
    assert not verify_password("wrong", h)

def test_login_sets_cookie_and_me(client_with_user):
    r = client_with_user.post("/api/auth/login", json={"username": "alice", "password": "TestPass123!"})
    assert r.status_code == 200
    assert "ly_session" in r.cookies
    me = client_with_user.get("/api/auth/me")
    assert me.json()["username"] == "alice"

def test_login_rate_limit(client_with_user):
    for _ in range(5):
        client_with_user.post("/api/auth/login", json={"username": "alice", "password": "bad"})
    r = client_with_user.post("/api/auth/login", json={"username": "alice", "password": "TestPass123!"})
    assert r.status_code == 429
```
还要有 `test_change_password_requires_csrf` 与 `test_logout_clears_session`。

- [ ] **步骤 2：运行测试验证失败**

运行：`pytest tests/test_auth.py -v`
预期：FAIL，`app.auth` 不存在。

- [ ] **步骤 3：实现 `app/auth.py`**

函数/类：
- `hash_password(password: str) -> str`：`hashlib.scrypt(password.encode(), salt=secrets.token_bytes(16), n=16384, r=8, p=1, dklen=32)`；格式 `scrypt$16384$8$1$<salt_hex>$<hash_hex>`。
- `verify_password(password: str, stored: str) -> bool`：解析并 `hmac.compare_digest`。
- `create_session(db_path, user_id, ip, ua) -> tuple[str, str]`：生成 32 字节 token 与 csrf token；session 表存 token 的 SHA-256；返回 `(session_token, csrf_token)`。
- `get_current_user(request) -> dict`：读 `ly_session` cookie，哈希查 sessions，检查未过期且用户 `active`；失败抛 401。
- `require_admin(user) -> dict`。
- `csrf_ok(request) -> bool`：写操作比较 `X-CSRF-Token` 与 `ly_csrf` cookie。
- `LoginRateLimiter`：内存 sliding window，key=`ip|username`，15 分钟 5 次失败；成功登录清零。
- 路由：`POST /api/auth/login`、`POST /api/auth/logout`、`GET /api/auth/me`、`POST /api/auth/change-password`。
- Cookie 设置：`ly_session` HttpOnly、SameSite=Lax、Secure（`request.url.scheme == "https"`）、max_age=7 天；`ly_csrf` 非 HttpOnly。

- [ ] **步骤 4：运行测试验证通过**

运行：`pytest tests/test_auth.py -v`
预期：PASS。

- [ ] **步骤 5：检查**

运行：`pytest tests/test_auth.py tests/test_db.py -v`
预期：全部 PASS。

---

## 任务 4：管理员引导与用户管理

**文件：**
- 创建：`app/users.py`
- 创建：`app/admin.py`
- 修改：`app/main.py`
- 创建：`tests/test_users.py`

- [ ] **步骤 1：编写失败的测试**

`tests/test_users.py`：
```python
def test_bootstrap_admin_writes_0600_credentials(tmp_path):
    from app.users import bootstrap_admin
    cred = bootstrap_admin(tmp_path)
    assert cred.path.exists()
    assert oct(cred.path.stat().st_mode & 0o777) == "0o600"
    assert cred.username == "admin"

def test_admin_can_create_and_disable_user(admin_client):
    r = admin_client.post("/api/admin/users", json={"username": "bob", "password": "TestPass123!", "daily_image_limit": 10})
    assert r.status_code == 200
    uid = r.json()["id"]
    r = admin_client.patch(f"/api/admin/users/{uid}", json={"status": "disabled"})
    assert r.status_code == 200

def test_normal_user_cannot_access_admin_api(user_client):
    assert user_client.get("/api/admin/users").status_code == 403
```
还要有 `test_admin_cannot_delete_self`。

- [ ] **步骤 2：运行测试验证失败**

运行：`pytest tests/test_users.py -v`
预期：FAIL。

- [ ] **步骤 3：实现**

`app/users.py`：
- `bootstrap_admin(data_dir: Path) -> AdminCredential`：若 users 表无 admin，生成 `admin` + 16 位随机密码（字母数字，至少含大小写和数字），创建用户（`must_change_password=1`），写 `data/admin-credentials.txt`（`os.open(..., 0o600)`），返回路径/用户名（不返回明文密码给 API）；若已存在则返回 `exists=True`。
- `create_user(db_path, username, password, role, daily_limit)`：用户名 3–32 位 `[A-Za-z0-9_\u4e00-\u9fff]+`，唯一；密码 ≥8。
- `list_users`、`update_user`（status、daily_image_limit、role、reset password）、`delete_user`。
`app/admin.py`：
- `GET /api/admin/users`
- `POST /api/admin/users`
- `PATCH /api/admin/users/{id}`
- `DELETE /api/admin/users/{id}`
- `GET /api/admin/stats`：用户数、今日用量、存储字节、queued/running 数。
- `GET /api/admin/gallery` 与 `PATCH /api/admin/gallery/{id}`（任务 8 接入后补实现，本任务先返回空列表/404）。
`app/main.py` lifespan 里调用 `bootstrap_admin`；日志只打印凭据文件路径，不打印密码。

- [ ] **步骤 4：运行测试验证通过**

运行：`pytest tests/test_users.py -v`
预期：PASS。

- [ ] **步骤 5：检查**

运行：`pytest tests/test_users.py tests/test_auth.py -v`
预期：全部 PASS。

---

## 任务 5：MCP 客户端

**文件：**
- 创建：`app/mcp_client.py`
- 创建：`tests/test_mcp_client.py`

- [ ] **步骤 1：编写失败的测试**

`tests/test_mcp_client.py` 用 `httpx.MockTransport` 模拟 MCP 端点：
```python
def test_parse_image_content():
    # 模拟 tools/call 返回 content=[{"type":"image","data":base64(png),"mimeType":"image/png"}]
    ...

def test_parse_text_url():
    # 模拟 content=[{"type":"text","text":"image: https://example.test/a.png"}]
    ...

def test_polls_generation_result_when_id_returned(monkeypatch):
    # 第一次 generate_image 返回 text='generation_result with id "job-1"'
    # 第二次 generation_result 返回 image content
    ...
```
还要有 `test_is_error_raises`。

- [ ] **步骤 2：运行测试验证失败**

运行：`pytest tests/test_mcp_client.py -v`
预期：FAIL。

- [ ] **步骤 3：实现 `app/mcp_client.py`**

- `class MCPError(Exception)`。
- `class MCPClient`：
  - `__init__(url, timeout=600)`。
  - `async connect()`：POST `initialize`（JSON-RPC 2.0，headers `Accept: application/json, text/event-stream`），保存 `Mcp-Session-Id`；发送 `notifications/initialized`。
  - `async _post(payload)`：处理 `application/json` 与 `text/event-stream`（取 `data:` 行最后一个 JSON）；非 2xx 抛 MCPError。
  - `async call_tool(name, arguments) -> dict`：`tools/call`；若 result `isError` 为 true，拼接 text 抛 `MCPError`。
  - `async generate_image(prompt, model, size, resolution, quality, n, reference_images) -> list[bytes]`：
    - 调 `generate_image`；解析 `content`：
      - `type == "image"` → base64 decode。
      - `type == "text"` → 用正则找 `https?://...`，httpx 下载；若包含 `generation_result with id "..."` 或 `id "..."`，循环 `call_tool("generation_result", {"id": ...})`，每 3 秒一次，最长 5 分钟。
    - 返回图片 bytes 列表。
- 会话按任务创建（每个生成任务 new 一个 client），避免并发共享 session。

- [ ] **步骤 4：运行测试验证通过**

运行：`pytest tests/test_mcp_client.py -v`
预期：PASS。

- [ ] **步骤 5：检查**

运行：`pytest tests/test_mcp_client.py -v`
预期：PASS；再用 `python -c "import app.mcp_client"` 验证导入。

---

## 任务 6：生成任务队列与 API

**文件：**
- 创建：`app/generation.py`
- 修改：`app/db.py`（增加 `transaction()` 上下文管理器）
- 修改：`app/main.py`
- 创建：`tests/test_generation.py`

- [ ] **步骤 1：编写失败的测试**

`tests/test_generation.py`：
```python
async def test_submit_deducts_quota_and_worker_completes(fake_mcp, tmp_path):
    # fake_mcp.generate_image 返回 1 张 64x64 PNG bytes
    # 调用 submit_generation，轮询直到 status == succeeded
    # 断言结果文件存在、usage.images == 1

async def test_failure_refunds_quota(fake_mcp_failing):
    # fake_mcp 抛 MCPError；提交后 status == failed，usage.images == 0

def test_quota_exceeded_returns_429(user_client):
    # 把用户 daily_image_limit 设为 0，POST /api/generations 应返回 429
```
还要有 `test_parameter_validation_rejects_bad_size` 与 `test_restart_marks_running_failed_and_refunds`。

- [ ] **步骤 2：运行测试验证失败**

运行：`pytest tests/test_generation.py -v`
预期：FAIL。

- [ ] **步骤 3：实现 `app/generation.py`**

- 先在 `app/db.py` 增加 `transaction(path)` 上下文管理器：`with transaction(db) as conn:` 内执行多条语句，退出时提交，异常回滚；配额预扣、退款必须使用它保证原子性。
- `@dataclass GenerationRequest`：prompt, model, size, resolution, quality, n, reference_files。
- `validate_request(req) -> None`：prompt 1–2000 字；model 在允许列表；n 1–4；size 匹配 `^\d{2,5}x\d{2,5}$` 或常见宽高比；resolution 枚举；quality 枚举；参考图数量 ≤4。
- `class GenerationService`：
  - `__init__(db_path, data_dir, config, mcp_factory)`：创建 `asyncio.Queue`、worker tasks、`set[int]` 取消标记（不做取消）。
  - `async start()`：启动 `generation_concurrency` 个 worker；把重启前 `queued/running` 的记录置 failed 并退款。
  - `async submit(user_id, req, reference_uploads) -> str`：事务检查 `usage.images + n <= daily_limit`；插入 generation；`usage.images += n`；保存参考图到 `data/uploads/{user_id}/`；入队；返回 id。
  - `async _worker()`：取 id；置 running；调用 `mcp_client.generate_image`；对每张图 `save_generation_image`；置 succeeded；异常置 failed 并 `refund_quota`。
  - `refund_quota(generation_id)`：`UPDATE generations SET status='failed'... WHERE id=? AND status IN ('queued','running')`，若 rowcount=1 则 `usage.images -= n`，记录 audit_log。
- 在 `app/db.py` 增加 `usage_day(now: int | None = None) -> str`，统一返回 UTC `YYYY-MM-DD`；配额读写与管理员 stats 的今日用量都使用它，避免本地时区错位。
- 内置 `FakeMCP`：当环境变量 `FAKE_MCP=1` 时启用，返回 512×512 的示例 PNG bytes，仅用于本地开发和前端验收，生产默认关闭。
- 路由：
  - `POST /api/generations`（multipart：prompt/model/size/resolution/quality/n + reference_images 文件列表）。
  - `GET /api/generations`（当前用户分页）。
  - `GET /api/generations/{id}`（本人或管理员；返回状态、结果 URL 列表、错误）。
  - `DELETE /api/generations/{id}`（仅未保存临时结果）。
- `app/main.py` lifespan 启动/停止 `GenerationService`。

- [ ] **步骤 4：运行测试验证通过**

运行：`pytest tests/test_generation.py -v`
预期：PASS。

- [ ] **步骤 5：检查**

运行：`pytest tests/test_generation.py tests/test_mcp_client.py -v`
预期：全部 PASS。

---

## 任务 7：我的创作

**文件：**
- 创建：`app/creations.py`
- 修改：`app/main.py`
- 创建：`tests/test_creations.py`

- [ ] **步骤 1：编写失败的测试**

`tests/test_creations.py`：
```python
def test_save_creation_copies_file_and_sets_7_day_expiry(user_client, succeeded_generation):
    r = user_client.post("/api/creations", json={"generation_id": succeeded_generation})
    assert r.status_code == 200
    data = r.json()
    assert data["days_left"] == 7
    assert (tmp_path / "data/creations").exists()

def test_list_only_own_creations(user_client, other_user_client):
    assert other_user_client.get("/api/creations").json()["items"] == []

def test_delete_creation_removes_file(user_client):
    ...
```
还要有 `test_cleanup_expired_creation`。

- [ ] **步骤 2：运行测试验证失败**

运行：`pytest tests/test_creations.py -v`
预期：FAIL。

- [ ] **步骤 3：实现 `app/creations.py`**

- `save_creation(db_path, data_dir, user_id, generation_id, retention_days) -> dict`：校验 generation 属于用户且 succeeded；复制文件；插入 creations，`expires_at = now + retention_days*86400`；返回含 `days_left`。
- `list_creations(db_path, user_id, limit, before)`：按 saved_at 倒序；`days_left = max(0, ceil((expires_at-now)/86400))`。
- `delete_creation(db_path, data_dir, user_id, creation_id)`：仅本人；删文件和记录。
- 路由：`POST /api/creations`、`GET /api/creations`、`DELETE /api/creations/{id}`、`GET /media/creations/{id}`（本人或管理员）。
- `cleanup_expired(db_path, data_dir, now=None) -> int`：删除 `expires_at < now` 的 creations 记录及文件，返回删除数量。
- 后台清理任务每小时调用 `creations.cleanup_expired` 和 `storage.cleanup_files`。

- [ ] **步骤 4：运行测试验证通过**

运行：`pytest tests/test_creations.py -v`
预期：PASS。

- [ ] **步骤 5：检查**

运行：`pytest tests/test_creations.py tests/test_storage.py -v`
预期：全部 PASS。

---

## 任务 8：在线画廊

**文件：**
- 创建：`app/gallery.py`
- 修改：`app/main.py`、`app/admin.py`
- 创建：`tests/test_gallery.py`

- [ ] **步骤 1：编写失败的测试**

`tests/test_gallery.py`：
```python
def test_publish_creation_copies_independent_file(user_client, saved_creation):
    r = user_client.post("/api/gallery", json={"creation_id": saved_creation["id"]})
    assert r.status_code == 200
    # 删除 creation 后，画廊图片仍可访问
    user_client.delete(f"/api/creations/{saved_creation['id']}")
    assert user_client.get(f"/media/gallery/{r.json()['id']}").status_code == 200

def test_gallery_requires_login(client):
    assert client.get("/api/gallery").status_code == 401

def test_gallery_list_contains_prompt(user_client, published_gallery):
    items = user_client.get("/api/gallery").json()["items"]
    assert items[0]["prompt"] == published_gallery["prompt"]

def test_owner_can_unpublish(user_client, published_gallery):
    assert user_client.delete(f"/api/gallery/{published_gallery['id']}").status_code == 200
    assert user_client.get("/api/gallery").json()["items"] == []

def test_other_user_cannot_delete_gallery(user_client, other_user_client, published_gallery):
    assert other_user_client.delete(f"/api/gallery/{published_gallery['id']}").status_code == 403
```
还要有 `test_admin_can_hide_gallery`。

- [ ] **步骤 2：运行测试验证失败**

运行：`pytest tests/test_gallery.py -v`
预期：FAIL。

- [ ] **步骤 3：实现 `app/gallery.py`**

- `publish(db_path, data_dir, user_id, generation_id=None, creation_id=None) -> dict`：从 generation 或 creation 取图；复制到 `data/gallery/{post_id}.png`；插入 `gallery_posts`（status=published，prompt/model/params）。
- `list_posts(db_path, limit, before)`：只返回 `published`，join users 取 `username`。
- `get_post(db_path, post_id)`：published 或本人/管理员可见。
- `delete_post(db_path, data_dir, actor, post_id)`：作者或管理员；status=deleted，删文件。
- `hide_post`（管理员）：status=hidden。
- 路由：`POST /api/gallery`、`GET /api/gallery`、`GET /api/gallery/{id}`、`DELETE /api/gallery/{id}`、`GET /media/gallery/{id}`、`GET /media/gallery/{id}/thumb`。
- 管理路由：`GET /api/admin/gallery`（含 hidden）、`PATCH /api/admin/gallery/{id}`（hidden/published）。

- [ ] **步骤 4：运行测试验证通过**

运行：`pytest tests/test_gallery.py -v`
预期：PASS。

- [ ] **步骤 5：检查**

运行：`pytest tests/test_gallery.py tests/test_creations.py -v`
预期：全部 PASS。

---

## 任务 9：后端整合、安全加固与完整测试

**文件：**
- 修改：`app/main.py`（中间件、静态文件、异常处理）
- 创建：`tests/test_api_security.py`
- 创建：`README.md`

- [ ] **步骤 1：编写失败的测试**

`tests/test_api_security.py`：
```python
def test_media_requires_owner(user_client, other_user_client, saved_creation):
    assert other_user_client.get(f"/media/creations/{saved_creation['id']}").status_code == 403

def test_path_traversal_upload_rejected(user_client):
    # 构造 filename="../../evil.png" 上传，断言 400

def test_security_headers(client):
    r = client.get("/healthz")
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"

def test_mutating_api_requires_csrf(user_client):
    assert user_client.post("/api/creations", json={"generation_id": "x"}).status_code == 403
```
还要有 `test_admin_api_requires_admin`、`test_unauthorized_returns_json`。

- [ ] **步骤 2：运行测试验证失败**

运行：`pytest tests/test_api_security.py -v`
预期：FAIL。

- [ ] **步骤 3：实现安全加固**

- `app/main.py` 添加中间件：统一安全响应头；`/api/*` 未登录返回 401 JSON；404/500 JSON。
- 全局强制改密 gate：已登录用户 `must_change_password=1` 时，只允许访问 `/api/auth/me`、`/api/auth/logout`、`/api/auth/change-password`，其他 API 返回 403 `password_change_required`。
- 所有写操作校验 CSRF（登录除外）；所有上传校验文件名与 MIME。
- 媒体路由检查 owner/admin；画廊媒体只要求登录。
- `GET /healthz` 返回 MCP 连通性（尝试 `initialize`，缓存 30 秒）。
- `README.md`：启动、环境变量、管理员凭据路径、备份说明。
- 运行完整测试：`pytest -q`。

- [ ] **步骤 4：运行测试验证通过**

运行：`pytest -q`
预期：全部 PASS。

- [ ] **步骤 5：检查**

运行：`python -m compileall app`
预期：无错误。

---

## 任务 10：前端骨架与登录页（designer）

**文件：**
- 创建：`app/static/index.html`
- 创建：`app/static/style.css`
- 创建：`app/static/app.js`
- 修改：`app/main.py`（服务静态文件）

- [ ] **步骤 1：实现登录页和主框架**

- 登录页：品牌「Laoyuan Image / 生图网关」、用户名、密码、登录按钮、错误提示。
- 主框架：左侧导航（画图 / 画廊 / 我的创作 / 管理 / 退出）、顶部用户信息、内容区。
- `app.js`：`api(path, options)` 统一 fetch，自动带 `X-CSRF-Token`（从 `ly_csrf` cookie 读取），401 跳登录；hash 路由 `#/draw`、`#/gallery`、`#/creations`、`#/admin`。
- `style.css`：沿用 `image-board` 的暗色工作室风格（背景 `#0b0c0c`、金色 `#c6ab7c`、细边框、低饱和），移动端响应式。

- [ ] **步骤 2：验证**

启动临时服务（或 TestClient 提供静态文件），用浏览器/Playwright 打开 `/`，确认登录页渲染、登录失败提示、登录成功后进入主框架。
运行：`pytest -q`（确保后端未破坏）。

- [ ] **步骤 3：检查**

用浏览器截图检查布局不溢出、移动端 390px 宽度可操作。

---

## 任务 10b：配额摘要 API

**文件：**
- 修改：`app/generation.py`
- 修改：`tests/test_generation.py`

- [ ] **步骤 1：编写失败的测试**

在 `tests/test_generation.py` 增加：
```python
def test_quota_summary_returns_limit_used_and_remaining(user_client):
    r = user_client.get("/api/generations/quota")
    assert r.status_code == 200
    data = r.json()
    assert data["daily_limit"] == 50
    assert data["used_today"] == 0
    assert data["remaining_today"] == 50
```
再增加一个用例：向 `usage` 表写入今日 12 张后，`used_today == 12`、`remaining_today == 38`。

- [ ] **步骤 2：运行测试验证失败**

运行：`.venv/bin/pytest tests/test_generation.py::test_quota_summary_returns_limit_used_and_remaining -v`
预期：FAIL，404。

- [ ] **步骤 3：实现 `GET /api/generations/quota`**

在 `app/generation.py` 的 generation router 增加只读路由（`Depends(auth.get_current_user)`，无需 CSRF）：
- 查当前用户 `daily_image_limit`。
- 用 `db.usage_day()` 查 `usage` 表今日 `images`（没有则为 0）。
- 返回 `{"daily_limit": int, "used_today": int, "remaining_today": max(0, daily_limit - used_today)}`。

- [ ] **步骤 4：运行测试验证通过**

运行：`.venv/bin/pytest tests/test_generation.py -v`
预期：PASS。

## 任务 10c：画廊发布支持单张 index

**文件：**
- 修改：`app/gallery.py`
- 修改：`tests/test_gallery.py`

- [ ] **步骤 1：编写失败的测试**

在 `tests/test_gallery.py` 增加：
```python
def test_publish_generation_index_selects_second_image(user_client, succeeded_generation_with_two_images):
    r = user_client.post("/api/gallery", json={"generation_id": succeeded_generation_with_two_images, "index": 1})
    assert r.status_code == 200
    # 读取已发布的 gallery 文件，与第二张源图字节一致（或哈希一致）
```

- [ ] **步骤 2：运行测试验证失败**

运行：`.venv/bin/pytest tests/test_gallery.py::test_publish_generation_index_selects_second_image -v`
预期：FAIL，`index` 被忽略或 422。

- [ ] **步骤 3：实现 index**

- `PublishBody` 增加 `index: int = Field(default=0, ge=0, le=99)`。
- `publish(..., index=0)` 传给 `_generation_source(..., index)`；`_generation_source` 用 `files[index]`（越界抛 `GallerySourceNotReady`）。
- `publish_route` 传 `body.index`。
- creation 来源忽略 index。

- [ ] **步骤 4：运行测试验证通过**

运行：`.venv/bin/pytest tests/test_gallery.py -v`
预期：PASS。

## 任务 11：画图页（designer）

**文件：**
- 修改：`app/static/index.html`
- 修改：`app/static/app.js`
- 修改：`app/static/style.css`

- [ ] **步骤 1：实现 composer 与结果区**

- 左栏：提示词 textarea（计数 2000）、模型下拉（4 个）、尺寸/分辨率/质量/张数、参考图拖拽上传（最多 4 张、预览、移除）、生成按钮、剩余额度显示。
- 右栏：当前任务状态（排队/生成中/成功/失败）、结果网格；每张结果卡片：下载、保存到我的创作、分享到画廊、删除。
- 生成请求用 `FormData` 提交到 `/api/generations`；每 2 秒轮询 `/api/generations/{id}`；成功后展示结果。
- 失败显示错误和重试按钮。

- [ ] **步骤 2：验证**

用 Playwright 或手工浏览器：登录 → 选择 fake MCP 模式（后端可用环境变量 `FAKE_MCP=1` 返回测试图）→ 生成 → 看到结果 → 保存/分享/下载按钮可用。

- [ ] **步骤 3：检查**

确认上传 5 张参考图时前端阻止并提示；确认刷新页面后当前任务能恢复（按 generation id 查询）。

---

## 任务 12：画廊与我的创作页（designer）

**文件：**
- 修改：`app/static/index.html`
- 修改：`app/static/app.js`
- 修改：`app/static/style.css`

- [ ] **步骤 1：实现画廊**

- 网格卡片：缩略图、作者、提示词摘要。
- Lightbox：原图、完整提示词、复制提示词按钮（toast 提示）、同款生成按钮（回填 composer 参数，不自动提交）。
- 分页加载更多。

- [ ] **步骤 2：实现我的创作**

- 网格卡片：缩略图、保存时间、剩余天数、下载/删除按钮。
- 删除二次确认。

- [ ] **步骤 3：验证**

用 fake 数据/真实生成图跑通：分享到画廊 → 另一个账号登录能看到 → 复制提示词成功 → 同款生成回填参数 → 我的创作显示剩余 7 天 → 下载文件。

- [ ] **步骤 4：检查**

移动端 390px 下画廊与我的创作可正常滚动、点击。

---

## 任务 12c：管理统计补充

**文件：**
- 修改：`app/users.py`
- 修改：`app/admin.py`
- 修改：`tests/test_users.py`

- [ ] **步骤 1：编写失败的测试**

在 `tests/test_users.py` 增加：
```python
def test_list_users_includes_today_usage(admin_client, db_path):
    # 给某个用户写今日 usage 12 张，GET /api/admin/users 返回该用户 used_today == 12
```
在 `tests/test_users.py` 增加：
```python
def test_stats_includes_failed_count(admin_client, db_path):
    # 插入一条 status='failed' 的 generation，GET /api/admin/stats 返回 failed == 1
```

- [ ] **步骤 2：运行测试验证失败**

运行：`.venv/bin/pytest tests/test_users.py -v`
预期：FAIL。

- [ ] **步骤 3：实现**

- `users.list_users(db_path, today=None)`：查询 `usage` 表当天 `user_id -> images` 映射，给每个用户加 `used_today`（无记录为 0）。
- `admin.stats` 增加 `failed` 字段：`SELECT COUNT(*) FROM generations WHERE status='failed'`。
- 保持既有字段不变。

- [ ] **步骤 4：运行测试验证通过**

运行：`.venv/bin/pytest tests/test_users.py -v`
预期：PASS。

## 任务 13：管理后台（designer）

**文件：**
- 修改：`app/static/index.html`
- 修改：`app/static/app.js`
- 修改：`app/static/style.css`

- [ ] **步骤 1：实现管理页**

- 用户表格：用户名、角色、状态、今日用量、每日额度、操作（重置密码、禁用/启用、删除）。
- 新建用户弹窗：用户名、初始密码（可随机生成并显示一次）、每日额度。
- 统计卡片：用户数、今日生成张数、存储占用、失败任务数。
- 画廊审核列表：隐藏/恢复/删除。

- [ ] **步骤 2：验证**

管理员登录：创建用户 → 新用户登录并强制改密 → 管理员调整额度 → 禁用用户后无法登录 → 隐藏画廊图片后普通用户看不到。

- [ ] **步骤 3：检查**

普通用户访问 `#/admin` 时自动跳回画图页并提示无权限。

---

## 任务 14：部署与真实 MCP 联调

**文件：**
- 创建：`deploy/laoyuan-image.service`
- 创建：`deploy/nginx.conf`
- 修改：`README.md`

- [ ] **步骤 1：准备部署文件**

`deploy/laoyuan-image.service`：
```ini
[Unit]
Description=Laoyuan Image Gateway
After=network.target

[Service]
User=www-data
WorkingDirectory=/opt/laoyuan-image
ExecStart=/opt/laoyuan-image/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 7866 --proxy-headers --forwarded-allow-ips=127.0.0.1
Restart=always
RestartSec=3
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```
`deploy/nginx.conf`：按现有 `board` 配置改 `server_name image.example.com`、`proxy_pass http://127.0.0.1:7866`、`client_max_body_size 20m`。

- [ ] **步骤 2：征得用户批准后执行部署**

需要用户明确批准：
1. `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`
2. `sudo cp deploy/laoyuan-image.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now laoyuan-image`
3. 新增 DNS `image.example.com` A 记录 → `YOUR_SERVER_IP`
4. `sudo cp deploy/nginx.conf /etc/nginx/sites-available/image && sudo ln -s ... && sudo nginx -t && sudo systemctl reload nginx`
5. `sudo certbot --nginx -d image.example.com`

- [ ] **步骤 3：真实 MCP 联调**

用管理员账号登录，生成 1 张 1024×1024 图片（会产生费用），确认：
- 生成状态从 queued → running → succeeded。
- 图片实际落盘，`/media` 可访问。
- 参考图生成可用。
- 保存到我的创作、分享到画廊、复制提示词、下载均正常。

- [ ] **步骤 4：验证**

运行：`curl -s https://image.example.com/healthz`
预期：`{"status":"ok","mcp":"ok"}`（或等价健康响应）。

- [ ] **步骤 5：收尾**

清理测试生成物（除验收样例），确认 `data/admin-credentials.txt` 权限 0600，向用户报告访问地址和凭据文件路径（不输出密码明文）。

---

## 任务 15：最终验收与清理

- [ ] 跑完整测试：`pytest -q`，全部 PASS。
- [ ] 按设计文档 §6.12 手工验收清单逐项确认。
- [ ] 检查日志中没有密码泄露。
- [ ] 检查 `data/` 目录权限与备份说明。
- [ ] 更新 `README.md` 的启动、部署、备份、管理员凭据说明。
