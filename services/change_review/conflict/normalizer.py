"""位置与路径归一化。"""
from __future__ import annotations

import re

_SEPARATORS = re.compile(r"[\\/]+")


def normalize_path(path: str) -> str:
    cleaned = _SEPARATORS.sub("/", (path or "").strip())
    cleaned = cleaned.removeprefix("./")
    return cleaned


def normalize_location(finding) -> dict[str, int | str]:
    start = getattr(finding, "start_line", None)
    end = getattr(finding, "end_line", None)
    if start is None:
        start = 0
    if end is None or end < start:
        end = start
    return {"file": normalize_path(getattr(finding, "file_path", "")), "start": int(start), "end": int(end)}


def intervals_overlap(a: dict, b: dict) -> bool:
    return a["start"] <= b["end"] and b["start"] <= a["end"]
