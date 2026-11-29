"""文档版本差异：以 chunk 为单元的对比内核。

纯函数，不访问数据库：输入两个版本的 chunk 列表，输出结构化差异。HTTP 路由与
Agent 工具复用同一份实现，避免"接口看到的差别"和"Agent 说的差别"不一致。

两个设计取舍：

* **以 chunk 为单元**：句级 diff 更细，但无法把一句变化映射回可点击的引用；
  chunk 自带页码与索引，回答里的"第 3 页"才能真正定位。
* **先剔噪声再比较**：页眉、页脚、水印会在每个 chunk 里重复，若不清掉，
  每一段都会被判成"变化"。噪声按"两版合并后的出现次数"判定，保证两边用
  同一个集合，不会因 chunk 数量不同而出现伪差异。
"""
from __future__ import annotations

import difflib
import re
from typing import Any, Iterable, Sequence

#: 每类变化最多返回多少条，避免一次对比撑爆模型上下文。
MAX_CHANGES_PER_KIND = 20
#: 单条文本的展示上限；超出部分截断并标注。
MAX_TEXT_CHARS = 600
#: 短行在两版合并后至少要出现这么多次，才可能是页眉/水印。
MAX_NOISE_LINES = 60

_INLINE_SPACE = re.compile(r"[ \t\u3000]+")


def normalise(text: str) -> str:
    """压缩行内空白，便于比较同一句话的排版差异。"""
    return _INLINE_SPACE.sub(" ", text or "").strip()


