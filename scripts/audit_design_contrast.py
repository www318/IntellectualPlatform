#!/usr/bin/env python3
"""WCAG 2.x contrast audit for the Desktop 2.0 Aurora palette.

The input is a computed-token snapshot produced by a real browser session for
``light`` and ``dark``.  Using computed values (instead of parsing CSS) catches
the cascade/specificity problem that originally left portals on the legacy
theme.  All ratios follow WCAG relative luminance; normal text targets 4.5:1
and non-text control boundaries target 3:1.

Usage:
    python3 scripts/audit_design_contrast.py --snapshot theme-after.json \
        --out build/desktop/qa/desktop-2.0/p1/contrast-after.json
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# (foreground, background, optional solid base behind a translucent bg, minimum)
PAIRS: list[tuple[str, str, str | None, float]] = []

for surface in ("--ipx-bg", "--ipx-surface", "--ipx-surface-2"):
    for ink in ("--ipx-ink", "--ipx-ink-2", "--ipx-ink-3", "--ipx-muted", "--ipx-muted-2"):
        PAIRS.append((ink, surface, None, 4.5))

for brand in ("--ipx-brand", "--ipx-brand-hover", "--ipx-brand-active"):
    for surface in ("--ipx-bg", "--ipx-surface", "--ipx-surface-2"):
        PAIRS.append((brand, surface, None, 4.5))
    PAIRS.append((brand, "--ipx-brand-soft", "--ipx-surface", 4.5))

for surface in ("--ipx-brand", "--ipx-brand-hover", "--ipx-brand-active"):
    PAIRS.append(("--ipx-on-brand", surface, None, 4.5))

for state in ("ok", "warn", "danger", "info"):
    color = f"--ipx-{state}"
    PAIRS.append((color, f"--ipx-{state}-soft", "--ipx-surface", 4.5))
    PAIRS.append((color, "--ipx-surface", None, 4.5))
    PAIRS.append((color, "--ipx-bg", None, 4.5))

for surface in ("--ipx-surface", "--ipx-bg", "--ipx-surface-2"):
    PAIRS.append(("--ipx-line-strong", surface, None, 3.0))


def parse_color(value: str) -> tuple[float, float, float, float]:
    value = value.strip()
    if value.startswith("#"):
        value = value[1:]
        if len(value) in (3, 4):
            value = "".join(ch * 2 for ch in value)
        if len(value) == 6:
            value += "ff"
        if len(value) != 8:
            raise ValueError(f"unsupported hex colour: {value!r}")
        return tuple(int(value[i : i + 2], 16) / 255.0 for i in range(0, 8, 2))  # type: ignore[return-value]

    match = re.match(r"rgba?\((.*)\)", value)
    if not match:
        raise ValueError(f"unsupported colour syntax: {value!r}")
    parts = [p.strip() for p in re.split(r"[,/\s]+", match.group(1).strip()) if p.strip()]
    if len(parts) not in (3, 4):
        raise ValueError(f"unsupported colour syntax: {value!r}")
    rgb = [float(p) / 255.0 for p in parts[:3]]
    alpha = float(parts[3]) if len(parts) == 4 else 1.0
    return rgb[0], rgb[1], rgb[2], alpha


def composite(fg: tuple[float, float, float, float], bg: tuple[float, float, float, float]):
    """Composite an RGBA layer over an opaque RGBA background."""
    return tuple(fg[i] * fg[3] + bg[i] * (1.0 - fg[3]) for i in range(3)) + (1.0,)


def luminance(rgb: tuple[float, float, float, float]) -> float:
    def channel(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(rgb[0]) + 0.7152 * channel(rgb[1]) + 0.0722 * channel(rgb[2])


def contrast(fg_value: str, bg_value: str, base_value: str | None) -> float:
    fg = parse_color(fg_value)
    bg = parse_color(bg_value)
    if bg[3] < 1.0:
        if base_value is None:
            raise ValueError("translucent background needs an opaque base")
        base = parse_color(base_value)
        bg = composite(bg, base)
        fg = composite(fg, bg)
    elif fg[3] < 1.0:
        fg = composite(fg, bg)
    high, low = sorted((luminance(fg), luminance(bg)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def audit(theme: str, tokens: dict[str, str]) -> list[dict]:
    rows: list[dict] = []
    for fg, bg, base, minimum in PAIRS:
        try:
            ratio = contrast(tokens[fg], tokens[bg], tokens[base] if base else None)
        except (KeyError, ValueError) as exc:
            rows.append({"theme": theme, "fg": fg, "bg": bg, "error": str(exc), "pass": False})
            continue
        rows.append(
            {
                "theme": theme,
                "fg": fg,
                "bg": bg,
                **({"base": base} if base else {}),
                "ratio": round(ratio, 2),
                "minimum": minimum,
                "pass": ratio >= minimum,
            }
        )
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    snapshot_path = args.snapshot if args.snapshot.is_absolute() else ROOT / args.snapshot
    payload = json.loads(snapshot_path.read_text(encoding="utf8"))
    themes = payload.get("themes") or {}
    rows: list[dict] = []
    missing: list[str] = []
    for theme in ("light", "dark"):
        if theme not in themes:
            missing.append(f"missing theme {theme}")
            continue
        tokens = themes[theme].get("root") or {}
        rows.extend(audit(theme, tokens))

    failures = [row for row in rows if not row.get("pass")]
    report = {
        "kind": "ipx-desktop-2.0-wcag-contrast",
        "snapshot": str(snapshot_path),
        "standard": "WCAG 2.x relative-luminance contrast; text 4.5:1, control boundary 3:1",
        "total": len(rows),
        "passed": len(rows) - len(failures),
        "failed": len(failures),
        "failures": failures,
        "rows": rows,
        "missing": missing,
    }
    if args.out:
        out = args.out if args.out.is_absolute() else ROOT / args.out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(json.dumps({k: report[k] for k in ("total", "passed", "failed", "missing")}, ensure_ascii=False))
    for row in failures[:40]:
        if "error" in row:
            print(f"  {row['theme']} {row['fg']} on {row['bg']}: {row['error']}")
        else:
            print(f"  {row['theme']} {row['fg']} on {row['bg']}: {row['ratio']:.2f} < {row['minimum']}")
    return 1 if failures or missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
