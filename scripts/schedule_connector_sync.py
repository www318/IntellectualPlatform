#!/usr/bin/env python3
"""为数据源启动 Temporal 同步工作流（可带 cron）。

一次性同步::

    python3 scripts/schedule_connector_sync.py --tenant <uuid> --data-source <uuid>

周期同步::

    python3 scripts/schedule_connector_sync.py --tenant <uuid> --data-source <uuid> \
        --cron "*/5 * * * *"
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.connector_hub.temporal import start_connector_sync  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="启动 Connector Hub Temporal 同步")
    parser.add_argument("--tenant", required=True, help="租户 UUID")
    parser.add_argument("--data-source", required=True, help="数据源 UUID")
    parser.add_argument("--cron", default="", help="Temporal cron，例如 '*/5 * * * *'")
    parser.add_argument("--temporal", default="", help="Temporal 地址，覆盖 IPX_TEMPORAL_ADDRESS")
    args = parser.parse_args(argv)
    if args.temporal:
        os.environ["IPX_TEMPORAL_ADDRESS"] = args.temporal
    workflow_id = asyncio.run(start_connector_sync(args.tenant, args.data_source, cron=args.cron))
    print(workflow_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
