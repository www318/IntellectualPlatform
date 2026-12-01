"""性能模式（P2）：图片尺寸、懒加载、优先级与渲染阻塞脚本。

这些规则全部是 advisory（``severity="info"``）：它们只提示可优化点，从不把
run 标记为失败，也不阻断回答。静态正则无法测量真实 LCP/INP/CLS，因此规则保持
保守：文件里已有对应属性时直接跳过，宁可漏报。
"""
from __future__ import annotations

import re

from services.guidance.rules import WEB_FILE_GLOBS, Rule

#: 只有 HTML 文档才会阻塞渲染；组件脚本由打包器处理，不在本规则范围。
_HTML_GLOBS: tuple[str, ...] = ("*.html", "*.htm")

_IMG_TAG = re.compile(r"<img\b[^>]*>", re.IGNORECASE)

#: 同一标签内缺少 width 或 height；属性可以跨行。
_IMG_WITHOUT_DIMENSIONS = re.compile(
    r"<img\b(?![^>]*\bwidth\s*=)(?![^>]*\bheight\s*=)[^>]*>",
    re.IGNORECASE,
)

_IMG_WITH_LAZY = re.compile(r"\bloading\s*=\s*[\"']?\s*lazy\b", re.IGNORECASE)
_FETCH_PRIORITY = re.compile(r"\bfetchpriority\s*=", re.IGNORECASE)

#: 没有 defer / async / type="module" 的脚本会阻塞 HTML 解析；JSON-LD 等
#: 非脚本数据块不执行，直接排除。
_RENDER_BLOCKING_SCRIPT = re.compile(
    r"<script\b"
    r"(?![^>]*\bdefer\b)"
    r"(?![^>]*\basync\b)"
    r"(?![^>]*\btype\s*=\s*[\"']module[\"'])"
    r"(?![^>]*\btype\s*=\s*[\"']application/)"
    r"[^>]*>",
    re.IGNORECASE,
)

RULES: tuple[Rule, ...] = (
    Rule(
        id="perf.img-no-dimensions",
        kind="perf",
        guide_slug="image-loading-and-priority",
        file_globs=WEB_FILE_GLOBS,
        pattern=_IMG_WITHOUT_DIMENSIONS,
        severity="info",
        message="检测到缺少 width / height 的 <img>，可能在加载时引发布局偏移",
        fix_hint="为图片声明 width 与 height（或 aspect-ratio），让浏览器预留布局空间",
    ),
    Rule(
        id="perf.img-no-lazy",
        kind="perf",
        guide_slug="image-loading-and-priority",
        file_globs=WEB_FILE_GLOBS,
        pattern=_IMG_TAG,
        severity="info",
        message="文件中的图片没有 loading=\"lazy\"，首屏外的图片会提前请求",
        fix_hint="为首屏外图片补 loading=\"lazy\"；首屏主图保留 eager 并配合 fetchpriority",
        absent_patterns=(_IMG_WITH_LAZY,),
    ),
    Rule(
        id="perf.img-no-fetchpriority",
        kind="perf",
        guide_slug="image-loading-and-priority",
        file_globs=WEB_FILE_GLOBS,
        pattern=_IMG_TAG,
        severity="info",
        message="文件中的图片没有声明 fetchpriority，LCP 候选图无法优先加载",
        fix_hint="给 LCP 候选图设置 fetchpriority=\"high\"，其余图片按需设为 low/auto",
        absent_patterns=(_FETCH_PRIORITY,),
    ),
    Rule(
        id="perf.render-blocking-script",
        kind="perf",
        guide_slug="",
        file_globs=_HTML_GLOBS,
        pattern=_RENDER_BLOCKING_SCRIPT,
        severity="info",
        message="检测到没有 defer / async / type=\"module\" 的 <script>，会阻塞 HTML 解析",
        fix_hint="为脚本加 defer 或 type=\"module\"；独立统计类脚本用 async",
    ),
)
