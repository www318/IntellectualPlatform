"""轻量 IPX CLI：只复用 HTTP API，不在本地另起执行内核。

登录凭据来自 ``IPX_API_TOKEN``（或 ``--token``）；服务地址来自
``IPX_API_URL``（或 ``--api``）。所有请求都走 ``/api/task-control``，因此
CLI 与桌面、手机看到的是同一 ``task_id`` 和同一事件游标。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

DEFAULT_API = "http://127.0.0.1:8000"
WAIT_SLICE_SECONDS = 30


class ApiError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _request(method: str, path: str, *, api: str, token: str,
             body: dict[str, Any] | None = None,
             params: dict[str, Any] | None = None) -> dict[str, Any]:
    url = api.rstrip("/") + path
    if params:
        query = urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
        if query:
            url += "?" + query
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as error:
        raw = error.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {"detail": raw}
        detail = payload.get("detail", payload)
        if isinstance(detail, dict):
            message = str(detail.get("reason") or detail.get("message") or detail)
        else:
            message = str(detail)
        raise ApiError(error.code, message) from None
    except urllib.error.URLError as error:
        raise ApiError(0, f"cannot reach {url}: {error.reason}") from None


def _print_task(task: dict[str, Any]) -> None:
    print(f"{task.get('id')}\t{task.get('status')}\t{task.get('kind')}\t{task.get('created_at')}")
    preview = task.get("answer_preview") or task.get("question_preview")
    if not preview and isinstance(task.get("agent"), dict):
        preview = task["agent"].get("answer") or task["agent"].get("question")
    if preview:
        print(f"  {preview}")


def _cmd_list(args, api: str, token: str) -> int:
    tasks = _request("GET", "/api/task-control/tasks", api=api, token=token, params={
        "limit": args.limit, "status": args.status, "kind": args.kind, "owner": args.owner,
    })
    if args.json:
        print(json.dumps(tasks, ensure_ascii=False, indent=2))
    else:
        for task in tasks:
            _print_task(task)
    return 0


def _cmd_show(args, api: str, token: str) -> int:
    task = _request("GET", f"/api/task-control/tasks/{args.task_id}", api=api, token=token)
    if args.json:
        print(json.dumps(task, ensure_ascii=False, indent=2))
    else:
        _print_task(task)
        agent = task.get("agent") or {}
        if agent.get("error"):
            print(f"error: {agent['error']}")
        question = task.get("pending_question")
        if question:
            print(f"pending question: {question['id']} {question['question']}")
        actions = task.get("actions") or {}
        for name in ("pause", "resume", "cancel", "input", "wait"):
            item = actions.get(name) or {}
            state = "supported" if item.get("supported") else "unsupported"
            reason = item.get("reason")
            print(f"{name}: {state}" + (f" ({reason})" if reason else ""))
    return 0


def _cmd_events(args, api: str, token: str) -> int:
    page = _request("GET", f"/api/task-control/tasks/{args.task_id}/events", api=api,
                    token=token, params={"after": args.after, "limit": args.limit})
    if args.json:
        print(json.dumps(page, ensure_ascii=False, indent=2))
    else:
        for event in page.get("events") or []:
            print(f"{event.get('aggregate_version')}\t{event.get('event_type')}\t{event.get('occurred_at')}")
        print(f"next_after={page.get('next_after')} terminal={page.get('terminal')}")
    return 0


def _cmd_wait(args, api: str, token: str) -> int:
    deadline = time.monotonic() + args.timeout
    while True:
        remaining = max(1, int(deadline - time.monotonic()))
        result = _request(
            "POST", f"/api/task-control/tasks/{args.task_id}/wait", api=api, token=token,
            body={"timeout_seconds": min(WAIT_SLICE_SECONDS, remaining)},
        )
        task = result.get("task") or {}
        if result.get("terminal"):
            if args.json:
                print(json.dumps(task, ensure_ascii=False, indent=2))
            else:
                _print_task(task)
            return 0
        if time.monotonic() >= deadline:
            if args.json:
                print(json.dumps(task, ensure_ascii=False, indent=2))
            else:
                _print_task(task)
                print("timed out", file=sys.stderr)
            return 3
        time.sleep(0.5)


def _cmd_cancel(args, api: str, token: str) -> int:
    result = _request("POST", f"/api/task-control/tasks/{args.task_id}/cancel",
                      api=api, token=token)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"{result.get('task_id')}\t{result.get('status')}")
    return 0


def _read_json(path: str) -> Any:
    if path == "-":
        return json.load(sys.stdin)
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _builtin_registry():
    from services.harness_plugins import builtin_registry

    return builtin_registry()


def _cmd_harness_inspect(args, api: str, token: str) -> int:
    from services.harness_kernel.contracts import ContractError
    from services.harness_kernel.diagnostics import inspect_harness, parse_profile

    try:
        layers = parse_profile(_read_json(args.profile))
        report = inspect_harness(layers, _builtin_registry(), args.required)
    except (ContractError, LookupError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_inspection(report)
    return 0


def _cmd_harness_docs(args, api: str, token: str) -> int:
    from services.harness_kernel.diagnostics import render_docs

    print(render_docs(_builtin_registry()), end="")
    return 0


def _cmd_plugin_validate(args, api: str, token: str) -> int:
    from services.harness_kernel.diagnostics import validate_manifest

    try:
        payload = _read_json(args.manifest)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    report = validate_manifest(payload, _builtin_registry())
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_validation(report)
    return 0 if report["valid"] else 1


def _print_inspection(report: dict[str, Any]) -> None:
    print(f"layers: {' -> '.join(report['layers']) or '(none)'}")
    print(f"kernel: {report['kernel_api_version']}  digest: {report['digest'][:12]}")
    for plugin in report["plugins"]:
        print(f"{plugin['order'] + 1}. {plugin['key']} {plugin['version']} "
              f"{plugin['trust']}/{plugin['lifecycle_scope']}")
        if plugin["reason"] == "selected":
            print(f"   reason: selected by {', '.join(plugin['selected_by'])}")
        else:
            print(f"   reason: dependency of {', '.join(plugin['required_by']) or 'assembly'}")
        provides = ", ".join(
            f"{item['type']}:{item['id']}" for item in plugin["capabilities"]
        ) or "-"
        print(f"   provides: {provides}")
        for requirement in plugin["requires"]:
            print(f"   requires: {requirement['requirement']} -> "
                  f"{requirement['provider'] or 'MISSING'}")
        for requirement in plugin["optional_requires"]:
            state = requirement["provider"] or (
                "missing" if requirement["status"] == "missing" else requirement["status"]
            )
            print(f"   optional: {requirement['requirement']} -> {state}")
        if plugin["config"]:
            values = ", ".join(
                f"{key}={value} ({plugin['config_origins'].get(key, '?')})"
                for key, value in sorted(plugin["config"].items())
            )
            print(f"   config: {values}")


def _print_validation(report: dict[str, Any]) -> None:
    header = "VALID" if report["valid"] else "INVALID"
    print(f"{header} {report['key'] or '(unparsed)'} "
          f"{report['version'] or ''} (kernel {report['kernel_api_version']})".rstrip())
    for problem in report["problems"]:
        print(f"  problem [{problem['code']}] {problem['field']}: {problem['message']}")
    for warning in report["warnings"]:
        print(f"  warning [{warning['code']}] {warning['field']}: {warning['message']}")


def _add_json(parser: argparse.ArgumentParser) -> None:
    """允许 ``ipx task list --json`` 与全局 ``--json`` 两种写法。"""
    parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ipx", description="IPX task control CLI")
    parser.add_argument("--api", default=os.getenv("IPX_API_URL", DEFAULT_API))
    parser.add_argument("--token", default=os.getenv("IPX_API_TOKEN", ""))
    parser.add_argument("--json", action="store_true", help="print raw JSON")
    if __package__:
        from . import deliver
    else:
        import deliver

    commands = parser.add_subparsers(dest="command", required=True)

    deliver.register(commands, _request)
    task = commands.add_parser("task", help="inspect and control execution tasks")
    actions = task.add_subparsers(dest="action", required=True)

    listing = actions.add_parser("list", help="list recent tasks")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    listing.add_argument("--owner", default="me")
    listing.add_argument("--limit", type=int, default=50)
    _add_json(listing)
    listing.set_defaults(handler=_cmd_list)

    show = actions.add_parser("show", help="show one task snapshot")
    show.add_argument("task_id")
    _add_json(show)
    show.set_defaults(handler=_cmd_show)

    events = actions.add_parser("events", help="read events from a sequence cursor")
    events.add_argument("task_id")
    events.add_argument("--after", type=int, default=0)
    events.add_argument("--limit", type=int, default=200)
    _add_json(events)
    events.set_defaults(handler=_cmd_events)

    wait = actions.add_parser("wait", help="wait for a terminal state")
    wait.add_argument("task_id")
    wait.add_argument("--timeout", type=int, default=60)
    _add_json(wait)
    wait.set_defaults(handler=_cmd_wait)

    cancel = actions.add_parser("cancel", help="cancel a task")
    cancel.add_argument("task_id")
    _add_json(cancel)
    cancel.set_defaults(handler=_cmd_cancel)

    harness = commands.add_parser("harness", help="inspect harness assemblies locally")
    harness_actions = harness.add_subparsers(dest="action", required=True)

    inspect_parser = harness_actions.add_parser(
        "inspect", help="explain plugin order, dependencies and config origins",
    )
    inspect_parser.add_argument("profile", help="profile JSON path, or - for stdin")
    inspect_parser.add_argument("--required", action="append", default=[],
                                help="required capability, repeatable (e.g. retriever:knowledge)")
    _add_json(inspect_parser)
    inspect_parser.set_defaults(handler=_cmd_harness_inspect)

    docs = harness_actions.add_parser("docs", help="print reference generated from contracts")
    docs.set_defaults(handler=_cmd_harness_docs)

    plugin = commands.add_parser("plugin", help="validate plugin manifests locally")
    plugin_actions = plugin.add_subparsers(dest="action", required=True)

    validate = plugin_actions.add_parser("validate", help="statically validate a manifest")
    validate.add_argument("manifest", help="manifest JSON path, or - for stdin")
    _add_json(validate)
    validate.set_defaults(handler=_cmd_plugin_validate)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        return args.handler(args, args.api, args.token)
    except ApiError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
