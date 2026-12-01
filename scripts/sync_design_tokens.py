#!/usr/bin/env python3
"""Sync IPX design tokens from the single source into both front ends.

Source: packages/design-tokens/tokens.css
Targets: web/src/styles/tokens.css, desktop/src/tokens.css

Usage:
    python3 scripts/sync_design_tokens.py          # write generated files
    python3 scripts/sync_design_tokens.py --check  # fail if out of sync
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "packages/design-tokens/tokens.css"
TARGETS = [
    ROOT / "web/src/styles/tokens.css",
    ROOT / "desktop/src/tokens.css",
]
HEADER = (
    "/* generated from packages/design-tokens/tokens.css — do not edit\n"
    " * run: python3 scripts/sync_design_tokens.py */\n"
)


def render() -> str:
    body = SOURCE.read_text(encoding="utf-8")
    return HEADER + body


def main(argv: list[str]) -> int:
    check = "--check" in argv
    if not SOURCE.exists():
        print(f"missing token source: {SOURCE}", file=sys.stderr)
        return 2

    expected = render()
    stale: list[Path] = []
    for target in TARGETS:
        current = target.read_text(encoding="utf-8") if target.exists() else ""
        if current == expected:
            continue
        stale.append(target)
        if not check:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(expected, encoding="utf-8")

    if check and stale:
        for target in stale:
            print(f"out of sync: {target.relative_to(ROOT)}", file=sys.stderr)
        print("run: python3 scripts/sync_design_tokens.py", file=sys.stderr)
        return 1

    if check:
        print("design tokens are in sync")
    else:
        print(f"synced {len(TARGETS)} target(s) from {SOURCE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
