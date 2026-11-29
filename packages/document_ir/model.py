"""IPX 统一文档中间表示（文档 §4.2）。

Parser Router 把 PDF、Office、HTML、代码统一成 Document IR，后续的分块、
实体抽取、Embedding、引用定位都以它为唯一输入。IR 必须保留来源 URI、
页码和 Bounding Box——否则答案无法给出可核验的引用。

IR 一旦生成就不可变：版本激活由新对象完成，而不是原地修改旧版本。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

BLOCK_TYPES = frozenset({"heading", "paragraph", "list", "table", "image", "formula", "code", "footnote"})
TEXTUAL_TYPES = frozenset({"heading", "paragraph", "list", "table", "formula", "code", "footnote"})


@dataclass(frozen=True, slots=True)
class BBox:
    """归一化坐标（0..1），与渲染分辨率无关。"""

    x0: float
    y0: float
    x1: float
    y1: float

    def __post_init__(self) -> None:
        values = (self.x0, self.y0, self.x1, self.y1)
        if any(not 0.0 <= value <= 1.0 for value in values):
            raise ValueError("bbox coordinates must be within 0..1")
        if self.x0 >= self.x1 or self.y0 >= self.y1:
            raise ValueError("bbox must have positive area")

    def to_list(self) -> list[float]:
        return [self.x0, self.y0, self.x1, self.y1]


@dataclass(frozen=True, slots=True)
class Provenance:
    source_uri: str
    page: int | None = None
    bbox: BBox | None = None
    parser: str = ""
    parser_version: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_uri": self.source_uri,
            "page": self.page,
            "bbox": self.bbox.to_list() if self.bbox else None,
            "parser": self.parser,
            "parser_version": self.parser_version,
        }


@dataclass(frozen=True, slots=True)
class Page:
    number: int
    width: float = 0.0
    height: float = 0.0

    def __post_init__(self) -> None:
        if self.number < 1:
            raise ValueError("page number starts at 1")
        if self.width < 0 or self.height < 0:
            raise ValueError("page dimensions cannot be negative")


@dataclass(frozen=True, slots=True)
class Block:
    id: str
    type: str
    text: str = ""
    page: int | None = None
    bbox: BBox | None = None
    level: int = 0
    attributes: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("block requires a non-empty id")
        if self.type not in BLOCK_TYPES:
            raise ValueError(f"unsupported block type: {self.type}")
        if self.type != "image" and not self.text.strip():
            raise ValueError(f"block {self.id} of type {self.type} requires text")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "text": self.text,
            "page": self.page,
            "bbox": self.bbox.to_list() if self.bbox else None,
            "level": self.level,
            "attributes": dict(self.attributes),
        }


@dataclass(frozen=True, slots=True)
class DocumentIR:
    document_id: str
    tenant_id: str
    source_uri: str
    version: int = 1
    mime_type: str = "application/octet-stream"
    title: str = ""
    language: str = ""
    pages: tuple[Page, ...] = ()
    blocks: tuple[Block, ...] = ()
    acl_subjects: frozenset[str] = frozenset()
    acl_public: bool = False
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in ("document_id", "tenant_id", "source_uri"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"document requires a non-empty {name}")
        if self.version < 1:
            raise ValueError("version starts at 1")
        seen: set[str] = set()
        page_numbers = {page.number for page in self.pages}
        for block in self.blocks:
            if block.id in seen:
                raise ValueError(f"duplicate block id: {block.id}")
            seen.add(block.id)
            if block.page is not None and page_numbers and block.page not in page_numbers:
                raise ValueError(f"block {block.id} references missing page {block.page}")

    @property
    def text(self) -> str:
        return "\n\n".join(block.text for block in self.blocks if block.type in TEXTUAL_TYPES and block.text.strip())

    @property
    def digest(self) -> str:
        """内容摘要，用于判断版本是否真的变化。"""
        return hashlib.sha256(self.text.encode()).hexdigest()

    def blocks_on(self, page: int) -> list[Block]:
        return [block for block in self.blocks if block.page == page]

    def to_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "tenant_id": self.tenant_id,
            "source_uri": self.source_uri,
            "version": self.version,
            "mime_type": self.mime_type,
            "title": self.title,
            "language": self.language,
            "acl_subjects": sorted(self.acl_subjects),
            "acl_public": self.acl_public,
            "pages": [{"number": p.number, "width": p.width, "height": p.height} for p in self.pages],
            "blocks": [block.to_dict() for block in self.blocks],
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> DocumentIR:
        pages = tuple(Page(number=int(p["number"]), width=float(p.get("width", 0)),
                           height=float(p.get("height", 0))) for p in data.get("pages", ()))
        blocks = tuple(
            Block(
                id=b["id"],
                type=b["type"],
                text=b.get("text", ""),
                page=b.get("page"),
                bbox=BBox(*b["bbox"]) if b.get("bbox") else None,
                level=int(b.get("level", 0)),
                attributes=dict(b.get("attributes") or {}),
            )
            for b in data.get("blocks", ())
        )
        return cls(
            document_id=data["document_id"],
            tenant_id=data["tenant_id"],
            source_uri=data["source_uri"],
            version=int(data.get("version", 1)),
            mime_type=data.get("mime_type", "application/octet-stream"),
            title=data.get("title", ""),
            language=data.get("language", ""),
            pages=pages,
            blocks=blocks,
            acl_subjects=frozenset(data.get("acl_subjects") or ()),
            acl_public=bool(data.get("acl_public", False)),
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass(frozen=True, slots=True)
class Chunk:
    """检索单元。页码区间与来源 URI 决定引用能否定位回原文。"""

    id: str
    document_id: str
    tenant_id: str
    version: int
    index: int
    text: str
    block_ids: tuple[str, ...]
    page_from: int | None = None
    page_to: int | None = None
    source_uri: str = ""
    acl_subjects: frozenset[str] = frozenset()
    acl_public: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "document_id": self.document_id,
            "tenant_id": self.tenant_id,
            "version": self.version,
            "index": self.index,
            "text": self.text,
            "block_ids": list(self.block_ids),
            "page_from": self.page_from,
            "page_to": self.page_to,
            "source_uri": self.source_uri,
            "acl_subjects": sorted(self.acl_subjects),
            "acl_public": self.acl_public,
        }


def _split(text: str, max_chars: int) -> list[str]:
    """优先在句末切分，保证引用片段语义完整。"""
    if len(text) <= max_chars:
        return [text]
    pieces: list[str] = []
    buffer = ""
    for sentence in _sentences(text):
        while len(sentence) > max_chars:
            cut = sentence.rfind(" ", 0, max_chars)
            cut = cut if cut > max_chars // 2 else max_chars
            if buffer:
                pieces.append(buffer)
                buffer = ""
            pieces.append(sentence[:cut])
            sentence = sentence[cut:]
        if len(buffer) + len(sentence) > max_chars:
            pieces.append(buffer)
            buffer = sentence
        else:
            buffer += sentence
    if buffer:
        pieces.append(buffer)
    return [piece for piece in pieces if piece]


def _sentences(text: str) -> list[str]:
    marks = "。！？；!?;\n"
    result, start = [], 0
    for index, char in enumerate(text):
        if char in marks:
            result.append(text[start:index + 1])
            start = index + 1
    if start < len(text):
        result.append(text[start:])
    return [item for item in result if item]


def chunk_document(document: DocumentIR, *, max_chars: int = 1200, overlap: int = 120) -> tuple[Chunk, ...]:
    """按块分块，超长块按句切分；分块继承原文的页码、ACL 和来源。"""
    if max_chars < 100:
        raise ValueError("max_chars must be >= 100")
    if not 0 <= overlap < max_chars:
        raise ValueError("overlap must satisfy 0 <= overlap < max_chars")

    chunks: list[Chunk] = []
    buffer = ""
    buffer_blocks: list[str] = []
    pages: list[int] = []

    def flush() -> None:
        nonlocal buffer, buffer_blocks, pages
        if not buffer.strip():
            buffer, buffer_blocks, pages = "", [], []
            return
        index = len(chunks)
        chunks.append(Chunk(
            id=f"{document.document_id}:v{document.version}:{index:04d}",
            document_id=document.document_id,
            tenant_id=document.tenant_id,
            version=document.version,
            index=index,
            text=buffer.strip(),
            block_ids=tuple(buffer_blocks),
            page_from=min(pages) if pages else None,
            page_to=max(pages) if pages else None,
            source_uri=document.source_uri,
            acl_subjects=document.acl_subjects,
            acl_public=document.acl_public,
        ))
        buffer, buffer_blocks, pages = "", [], []

    for block in document.blocks:
        if block.type not in TEXTUAL_TYPES or not block.text.strip():
            continue
        for piece in _split(block.text, max_chars):
            if len(buffer) + len(piece) + 2 > max_chars and buffer:
                flush()
            buffer = f"{buffer}\n\n{piece}" if buffer else piece
            if block.id not in buffer_blocks:
                buffer_blocks.append(block.id)
            if block.page is not None and block.page not in pages:
                pages.append(block.page)
    flush()
    return tuple(chunks)


def from_plain_text(*, document_id: str, tenant_id: str, source_uri: str, text: str,
                    title: str = "", acl_subjects: Iterable[str] = (), page: int = 1) -> DocumentIR:
    """把纯文本包成最小 IR，供测试与非结构化来源使用。"""
    paragraphs = [part.strip() for part in text.split("\n\n") if part.strip()]
    blocks = tuple(Block(id=f"b{index + 1}", type="paragraph", text=part, page=page)
                   for index, part in enumerate(paragraphs))
    return DocumentIR(
        document_id=document_id,
        tenant_id=tenant_id,
        source_uri=source_uri,
        title=title,
        pages=(Page(number=page),),
        blocks=blocks,
        acl_subjects=frozenset(acl_subjects),
    )
