# 测试基线

记录时间：2026-12-04  
基线提交：`8b3d347`（工作区仍有大量并发修改，基线并非干净提交）

| 项目 | 结果 |
| --- | --- |
| Python 全量 pytest | 最近一次 1061 passed / 46 failed / 96 errors（失败集中在已知模块，且会级联污染后续用例） |
| Python 排除已知失败模块 | 1089 passed / 2 skipped |
| Rust `cargo test --lib` | 67 passed |
| Desktop `npx vitest run` | 102 passed |
| Desktop `npx tsc --noEmit` | passed |
| Database Schema Version | V098（Python 与 Java 迁移副本一致） |
| AI Change Digest 专项 | 22 passed |
| Multi-Agent Change Review 专项 | 5 passed |

说明：

- 全量 pytest 的失败在 `docs/quality/known-test-failures.md` 中登记。
- 专项测试是判断新功能是否引入回归的主要依据；全量失败数量不得增加。
- 基线提交与当前工作区不一致，后续应在干净提交上重新固定基线。
