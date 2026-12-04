"""插件运行时（PLG-06）：进程与容器双隔离，Unix Socket RPC 通信。

设计边界：

* 插件代码**永不**进入 API/worker 进程——L3 subprocess 边界
  （harness_kernel.registry）在这里兑现；
* 协议是 ``packages.plugin_spec.rpc`` 的长度前缀 JSON（v1 冻结）；
* 宿主生成并校验调用上下文（tenant/actor/run/trace/deadline），
  插件自报身份一律不信任；
* secret 不进 env 明文：写入 instance 目录 secrets/ 后以 ``<NAME>_FILE``
  指向文件（复用 services/api/secrets.py 约定）。
"""
from .base import Health, Instance, RuntimeProtocol, RuntimeUnavailable
from .container import ContainerRuntime
from .process import ProcessRuntime
from .rpc import RpcClient

__all__ = [
    "ContainerRuntime",
    "Health",
    "Instance",
    "ProcessRuntime",
    "RpcClient",
    "RuntimeProtocol",
    "RuntimeUnavailable",
]
