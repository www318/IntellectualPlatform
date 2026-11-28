"""MinerU 解析器适配。"""
from __future__ import annotations

from services.api.parsers.base import HttpDocumentParser


class MinerUParser(HttpDocumentParser):
    name = "mineru"