def noise_lines(chunks: Iterable[str], *, minimum: int = 3) -> set[str]:
    """跨 chunk 反复出现的短行：页眉、页脚、水印。

    阈值取 ``max(minimum, 半数 chunk)``：文档只有两三段时不会误删，段落较多时
    同一行若出现在一半以上的片段里，基本只可能是模板痕迹。
    """
    texts = list(chunks)
    threshold = max(minimum, (len(texts) + 1) // 2)
    counts: dict[str, int] = {}
    for text in texts:
        for line in (text or "").splitlines():
            cleaned = normalise(line)
            if 0 < len(cleaned) <= MAX_NOISE_LINES:
                counts[cleaned] = counts.get(cleaned, 0) + 1
    return {line for line, count in counts.items() if count >= threshold}


def strip_noise(chunks: Sequence[dict], noise: set[str]) -> list[dict]:
    """去掉噪声行与空片段，保留页/索引等定位信息。"""
    cleaned: list[dict] = []
    for chunk in chunks:
        lines = [
            normalise(line)
            for line in (chunk.get("text") or "").splitlines()
            if normalise(line) and normalise(line) not in noise
        ]
        text = " ".join(lines)
        if text:
            cleaned.append({**chunk, "text": text})
    return cleaned


def _clip(text: str) -> str:
    text = normalise(text)
    return text if len(text) <= MAX_TEXT_CHARS else f"{text[:MAX_TEXT_CHARS]}…"


def _entry(kind: str, chunk: dict, **extra: Any) -> dict[str, Any]:
    return {
        "kind": kind,
        "chunk_index": chunk.get("chunk_index"),
        "page_start": chunk.get("page_start"),
        "page_end": chunk.get("page_end"),
        **extra,
    }


def diff_chunks(before: Sequence[dict], after: Sequence[dict]) -> dict[str, Any]:
    """比较两个版本的 chunk，返回结构化的新增/删除/修改。

    每个 chunk 至少要有 ``text``；``chunk_index``、``page_start``、``page_end``
    用于把变化映射回可引用的位置。
    """
    noise = noise_lines([chunk.get("text") or "" for chunk in before]
                        + [chunk.get("text") or "" for chunk in after])
    old = strip_noise(before, noise)
    new = strip_noise(after, noise)

    matcher = difflib.SequenceMatcher(
        a=[chunk["text"] for chunk in old],
        b=[chunk["text"] for chunk in new],
        autojunk=False,
    )
    added: list[dict] = []
    removed: list[dict] = []
    changed: list[dict] = []
    unchanged = 0

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            unchanged += i2 - i1
        elif tag == "insert":
            for j in range(j1, j2):
                added.append(_entry("added", new[j], text=_clip(new[j]["text"])))
        elif tag == "delete":
            for i in range(i1, i2):
                removed.append(_entry("removed", old[i], text=_clip(old[i]["text"])))
        else:  # replace：先按顺序配对成"修改"，多出来的分别算增/删
            paired = min(i2 - i1, j2 - j1)
            for offset in range(paired):
                changed.append(_entry(
                    "changed", new[j1 + offset],
                    before=_clip(old[i1 + offset]["text"]),
                    after=_clip(new[j1 + offset]["text"]),
                ))
            for i in range(i1 + paired, i2):
                removed.append(_entry("removed", old[i], text=_clip(old[i]["text"])))
            for j in range(j1 + paired, j2):
                added.append(_entry("added", new[j], text=_clip(new[j]["text"])))

    counts = {
        "added": len(added),
        "removed": len(removed),
        "changed": len(changed),
        "unchanged": unchanged,
    }
    truncated = any(len(items) > MAX_CHANGES_PER_KIND for items in (added, removed, changed))
    return {
        "counts": counts,
        "similarity": round(matcher.ratio(), 4),
        "changes": {
            "added": added[:MAX_CHANGES_PER_KIND],
            "removed": removed[:MAX_CHANGES_PER_KIND],
            "changed": changed[:MAX_CHANGES_PER_KIND],
        },
        "ignored_noise": sorted(noise)[:10],
        "truncated": truncated,
        "sections": {
            "before": len(old),
            "after": len(new),
            "ignored_before": len(before) - len(old),
            "ignored_after": len(after) - len(new),
        },
    }


def _page_hint(entry: dict) -> str:
    start, end = entry.get("page_start"), entry.get("page_end")
    if start and end and start != end:
        return f"第 {start}–{end} 页"
    if start:
        return f"第 {start} 页"
    return ""


def render_summary(result: dict[str, Any], *, filename: str = "",
                   from_version: int, to_version: int, limit: int = 5) -> str:
    """把差异渲染成一段可直接作为回答的中文摘要。"""
    counts = result["counts"]
    head = f"《{filename}》v{from_version} → v{to_version}" if filename else f"v{from_version} → v{to_version}"
    if not any(counts[key] for key in ("added", "removed", "changed")):
        return f"{head}：没有检测到实质内容变化（{counts['unchanged']} 段一致）。"

    parts = []
    if counts["added"]:
        parts.append(f"新增 {counts['added']} 段")
    if counts["removed"]:
        parts.append(f"删除 {counts['removed']} 段")
    if counts["changed"]:
        parts.append(f"修改 {counts['changed']} 段")
    parts.append(f"未变 {counts['unchanged']} 段")
    lines = [f"{head}：{'、'.join(parts)}（相似度 {result['similarity']:.0%}）。"]

    sample: list[str] = []
    for entry in result["changes"]["added"]:
        page = _page_hint(entry)
        sample.append(f"新增{(' · ' + page) if page else ''}：{entry['text'][:120]}")
    for entry in result["changes"]["removed"]:
        page = _page_hint(entry)
        sample.append(f"删除{(' · ' + page) if page else ''}：{entry['text'][:120]}")
    for entry in result["changes"]["changed"]:
        page = _page_hint(entry)
        sample.append(f"修改{(' · ' + page) if page else ''}：{entry['before'][:80]} → {entry['after'][:80]}")
    if sample:
        lines.append("主要变化：")
        lines.extend(f"{index}. {text}" for index, text in enumerate(sample[:limit], start=1))
        if len(sample) > limit:
            lines.append(f"另有 {len(sample) - limit} 处变化，详见 changes 字段。")
    if result.get("truncated"):
        lines.append("（变化过多，已按类型各保留前 20 条。）")
    return "\n".join(lines)
