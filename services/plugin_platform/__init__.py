"""IPX 插件平台：注册表、安装、配置、生命周期、运行时与能力网关。

分层（对齐 docs/plugins/00-existing-architecture.md）：

* ``registry``      —— 版本化注册（V124 plugin_versions）
* ``jobs`` / ``installer`` —— 异步安装任务（V125/V126）
* ``config``        —— Schema 驱动配置与 secret 引用
* ``lifecycle``     —— 状态机，唯一状态写入口
* ``runtime``       —— 进程 / 容器隔离运行时（Unix Socket RPC）
* ``gateway``       —— 能力出口，接入既有 Tool Registry / MCP / hooks
* ``security``      —— 权限判定、制品校验、egress 白名单
"""
