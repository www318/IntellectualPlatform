"""包清单 → 既有两套清单的适配器。

IPX 已经存在两份清单语义，插件包不能逼它们合流，只能翻译：

* ``packages.harness_contracts.contracts.PluginManifest`` —— 内核扩展点的
  L2 契约（trust/capabilities/requires/compatibility），L3 subprocess 插件
  在内核里只被「描述」，永不进程内加载；
* ``packages.plugin_runtime.PluginManifest`` —— L1 声明式清单
  （permissions + hooks），接入 run 装配与工具前后的治理钩子。

适配器是单向的：包清单是超集，翻译时丢掉的字段（runtime/entrypoint/
sandbox/marketplace）由 plugin_platform 的安装与运行时消费。
"""
from __future__ import annotations

from packages.harness_contracts.contracts import (
    Capability as KernelCapability,
    CapabilityType as KernelCapabilityType,
    LifecycleScope as KernelLifecycleScope,
    PluginManifest as KernelPluginManifest,
    PluginTrust,
    Requirement as KernelRequirement,
)
from packages.plugin_runtime.manifest import (
    HookSpec,
    PluginManifest as L1PluginManifest,
)

from .manifest import PluginPackageManifest


def to_kernel_manifest(manifest: PluginPackageManifest) -> KernelPluginManifest:
    """翻译为 harness_kernel 的内核清单，trust 固定为 SUBPROCESS。

    L3 边界：registry.py 只允许 builtin 进程内注册，subprocess 描述的插件
    由独立 Runtime 执行——这里显式写死 trust，防止调用方误传 builtin。
    """
    return KernelPluginManifest(
        key=manifest.key,
        name=manifest.name,
        version=manifest.version,
        trust=PluginTrust.SUBPROCESS,
        capabilities=tuple(
            KernelCapability(type=KernelCapabilityType(item.type), id=item.id)
            for item in manifest.capabilities
        ),
        config_schema=dict(manifest.config_schema),
        permissions=manifest.permissions,
        hooks=tuple(dict(item) for item in manifest.hooks),
        description=manifest.description,
        requires=tuple(
            KernelRequirement(type=item.type, id=item.id, version=item.version)
            for item in manifest.requires
        ),
        optional_requires=tuple(
            KernelRequirement(type=item.type, id=item.id, version=item.version)
            for item in manifest.optional_requires
        ),
        compatibility=manifest.compatibility,
        lifecycle_scope=KernelLifecycleScope(manifest.lifecycle_scope),
    )


def to_l1_manifest(manifest: PluginPackageManifest) -> L1PluginManifest:
    """翻译为 L1 声明式清单（只保留 permissions + hooks + 元数据）。"""
    return L1PluginManifest(
        key=manifest.key,
        name=manifest.name,
        version=manifest.version,
        permissions=manifest.permissions,
        hooks=tuple(HookSpec.from_dict(dict(item)) for item in manifest.hooks),
        description=manifest.description,
        risk_level=manifest.risk_level,
    )
