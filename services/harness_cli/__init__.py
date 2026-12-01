"""Standalone Harness CLI speaking the L3 ``ipx-jsonl`` protocol.

The CLI is the "expose the kernel to the outside" adapter: it reads one
``{"type": "run", ...}`` line from stdin, creates the run through the generic
Harness API and translates the persisted execution events back into the L3
event stream that an external orchestrator understands. It deliberately does
not touch the database or copy the execution loop, so an IPX deployment can be
used as an external Harness by another IPX (or any L3 client) with one command.

``ask_user`` is reported as a ``message``. The L3 transport is one-way after
the run request, so the answer has to come from the platform that owns the
conversation; the CLI keeps waiting and emits heartbeats until then.
"""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Any, Callable, Mapping, Protocol

import httpx

PROTOCOL = "ipx-jsonl"
DEFAULT_BASE_URL = "http://127.0.0.1:8000"
DEFAULT_TIMEOUT_SECONDS = 600.0
DEFAULT_POLL_INTERVAL = 0.5
DEFAULT_HEARTBEAT_SECONDS = 30.0
TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled"})


class HarnessCliError(RuntimeError):
    """The CLI cannot continue: transport, protocol or Harness API failure."""


class RunClient(Protocol):
    def create_run(self, question: str) -> dict[str, Any]: ...

    def get_run(self, run_id: str) -> dict[str, Any]: ...

    def get_events(self, run_id: str, after: int) -> dict[str, Any]: ...


class HttpRunClient:
    """Drive the generic Harness API over HTTP with a tenant token."""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        agent_id: str | None = None,
        knowledge_base_id: str | None = None,
        timeout: float = 30.0,
        http: httpx.Client | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.agent_id = agent_id
        self.knowledge_base_id = knowledge_base_id
        self._http = http or httpx.Client(timeout=timeout)

    def create_run(self, question: str) -> dict[str, Any]:
        body: dict[str, Any] = {"question": question}
        if self.agent_id:
            body["agent_id"] = self.agent_id
        if self.knowledge_base_id:
            body["knowledge_base_id"] = self.knowledge_base_id
        return self._request("POST", "/api/harness/runs", json=body)

    def get_run(self, run_id: str) -> dict[str, Any]:
        return self._request("GET", f"/api/harness/runs/{run_id}")

    def get_events(self, run_id: str, after: int) -> dict[str, Any]:
        return self._request(
            "GET", f"/api/harness/runs/{run_id}/events",
            params={"format": "json", "after": int(after)},
        )

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            response = self._http.request(
                method,
                f"{self.base_url}{path}",
                headers={"Authorization": f"Bearer {self.token}"},
                **kwargs,
            )
        except httpx.HTTPError as error:
            raise HarnessCliError(f"Harness API unreachable: {error}") from error
        if response.status_code >= 400:
            raise HarnessCliError(
                f"Harness API {response.status_code}: {response.text[:500]}"
            )
        try:
            payload = response.json()
        except ValueError as error:
            raise HarnessCliError("Harness API returned a non-JSON response") from error
        return payload if isinstance(payload, dict) else {}


def translate_event(event: Mapping[str, Any]) -> dict[str, Any] | None:
    """Translate one persisted execution event into an L3 event, or ``None``."""
    kind = str(event.get("event_type") or "")
    payload = event.get("payload")
    payload = payload if isinstance(payload, dict) else {}
    step_id = str(payload.get("step_id") or event.get("event_id") or "")
    tool = str(payload.get("tool") or "tool")

    if kind == "execution.tool.started":
        return {
            "type": "tool_call",
            "call_id": step_id,
            "tool": tool,
            "arguments": {},
        }
    if kind in {"execution.tool.succeeded", "execution.tool.failed"}:
        result: dict[str, Any] = {
            "type": "tool_result",
            "call_id": step_id,
            "tool": tool,
            "status": "completed" if kind.endswith(".succeeded") else "failed",
            "result": None,
        }
        if payload.get("error"):
            result["error"] = str(payload["error"])[:1000]
        return result
    if kind == "execution.usage.reported":
        return {
            "type": "usage",
            "model": str(payload.get("model") or ""),
            "prompt_tokens": max(0, int(payload.get("prompt_tokens") or 0)),
            "completion_tokens": max(0, int(payload.get("completion_tokens") or 0)),
        }
    if kind == "execution.question.asked":
        return {"type": "message", "text": str(payload.get("question") or "")}
    return None


def _write(stream, payload: Mapping[str, Any]) -> None:
    stream.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")
    stream.flush()


def _read_request(stream) -> dict[str, Any] | None:
    for line in stream:
        line = line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except ValueError:
            return None
        return payload if isinstance(payload, dict) else None
    return None


def _final_event(detail: Mapping[str, Any]) -> dict[str, Any]:
    answer = detail.get("answer")
    citations = detail.get("citations")
    return {
        "type": "final",
        "answer": answer if isinstance(answer, str) else "",
        "citations": citations if isinstance(citations, list) else [],
    }


