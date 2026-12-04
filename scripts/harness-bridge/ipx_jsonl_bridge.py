#!/usr/bin/env python3
"""ipx-jsonl 桥接模板（G19）：把外部 Agent CLI 接到 IPX 外部 Harness 协议。

平台侧 ``services.agent_runtime.external`` 以 ``ipx-jsonl`` 协议驱动子进程：
stdin 收一行 run 请求（question / workspace / skills / permission_mode），
stdout 回若干行 JSON 事件（message / tool_call / tool_result / usage / final /
error）。本模板负责把 Claude Code / Codex / OpenCode 的 CLI 输出翻成这套事件。

用法（作为 Harness 的 ``config.command``）::

    python3 scripts/harness-bridge/ipx_jsonl_bridge.py --preset claude
    python3 scripts/harness-bridge/ipx_jsonl_bridge.py --preset codex
    python3 scripts/harness-bridge/ipx_jsonl_bridge.py --preset opencode
    python3 scripts/harness-bridge/ipx_jsonl_bridge.py -- sh -c 'my-agent "$1"' --

已知边界（与 harness.py 的能力声明一致，不在本模板内伪装）：

* resume / checkpoint 不支持——每次运行起一个新子进程，无会话恢复；
* 审批不支持——``session/request_permission`` 类请求按平台策略拒绝；
* 原生工具不经 Tool Gateway——越界调用由平台事件审计（tool_call.out_of_policy）。

预置翻译表覆盖各 CLI 的稳定事件子集；未知事件降级为 message，不会中断运行。
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import time
from typing import Any, Callable

#: 无输出心跳间隔：平台据此判定子进程仍活着（external.py 的 heartbeat_timeout）。
HEARTBEAT_SECONDS = 15.0

PRESETS: dict[str, list[str]] = {
    # claude -p 输出 stream-json 事件；--verbose 让 result 事件带 usage。
    "claude": ["claude", "-p", "{prompt}", "--output-format", "stream-json", "--verbose"],
    # codex exec --json 输出逐行 JSON（item.* / turn.* 事件）。
    "codex": ["codex", "exec", "--json", "{prompt}"],
    # opencode run --format json 输出一次 JSON 结果；失败时回退纯文本。
    "opencode": ["opencode", "run", "--format", "json", "{prompt}"],
}


def emit(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")
    sys.stdout.flush()


def build_prompt(request: dict[str, Any]) -> str:
    question = str(request.get("question") or "")
    skills = str(request.get("skills") or "").strip()
    if skills:
        return f"{skills}\n\n{question}"
    return question


def _text_of(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(_text_of(item) for item in value if item is not None)
    if isinstance(value, dict):
        return _text_of(value.get("text") or value.get("content") or "")
    return str(value) if value is not None else ""


# ---------------------------------------------------------------------------
# 各 CLI 事件翻译：输入一行解码后的 JSON，输出 ipx-jsonl 事件（或 None 表示忽略）。
# ---------------------------------------------------------------------------

def translate_claude(payload: dict[str, Any]) -> list[dict[str, Any]]:
    kind = str(payload.get("type") or "")
    if kind == "assistant":
        content = ((payload.get("message") or {}).get("content")) or []
        events: list[dict[str, Any]] = []
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text":
                events.append({"type": "message", "text": _text_of(block.get("text"))})
            elif block.get("type") == "tool_use":
                events.append({
                    "type": "tool_call",
                    "call_id": str(block.get("id") or ""),
                    "tool": str(block.get("name") or "tool"),
                    "arguments": block.get("input") if isinstance(block.get("input"), dict) else {},
                })
        return events
    if kind == "user":
        content = ((payload.get("message") or {}).get("content")) or []
        events = []
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_result":
                raw = block.get("content")
                events.append({
                    "type": "tool_result",
                    "call_id": str(block.get("tool_use_id") or ""),
                    "status": "failed" if block.get("is_error") else "completed",
                    "result": raw if isinstance(raw, (dict, list)) else _text_of(raw),
                })
        return events
    if kind == "result":
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        events = [
            {
                "type": "usage",
                "model": str(payload.get("model") or ""),
                "prompt_tokens": int(usage.get("input_tokens") or 0),
                "completion_tokens": int(usage.get("output_tokens") or 0),
            },
            {
                "type": "final",
                "answer": _text_of(payload.get("result")),
                "citations": [],
            },
        ]
        return events
    return []


def translate_codex(payload: dict[str, Any]) -> list[dict[str, Any]]:
    kind = str(payload.get("type") or "")
    item = payload.get("item") if isinstance(payload.get("item"), dict) else {}
    if kind in {"item.started", "item.updated", "item.completed"}:
        item_type = str(item.get("item_type") or item.get("type") or "")
        if item_type in {"command_execution", "command"}:
            status = "completed" if kind == "item.completed" else "in_progress"
            if kind == "item.completed":
                return [{
                    "type": "tool_result",
                    "call_id": str(item.get("id") or ""),
                    "status": "failed" if item.get("exit_code") not in (None, 0) else status,
                    "result": _text_of(item.get("aggregated_output") or item.get("output")),
                }]
            return [{
                "type": "tool_call",
                "call_id": str(item.get("id") or ""),
                "tool": "command_execution",
                "arguments": {"command": _text_of(item.get("command"))},
            }]
        if item_type in {"agent_message", "assistant_message"} and kind == "item.completed":
            return [{"type": "message", "text": _text_of(item.get("text") or item.get("content"))}]
        return []
    if kind == "turn.completed":
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        return [{
            "type": "usage",
            "model": str(usage.get("model") or ""),
            "prompt_tokens": int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("output_tokens") or usage.get("completion_tokens") or 0),
        }]
    return []


def translate_opencode(payload: dict[str, Any]) -> list[dict[str, Any]]:
    if "output" in payload or "summary" in payload:
        return [{
            "type": "final",
            "answer": _text_of(payload.get("output") or payload.get("summary")),
            "citations": [],
        }]
    return []


TRANSLATORS: dict[str, Callable[[dict[str, Any]], list[dict[str, Any]]]] = {
    "claude": translate_claude,
    "codex": translate_codex,
    "opencode": translate_opencode,
}


def run_child(command: list[str], request: dict[str, Any]) -> int:
    prompt = build_prompt(request)
    resolved = [part.replace("{prompt}", prompt) for part in command]
    env = dict(os.environ)
    env.setdefault("IPX_RUN_ID", str(request.get("run_id") or ""))
    env.setdefault("IPX_TENANT_ID", str(request.get("tenant_id") or ""))
    env.setdefault("IPX_PERMISSION_MODE", str(request.get("permission_mode") or "default"))

    started = time.monotonic()
    try:
        child = subprocess.Popen(  # noqa: S603 - 命令来自管理员配置的 Harness 模板
            resolved,
            cwd=str(request.get("workspace") or ".") or ".",
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as error:
        emit({"type": "error", "message": f"无法启动桥接命令：{error}"})
        return 127

    answer_parts: list[str] = []
    final_sent = False
    last_output = time.monotonic()
    assert child.stdout is not None
    for raw in child.stdout:
        last_output = time.monotonic()
        if time.monotonic() - last_output >= HEARTBEAT_SECONDS:
            emit({"type": "heartbeat"})
        line = raw.strip()
        if not line:
            continue
        events: list[dict[str, Any]]
        try:
            payload = json.loads(line)
        except ValueError:
            events = [{"type": "message", "text": line}]
        else:
            if isinstance(payload, dict) and str(payload.get("type") or "") in {"message", "tool_call", "tool_result", "usage", "final", "error"}:
                events = [payload]
            elif isinstance(payload, dict):
                events = TRANSLATORS.get(str(request.get("_preset") or ""), lambda _: [])(payload)
            else:
                events = []
        for event in events:
            if event.get("type") == "message":
                answer_parts.append(str(event.get("text") or ""))
            if event.get("type") == "final":
                final_sent = True
            emit(event)
    child.wait()

    if not final_sent:
        answer = "\n".join(part for part in answer_parts if part.strip()).strip()
        emit({"type": "final", "answer": answer, "citations": []})
    emit({
        "type": "usage",
        "model": "",
        "prompt_tokens": 0,
        "completion_tokens": 0,
    })
    if child.returncode not in (0, None):
        emit({"type": "error", "message": f"桥接命令退出码 {child.returncode}"})
    _ = started  # 预留给后续 latency 上报
    return int(child.returncode or 0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--preset", choices=sorted(PRESETS), default="", help="CLI 预置翻译表")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="自定义桥接命令；'--' 之后的部分原样执行")
    args = parser.parse_args(argv)

    raw = sys.stdin.readline()
    if not raw.strip():
        emit({"type": "error", "message": "未收到 ipx-jsonl run 请求"})
        return 2
    try:
        request = json.loads(raw)
    except ValueError:
        emit({"type": "error", "message": "ipx-jsonl run 请求不是合法 JSON"})
        return 2
    if not isinstance(request, dict):
        emit({"type": "error", "message": "ipx-jsonl run 请求必须是 JSON 对象"})
        return 2

    command = list(args.command)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        if not args.preset:
            emit({"type": "error", "message": "必须指定 --preset 或 -- 后跟自定义命令"})
            return 2
        command = PRESETS[args.preset]
    request["_preset"] = args.preset
    return run_child(command, request)


if __name__ == "__main__":
    sys.exit(main())
