"""Execute a Harness that lives in its own process.

Two wire protocols are supported:

* ``ipx-jsonl`` — one ``{"type": "run", ...}`` line on stdin, then
  newline-delimited JSON events on stdout (message / tool_call / tool_result /
  usage / final / error). This is the smallest contract an external agent
  runtime needs to implement. A Harness that declares
  ``ipx-tool-proxy-v1`` may additionally send ``tool_request`` and receives a
  structured ``tool_response`` on stdin; HARNESS-04 answers every request
  ``denied`` until the Controlled Tool Broker (HARNESS-05) exists.
* ``acp`` — the minimal Agent Client Protocol JSON-RPC sequence
  (initialize → session/new → session/prompt) over newline-delimited JSON.

The process only sees the Agent workspace as its cwd and an explicit
environment whitelist. Secrets in the platform environment are not forwarded
unless their *names* are listed in ``config.env``.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from services.agent_runtime.isolation import (
    SandboxSupervisor,
    isolation_required,
    terminate_process_group,
)
from services.agent_runtime.tool_proxy import (
    TOOL_PROXY_PROTOCOL,
    ToolError,
    ToolProxyContractError,
    ToolRequest,
    ToolResponse,
)

LINE_LIMIT = 2 * 1024 * 1024
STDERR_LIMIT = 64 * 1024
MAX_INVALID_LINES = 20
DEFAULT_TIMEOUT_SECONDS = 600
DEFAULT_HEARTBEAT_TIMEOUT = 60
DEFAULT_MAX_OUTPUT_BYTES = 64 * 1024 * 1024
MAX_TOOL_REQUESTS = 256

_BASE_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TEMP", "TMP", "SHELL", "USER")


class ExternalHarnessError(RuntimeError):
    """The external process failed, timed out, or broke its protocol."""

    def __init__(self, message: str, *, timeout: bool = False):
        super().__init__(message)
        self.timeout = timeout


@dataclass
class ExternalStep:
    step_id: str
    tool: str
    arguments: dict[str, Any] = field(default_factory=dict)
    result: Any = None
    status: str = "running"
    error: str | None = None
    duration_ms: int = 0
    started: float = field(default_factory=time.monotonic, repr=False)

    def finish(self, status: str, result: Any = None, error: str | None = None) -> None:
        self.status = status
        self.result = result
        self.error = error
        self.duration_ms = max(0, int((time.monotonic() - self.started) * 1000))

    def as_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "tool": self.tool,
            "arguments": self.arguments,
            "result": self.result,
            "status": self.status,
            "error": self.error,
            "duration_ms": self.duration_ms,
        }


@dataclass
class ExternalUsage:
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0


@dataclass
class ExternalResult:
    answer: str
    citations: list[dict[str, Any]]
    usage: ExternalUsage
    steps: list[ExternalStep]


class _RunState:
    """Accumulates one run while emitting the shared internal events."""

    def __init__(self, emit: Callable[[dict[str, Any]], Awaitable[None]]):
        self.emit = emit
        self.steps: list[ExternalStep] = []
        self._by_id: dict[str, ExternalStep] = {}
        self._answer_parts: list[str] = []
        self.final_answer: str | None = None
        self.citations: list[dict[str, Any]] = []
        self.usage = ExternalUsage()
        self.finished = False

    def _new_step(self, step_id: str, tool: str, arguments: dict[str, Any] | None) -> ExternalStep:
        step = ExternalStep(
            step_id=step_id or f"step-{len(self.steps) + 1}",
            tool=tool or "tool",
            arguments=arguments if isinstance(arguments, dict) else {},
        )
        # A resumed/duplicated call id must not fork the timeline.
        existing = self._by_id.get(step.step_id)
        if existing is not None:
            return existing
        self.steps.append(step)
        self._by_id[step.step_id] = step
        return step

    async def message(self, text: str) -> None:
        if not text:
            return
        self._answer_parts.append(text)
        await self.emit({"type": "message", "text": text})

    async def notice(self, text: str) -> None:
        """A platform message for the timeline that must not join the answer."""
        if text:
            await self.emit({"type": "message", "text": text})

    async def tool_started(
        self, step_id: str, tool: str, arguments: dict[str, Any] | None = None,
    ) -> None:
        step = self._new_step(step_id, tool, arguments)
        await self.emit({"type": "tool_call_started", "step_id": step.step_id, "tool": step.tool})

    async def tool_finished(
        self,
        step_id: str,
        status: str,
        result: Any = None,
        error: str | None = None,
        tool: str = "",
    ) -> None:
        step = self._by_id.get(step_id)
        if step is None:
            step = self._new_step(step_id, tool, None)
        normalized = "completed" if status in {"completed", "succeeded", "success", "ok"} else "failed"
        step.finish(normalized, result, (error or "")[:1000] or None)
        await self.emit({
            "type": "tool_call_finished",
            "step_id": step.step_id,
            "tool": step.tool,
            "status": step.status,
            "duration_ms": step.duration_ms,
            "error": step.error,
        })

    async def report_usage(self, model: str, prompt_tokens: Any, completion_tokens: Any) -> None:
        self.usage = ExternalUsage(
            model=str(model or "")[:160],
            prompt_tokens=_non_negative_int(prompt_tokens),
            completion_tokens=_non_negative_int(completion_tokens),
        )
        await self.emit({
            "type": "usage",
            "model": self.usage.model,
            "prompt_tokens": self.usage.prompt_tokens,
            "completion_tokens": self.usage.completion_tokens,
        })

    async def finalize(self) -> ExternalResult:
        for step in self.steps:
            if step.status != "running":
                continue
            step.finish("failed", None, "harness finished without a tool_result")
            await self.emit({
                "type": "tool_call_finished",
                "step_id": step.step_id,
                "tool": step.tool,
                "status": step.status,
                "duration_ms": step.duration_ms,
                "error": step.error,
            })
        answer = self.final_answer if self.final_answer is not None else "".join(self._answer_parts)
        return ExternalResult(
            answer=answer,
            citations=self.citations,
            usage=self.usage,
            steps=self.steps,
        )


def _non_negative_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _command(config: dict[str, Any]) -> list[str]:
    command = config.get("command")
    if not isinstance(command, list) or not command:
        raise ExternalHarnessError("外部 Harness 未配置可执行命令")
    for item in command:
        if not isinstance(item, str) or not item or "\x00" in item:
            raise ExternalHarnessError("外部 Harness 的 command 配置无效")
    return command


def _protocol(config: dict[str, Any], kind: str = "") -> str:
    if (kind or "").strip().lower() == "acp":
        return "acp"
    protocol = str(config.get("protocol") or "ipx-jsonl").strip().lower()
    if protocol not in {"ipx-jsonl", "acp"}:
        raise ExternalHarnessError(f"未知的 Harness 协议：{protocol}")
    return protocol


def _timeout(config: dict[str, Any]) -> int:
    value = config.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 3600:
        return DEFAULT_TIMEOUT_SECONDS
    return value


def _heartbeat_timeout(config: dict[str, Any]) -> int:
    """No-output timeout: how long the process may stay silent before we assume
    it is wedged. A heartbeat event resets it; a process that never sends
    heartbeats is still protected as long as it keeps producing lines."""
    value = config.get("heartbeat_timeout_seconds", DEFAULT_HEARTBEAT_TIMEOUT)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 3600:
        return DEFAULT_HEARTBEAT_TIMEOUT
    return value


def _max_output_bytes(config: dict[str, Any]) -> int:
    """Total stdout+stderr budget; flooding terminates the process."""
    value = config.get("max_output_bytes", DEFAULT_MAX_OUTPUT_BYTES)
    if isinstance(value, bool) or not isinstance(value, int) or not 1024 <= value <= 512 * 1024 * 1024:
        return DEFAULT_MAX_OUTPUT_BYTES
    return value


def _tool_proxy_channel(config: dict[str, Any]) -> bool:
    """Whether this Harness declared the bidirectional tool-proxy channel.

    Keeping stdin open changes the historical one-way JSONL behaviour, so it
    is only enabled for Harnesses that explicitly declare
    ``tool_request_proxy`` and the frozen ``ipx-tool-proxy-v1`` protocol.
    """
    declared = config.get("declared_capabilities")
    if not isinstance(declared, dict):
        return False
    protocols = declared.get("tool_proxy_protocols")
    return (
        declared.get("tool_request_proxy") is True
        and isinstance(protocols, list)
        and TOOL_PROXY_PROTOCOL in protocols
    )


def _environment(config: dict[str, Any], *, run_id: str, tenant_id: str, agent_id: str,
                 permission_mode: str) -> dict[str, str]:
    env = {name: os.environ[name] for name in _BASE_ENV if name in os.environ}
    for name in config.get("env") or []:
        if isinstance(name, str) and name in os.environ:
            env[name] = os.environ[name]
    env.update({
        "IPX_RUN_ID": run_id,
        "IPX_TENANT_ID": tenant_id,
        "IPX_AGENT_ID": agent_id,
        "IPX_PERMISSION_MODE": permission_mode,
    })
    return env


class _OutputBudget:
    """Shared stdout+stderr byte budget for one run."""

    def __init__(self, limit: int):
        self.limit = max(0, int(limit))
        self.used = 0
        self.exceeded = False

    def add(self, size: int) -> bool:
        self.used += max(0, int(size))
        if self.limit and self.used > self.limit:
            self.exceeded = True
        return self.exceeded

    @property
    def error(self) -> str:
        return f"外部 Harness 输出超过 {self.limit} 字节上限，已终止"


async def _drain_stderr(
    stream: asyncio.StreamReader,
    budget: _OutputBudget | None = None,
    process: asyncio.subprocess.Process | None = None,
) -> bytes:
    kept = bytearray()
    while True:
        chunk = await stream.read(4096)
        if not chunk:
            break
        if len(kept) < STDERR_LIMIT:
            kept.extend(chunk[: STDERR_LIMIT - len(kept)])
        if budget is not None and budget.add(len(chunk)) and process is not None:
            await terminate_process_group(process)
    return bytes(kept)


async def _stderr_text(task: asyncio.Task[bytes] | None) -> str:
    if task is None:
        return ""
    try:
        data = await asyncio.wait_for(asyncio.shield(task), timeout=2)
    except Exception:
        return ""
    return data.decode("utf-8", "replace").strip()[-2000:]


async def _lines(
    stream: asyncio.StreamReader,
    heartbeat_timeout: int | None = None,
    budget: _OutputBudget | None = None,
):
    while True:
        try:
            if heartbeat_timeout:
                line = await asyncio.wait_for(stream.readline(), timeout=heartbeat_timeout)
            else:
                line = await stream.readline()
        except asyncio.TimeoutError:
            raise ExternalHarnessError(
                f"外部 Harness 超过 {heartbeat_timeout}s 无任何输出，判定为卡死", timeout=True
            ) from None
        except (asyncio.LimitOverrunError, ValueError) as error:
            raise ExternalHarnessError("外部 Harness 输出单行超过 2 MiB") from error
        except asyncio.IncompleteReadError:
            return
        if not line:
            return
        if budget is not None and budget.add(len(line)):
            raise ExternalHarnessError(budget.error)
        yield line


def _decode_event(raw: bytes) -> dict[str, Any] | None:
    try:
        payload = json.loads(raw.decode("utf-8", "replace"))
    except (ValueError, UnicodeDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


async def _write_tool_response(
    process: asyncio.subprocess.Process, response: ToolResponse,
) -> None:
    try:
        assert process.stdin is not None
        process.stdin.write((
            json.dumps(response.to_dict(), ensure_ascii=False) + "\n"
        ).encode("utf-8"))
        await process.stdin.drain()
    except (BrokenPipeError, ConnectionResetError) as error:
        raise ExternalHarnessError(f"无法向外部 Harness 写回工具响应：{error}") from error


async def _handle_tool_request(
    process: asyncio.subprocess.Process,
    payload: dict[str, Any],
    seen: set[str],
    *,
    tool_handler: Callable[[ToolRequest, bool], Awaitable[ToolResponse]] | None = None,
    isolated: bool = False,
) -> None:
    """Answer one ``tool_request``.

    HARNESS-04 answers everything ``denied``. HARNESS-05 may inject a broker
    (only for Harnesses that declared ``ipx-tool-proxy-v1``); the broker
    repeats the enabled/isolation gates and reuses the existing executor.
    Contract violations (including smuggled identity fields) terminate the Run
    instead of being answered.
    """
    if len(seen) >= MAX_TOOL_REQUESTS:
        raise ExternalHarnessError(f"单次 Run 的工具请求超过 {MAX_TOOL_REQUESTS} 个")
    try:
        request = ToolRequest.from_dict(payload)
    except ToolProxyContractError as error:
        raise ExternalHarnessError(
            f"工具代理请求违反 {TOOL_PROXY_PROTOCOL}：{error}"
        ) from error

    if request.request_id in seen:
        response = ToolResponse(
            request_id=request.request_id,
            status="denied",
            error=ToolError("tool_proxy.duplicate_request", "重复的 request_id，未执行"),
        )
    elif request.cancelled:
        response = ToolResponse(
            request_id=request.request_id,
            status="cancelled",
            error=ToolError("tool_proxy.cancelled", "工具请求已取消"),
            cancelled=True,
        )
    elif tool_handler is not None:
        response = await tool_handler(request, isolated)
    else:
        response = ToolResponse(
            request_id=request.request_id,
            status="denied",
            error=ToolError(
                "tool_proxy.not_enabled",
                "受控工具代理尚未启用（HARNESS-05 未交付），请求未执行",
            ),
        )
    seen.add(request.request_id)
    await _write_tool_response(process, response)


async def _run_jsonl(
    process: asyncio.subprocess.Process,
    state: _RunState,
    *,
    question: str,
    run_id: str,
    tenant_id: str,
    agent_id: str,
    permission_mode: str,
    workspace_dir: str,
    heartbeat_timeout: int | None = None,
    skills_text: str = "",
    budget: _OutputBudget | None = None,
    bidirectional: bool = False,
    tool_handler: Callable[[ToolRequest, bool], Awaitable[ToolResponse]] | None = None,
    isolated: bool = False,
) -> None:
    request = {
        "type": "run",
        "protocol": "ipx-jsonl",
        "run_id": run_id,
        "tenant_id": tenant_id,
        "agent_id": agent_id,
        "question": question,
        "permission_mode": permission_mode,
        "workspace": workspace_dir,
        "skills": skills_text,
    }
    try:
        assert process.stdin is not None
        process.stdin.write((json.dumps(request, ensure_ascii=False) + "\n").encode("utf-8"))
        await process.stdin.drain()
        if not bidirectional:
            process.stdin.close()
    except (BrokenPipeError, ConnectionResetError) as error:
        raise ExternalHarnessError(f"无法向外部 Harness 写入请求：{error}") from error

    invalid = 0
    seen_tool_requests: set[str] = set()
    assert process.stdout is not None
    async for raw in _lines(process.stdout, heartbeat_timeout, budget):
        payload = _decode_event(raw)
        if payload is None:
            invalid += 1
            if invalid > MAX_INVALID_LINES:
                raise ExternalHarnessError("外部 Harness 输出了过多非 JSON 行，协议不兼容")
            continue
        kind = str(payload.get("type") or "")
        if kind == "heartbeat":
            # 心跳只用于刷新无输出超时，不进入事件流。
            continue
        if kind == "message":
            await state.message(str(payload.get("text") or ""))
        elif kind == "tool_request":
            if not bidirectional:
                raise ExternalHarnessError(
                    f"该 Harness 未声明 {TOOL_PROXY_PROTOCOL}，工具请求被拒绝"
                )
            await _handle_tool_request(
                process, payload, seen_tool_requests,
                tool_handler=tool_handler, isolated=isolated,
            )
        elif kind == "tool_call":
            await state.tool_started(
                str(payload.get("call_id") or payload.get("id") or ""),
                str(payload.get("tool") or payload.get("name") or "tool"),
                payload.get("arguments") if isinstance(payload.get("arguments"), dict) else {},
            )
        elif kind == "tool_result":
            await state.tool_finished(
                str(payload.get("call_id") or payload.get("id") or ""),
                str(payload.get("status") or ""),
                payload.get("result"),
                str(payload.get("error") or "") or None,
                tool=str(payload.get("tool") or ""),
            )
        elif kind == "usage":
            await state.report_usage(
                str(payload.get("model") or ""),
                payload.get("prompt_tokens"),
                payload.get("completion_tokens"),
            )
        elif kind == "final":
            state.final_answer = str(payload.get("answer") or "")
            citations = payload.get("citations")
            state.citations = citations if isinstance(citations, list) else []
            state.finished = True
            return
        elif kind == "error":
            raise ExternalHarnessError(
                str(payload.get("message") or payload.get("error") or "外部 Harness 报告了错误")[:2000]
            )


# ---------------------------------------------------------------------------
# ACP (Agent Client Protocol) — minimal JSON-RPC


async def _send(process: asyncio.subprocess.Process, payload: dict[str, Any]) -> None:
    try:
        assert process.stdin is not None
        process.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        await process.stdin.drain()
    except (BrokenPipeError, ConnectionResetError) as error:
        raise ExternalHarnessError(f"ACP 连接已关闭：{error}") from error


async def _read_message(
    process: asyncio.subprocess.Process,
    invalid: list[int],
    heartbeat_timeout: int | None = None,
    budget: _OutputBudget | None = None,
) -> dict[str, Any]:
    assert process.stdout is not None
    while True:
        try:
            if heartbeat_timeout:
                raw = await asyncio.wait_for(process.stdout.readline(), timeout=heartbeat_timeout)
            else:
                raw = await process.stdout.readline()
        except asyncio.TimeoutError:
            raise ExternalHarnessError(
                f"ACP 超过 {heartbeat_timeout}s 无响应，判定为卡死", timeout=True
            ) from None
        except (asyncio.LimitOverrunError, ValueError) as error:
            raise ExternalHarnessError("ACP 输出单行超过 2 MiB") from error
        if not raw:
            raise ExternalHarnessError("ACP 进程在响应前退出")
        if budget is not None and budget.add(len(raw)):
            raise ExternalHarnessError(budget.error)
        payload = _decode_event(raw)
        if payload is None:
            invalid[0] += 1
            if invalid[0] > MAX_INVALID_LINES:
                raise ExternalHarnessError("ACP 输出了过多非 JSON 行，协议不兼容")
            continue
        return payload


async def _handle_acp_update(state: _RunState, params: dict[str, Any]) -> None:
    update = params.get("update")
    if not isinstance(update, dict):
        return
    kind = str(update.get("sessionUpdate") or "")
    if kind == "agent_message_chunk":
        content = update.get("content")
        if isinstance(content, dict) and content.get("type") == "text":
            await state.message(str(content.get("text") or ""))
    elif kind == "tool_call":
        raw_input = update.get("rawInput")
        await state.tool_started(
            str(update.get("toolCallId") or ""),
            str(update.get("title") or update.get("kind") or "tool"),
            raw_input if isinstance(raw_input, dict) else {},
        )
    elif kind == "tool_call_update":
        status = str(update.get("status") or "")
        if status in {"pending", "in_progress"}:
            return
        await state.tool_finished(
            str(update.get("toolCallId") or ""),
            status,
            update.get("rawOutput"),
            str(update.get("error") or "") or None,
            tool=str(update.get("title") or ""),
        )


async def _handle_server_request(
    process: asyncio.subprocess.Process, state: _RunState, message: dict[str, Any],
) -> None:
    method = str(message.get("method") or "")
    request_id = message.get("id")
    if method == "session/request_permission":
        # ACP 权限桥（G20）：先把请求留痕（事件 + 审批台账由 API 层落库），
        # 再按平台策略回 cancelled——子进程会话内无法同步等人工审批。
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        tool_call = params.get("toolCall") if isinstance(params.get("toolCall"), dict) else {}
        raw_input = tool_call.get("rawInput")
        await state.emit({
            "type": "acp_permission_request",
            "tool_call_id": str(tool_call.get("toolCallId") or ""),
            "tool": str(tool_call.get("title") or tool_call.get("kind") or "tool"),
            "arguments": raw_input if isinstance(raw_input, dict) else {},
        })
        await _send(process, {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {"outcome": {"outcome": "cancelled"}},
        })
        await state.notice("外部 Harness 请求权限，已按平台策略拒绝。")
        return
    await _send(process, {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": -32601, "message": f"method not supported: {method}"},
    })


async def _request(
    process: asyncio.subprocess.Process,
    state: _RunState,
    message_id: int,
    method: str,
    params: dict[str, Any],
    invalid: list[int],
    heartbeat_timeout: int | None = None,
    budget: _OutputBudget | None = None,
) -> dict[str, Any]:
    await _send(process, {"jsonrpc": "2.0", "id": message_id, "method": method, "params": params})
    while True:
        message = await _read_message(process, invalid, heartbeat_timeout, budget)
        if "id" in message and message.get("id") == message_id and "method" not in message:
            error = message.get("error")
            if error:
                detail = error.get("message") if isinstance(error, dict) else str(error)
                raise ExternalHarnessError(f"ACP {method} 失败：{detail}")
            result = message.get("result")
            return result if isinstance(result, dict) else {}
        if "method" in message and "id" in message:
            await _handle_server_request(process, state, message)
            continue
        if message.get("method") == "session/update":
            params = message.get("params")
            if isinstance(params, dict):
                await _handle_acp_update(state, params)
            continue
        # A response to an unknown request id is not fatal; ignore it.


async def _run_acp(
    process: asyncio.subprocess.Process,
    state: _RunState,
    *,
    question: str,
    workspace_dir: str,
    heartbeat_timeout: int | None = None,
    skills_text: str = "",
    budget: _OutputBudget | None = None,
) -> None:
    invalid = [0]
    await _request(process, state, 1, "initialize", {
        "protocolVersion": 1,
        "clientCapabilities": {
            "fs": {"readTextFile": False, "writeTextFile": False},
            "terminal": False,
        },
    }, invalid, heartbeat_timeout, budget)
    session = await _request(process, state, 2, "session/new", {
        "cwd": workspace_dir,
        "mcpServers": [],
    }, invalid, heartbeat_timeout, budget)
    session_id = session.get("sessionId") or session.get("session_id")
    if not session_id:
        raise ExternalHarnessError("ACP session/new 没有返回 sessionId")
    prompt_text = f"{skills_text.strip()}\n\n{question}" if skills_text.strip() else question
    result = await _request(process, state, 3, "session/prompt", {
        "sessionId": session_id,
        "prompt": [{"type": "text", "text": prompt_text}],
    }, invalid, heartbeat_timeout, budget)
    stop_reason = str(result.get("stopReason") or "")
    if stop_reason == "cancelled":
        raise ExternalHarnessError("外部 Harness 取消了本次运行")
    state.finished = True


async def run_external_harness(
    *,
    config: dict[str, Any],
    kind: str = "",
    workspace_dir: str,
    question: str,
    run_id: str,
    tenant_id: str,
    agent_id: str,
    permission_mode: str,
    emit: Callable[[dict[str, Any]], Awaitable[None]],
    skills_text: str = "",
    tool_handler: Callable[[ToolRequest, bool], Awaitable[ToolResponse]] | None = None,
) -> ExternalResult:
    """Run one external Harness turn and return its normalized result."""
    command = _command(config)
    protocol = _protocol(config, kind)
    timeout = _timeout(config)
    heartbeat_timeout = _heartbeat_timeout(config)
    budget = _OutputBudget(_max_output_bytes(config))
    bidirectional = protocol == "ipx-jsonl" and _tool_proxy_channel(config)
    env = _environment(
        config, run_id=run_id, tenant_id=tenant_id, agent_id=agent_id,
        permission_mode=permission_mode,
    )
    if skills_text.strip():
        try:
            skills_file = Path(workspace_dir) / ".ipx" / "skills.md"
            skills_file.parent.mkdir(parents=True, exist_ok=True)
            skills_file.write_text(skills_text, encoding="utf-8")
        except OSError:
            pass
    # The Sandbox Supervisor owns process creation and teardown. A ready
    # provider isolates the process; otherwise the run is explicit
    # ``unmanaged``. Harnesses marked ``execution_isolation=required`` (or a
    # deployment with IPX_HARNESS_REQUIRE_ISOLATION) are refused outright when
    # no provider is ready — never downgraded.
    supervisor = SandboxSupervisor(workspace_dir=workspace_dir, env=env)
    if isolation_required(config) and not supervisor.isolated:
        raise ExternalHarnessError(
            "该 Harness 要求真实执行隔离，但当前没有可用的隔离 Provider："
            + (supervisor.probe.reason or "未知原因")
        )
    try:
        handle = await supervisor.spawn(command, limit=LINE_LIMIT)
    except (OSError, ValueError) as error:
        raise ExternalHarnessError(f"无法启动外部 Harness：{error}") from error
    process = handle.process

    stderr_task = (
        asyncio.create_task(_drain_stderr(process.stderr, budget, process))
        if process.stderr else None
    )
    state = _RunState(emit)
    try:
        if protocol == "acp":
            await asyncio.wait_for(
                _run_acp(
                    process, state, question=question, workspace_dir=workspace_dir,
                    heartbeat_timeout=heartbeat_timeout, skills_text=skills_text,
                    budget=budget,
                ),
                timeout=timeout,
            )
        else:
            await asyncio.wait_for(
                _run_jsonl(
                    process, state,
                    question=question, run_id=run_id, tenant_id=tenant_id,
                    agent_id=agent_id, permission_mode=permission_mode,
                    workspace_dir=workspace_dir, heartbeat_timeout=heartbeat_timeout,
                    skills_text=skills_text, budget=budget, bidirectional=bidirectional,
                    tool_handler=tool_handler, isolated=bool(handle.isolated),
                ),
                timeout=timeout,
            )
        # 给正常结束的进程一个短暂的退出窗口；超时未退出由 finally 终止。
        try:
            await asyncio.wait_for(process.wait(), timeout=5 if not state.finished else 2)
        except asyncio.TimeoutError:
            pass
        if budget.exceeded:
            raise ExternalHarnessError(budget.error)
        if not state.finished and process.returncode not in (0, None):
            detail = await _stderr_text(stderr_task)
            raise ExternalHarnessError(
                f"外部 Harness 退出码 {process.returncode}" + (f"：{detail}" if detail else "")
            )
        return await state.finalize()
    except asyncio.TimeoutError:
        raise ExternalHarnessError(f"外部 Harness 执行超时（{timeout}s）", timeout=True) from None
    except ExternalHarnessError as error:
        if budget.exceeded:
            raise ExternalHarnessError(budget.error, timeout=error.timeout) from None
        detail = await _stderr_text(stderr_task)
        if detail and detail not in str(error):
            raise ExternalHarnessError((str(error) + "\n" + detail)[-2000:], timeout=error.timeout) from error
        raise
    finally:
        if process.returncode is None:
            await supervisor.terminate(handle)
        await supervisor.cleanup(handle)
        if process.stdin is not None and not process.stdin.is_closing():
            try:
                process.stdin.close()
            except (BrokenPipeError, ConnectionResetError):
                pass
        if stderr_task is not None:
            if stderr_task.done():
                try:
                    stderr_task.result()
                except Exception:
                    pass
            else:
                stderr_task.cancel()
