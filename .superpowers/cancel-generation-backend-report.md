
## 复审修复（第 2 轮）

### 1. Important：杂散 CancelledError 不再静默杀死 worker
`_worker` 的 `except asyncio.CancelledError` 改为不再依赖 `task.cancelled()` /
`gid in _cancel_requested` 判定：

- 先取消并等待仍未完成的 child 任务；
- `not self._stopping` 时（用户取消或 child 自行抛出 CancelledError），记 warning，
  调 `refund_quota(gid, "cancelled")`（幂等：任务已 failed 时返回 False，不重复退款），
  然后 `continue` 继续消费队列；
- `self._stopping` 时仍按 shutdown 语义取消 child 后 `raise`。

这样 child 把 `CancelledError` 当普通异常抛出（或任一来源的取消）都不会让 worker 永久退出，
任务也不会卡在 running 直到重启。

新增测试 `test_stray_cancelled_error_does_not_kill_worker`：fake MCP 第一次调用直接
`raise asyncio.CancelledError()`（Task 未被 cancel）→ 任务 failed / error 含 `cancelled`、额度退回；
随后提交的新任务 succeeded，且 worker 任务仍存活（`not service._tasks[0].done()`）。

### 2. Minor：queued 取消清理参考图上传目录
- `_purge_generation_files` 追加 `shutil.rmtree(self._upload_dir(user_id, generation_id), ignore_errors=True)`，
  覆盖 `uploads/<uid>/<gid>`。
- `_process` 入口改为一次查询同时取 `user_id` 与 `status`；若 `gid in _cancel_requested` 或
  `status != "queued"`，先 `_purge_generation_files(user_id, gid)` 再返回。这样排队中被取消的任务
  仍会在其队列条目被消费时清掉提交阶段写入的参考图。

新增测试 `test_cancelled_queued_generation_removes_reference_uploads`：带参考图提交的第二个任务在
concurrency=1 下排队，取消后断言 `uploads/u-carol/<gid>` 目录最终被删除，且第一个任务仍 succeeded。

### 本轮 RED / GREEN
RED（回退 `app/generation.py`，只保留新测试）：
```
$ pytest tests/test_generation.py -q -k "stray_cancelled or removes_reference_uploads"
FAILED test_stray_cancelled_error_does_not_kill_worker
FAILED test_cancelled_queued_generation_removes_reference_uploads
2 failed
```

GREEN：
```
$ pytest tests/test_generation.py -q
24 passed

$ pytest -q
141 passed, 1 warning in 23.72s
```
