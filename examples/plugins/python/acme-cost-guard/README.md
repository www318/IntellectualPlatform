# acme-cost-guard

IPX Python SDK（`packages/plugin_sdk`）的参考插件：估算并封顶单次运行的
模型开销。

## 能力

| 能力 | 说明 |
| --- | --- |
| `acme.cost-guard.estimate` | 按价目表估算一次模型调用的 USD 成本 |
| `acme.cost-guard.remaining_budget` | 返回配置预算与剩余额度 |
| `acme.cost-guard.auth_status` | 报告 `ACME_API_TOKEN` secret 是否可用（不回显值） |

## Hook

* **动态 deny**（`@app.hook`，仅经 `plugin.invoke_hook` 求值）：payload 中
  `estimated_cost` 超过配置 `budget` 即返回 `deny`；
* **声明式 observe**（`app.add_hook`，写入 `ipx-plugin.json`）：L1 在
  `tool.pre_invoke` 观测，不改变判定。

## 配置

`config_schema`（显式关闭式）：

* `budget`（number，必填）—— 单次运行成本上限；
* `currency`（string）—— 展示币种，默认 `USD`；
* `api_token`（object）—— `{"$secret": "ACME_API_TOKEN"}` 引用；进程内经
  `<NAME>_FILE` 文件注入，明文不落库、不进环境变量。

## 本地运行

```bash
IPX_PLUGIN_SOCKET=/tmp/acme-cost-guard.sock \
IPX_PLUGIN_KEY=acme.cost-guard \
python3 examples/plugins/python/acme-cost-guard/main.py
```

宿主侧由 `ProcessRuntime` 按清单 `entrypoint: ["python", "main.py"]` 拉起，
帧协议见 `docs/plugins/manifest-spec.md`。