def run_session(
    stream_in,
    stream_out,
    client: RunClient,
    *,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    poll_interval: float = DEFAULT_POLL_INTERVAL,
    heartbeat_seconds: float = DEFAULT_HEARTBEAT_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> int:
    """Run one L3 session; returns the process exit code."""
    request = _read_request(stream_in)
    if request is None or str(request.get("type") or "") != "run":
        _write(stream_out, {"type": "error", "message": 'expected one {"type": "run"} line on stdin'})
        return 3
    question = str(request.get("question") or "").strip()
    if not question:
        _write(stream_out, {"type": "error", "message": "the run request has no question"})
        return 3

    try:
        created = client.create_run(question)
    except HarnessCliError as error:
        _write(stream_out, {"type": "error", "message": str(error)})
        return 3
    run_id = str(created.get("run_id") or "")
    if not run_id:
        _write(stream_out, {"type": "error", "message": "the Harness API returned no run_id"})
        return 3

    cursor = 0
    started = monotonic()
    last_beat = started
    while True:
        try:
            page = client.get_events(run_id, cursor)
        except HarnessCliError as error:
            _write(stream_out, {"type": "error", "message": str(error)})
            return 3
        events = page.get("events")
        for event in events if isinstance(events, list) else []:
            if not isinstance(event, dict):
                continue
            try:
                cursor = max(cursor, int(event.get("aggregate_version") or cursor))
            except (TypeError, ValueError):
                pass
            translated = translate_event(event)
            if translated is not None:
                _write(stream_out, translated)

        try:
            detail = client.get_run(run_id)
        except HarnessCliError as error:
            _write(stream_out, {"type": "error", "message": str(error)})
            return 3
        status = str(detail.get("status") or "")
        if status == "succeeded":
            _write(stream_out, _final_event(detail))
            return 0
        if status in {"failed", "cancelled"}:
            detail_error = str(detail.get("error") or "").strip()
            _write(stream_out, {
                "type": "error",
                "message": detail_error or f"run {status}",
            })
            return 2

        now = monotonic()
        if now - started >= timeout_seconds:
            _write(stream_out, {
                "type": "error",
                "message": f"run did not finish within {timeout_seconds:g}s",
            })
            return 2
        if now - last_beat >= heartbeat_seconds:
            _write(stream_out, {"type": "heartbeat"})
            last_beat = now
        sleep(poll_interval)


def main(
    argv: list[str] | None = None,
    *,
    stdin=None,
    stdout=None,
) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m services.harness_cli",
        description="Run one IPX agent turn over the L3 ipx-jsonl protocol.",
    )
    parser.add_argument(
        "--base-url",
        default=os.getenv("IPX_HARNESS_BASE_URL", DEFAULT_BASE_URL),
        help="IPX API base URL (env IPX_HARNESS_BASE_URL)",
    )
    parser.add_argument(
        "--token",
        default=os.getenv("IPX_HARNESS_TOKEN", ""),
        help="Tenant bearer token (env IPX_HARNESS_TOKEN)",
    )
    parser.add_argument(
        "--agent-id",
        default=os.getenv("IPX_HARNESS_AGENT_ID") or None,
        help="Agent that answers the run (env IPX_HARNESS_AGENT_ID)",
    )
    parser.add_argument(
        "--knowledge-base-id",
        default=os.getenv("IPX_HARNESS_KB_ID") or None,
        help="Knowledge base assembled into the run (env IPX_HARNESS_KB_ID)",
    )
    parser.add_argument(
        "--timeout", type=float,
        default=float(os.getenv("IPX_HARNESS_TIMEOUT", DEFAULT_TIMEOUT_SECONDS)),
    )
    parser.add_argument("--poll-interval", type=float, default=DEFAULT_POLL_INTERVAL)
    parser.add_argument("--heartbeat", type=float, default=DEFAULT_HEARTBEAT_SECONDS)
    args = parser.parse_args(argv)

    stream_in = stdin or sys.stdin
    stream_out = stdout or sys.stdout
    if not args.token:
        _write(stream_out, {
            "type": "error",
            "message": "IPX_HARNESS_TOKEN (or --token) is required",
        })
        return 3

    client = HttpRunClient(
        args.base_url,
        args.token,
        agent_id=args.agent_id,
        knowledge_base_id=args.knowledge_base_id,
    )
    return run_session(
        stream_in, stream_out, client,
        timeout_seconds=args.timeout,
        poll_interval=args.poll_interval,
        heartbeat_seconds=args.heartbeat,
    )


__all__ = [
    "DEFAULT_BASE_URL",
    "HarnessCliError",
    "HttpRunClient",
    "PROTOCOL",
    "RunClient",
    "main",
    "run_session",
    "translate_event",
]
