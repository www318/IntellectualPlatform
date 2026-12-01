"""设备通道冒烟：注册设备 → 模拟设备连上来 → 内部接口下发调用 → 校验结果与审计。

这个脚本扮演的是「用户的电脑」：它用与桌面端相同的帧格式连到 device gateway，
读一个临时工作区里的文件，再把结果回传。因此它同时验证了四件事：

* ``V046`` 迁移建出来的表能被读写（``devices`` / ``device_capabilities`` / ``device_requests``）
* WebSocket 握手、能力协商、心跳与结果关联都对得上
* ``POST /internal/invoke`` 能把调用真正投递到在线设备并拿回结果
* 每次下发都留下一条 ``device_requests`` 审计行

在容器内跑（推荐，网关不对外暴露）::

    docker compose --env-file .env -f deployments/compose/compose.yaml \\
        exec -T device-gateway python scripts/device_gateway_smoke.py \\
        --tenant-id <tenant uuid> --user-id <user uuid>

退出码：0 通过，1 断言失败，2 参数或环境问题。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
import uuid
from pathlib import Path

# 直接 `python scripts/...` 时 sys.path[0] 是 scripts/，仓库根必须自己加进去，
# 否则容器里 `python scripts/device_gateway_smoke.py` 会 import 不到 services。
# 通过 stdin 运行时（`docker exec -T ... python - < script`）没有 __file__，
# 此时工作目录就是 /app，仓库根即 cwd。
try:
    ROOT = Path(__file__).resolve().parents[1]
except NameError:  # pragma: no cover - 只在 stdin 方式下触发
    ROOT = Path.cwd()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_BASE_URL = os.getenv("IPX_DEVICE_GATEWAY_URL", "http://127.0.0.1:8110")
WORKSPACE_FILE = "smoke-note.md"
WORKSPACE_BODY = "device gateway smoke: this line was read on the device side\n"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="device gateway end-to-end smoke")
    parser.add_argument("--tenant-id", required=True, help="已存在的租户 UUID")
    parser.add_argument("--user-id", required=True, help="该租户下的用户 UUID（devices.created_by）")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="网关内部 HTTP 入口")
    parser.add_argument("--ws-url", default="", help="设备 WebSocket 地址；默认由 base-url 推导")
    parser.add_argument("--keep", action="store_true", help="保留设备与审计行，便于事后查看")
    parser.add_argument(
        "--seed-only",
        action="store_true",
        help="只注册一台设备并以 JSON 打印 device_id/token/workspace，供真机联调使用",
    )
    return parser.parse_args()


def ws_url_for(base_url: str) -> str:
    if base_url.startswith("https://"):
        return base_url.replace("https://", "wss://", 1).rstrip("/") + "/device/ws"
    return base_url.replace("http://", "ws://", 1).rstrip("/") + "/device/ws"


def seed_device(tenant_id: str, user_id: str, workspace: Path) -> str:
    """插入一台设备与两条只读能力授权，返回 device_id。"""
    from services.api import database

    device_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO devices(id,tenant_id,name,platform,status,workspace,fingerprint,created_by) "
            "VALUES(?,?,?,'linux','active',?,'',?)",
            (device_id, tenant_id, f"smoke-{device_id[:8]}", str(workspace), user_id),
        )
        for tool in ("local_read_file", "local_list_dir"):
            db.execute(
                "INSERT INTO device_capabilities(tenant_id,device_id,tool_name,granted) "
                "VALUES(?,?,?,TRUE)",
                (tenant_id, device_id, tool),
            )
        db.commit()
    finally:
        db.close()
    return device_id


def cleanup_device(tenant_id: str, device_id: str) -> None:
    from services.api import database

    db = database.connect(tenant_id)
    try:
        db.execute("DELETE FROM devices WHERE tenant_id=? AND id=?", (tenant_id, device_id))
        db.commit()
    finally:
        db.close()


def audit_rows(tenant_id: str, device_id: str):
    from services.api import database

    db = database.connect(tenant_id)
    try:
        return db.execute(
            "SELECT status,tool_name,result_bytes,error FROM device_requests "
            "WHERE tenant_id=? AND device_id=?",
            (tenant_id, device_id),
        ).fetchall()
    finally:
        db.close()


def execute_locally(tool: str, arguments: dict, workspace: Path) -> dict:
    """设备侧的最小实现：只读，且路径必须落在工作区里。"""
    requested = str(arguments.get("path") or "")
    root = workspace.resolve()
    if requested.startswith("/") or ".." in Path(requested).parts:
        return {"ok": False, "error": f"'{requested}' is outside the authorised workspace"}
    target = (root / requested).resolve() if requested else root
    if not str(target).startswith(str(root)):
        return {"ok": False, "error": f"'{requested}' is outside the authorised workspace"}

    if tool == "local_read_file":
        if not target.is_file():
            return {"ok": False, "error": f"'{requested}' is not a file"}
        return {
            "ok": True,
            "result": {
                "path": str(target.relative_to(root)),
                "bytes": target.stat().st_size,
                "content": target.read_text(encoding="utf-8"),
            },
        }
    if tool == "local_list_dir":
        entries = sorted(
            (
                {"name": item.name, "kind": "dir" if item.is_dir() else "file"}
                for item in target.iterdir()
            ),
            key=lambda entry: entry["name"],
        )
        return {"ok": True, "result": {"path": requested, "count": len(entries), "entries": entries}}
    return {"ok": False, "error": f"tool '{tool}' is not implemented"}


async def serve_device(ws_url: str, hello: dict, workspace: Path, ready: asyncio.Event) -> None:
    import websockets

    async with websockets.connect(ws_url, max_size=2_000_000) as socket:
        await socket.send(json.dumps(hello))
        first = json.loads(await socket.recv())
        if first.get("type") != "hello_ok":
            raise RuntimeError(f"handshake rejected: {first}")
        print(f"  [1/4] 握手成功，授权能力 {first.get('capabilities')}")
        ready.set()

        async for raw in socket:
            frame = json.loads(raw)
            kind = frame.get("type")
            if kind == "invoke":
                outcome = execute_locally(
                    str(frame.get("tool") or ""), frame.get("arguments") or {}, workspace
                )
                await socket.send(json.dumps({
                    "type": "result",
                    "request_id": frame.get("request_id"),
                    **outcome,
                }))
            elif kind == "ping":
                await socket.send(json.dumps({"type": "pong"}))


async def run(args: argparse.Namespace) -> int:
    import httpx
    from services.device_gateway import protocol

    base_url = args.base_url.rstrip("/")
    ws_url = args.ws_url or ws_url_for(base_url)

    workspace = Path(tempfile.mkdtemp(prefix="ipx-device-smoke-"))
    (workspace / WORKSPACE_FILE).write_text(WORKSPACE_BODY, encoding="utf-8")

    device_id = seed_device(args.tenant_id, args.user_id, workspace)
    token = protocol.device_token(args.tenant_id, device_id)
    print(f"device {device_id} seeded for tenant {args.tenant_id}")

    if args.seed_only:
        # 真机联调：拿到凭据后用 desktop/runtime 或桌面端直接连，设备不会被删除。
        print(json.dumps({
            "tenant_id": args.tenant_id,
            "device_id": device_id,
            "token": token,
            "workspace": str(workspace),
            "capabilities": ["local_read_file", "local_list_dir"],
            "cleanup": f"DELETE FROM devices WHERE id='{device_id}'",
        }, ensure_ascii=False))
        return 0

    hello = {
        "type": protocol.HELLO,
        "tenant": args.tenant_id,
        "device_id": device_id,
        "token": token,
        "workspace": str(workspace),
        "platform": "linux",
        "capabilities": ["local_read_file", "local_list_dir"],
    }

    ready = asyncio.Event()
    device = asyncio.create_task(serve_device(ws_url, hello, workspace, ready))
    failures: list[str] = []
    try:
        await asyncio.wait_for(ready.wait(), timeout=15)

        # 必须用异步客户端：同步 httpx.post 会把事件循环堵住，模拟设备那一侧
        # 读不到 invoke，只能在 10 秒后等到一个假的 504。
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                f"{base_url}/internal/invoke",
                headers={"X-IPX-Internal": protocol.internal_token()},
                json={
                    "tenant_id": args.tenant_id,
                    "tool": "local_read_file",
                    "arguments": {"path": WORKSPACE_FILE},
                    "timeout_ms": 10_000,
                    "run_id": None,
                },
            )
            if response.status_code != 200:
                failures.append(f"invoke returned {response.status_code}: {response.text[:300]}")
            else:
                body = response.json()
                if body.get("device_id") != device_id:
                    failures.append(f"result came from {body.get('device_id')}, expected {device_id}")
                content = (body.get("result") or {}).get("content")
                if content != WORKSPACE_BODY:
                    failures.append(f"unexpected content: {content!r}")
                print(f"  [2/4] invoke 返回 200，设备 {body.get('device_id')}")

            # 越界的路径必须由设备侧拒绝，而不是被服务端直接放行。
            escape = await client.post(
                f"{base_url}/internal/invoke",
                headers={"X-IPX-Internal": protocol.internal_token()},
                json={
                    "tenant_id": args.tenant_id,
                    "tool": "local_read_file",
                    "arguments": {"path": "../../etc/passwd"},
                    "timeout_ms": 10_000,
                },
            )
        if escape.status_code != 502:
            failures.append(f"escape attempt returned {escape.status_code}, expected 502")
        else:
            print("  [3/4] 越界路径被设备拒绝（网关转成 502）")

        rows = audit_rows(args.tenant_id, device_id)
        succeeded = [row for row in rows if row["status"] == "ok" and row["result_bytes"] > 0]
        denied = [
            row for row in rows
            if row["status"] == "failed"
            and "outside the authorised workspace" in (row["error"] or "")
        ]
        if not succeeded:
            failures.append(f"no successful audit row: {[dict(row) for row in rows]}")
        elif not denied:
            failures.append(f"the rejected call left no audit row: {[dict(row) for row in rows]}")
        else:
            print(
                f"  [4/4] 审计行 {len(rows)} 条：ok={succeeded[0]['result_bytes']}B，"
                f"failed={denied[0]['error'][:60]}"
            )
    finally:
        device.cancel()
        await asyncio.gather(device, return_exceptions=True)
        if args.keep:
            print(f"kept device {device_id} and workspace {workspace}")
        else:
            cleanup_device(args.tenant_id, device_id)
            print(f"cleaned up device {device_id}")

    if failures:
        print("\nFAILED:", file=sys.stderr)
        for item in failures:
            print(f"  - {item}", file=sys.stderr)
        return 1
    print("\nOK: device channel end-to-end verified")
    return 0


def main() -> int:
    args = parse_args()
    try:
        from services.api import database
    except ImportError as error:  # 在错误的镜像里跑
        print(f"cannot import services: {error}", file=sys.stderr)
        return 2
    try:
        database.database_url()
    except RuntimeError as error:
        print(str(error), file=sys.stderr)
        return 2
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
