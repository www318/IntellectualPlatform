# 企业数据接入项目源码研究（Connector Hub）

- 研究日期：2026-11-29
- 目标：为 IPX Connector Hub 提取「连接器生命周期、增量同步、状态/检查点、权限
  同步、删除处理、连接器管理」的成熟做法。
- 原则：只借鉴算法与架构，独立实现；所有上游代码未复制进 IPX。

## 1. Onyx（原 Danswer）

- 仓库：`https://github.com/onyx-dot-app/onyx`
- 研究 commit：`0794d9205187e0c0e15adc97846a341c9ec6e4ea`（2026-11-28）
- 许可证：**MIT Expat**；`ee/` 目录为 Onyx Enterprise License，权限同步等部分
  能力属于企业版。IPX 只参考开源部分的接口设计。

### 1.1 连接器生命周期

`backend/onyx/connectors/interfaces.py` 把连接器拆成四种能力接口，而不是一个
万能接口：

| 接口 | 语义 | IPX 对应 |
|---|---|---|
| `LoadConnector.load_from_state()` | 全量/大型重建，可断点续传 | `SyncMode.full` |
| `PollConnector.poll_source(start, end)` | 按时间窗口拉增量 | `SyncMode.incremental` + `cursor` |
| `SlimConnector.retrieve_all_slim_docs()` | 只返回文档 id，用于删除检测 | 状态差分删除 |
| `SlimConnectorWithPermSync` | 同时返回权限信息 | `AclEntry` |
| `OAuthConnector` | OAuth 元数据与 PKCE | 后续 Nango 式适配 |

共同基类 `BaseConnector` 提供：

- `validate_connector_settings()`：凭证/配置校验；
- `build_dummy_checkpoint()`：`ConnectorCheckpoint(has_more=True)`，用
  `has_more` 表达「还有下一页」，比游标字符串更通用；
- `load_credentials()`：把凭证加载与连接器逻辑分离；
- `raw_file_callback`：可选保存原始文件，便于后续重解析；
- `SourceApiLimiter` / `RunScopedCache`：按凭证共享限流、按同步运行共享短期缓存。

IPX 吸收：能力拆分、`has_more` 式检查点、原始文件回调、运行级缓存/限流位。
IPX 的 `DiscoveryResult.complete` 对应「本次列举是否完整」，用于安全判定删除。

### 1.2 索引与失败模型

`backend/onyx/indexing/indexing_pipeline.py` 的几个关键点：

- 文档级失败类型 `ConnectorFailure(failed_document=DocumentFailure(...))`，
  失败不会中断整批；
- `get_docs_to_update` 先比较已有文档，避免无变化重索引；
- `filter_documents` / `skip_tabular_content` 在写索引前做内容过滤；
- 删除通过 slim listing 与索引对比完成，而不是依赖源端删除事件；
- 索引结果区分 `failures` 与 `total_docs`，便于 UI 展示失败文件。

IPX 吸收：**单资源失败不阻断整批 + 失败原因可枚举 + 未变化跳过**，对应
`SyncEngine` 的 `failed/errors/skipped` 和「失败资源不推进状态」。

### 1.3 连接器配置管理

`connectors/config_hash.py`、`config_diff.py` 表明 Onyx 把连接器配置当作需要
版本化/比较的对象：配置变化会影响索引重建。IPX 目前只保存 `config_json`，
在 PATCH 时更新；后续需要补「配置哈希 + 变更后强制全量」策略。

## 2. Airbyte Python CDK

- 仓库：`https://github.com/airbytehq/airbyte-python-cdk`
- 研究 commit：`9b547097da5e8c1eb3fefee4aceafa98cd7f2d39`（2026-11-24）
- 许可证：MIT

### 2.1 Stream / Slice / Record

`airbyte_cdk/sources/streams/core.py`：

- `Stream.read(configured_stream, state_manager, ...)` 以 **slice** 为单位循环：
  `next_slice → read_records → 更新状态 → checkpoint`；
- `stream_slices()` 把大范围拆成可恢复的小块（时间窗、分页、分区）；
- `state_checkpoint_interval` 每 N 条记录发一次 STATE，而不是每条都发；
- 每处理完一个 slice 后再发一次 checkpoint；
- `ConnectorStateManager` 以 `(stream, namespace)` 为键保存 per-stream state，
  并显式拒绝带 shared state 的 GLOBAL 消息，避免多流互相覆盖。

### 2.2 游标

`sources/streams/concurrent/cursor.py` 与 `checkpoint_reader` 展示了：

- 游标字段由连接器声明，状态由框架统一推进；
- `observe(record)` 与 `get_checkpoint()` 分离，支持「读到哪」和「提交到哪」
  不一致的失败恢复；
- 分页游标（RFR）与增量游标是两种不同状态，不能混用。

### 2.3 IPX 的取舍

IPX 不实现完整的 slice 抽象，而是保留最小等价物：

