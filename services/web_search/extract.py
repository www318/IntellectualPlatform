"""网页正文提取。

优先用 trafilatura（若镜像里安装了），否则退回到标准库解析：去掉脚本、
样式、导航、页脚与广告容器。两条路径都只负责"正文"，下载由 ``fetch`` 负责。
"""
from __future__ import annotations

import re
from html import unescape
from html.parser import HTMLParser

_DROP_TAGS = {"script", "style", "noscript", "nav", "footer", "aside", "form", "svg", "iframe"}
_BLOCK_TAGS = {"p", "div", "section", "article", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre"}
_NOISE_ATTR = re.compile(
    r"(?:^|[-_\s])(?:nav|navbar|navigation|menu|header|footer|sidebar|breadcrumb|"
    r"cookie|consent|banner|signin|login|share|social|toolbar|pagination)(?:$|[-_\s])",
    re.IGNORECASE,
)
_WHITESPACE = re.compile(r"[ \t\u00a0]+")


def _is_noise(attrs: list[tuple[str, str | None]]) -> bool:
    """按 class/id/role 判断容器是否是导航、页脚等噪声。

    很多站点不用语义标签，只靠 ``class="navbar"``；这里只做容器级过滤，
    命中后整块丢弃，不参与正文统计。
    """
    for name, value in attrs:
        if not value:
            continue
        if name in {"class", "id"} and _NOISE_ATTR.search(value):
            return True
        if name == "role" and value in {"navigation", "banner", "contentinfo", "complementary"}:
            return True
    return False


class _TextExtractor(HTMLParser):
    def __init__(self, *, drop_noise: bool = True) -> None:
        super().__init__(convert_charrefs=True)
        self._drop_noise = drop_noise
        self._depth_skip = 0
        self._noise_stack: list[str] = []
        self._parts: list[str] = []
        self._in_title = False
        self.title = ""

    def handle_starttag(self, tag: str, attrs) -> None:  # noqa: D401 - HTMLParser hook
        noise = self._drop_noise and _is_noise(attrs)
        if tag in _DROP_TAGS or noise:
            self._depth_skip += 1
            self._noise_stack.append(tag)
        elif tag == "title":
            self._in_title = True
        elif tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _DROP_TAGS:
            self._depth_skip = max(0, self._depth_skip - 1)
        elif self._noise_stack and tag == self._noise_stack[-1]:
            self._noise_stack.pop()
            self._depth_skip = max(0, self._depth_skip - 1)
        elif tag == "title":
            self._in_title = False
        elif tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
            return
        if self._depth_skip:
            return
        text = _WHITESPACE.sub(" ", data)
        if text.strip():
            self._parts.append(text)

    def text(self) -> str:
        raw = "".join(self._parts)
        lines = [line.strip() for line in raw.splitlines()]
        cleaned = [line for line in lines if line]
        # 合并被块级标签切开的短行，避免正文变成一行一句。
        paragraphs: list[str] = []
        buffer: list[str] = []
        for line in cleaned:
            buffer.append(line)
            if len(" ".join(buffer)) > 120:
                paragraphs.append(" ".join(buffer))
                buffer = []
        if buffer:
            paragraphs.append(" ".join(buffer))
        return "\n\n".join(paragraphs).strip()


def _trafilatura(html: str) -> str:
    try:
        import trafilatura  # type: ignore
    except Exception:
        return ""
    try:
        extracted = trafilatura.extract(html, include_tables=True, include_comments=False)
    except Exception:
        return ""
    return (extracted or "").strip()


def _parse(html: str, *, drop_noise: bool) -> tuple[str, str]:
    parser = _TextExtractor(drop_noise=drop_noise)
    parser.feed(html)
    parser.close()
    return unescape(parser.title).strip()[:300], parser.text()


def extract_article(html: str) -> tuple[str, str]:
    """返回 ``(title, text)``；正文为空时抛 ``ValueError``。

    噪声容器过滤是启发式的：有些站点把整页包在 ``class="header"`` 里。所以
    过滤后正文过短时，回退到不过滤的版本，宁可留一点导航也不能误删正文。
    """
    text = _trafilatura(html)
    title, fallback = _parse(html, drop_noise=True)
    if not text:
        text = fallback
        if len(text) < 200:
            title, unfiltered = _parse(html, drop_noise=False)
            if len(unfiltered) > len(text):
                text = unfiltered
    if len(text) < 40:
        raise ValueError("No article content extracted")
    return title, text


def plain_text(body: str) -> str:
    return unescape(body).strip()
