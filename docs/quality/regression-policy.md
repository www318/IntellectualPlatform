# 回归门禁

新功能开发期间，每次提交前必须同时满足：

1. 本模块专项测试通过。
2. 新增安全测试通过（敏感信息过滤、租户隔离、证据验证）。
3. 数据库迁移测试通过：`tests/test_schema_version.py`。
4. Rust 全量测试通过：`cargo test --lib`。
5. Desktop 测试与类型检查通过：`npx vitest run`、`npx tsc --noEmit`。
6. 排除 `docs/quality/known-test-failures.md` 登记的模块后，其余 pytest 必须全绿；全量失败数不得增加。当前排除后为 1089 passed / 2 skipped。

对已知的 12 failed / 84 errors，不按模块名称推断为历史问题；必须在相同环境下与基线提交对比。若新功能导致失败数上升，先修复再继续。

Multi-Agent Change Review 的专项入口：

```
python -m pytest tests/test_change_review_sessions.py tests/test_change_reviews.py -q
```
