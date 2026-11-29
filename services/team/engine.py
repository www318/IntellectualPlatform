"""协作执行引擎的选择开关。

单独放一个模块，是为了让「选哪种引擎」这个判断不依赖工作流客户端：HTTP 进程
在数据库模式下不应该为了读一个环境变量而把 Temporal SDK 拉进来。
"""
from __future__ import annotations

import os

DEFAULT_ENGINE = "database"


def engine() -> str:
    return os.getenv("IPX_COLLABORATION_ENGINE", DEFAULT_ENGINE).strip().lower() or DEFAULT_ENGINE


def temporal_enabled() -> bool:
    return engine() == "temporal"
