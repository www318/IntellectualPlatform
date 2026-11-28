#!/usr/bin/env python3
"""Backfill chunk/vector indexes for documents uploaded before hybrid retrieval."""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.api.database import initialize  # noqa: E402
from services.ingestion_worker.pipeline import reindex_missing  # noqa: E402


def main() -> None:
    logging.basicConfig(level="INFO")
    parser = argparse.ArgumentParser()
    parser.add_argument("--tenant", default=None, help="Only reindex one tenant id")
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--force", action="store_true", help="Reindex documents that already have chunks (e.g. after changing embedding model)")
    args = parser.parse_args()
    initialize()
    count = reindex_missing(args.tenant, args.limit, args.force)
    print(f"reindexed {count} document(s)")


if __name__ == "__main__":
    main()
