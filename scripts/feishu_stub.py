#!/usr/bin/env python3
"""Minimal Feishu Open API stub used by the acceptance run.

It answers the two endpoints the worker needs — tenant access token and
message reply — and records every request so the harness can prove a reply was
actually sent without touching a real Feishu tenant.

    python3 scripts/feishu_stub.py --port 8899

Endpoints:
    POST /open-apis/auth/v3/tenant_access_token/internal
    POST /open-apis/im/v1/messages/<message_id>/reply
    GET  /__requests   recorded calls (JSON)
    POST /__reset      clear the recording
"""
from __future__ import annotations

import argparse
import json
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_LOCK = threading.Lock()
_RECORDED: list[dict] = []


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):  # keep the console quiet
        pass

    def _json(self, status: int, body: dict) -> None:
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path == "/health":
            self._json(200, {"status": "ok"})
            return
        if self.path == "/__requests":
            with _LOCK:
                self._json(200, {"requests": list(_RECORDED)})
            return
        if self.path.startswith("/open-apis/im/v1/messages"):
            # Message history polling: the stub has no history to replay.
            self._json(200, {"code": 0, "msg": "ok", "data": {"items": [], "has_more": False}})
            return
        self._json(404, {"code": 404, "msg": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            body = {"_raw": raw.decode("utf-8", "replace")}

        if self.path == "/__reset":
            with _LOCK:
                _RECORDED.clear()
            self._json(200, {"reset": True})
            return

        if self.path == "/open-apis/auth/v3/tenant_access_token/internal":
            with _LOCK:
                _RECORDED.append({"path": self.path, "body": body, "at": datetime.now(UTC).isoformat()})
            self._json(200, {"code": 0, "msg": "ok", "tenant_access_token": "t-e2e-stub", "expire": 7200})
            return

        if self.path.startswith("/open-apis/im/v1/messages/"):
            with _LOCK:
                _RECORDED.append({"path": self.path, "body": body, "at": datetime.now(UTC).isoformat()})
            self._json(200, {"code": 0, "msg": "ok", "data": {"message_id": "om_e2e_stub_reply"}})
            return

        with _LOCK:
            _RECORDED.append({"path": self.path, "body": body, "unhandled": True,
                              "at": datetime.now(UTC).isoformat()})
        self._json(200, {"code": 0, "msg": "ok"})


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8899)
    parser.add_argument("--host", default="0.0.0.0")
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"feishu stub listening on {args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