- `DiscoveryResult` 一次给出一批资源（可带 `cursor`）；
- `SyncState.cursor` 保存连接器自定义游标；
- `SyncEngine` 每处理 N 条变更调用 `StateStore.save()`；
- 状态只对**成功写入 Sink** 的资源推进，失败资源下次重试；
- 删除仅在 `DiscoveryResult.complete=True` 时执行。

这保留了 Airbyte 的恢复语义，但不需要引入它的消息协议与目录系统。

## 3. Meltano / Singer SDK

- 仓库：`https://github.com/meltano/sdk`
- 研究 commit：`093f579d41e0316cbbe074d7037bf70a38994599`（2026-11-26）
- 许可证：Apache-2.0

`streams/core.py`、`streams/_state.py`、`helpers/_state.py` 的关键机制：

- `StreamStateManager` 管理 `tap_state` 中的 stream/partition 状态；
- `get_starting_replication_key_value()` 从状态恢复上次的 replication key；
- `_increment_stream_state(record)` 按 replication key 单调推进；
- `PROGRESS_MARKERS` / `replication_key_signpost` / `starting_replication_value`
  用于标记「已完成到哪」与「本次从哪开始」；
- `finalize_state_progress_markers()` 在结束时清理临时进度标记，避免状态膨胀；
- 不排序流会明确警告「中断后不可恢复」，不做虚假承诺。

IPX 吸收：

- 状态里同时保存 `cursor`（下次从哪开始）和每资源 `checksum/version`（是否变化）；
- 只保存可 JSON 化的值；
- 明确区分「完整列举」与「增量列举」，后者不删除资源；
- 失败资源不写入状态，等价于 Singer 的「不推进 bookmark」。

## 4. rclone

- 仓库：`https://github.com/rclone/rclone`
- 研究 commit：`311d5270607240dac5774f0a7dd727ca5c02f943`（2026-11-27）
- 许可证：MIT

`fs/sync/sync.go`、`fs/operations/check.go` 的核心顺序：

1. 先按 size + modtime 快速比较（可配置精度），相同则跳过；
2. 需要时再比较 hash（后端支持时）；
3. 传输前再次校验源/目标大小，避免同步过程中变化；
4. 删除只在 `--delete-*` 策略下执行，且区分「源端删除」与「传输失败」；
5. `track-renames` 用 hash 识别重命名，避免删除后重传。

IPX 吸收：**两段式比较**（mtime+size 快速跳过，必要时内容 SHA-256）、
「删除必须基于完整列举」、单文件失败不影响其他文件。IPX 不使用 rclone 的
传输引擎，只实现本地文件连接器；S3/WebDAV 等后续按同一接口扩展。

## 5. Nango

- 仓库：`https://github.com/NangoHQ/nango`
- 许可证：**Elastic License 2.0**（自托管有功能限制，商业化前必须逐条核对）
- 提取内容：OAuth 2.0 授权、token 自动刷新、多租户 connection 记录、
  API proxy、webhook、同步任务。这些属于「凭证生命周期」层，IPX 尚未实现。

IPX 的边界：只保存 `auth_env` 这类**环境变量名**，不保存第三方 token；
OAuth 流程后续作为独立 Auth Manager 实现，不直接引入 Nango 代码。

## 6. Debezium

- 仓库：`https://github.com/debezium/debezium`
- 许可证：Apache-2.0
- 提取内容：日志型 CDC（PostgreSQL WAL/MySQL binlog）、变更事件顺序、
  offset/恢复位置、Outbox Event Router（业务事务与消息发布的一致性）。

IPX 已有 outbox + relay（V023），与 Debezium 的 Outbox Router 思路一致；
数据库 CDC 作为后续「Database Connector」实现：优先复用 outbox，只有在需要
捕获第三方库变更时才引入 Debezium（独立服务，通过 Kafka 接入）。

## 7. 对 IPX 的直接结论

| 能力 | 采用的做法 | 来源 |
|---|---|---|
| 连接器能力拆分 | `Connector` 协议 + `discover/read/acl` | Onyx |
| 增量与检查点 | `SyncState.cursor` + 每资源 checksum，成功才推进 | Airbyte / Singer |
| 快速跳过 | mtime+size 版本串，变化后再算 SHA-256 | rclone |
| 删除 | 仅完整列举时按状态差分删除 | Onyx / rclone |
| 失败处理 | 单资源失败不阻断，记录 `failed/errors` | Onyx |
| 权限 | `AclEntry` 随记录落库，检索强制执行留待 Phase 2 | Onyx |
| 凭证 | 配置只存环境变量名，不存 token | Onyx / Nango 教训 |
| 调度 | 先提供手动/API 触发，再接入 Temporal | Airbyte 平台层 |
| CDC | 复用 outbox；Debezium 作为后续 Database Connector | Debezium |

实现代码：`packages/connector_hub`、`services/connector_hub`、
`docs/architecture/connector-hub.md`。
