#!/usr/bin/env python3
"""Run the IPX MCP Tool Protocol v1 conformance suite against every reference server.

Each language implementation under ``examples/mcp`` must behave identically for
the eight assertions defined in ``examples/mcp/spec/mcp-tool-protocol-v1.md``.

Usage:
    python3 scripts/test_mcp_consistency.py                 # build what is needed, then test
    python3 scripts/test_mcp_consistency.py --only python   # single language
    python3 scripts/test_mcp_consistency.py --no-build      # use prebuilt artifacts only

Exit code is 0 only when every enabled language passes every assertion.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples" / "mcp"
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

from services.agent_runtime.remote_mcp import RemoteMcpClient, RemoteMcpError  # noqa: E402
from services.mcp_server.auth import McpContext, sign_headers  # noqa: E402

SECRET = "ipx-mcp-consistency-secret"
BEARER_TOKEN = "ipx-mcp-consistency-bearer-token"
TOOL_NAME = "crm_customer_lookup"
EXPECTED_SCHEMA = {
    "type": "object",
    "properties": {"customer_id": {"type": "string"}},
    "required": ["customer_id"],
    "additionalProperties": False,
}
IDENTITY = {"tenant_id": "tenant-consistency", "user_id": "user-consistency", "agent_id": "agent-consistency"}


class LanguageSpec:
    def __init__(self, language, directory, command, port, build=None, artifact=None):
        self.language = language
        self.directory = EXAMPLES / directory
        self.command = command
        self.port = port
        self.build = build
        self.artifact = artifact

    @property
    def endpoint(self) -> str:
        return f"http://127.0.0.1:{self.port}/mcp"

    def available(self) -> tuple[bool, str]:
        if self.build and shutil.which(self.build[0]) is None:
            return False, f"{self.build[0]} not installed"
        return True, ""


SPECS = [
    LanguageSpec("python", "python", ["python3", "server.py"], 8211),
    LanguageSpec("typescript", "typescript", ["node", "server.ts"], 8212),
    LanguageSpec(
        "go", "go", ["./server"], 8213,
        build=("go",), artifact="server",
    ),
    LanguageSpec(
        "rust", "rust", ["./target/release/ipx-mcp-reference-rust"], 8214,
        build=("cargo",), artifact="target/release/ipx-mcp-reference-rust",
    ),
    LanguageSpec(
        "java", "java", ["java", "-jar", "target/ipx-mcp-reference-java.jar", "--server.port={port}"], 8215,
        build=("mvn",), artifact="target/ipx-mcp-reference-java.jar",
    ),
    LanguageSpec(
        "c", "c", ["./server"], 8216,
        build=("make",), artifact="server",
    ),
    LanguageSpec(
        "cpp", "cpp", ["./server"], 8217,
        build=("make",), artifact="server",
    ),
]


def free_port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        return sock.connect_ex(("127.0.0.1", port)) != 0


def wait_for_health(port: int, process: subprocess.Popen, timeout: float = 45.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if process.poll() is not None:
            return False
        try:
            response = httpx.get(f"http://127.0.0.1:{port}/health", timeout=2.0, trust_env=False)
            if response.status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.25)
    return False


def raw_signed_post(endpoint: str, payload: dict, identity: dict, secret: str = SECRET,
                    signed_tenant: str | None = None, sent_tenant: str | None = None,
                    include_version: bool = True) -> dict:
    """Send a request with a signature we control, so tampering can be simulated."""
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    path = "/mcp"
    context = McpContext(
        tenant_id=signed_tenant or identity["tenant_id"],
        user_id=identity["user_id"],
        agent_id=identity["agent_id"],
        approval_id="",
        timestamp=str(int(time.time())),
        nonce=str(__import__("uuid").uuid4()),
    )
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        **sign_headers(secret, context, "POST", path, body),
    }
    if sent_tenant is not None:
        headers["x-ipx-tenant-id"] = sent_tenant
    if not include_version:
        headers.pop("x-ipx-signature-version", None)
    with httpx.Client(timeout=15.0, trust_env=False) as client:
        response = client.post(endpoint, content=body, headers=headers)
    return response.json()


def check(name: str, condition: bool, detail: str = "") -> tuple[str, bool, str]:
    return name, bool(condition), detail


def run_assertions(spec: LanguageSpec) -> list[tuple[str, bool, str]]:
    results: list[tuple[str, bool, str]] = []
    client = RemoteMcpClient(spec.endpoint, SECRET, timeout=15.0, allowed_hosts=["127.0.0.1", "localhost"])

    # 1. initialize handshake
    try:
        init = client.initialize(IDENTITY)
        results.append(check("initialize 握手", init.get("protocolVersion") in
                             ("2025-11-25", "2025-06-18", "2025-03-26"), str(init.get("protocolVersion"))))
    except Exception as error:
        results.append(check("initialize 握手", False, str(error)[:120]))
        return results

    # 2. tool discovery
    try:
        tools = client.list_tools(IDENTITY)
        found = next((tool for tool in tools if tool.get("name") == TOOL_NAME), None)
        results.append(check("工具发现", found is not None, f"{len(tools)} tools"))
        results.append(check("Schema 一致", bool(found) and found.get("inputSchema") == EXPECTED_SCHEMA,
                             json.dumps(found.get("inputSchema"), ensure_ascii=False) if found else "missing"))
    except Exception as error:
        results.append(check("工具发现", False, str(error)[:120]))
        return results

    # 3. successful tool call
    try:
        result = client.call_tool(TOOL_NAME, {"customer_id": "C-10086"}, IDENTITY, EXPECTED_SCHEMA)
        structured = result.get("structuredContent") or {}
        results.append(check("工具调用", structured.get("name") == "张三" and structured.get("level") == "VIP",
                             json.dumps(structured, ensure_ascii=False)))
    except Exception as error:
        results.append(check("工具调用", False, str(error)[:120]))

    # 4. invalid arguments are rejected with -32602
    try:
        client.call_tool(TOOL_NAME, {}, IDENTITY, EXPECTED_SCHEMA)
        results.append(check("非法参数拒绝", False, "no error raised"))
    except RemoteMcpError as error:
        results.append(check("非法参数拒绝", error.code == -32602, f"code={error.code}"))
    except Exception as error:
        results.append(check("非法参数拒绝", False, str(error)[:120]))

    # 5. unknown method is rejected with -32601
    try:
        raw = raw_signed_post(spec.endpoint, {"jsonrpc": "2.0", "id": 99, "method": "does/not/exist"}, IDENTITY)
        code = (raw.get("error") or {}).get("code")
        results.append(check("未知方法错误", code == -32601, f"code={code}"))
    except Exception as error:
        results.append(check("未知方法错误", False, str(error)[:120]))

    # 6. a tenant swapped after signing is rejected with -32001
    try:
        raw = raw_signed_post(spec.endpoint, {"jsonrpc": "2.0", "id": 100, "method": "tools/list"},
                              IDENTITY, signed_tenant=IDENTITY["tenant_id"], sent_tenant="tenant-attacker")
        code = (raw.get("error") or {}).get("code")
        results.append(check("篡改租户被拒", code == -32001, f"code={code}"))
    except Exception as error:
        results.append(check("篡改租户被拒", False, str(error)[:120]))

    # 7. a missing signature version is rejected with -32001
    try:
        raw = raw_signed_post(spec.endpoint, {"jsonrpc": "2.0", "id": 101, "method": "tools/list"},
                              IDENTITY, include_version=False)
        code = (raw.get("error") or {}).get("code")
        results.append(check("缺签名版本被拒", code == -32001, f"code={code}"))
    except Exception as error:
        results.append(check("缺签名版本被拒", False, str(error)[:120]))

    # 8. health endpoint
    try:
        response = httpx.get(f"http://127.0.0.1:{spec.port}/health", timeout=5.0, trust_env=False)
        results.append(check("健康检查", response.status_code == 200, f"status={response.status_code}"))
    except Exception as error:
        results.append(check("健康检查", False, str(error)[:120]))

    return results


def run_bearer_assertions(spec: LanguageSpec) -> list[tuple[str, bool, str]]:
    """Assertions for the enterprise facing bearer authentication mode."""
    results: list[tuple[str, bool, str]] = []
    client = RemoteMcpClient(
        spec.endpoint, "unused-in-bearer-mode", timeout=15.0, auth_token=f"Bearer {BEARER_TOKEN}",
        allowed_hosts=["127.0.0.1", "localhost"],
    )

    # 1. A valid bearer token is accepted.
    try:
        tools = client.list_tools({})
        results.append(check("Bearer 工具发现", any(t.get("name") == TOOL_NAME for t in tools), f"{len(tools)} tools"))
    except Exception as error:
        results.append(check("Bearer 工具发现", False, str(error)[:120]))
        return results

    # 2. A wrong bearer token is refused with -32001.
    try:
        raw = raw_bearer_post(spec.endpoint, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, "wrong-token")
        code = (raw.get("error") or {}).get("code")
        results.append(check("错误 Token 被拒", code == -32001, f"code={code}"))
    except Exception as error:
        results.append(check("错误 Token 被拒", False, str(error)[:120]))

    # 3. A missing bearer token is refused with -32001.
    try:
        raw = raw_bearer_post(spec.endpoint, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, None)
        code = (raw.get("error") or {}).get("code")
        results.append(check("缺失 Token 被拒", code == -32001, f"code={code}"))
    except Exception as error:
        results.append(check("缺失 Token 被拒", False, str(error)[:120]))

    # 4. An unsupported MCP protocol version is refused.
    try:
        raw = raw_bearer_post(
            spec.endpoint, {"jsonrpc": "2.0", "id": 3, "method": "initialize",
                            "params": {"protocolVersion": "1999-01-01", "capabilities": {}, "clientInfo": {"name": "pytest", "version": "1"}}},
            BEARER_TOKEN,
        )
        code = (raw.get("error") or {}).get("code")
        results.append(check("错误协议版本被拒", code == -32602, f"code={code}"))
    except Exception as error:
        results.append(check("错误协议版本被拒", False, str(error)[:120]))

    # 5. An incomplete Accept header is refused with HTTP 406.
    try:
        raw = raw_bearer_post(
            spec.endpoint, {"jsonrpc": "2.0", "id": 4, "method": "tools/list"}, BEARER_TOKEN,
            accept="application/json",
        )
        code = (raw.get("error") or {}).get("code")
        results.append(check("非法 Accept 被拒", code == -32600, f"code={code}"))
    except Exception as error:
        results.append(check("非法 Accept 被拒", False, str(error)[:120]))

    return results


def raw_bearer_post(endpoint: str, payload: dict, token: str | None, accept: str | None = None) -> dict:
    """Send a bearer authenticated request with full control over the headers."""
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    headers = {
        "Accept": accept or "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    with httpx.Client(timeout=15.0, trust_env=False) as client:
        response = client.post(endpoint, content=body, headers=headers)
    return response.json()


def build(spec: LanguageSpec) -> tuple[bool, str]:
    if not spec.build:
        return True, ""
    command = list(spec.build)
    if spec.language == "go":
        command += ["build", "-o", "server", "."]
    elif spec.language == "rust":
        command += ["build", "--release", "--quiet"]
    elif spec.language == "java":
        command += ["-B", "-o", "package", "-DskipTests"]
    elif spec.language in {"c", "cpp"}:
        command += ["-s", "server"]
    try:
        completed = subprocess.run(command, cwd=spec.directory, capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        return False, "build timed out"
    if completed.returncode != 0:
        tail = (completed.stderr or completed.stdout)[-400:]
        return False, f"build failed: {tail}"
    return True, ""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", action="append", help="limit to one language (repeatable)")
    parser.add_argument("--no-build", action="store_true", help="do not build, use existing artifacts")
    parser.add_argument("--verbose", action="store_true", help="show server output on failure")
    args = parser.parse_args()

    specs = [spec for spec in SPECS if not args.only or spec.language in args.only]
    if not specs:
        print("no matching language")
        return 2

    summary: list[tuple[str, str]] = []
    failures = 0

    for spec in specs:
        available, reason = spec.available()
        if not available:
            summary.append((spec.language, f"SKIP ({reason})"))
            print(f"[{spec.language}] SKIP — {reason}")
            continue
        if spec.artifact and not (spec.directory / spec.artifact).exists():
            if args.no_build:
                summary.append((spec.language, "SKIP (artifact missing, --no-build)"))
                print(f"[{spec.language}] SKIP — artifact missing")
                continue
        if not args.no_build:
            ok, detail = build(spec)
            if not ok:
                summary.append((spec.language, "BUILD FAIL"))
                failures += 1
                print(f"[{spec.language}] BUILD FAIL — {detail}")
                continue

        if not free_port_free(spec.port):
            summary.append((spec.language, f"SKIP (port {spec.port} busy)"))
            print(f"[{spec.language}] SKIP — port {spec.port} already in use")
            continue

        command = [part.replace("{port}", str(spec.port)) for part in spec.command]
        results: list[tuple[str, bool, str]] = []

        # Phase one: the platform internal HMAC identity context.
        for phase, extra_env, assertions in (
            ("hmac", {"IPX_MCP_AUTH_MODE": "hmac", "IPX_INTERNAL_HMAC_SECRET": SECRET}, run_assertions),
            ("bearer", {"IPX_MCP_AUTH_MODE": "bearer", "IPX_MCP_EXAMPLE_TOKEN": BEARER_TOKEN}, run_bearer_assertions),
        ):
            env = dict(os.environ)
            env.update(extra_env)
            env["IPX_MCP_PORT"] = str(spec.port)
            process = subprocess.Popen(command, cwd=spec.directory, env=env,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            try:
                if not wait_for_health(spec.port, process):
                    output = ""
                    if process.poll() is not None and process.stdout:
                        output = process.stdout.read()[-400:]
                    summary.append((spec.language, f"START FAIL ({phase})"))
                    failures += 1
                    print(f"[{spec.language}] START FAIL ({phase}) — {output.strip()}")
                    results = []
                    break
                results += assertions(spec)
            finally:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
            if not results:
                break
            time.sleep(0.3)

        if not results:
            continue
        passed = sum(1 for _, ok, _ in results if ok)
        total = len(results)
        if passed == total:
            summary.append((spec.language, f"PASS {passed}/{total}"))
            print(f"[{spec.language}] PASS {passed}/{total}")
        else:
            summary.append((spec.language, f"FAIL {passed}/{total}"))
            failures += 1
            print(f"[{spec.language}] FAIL {passed}/{total}")
            for name, ok, detail in results:
                if not ok:
                    print(f"    ✗ {name} — {detail}")

    print("\n=== summary ===")
    for language, outcome in summary:
        print(f"  {language:<12} {outcome}")
    print(f"\n{len(summary) - failures}/{len(summary)} language implementations conform to IPX MCP Tool Protocol v1")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
