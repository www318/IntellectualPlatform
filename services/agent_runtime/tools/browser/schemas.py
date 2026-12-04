"""服务端浏览器工具的输入契约与元数据。"""
from __future__ import annotations

BROWSER_FETCH = "web_browser_fetch"
BROWSER_EXTRACT = "web_browser_extract"
BROWSER_NAVIGATE = "web_browser_navigate"
BROWSER_INTERACT = "web_browser_interact"

BROWSER_TOOL_NAMES = frozenset({
    BROWSER_FETCH, BROWSER_EXTRACT, BROWSER_NAVIGATE, BROWSER_INTERACT,
})

URL_PROPERTY = {"type": "string", "minLength": 8, "maxLength": 2048}
TENANT_FREE_SCHEMA = {
    "type": "object",
    "properties": {
        "url": URL_PROPERTY,
        "format": {"type": "string", "enum": ["markdown", "html", "json", "semantic_tree_text"]},
        "wait": {"type": "string", "enum": ["done", "domcontentloaded", "networkidle"]},
    },
    "required": ["url"],
    "additionalProperties": False,
}

TOOL_SCHEMAS: dict[str, dict] = {
    BROWSER_FETCH: TENANT_FREE_SCHEMA,
    BROWSER_EXTRACT: {
        "type": "object",
        "properties": {
            "content": {"type": "string", "maxLength": 2000000},
            "url": URL_PROPERTY,
            "session_id": {"type": "string", "maxLength": 120},
            "selector": {"type": "string", "maxLength": 500},
        },
        "additionalProperties": False,
    },
    BROWSER_NAVIGATE: {
        "type": "object",
        "properties": {
            "session_id": {"type": "string", "minLength": 1, "maxLength": 120},
            "url": URL_PROPERTY,
            "wait_until": {
                "type": "string",
                "enum": ["load", "domcontentloaded", "networkidle", "commit"],
            },
        },
        "required": ["session_id", "url"],
        "additionalProperties": False,
    },
    BROWSER_INTERACT: {
        "type": "object",
        "properties": {
            "session_id": {"type": "string", "minLength": 1, "maxLength": 120},
            "action": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": ["click", "fill", "press", "select",
                                                         "scroll", "screenshot", "read"]},
                    "selector": {"type": "string", "maxLength": 500},
                    "text": {"type": "string", "maxLength": 4000},
                    "key": {"type": "string", "maxLength": 80},
                    "value": {"type": "string", "maxLength": 500},
                },
                "required": ["type"],
                "additionalProperties": False,
            },
        },
        "required": ["session_id", "action"],
        "additionalProperties": False,
    },
}

TOOL_DESCRIPTIONS = {
    BROWSER_FETCH: (
        "Fetch a page with Moli Browser Runtime and return Markdown plus provenance metadata."
    ),
    BROWSER_EXTRACT: "Extract structured text from fetched content or an active browser session.",
    BROWSER_NAVIGATE: (
        "Navigate an existing browser session to an HTTP(S) URL. Requires an active session."
    ),
    BROWSER_INTERACT: (
        "Click/fill/scroll/screenshot in an existing browser session. "
        "Sensitive actions are blocked."
    ),
}
