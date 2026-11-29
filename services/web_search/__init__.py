"""IPX Web Intelligence：互联网搜索、网页读取与证据引用。

这里是 IPX 自己的能力层，不绑定任何搜索供应商：供应商只是 ``providers`` 下的
适配器，Gateway 负责并发、去重与 RRF 融合，Fetcher 负责安全抓取，Evidence 负责
证据编号与引用校验。
"""
from services.web_search.config import web_search_enabled
from services.web_search.models import Evidence, SearchRequest, SearchResult, WebDocument

__all__ = ["Evidence", "SearchRequest", "SearchResult", "WebDocument", "web_search_enabled"]
