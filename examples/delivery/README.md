# 单页应用交付

使用原生 IPX Agent、Python Playwright 和 Chromium。先将 API 数据库迁移到 V151，配置可用的聊天模型和环境变量 `IPX_API_URL`、`IPX_API_TOKEN`。在仓库根目录运行以下命令。输出目录必须不存在。

```sh
python3 -m playwright install chromium
python3 -m cli.ipx deliver examples/delivery/counter.json --out build/new-counter --repairs 2
```

可用 `--agent-id` 选择原生 Agent。默认允许两次修复，范围 0 到 3。每次生成会调用模型并可能产生费用。规格和失败后的页面源码会作为对话内容发给 IPX，请勿包含密钥。

## 验收规则

- `goal` 描述需求。`checks` 包含 1 到 12 项，每项有唯一的 `id`、目标 `selector` 和预期可见文本 `text`。
- 每项从独立浏览器上下文开始。可选的 `steps` 数组支持 `{"click":"#add"}` 和 `{"selector":"#name","fill":"小林"}`。同一流程的操作放在同一项中。
- 每轮重跑全部验收点。页面为内联脚本和样式的单个 HTML 文件，上限 32 KiB。预览阻止外部资源，无法覆盖后端服务与跨站工作流。验收仅覆盖已声明的场景，请在部署前审查生成代码。
- 每轮目录保留页面、截图和带模型运行 ID、SHA-256 的 qa-verdict.json。只有全部通过才生成 delivery.zip，含最终页面、规格、截图和验收报告。失败返回非零退出码。不会自动发布到外部服务。

## 复测

```sh
python3 -m pytest e2e/test_delivery.py -q
IPX_UNIT_ONLY=1 python3 -m pytest tests/unit/test_fix_loop.py tests/test_schema_version.py -q
```

浏览器测试固定编码响应，覆盖修复成功和耗尽重试。使用专用 PostgreSQL 测试库运行 `tests/test_delivery_api.py` 可验证聊天接口向模型传递修复材料。

团队仓库任务另走 `POST /api/teams/{team_id}/fix-loops`，需要已完成的源 QA、证据和两个独立工作树。该接口的验收报告与本地单页 ZIP 分开管理。多工作树之间的代码同步、审批后的继续执行及部署版本仍需设备端联调。
