"""Reusable Feishu card layouts for answer replies.

Everything here is pure: no network, no database, no logging. The worker
resolves citations and downloads files; this module only decides how they are
laid out, so the same builders serve any document type or channel.

Extension points:
    * ``sources`` entries are plain dicts, so callers can add ``url``, ``size``
      or ``type`` without touching the layout.
    * ``extra_elements`` lets a caller append charts, images or notice blocks.
    * ``source_action`` names the card callback the buttons trigger.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Iterator

MAX_TABLE_COLUMNS = 6
MAX_TABLE_ROWS = 50
MAX_CARD_ELEMENTS = 100
MAX_TITLE_CHARS = 36
MAX_TEXT_CHARS = 6000

#: Feishu appends a long numeric suffix to uploaded files; it is noise in a button.
UPLOAD_SUFFIX = re.compile(r"_\d{10,}(?=\.[^.]+$)")

#: Extension -> (emoji, human label). Unknown types fall back to a paperclip.
FILE_STYLES: dict[str, tuple[str, str]] = {
    "pdf": ("📄", "PDF"),
    "doc": ("📝", "Word"),
    "docx": ("📝", "Word"),
    "xls": ("📊", "Excel"),
    "xlsx": ("📊", "Excel"),
    "csv": ("📊", "CSV"),
    "ppt": ("📽️", "PPT"),
    "pptx": ("📽️", "PPT"),
    "md": ("📃", "Markdown"),
    "txt": ("📃", "Text"),
    "png": ("🖼️", "Image"),
    "jpg": ("🖼️", "Image"),
    "jpeg": ("🖼️", "Image"),
    "gif": ("🖼️", "Image"),
    "webp": ("🖼️", "Image"),
}


def clean_filename(name: str) -> str:
    """Strip the numeric suffix Feishu adds when a file is uploaded to a chat."""
    return UPLOAD_SUFFIX.sub("", name)


def file_emoji(name: str) -> str:
    suffix = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return FILE_STYLES.get(suffix, ("📎", ""))[0]


def file_label(name: str) -> str:
    suffix = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return FILE_STYLES.get(suffix, ("📎", ""))[1]


def _table_cells(line: str) -> list[str]:
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    return [cell.strip() for cell in text.split("|")]


def _is_table_divider(line: str) -> bool:
    stripped = line.strip()
    if not stripped or "|" not in stripped:
        return False
    return all(set(part.strip()) <= {"-", ":", " "} and "-" in part for part in _table_cells(stripped))


def split_answer_blocks(answer: str) -> Iterator[tuple[str, Any]]:
    """Yield ("text", str) and ("table", (header, rows)) in the original order."""
    lines = answer.splitlines()
    index, buffer = 0, []
    while index < len(lines):
        if "|" in lines[index] and index + 1 < len(lines) and _is_table_divider(lines[index + 1]):
            if buffer:
                yield "text", "\n".join(buffer)
                buffer = []
            header = _table_cells(lines[index])
            index += 2
            rows = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                rows.append(_table_cells(lines[index]))
                index += 1
            yield "table", (header, rows[:MAX_TABLE_ROWS])
            continue
        buffer.append(lines[index])
        index += 1
    if buffer:
        yield "text", "\n".join(buffer)


def column_weights(header: list[str], rows: list[list[str]], columns: int) -> list[int]:
    """Give wide cells more of the row so long values are not squeezed flat."""
    widths: list[int] = []
    for index in range(columns):
        candidates = [header[index]] if index < len(header) else []
        candidates += [row[index] for row in rows if index < len(row)]
        widths.append(max((len(value) for value in candidates), default=1))
    average = (sum(widths) / columns) if columns else 1
    return [max(1, min(3, round(width / average))) if average else 1 for width in widths]


def _table_row(cells: list[str], columns: int, header: bool, weights: list[int]) -> dict[str, Any]:
    padded = (cells + [""] * columns)[:columns]
    return {
        "tag": "column_set",
        "flex_mode": "none",
        "background_style": "grey" if header else "default",
        "horizontal_spacing": "small",
        "columns": [
            {
                "tag": "column",
                "width": "weighted",
                "weight": weights[index] if index < len(weights) else 1,
                "vertical_align": "top",
                "elements": [{
                    "tag": "div",
                    "text": {"tag": "lark_md", "content": (f"**{cell}**" if header else cell) or " "},
                }],
            }
            for index, cell in enumerate(padded)
        ],
    }


def _table_records(header: list[str], rows: list[list[str]]) -> list[dict[str, Any]]:
    """Wide tables read better as one key/value block per row than as text."""
    blocks: list[dict[str, Any]] = []
    for row in rows:
        lines: list[str] = []
        for index, label in enumerate(header):
            value = row[index] if index < len(row) else ""
            if not value:
                continue
            lines.append(f"**{value}**" if index == 0 else f"{label}：{value}")
        if not lines:
            continue
        blocks.append({"tag": "div", "text": {"tag": "lark_md", "content": "\n".join(lines)}})
        blocks.append({"tag": "hr"})
    return blocks


def table_elements(header: list[str], rows: list[list[str]]) -> list[dict[str, Any]]:
    """Layout one markdown table for a Feishu card.

    Narrow tables become column_set rows; wide ones become key/value blocks,
    because the card width cannot fit seven or more readable columns.
    """
    columns = len(header)
    if columns < 2:
        fallback = " | ".join(header) + "\n" + "\n".join(" | ".join(row) for row in rows)
        return [{"tag": "div", "text": {"tag": "lark_md", "content": fallback[:MAX_TEXT_CHARS]}}]
    if columns > MAX_TABLE_COLUMNS:
        return _table_records(header, rows)
    weights = column_weights(header, rows, columns)
    elements = [_table_row(header, columns, header=True, weights=weights)]
    elements.extend(_table_row(row, columns, header=False, weights=weights) for row in rows)
    return elements


def source_elements(sources: Iterable[dict[str, Any]], action: str) -> list[dict[str, Any]]:
    """One clickable button per source; the file is sent only after the click."""
    elements: list[dict[str, Any]] = []
    for entry in sources:
        index = entry.get("index")
        name = str(entry.get("name") or "")
        label = f"{file_emoji(name)} [{index}] {name}" if index else f"{file_emoji(name)} {name}"
        if entry.get("pages"):
            label += f"（第{'、'.join(list(entry['pages'])[:4])}页）"
        elements.append({
            "tag": "action",
            "actions": [{
                "tag": "button",
                "text": {"tag": "plain_text", "content": label[:50]},
                "type": "default",
                "value": {
                    "action": action,
                    "document_id": entry.get("document_id"),
                    "name": name,
                },
            }],
        })
    return elements


def build_answer_card(
    answer: str,
    sources: Iterable[dict[str, Any]] = (),
    title: str = "",
    *,
    extra_elements: Iterable[dict[str, Any]] = (),
    source_action: str = "open_source",
    header_template: str = "blue",
) -> dict[str, Any]:
    """Assemble the answer card: title, body, tables, extras and source buttons."""
    elements: list[dict[str, Any]] = []
    for kind, payload in split_answer_blocks(answer):
        if kind == "text":
            text = payload.strip()
            if text:
                elements.append({"tag": "div", "text": {"tag": "lark_md", "content": text[:MAX_TEXT_CHARS]}})
            continue
        header, rows = payload
        elements.extend(table_elements(header, rows))
    while elements and elements[-1].get("tag") == "hr":
        elements.pop()
    if not elements:
        elements.append({"tag": "div", "text": {"tag": "lark_md", "content": "（无内容）"}})
    elements.extend(extra_elements)
    elements = elements[:MAX_CARD_ELEMENTS]
    buttons = source_elements(sources, source_action)
    if buttons:
        elements.append({"tag": "hr"})
        elements.append({"tag": "div", "text": {"tag": "lark_md", "content": "**来源文件**（点击后发送到会话）"}})
        elements.extend(buttons)
    heading = (title or "知识库回答").strip() or "知识库回答"
    if len(heading) > MAX_TITLE_CHARS:
        heading = heading[:MAX_TITLE_CHARS] + "…"
    return {
        "config": {"wide_screen_mode": True},
        "header": {"template": header_template, "title": {"tag": "plain_text", "content": heading}},
        "elements": elements,
    }
