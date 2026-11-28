"""OCR 插件接口与 Tesseract 适配。

OCR 在 IPX 中是**可替换引擎**，不是核心算法：默认关闭，只有文本层为空的页面
才会调用。PDF 转图片需要外部渲染器（pdftoppm/mutool）或后续接入 pypdfium2。
"""
from __future__ import annotations

import csv
import io
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from packages.document_intelligence.ir import BBox

CJK = re.compile(r"[\u4e00-\u9fff]")


@dataclass(frozen=True)
class OcrLine:
    text: str
    bbox: BBox
    confidence: float


class OcrEngine(Protocol):
    name: str

    def recognize(self, image: bytes, lang: str = "chi_sim+eng") -> list[OcrLine]: ...


def _clamp(value: float) -> float:
    return min(max(value, 0.0), 1.0)


def _image_size(payload: bytes) -> tuple[int, int]:
    """读取 PNG/JPEG 尺寸，避免为 OCR 引入图像库依赖。"""
    if payload.startswith(b"\x89PNG\r\n\x1a\n") and len(payload) >= 24:
        return (
            int.from_bytes(payload[16:20], "big"),
            int.from_bytes(payload[20:24], "big"),
        )
    if payload.startswith(b"\xff\xd8"):
        index = 2
        while index + 9 < len(payload):
            if payload[index] != 0xFF:
                index += 1
                continue
            marker = payload[index + 1]
            if marker in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}:
                height = int.from_bytes(payload[index + 5:index + 7], "big")
                width = int.from_bytes(payload[index + 7:index + 9], "big")
                return width, height
            if marker in {0xD8, 0xD9} or 0xD0 <= marker <= 0xD7:
                index += 2
                continue
            length = int.from_bytes(payload[index + 2:index + 4], "big")
            index += 2 + max(length, 2)
    raise ValueError("unsupported image format for OCR; PNG/JPEG is required")


def _join(words: list[str]) -> str:
    text = ""
    for word in words:
        if not text:
            text = word
        elif CJK.match(text[-1]) or CJK.match(word[0]):
            text += word
        else:
            text += f" {word}"
    return text


class TesseractOcrEngine:
    """调用系统 tesseract 的 TSV 输出；未安装时构造不报错，调用才失败。"""

    name = "tesseract"

    def __init__(self, binary: str = "tesseract", psm: int = 6, min_confidence: float = 40.0, timeout: float = 60.0) -> None:
        self.binary = binary
        self.psm = psm
        self.min_confidence = min_confidence
        self.timeout = timeout

    def recognize(self, image: bytes, lang: str = "chi_sim+eng") -> list[OcrLine]:
        if shutil.which(self.binary) is None:
            raise RuntimeError(f"tesseract binary not found: {self.binary}")
        width, height = _image_size(image)
        completed = subprocess.run(
            [self.binary, "stdin", "stdout", "-l", lang, "--psm", str(self.psm), "tsv"],
            input=image, capture_output=True, timeout=self.timeout, check=False,
        )
        if completed.returncode != 0:
            raise RuntimeError(f"tesseract failed: {completed.stderr.decode('utf-8', 'replace')[:300]}")
        return self._parse_tsv(completed.stdout.decode("utf-8", "replace"), width, height)

    def _parse_tsv(self, body: str, width: int, height: int) -> list[OcrLine]:
        grouped: dict[tuple[str, str, str], list[dict]] = {}
        for row in csv.DictReader(io.StringIO(body), delimiter="\t"):
            if row.get("level") != "5":
                continue
            text = (row.get("text") or "").strip()
            if not text:
                continue
            try:
                confidence = float(row.get("conf") or -1)
            except ValueError:
                continue
            if confidence < self.min_confidence:
                continue
            key = (row.get("block_num", ""), row.get("par_num", ""), row.get("line_num", ""))
            grouped.setdefault(key, []).append({
                "text": text,
                "left": int(row.get("left") or 0),
                "top": int(row.get("top") or 0),
                "width": int(row.get("width") or 0),
                "height": int(row.get("height") or 0),
                "conf": confidence,
            })
        lines: list[OcrLine] = []
        for words in grouped.values():
            words.sort(key=lambda item: item["left"])
            left = min(item["left"] for item in words)
            top = min(item["top"] for item in words)
            right = max(item["left"] + item["width"] for item in words)
            bottom = max(item["top"] + item["height"] for item in words)
            if right <= left or bottom <= top:
                continue
            bbox = BBox(
                _clamp(left / width), _clamp(top / height),
                _clamp(right / width), _clamp(bottom / height),
            )
            if bbox.x1 <= bbox.x0 or bbox.y1 <= bbox.y0:
                continue
            lines.append(OcrLine(
                text=_join([item["text"] for item in words]),
                bbox=bbox,
                confidence=round(sum(item["conf"] for item in words) / len(words), 2),
            ))
        return sorted(lines, key=lambda line: (line.bbox.y0, line.bbox.x0))


def render_pdf_page(payload: bytes, page: int, *, dpi: int = 200, binary: str = "pdftoppm") -> bytes:
    """用 poppler 把单页渲染成 PNG；未安装时给出明确错误。"""
    if shutil.which(binary) is None:
        raise RuntimeError(
            f"{binary} not found; install poppler or provide a custom page renderer for OCR"
        )
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / "input.pdf"
        source.write_bytes(payload)
        prefix = Path(directory) / "page"
        completed = subprocess.run(
            [binary, "-f", str(page), "-l", str(page), "-r", str(dpi), "-png", str(source), str(prefix)],
            capture_output=True, timeout=120, check=False,
        )
        if completed.returncode != 0:
            raise RuntimeError(f"{binary} failed: {completed.stderr.decode('utf-8', 'replace')[:300]}")
        outputs = sorted(Path(directory).glob("page*.png"))
        if not outputs:
            raise RuntimeError(f"{binary} produced no image for page {page}")
        return outputs[0].read_bytes()
