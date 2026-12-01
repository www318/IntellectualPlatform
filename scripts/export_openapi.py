#!/usr/bin/env python3
"""Write the full IPX HTTP API contract to ``contracts/openapi/ipx-api-v1.json``.

Run from the repository root:

    python3 scripts/export_openapi.py
    python3 scripts/export_openapi.py --check   # fail if the file is stale

CI should use ``--check`` so a route change cannot land without updating the
published snapshot. The identity-only contract stays in ``identity-v1.yaml``.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "contracts/openapi/ipx-api-v1.json"


def render() -> str:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from services.api.main import app

    spec = app.openapi()
    return json.dumps(spec, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="fail instead of writing when stale")
    args = parser.parse_args()

    text = render()
    if args.check:
        if not TARGET.exists():
            print(f"missing {TARGET.relative_to(ROOT)}; run scripts/export_openapi.py", file=sys.stderr)
            return 1
        if TARGET.read_text(encoding="utf-8") != text:
            print(
                f"{TARGET.relative_to(ROOT)} is stale; run scripts/export_openapi.py",
                file=sys.stderr,
            )
            return 1
        print("OpenAPI snapshot is up to date.")
        return 0

    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(text, encoding="utf-8")
    paths = len(json.loads(text)["paths"])
    print(f"Wrote {TARGET.relative_to(ROOT)} ({paths} paths).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
