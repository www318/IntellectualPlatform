# Modern Web Guidance — IPX offline snapshot

这是 IPX 离线快照说明，不是上游 SKILL.md 原文。

## 这是什么

本目录是 `GoogleChrome/modern-web-guidance` 的**离线占位快照**，冻结于 2026-12-01。
冻结时构建环境无外网，无法获取真实上游 commit，因此 `commit` 字段
`offline-2026-12-01` 只是本地标签，不指向任何上游提交。

`guides/` 下的 8 篇 Markdown 是 IPX 自写的离线验证语料，用于验证导入、检索、
上下文注入与安全清洗链路；它们**不是**上游正文，不得作为上游内容引用或分发说明。
`LICENSE` 为 Apache-2.0 原文，`NOTICE` 记录归属与替代性质。

## 如何导入

导入器为 `scripts/import_web_guidance.py`（P0 交付物）。先做 dry-run 校验，
确认文件数量、front matter 与哈希后再正式写入：

```bash
python scripts/import_web_guidance.py \
  --source vendor/modern-web-guidance/offline-2026-12-01 \
  --dsn "$IPX_MIGRATION_DATABASE_URL" \
  --dry-run
```

校验通过后去掉 `--dry-run` 再执行一次。同一 `manifest_hash` 重复导入应输出
`unchanged`，不产生新 release。

## 替换为真实快照

联网后请用真实上游 commit 目录替换本目录，并更新 `SOURCE.json` 的 `commit`、
`fetched_at`、`tarball_sha256` 与 `guide_count`。具体命令见 `SOURCE.json` 的
`notes` 字段。
