"""IPX 插件包规范：清单校验、既有清单适配与 Runtime 帧协议。"""
from .manifest import (
    PLUGIN_TYPES,
    Capability,
    PluginPackageManifest,
    PluginSpecError,
    Requirement,
    validate_package_dir,
)
from .rpc import (
    MAX_FRAME_BYTES,
    RPC_METHODS,
    RpcFrameError,
    decode_frame,
    encode_frame,
    error_response,
    read_frame,
    response,
    write_frame,
)

__all__ = [
    "MAX_FRAME_BYTES",
    "PLUGIN_TYPES",
    "RPC_METHODS",
    "Capability",
    "PluginPackageManifest",
    "PluginSpecError",
    "Requirement",
    "RpcFrameError",
    "decode_frame",
    "encode_frame",
    "error_response",
    "read_frame",
    "response",
    "validate_package_dir",
    "write_frame",
]
