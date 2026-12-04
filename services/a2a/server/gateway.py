"""A2A HTTP 网关：租户路由、请求校验、限流、超时与提交前的信任闸门。

外部 Agent 只能到达这里，不能直接调用内部 Python 函数或 Agent Runtime。网关在
把请求交给官方 SDK 的 JSON-RPC 分发器之前完成所有「不该产生任务」的判断：

* 路径里的租户 slug 决定服务哪个租户；未知租户 404，不猜。
* 请求体大小、协议版本头、令牌、限流、nonce 依次校验。
* 提交类请求还要取幂等键、校验消息内容、解析要执行的 Skill，并在**建任务之前**
  做一次信任评估。未授权的请求因此不会留下任何任务记录。

协议端点、JSON-RPC 分发与请求处理器全部来自官方 SDK；网关只做前置校验与租户
路由，不重新实现协议。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any
from urllib.parse import parse_qs

from a2a.server.request_handlers.default_request_handler_v2 import DefaultRequestHandlerV2
from a2a.server.routes.agent_card_routes import create_agent_card_routes
from a2a.server.routes.common import create_event_source_response
from a2a.server.routes.jsonrpc_routes import create_jsonrpc_routes
from a2a.types.a2a_pb2 import SendMessageResponse, Task
from a2a.utils import constants, proto_utils
from a2a.utils.errors import A2AError
from google.protobuf.json_format import MessageToDict, ParseDict
from jsonrpc.jsonrpc2 import JSONRPC20Response
from starlette.applications import Starlette
from starlette.responses import JSONResponse

from services.a2a.server import auth, authorization, card, config, events, tasks
from services.a2a.server.executor import IpxAgentExecutor

logger = logging.getLogger("ipx.a2a.gateway")

#: 网关接受的协议主版本。SDK 自己也会校验，这里提前失败是为了在碰数据库之前
#: 就给出明确错误。
SUPPORTED_MAJOR = constants.PROTOCOL_VERSION_CURRENT.split(".", 1)[0]

#: 消息文本长度上限，与内部 QueryRequest 的约束保持一致。
MAX_QUESTION_CHARS = 2000

#: 只接受文本部件。文件与结构化数据部件需要单独的数据共享授权，本阶段不开放。
ALLOWED_PART_FIELDS = ("text",)


class A2AGateway:
    """挂载在 ``/a2a`` 下的 ASGI 应用。"""

    def __init__(self, connect=None, run_agent=None) -> None:
        if connect is None:
            from services.api.database import connect as connect  # noqa: PLC0415
        self._connect = connect
        self._run_agent = run_agent
        self._apps: dict[str, tuple[float, Starlette, Any]] = {}
        self._background: set[asyncio.Task] = set()

    def _resolve_run_agent(self):
        """内部执行入口在调用时才解析。

        延迟解析让测试可以替换内部执行链路，而不需要在导入时把真实实现固化
        进网关实例。
        """
        if self._run_agent is not None:
            return self._run_agent
        from services.api.routers.agent import execute_agent_run

        return execute_agent_run

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self._not_found(send)
            return
        # Starlette 的 Mount 只设置 root_path，不会改写 scope["path"]，
        # 因此这里必须自己把挂载前缀去掉，否则会把 "a2a" 当成租户 slug。
        path = scope.get("path", "")
        root_path = scope.get("root_path", "")
        if root_path and path.startswith(root_path):
            path = path[len(root_path):]
        parts = [item for item in path.split("/") if item]
        if len(parts) < 2:
            await self._not_found(send)
            return
        slug, remainder = parts[0], "/" + "/".join(parts[1:])
        tenant = self._resolve_tenant(slug)
        if tenant is None:
            await self._json(send, 404, None, -32004, "未知的租户")
            return
        if scope.get("method") == "GET" and len(parts) == 4 and parts[1] == "tasks" and parts[3] == "events":
            await self._handle_events(scope, receive, send, tenant, parts[2])
            return
        if scope.get("method") == "GET" and remainder == constants.AGENT_CARD_WELL_KNOWN_PATH:
            try:
                app = self._tenant_app(tenant)
            except card.CardError as error:
                # 没有配置公开地址或端点没挂载时宁可不发布，也不要发布一个假端点。
                logger.warning("a2a card not published for %s: %s", slug, error)
                await self._json(send, 503, None, -32009, str(error))
                return
            child = dict(scope)
            child["path"] = remainder
            child["raw_path"] = remainder.encode("latin-1")
            child["root_path"] = ""
            await app(child, receive, send)
            return
        if scope.get("method") != "POST" or remainder != "/rpc":
            await self._not_found(send)
            return
        await self._handle_rpc(scope, receive, send, tenant)

    async def aclose(self) -> None:
        """关停时排空所有活跃任务，避免留下悬挂的 asyncio 任务。"""
        for _, _, handler in list(self._apps.values()):
            try:
                await handler.aclose()
            except Exception:  # 关停清理不能掩盖原始错误
                logger.exception("a2a handler shutdown failed")
        self._apps.clear()

    # ------------------------------------------------------------------ #
    # 租户与子应用
    # ------------------------------------------------------------------ #

    def _resolve_tenant(self, slug: str) -> dict[str, Any] | None:
        db = self._connect()
        try:
            row = db.execute(
                "SELECT id, name, slug FROM tenants WHERE slug=? AND status='active'", (slug,)
            ).fetchone()
        finally:
            db.close()
        return dict(row) if row else None

    def _tenant_app(self, tenant: dict[str, Any]) -> Starlette:
        tenant_id = str(tenant["id"])
        cached = self._apps.get(tenant_id)
        if cached and time.time() - cached[0] < config.card_cache_seconds():
            return cached[1]
        db = self._connect(tenant_id)
        try:
            agent_card = card.build_card(
                db, tenant_id=tenant_id, tenant_slug=tenant["slug"], tenant_name=tenant["name"]
            )
            handler = DefaultRequestHandlerV2(
                agent_executor=IpxAgentExecutor(self._connect, self._resolve_run_agent()),
                task_store=tasks.IpxTaskStore(self._connect),
                agent_card=agent_card,
                validate_input_modes=True,
            )
            routes = create_agent_card_routes(agent_card) + create_jsonrpc_routes(
                handler, "/rpc", context_builder=auth.IpxContextBuilder()
            )
            # 发布前确认 Card 声明的 Endpoint 就是刚刚挂出来的路由。
            mounted = {f"/a2a/{tenant['slug']}{route.path}" for route in routes}
            card.verify_published_endpoint(agent_card, mounted)
            published = card.publish(db, tenant_id=tenant_id, card=agent_card)
            if published["material_changes"]:
                logger.info(
                    "a2a card changed for tenant %s: %s",
                    tenant["slug"], "、".join(published["material_changes"]),
                )
        finally:
            db.close()
        app = Starlette(routes=routes)
        self._apps[tenant_id] = (time.time(), app, handler)
        return app

    # ------------------------------------------------------------------ #
    # JSON-RPC 前置校验
    # ------------------------------------------------------------------ #

    async def _handle_rpc(self, scope, receive, send, tenant: dict[str, Any]) -> None:
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        body = await self._read_body(receive, send)
        if body is None:
            return
        try:
            payload = json.loads(body or b"{}")
        except (ValueError, UnicodeDecodeError):
            await self._json(send, 400, None, -32700, "请求体不是合法 JSON")
            return
        if not isinstance(payload, dict):
            await self._json(send, 400, None, -32600, "不支持批量请求")
            return
        request_id = payload.get("id")
        method = str(payload.get("method") or "")
        params = payload.get("params") if isinstance(payload.get("params"), dict) else {}

        version = (headers.get(constants.VERSION_HEADER.lower()) or "").strip()
        if not version or version.split(".", 1)[0] != SUPPORTED_MAJOR:
            await self._json(
                send, 400, request_id, -32005,
                f"必须携带 {constants.VERSION_HEADER}: {constants.PROTOCOL_VERSION_CURRENT}",
            )
            return

        tenant_id = str(tenant["id"])
        db = self._connect(tenant_id)
        try:
            try:
                identity_context = auth.authenticate(db, tenant_id=tenant_id, headers=headers)
            except auth.GatewayError as error:
                await self._json(send, error.status, request_id, error.code, error.message)
                return

            from services.api import ratelimit

            allowed, _remaining, retry_after = ratelimit.check(
                f"a2a:{tenant_id}:{identity_context.organization_id}",
                limit=config.rate_limit_per_minute(),
            )
            if not allowed:
                await self._json(send, 429, request_id, -32029, "请求过于频繁",
                                 extra_headers={"Retry-After": str(retry_after)})
                return

            gateway_state: dict[str, Any] = {
                "tenant_id": tenant_id,
                "tenant_slug": tenant["slug"],
                "identity": identity_context,
                "method": method,
                "correlation_id": auth.correlation_id(headers),
            }
            try:
                if method in auth.MUTATING_METHODS:
                    gateway_state["request_nonce"] = auth.consume_nonce(
                        db, tenant_id=tenant_id,
                        organization_id=identity_context.organization_id, headers=headers,
                    )
                if method in auth.SUBMIT_METHODS:
                    prepared = self._prepare_submission(
                        db, tenant_id, identity_context, headers, params,
                        nonce=str(gateway_state.get("request_nonce") or ""),
                        correlation=str(gateway_state.get("correlation_id") or ""),
                    )
                    if prepared.get("short_circuit") is not None:
                        await self._short_circuit(send, method, request_id, prepared["short_circuit"])
                        return
                    params = prepared["params"]
                    gateway_state.update(prepared["state"])
                    payload = {**payload, "params": params}
                    body = json.dumps(payload).encode("utf-8")
            except auth.GatewayError as error:
                await self._json(send, error.status, request_id, error.code, error.message)
                return
        finally:
            db.close()

        scope = dict(scope)
        scope["path"] = "/rpc"
        scope["raw_path"] = b"/rpc"
        scope["root_path"] = ""
        scope["ipx.a2a"] = gateway_state
        streaming = method in ("SendStreamingMessage", "SubscribeToTask")
        response_started = False
        client_gone = False

        async def send_wrapper(message):
            nonlocal response_started
            if client_gone:
                return
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        app = self._tenant_app(tenant)
        # 超时是 HTTP 请求的超时，不是任务的超时：任务继续执行，调用方可以用
        # GetTask 轮询结果。把整个请求取消掉会连带杀掉已经跑起来的内部 Run。
        runner = asyncio.create_task(app(scope, _replay(body, receive), send_wrapper))
        self._background.add(runner)
        runner.add_done_callback(self._background.discard)
        try:
            done, _pending = await asyncio.wait({runner}, timeout=config.request_timeout_seconds())
            if not done:
                if not response_started:
                    client_gone = True
                    await self._json(send, 504, request_id, -32008, "请求处理超时，任务仍在执行")
                return
            await runner
        except A2AError as error:
            if not response_started:
                await self._json(send, 200, request_id, -32603, str(error))

    async def _handle_events(self, scope, receive, send, tenant: dict[str, Any], task_id: str) -> None:
        """按序号恢复订阅：``GET /a2a/{slug}/tasks/{task_id}/events?after=<序号>``。

        这是 IPX 自己的扩展端点，不是 A2A 1.0 的方法：标准协议只有
        ``SubscribeToTask``，而它依赖事件流在当前进程的内存里。任务落到另一个
        副本、或者服务重启之后，客户端需要的是「我上次读到第 N 条，把 N 之后的
        给我」——事件存在 PostgreSQL 里，任何实例都能回答。
        """
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
        try:
            after = int((query.get("after") or ["0"])[0])
        except ValueError:
            await self._json(send, 400, None, -32602, "after 必须是整数序号")
            return
        follow_stream = (query.get("follow") or ["false"])[0].lower() in ("1", "true", "yes")

        tenant_id = str(tenant["id"])
        db = self._connect(tenant_id)
        try:
            try:
                identity_context = auth.authenticate(db, tenant_id=tenant_id, headers=headers)
            except auth.GatewayError as error:
                await self._json(send, error.status, None, error.code, error.message)
                return
            from services.api import ratelimit

            allowed, _remaining, retry_after = ratelimit.check(
                f"a2a:{tenant_id}:{identity_context.organization_id}",
                limit=config.rate_limit_per_minute(),
            )
            if not allowed:
                await self._json(send, 429, None, -32029, "请求过于频繁",
                                 extra_headers={"Retry-After": str(retry_after)})
                return
            task = tasks.get_task(db, tenant_id, task_id)
            # 别的组织的任务 id 在这里等同于不存在：存在性本身不该泄露。
            if task is None or task["organization_id"] != identity_context.organization_id:
                await self._json(send, 404, None, -32001, "任务不存在")
                return
            if not follow_stream:
                events_payload = events.replay(db, tenant_id=tenant_id, task_id=task_id, after=after)
                await JSONResponse(
                    {
                        "taskId": task_id,
                        "events": events_payload,
                        "lastSequence": events.last_sequence(db, tenant_id=tenant_id, task_id=task_id),
                        "terminal": task["state"] in tasks.TERMINAL_STATES,
                    }
                )(_empty_scope(), _unused_receive(), send)
                return
        finally:
            db.close()

        async def content():
            async for event in events.follow(
                self._connect, tenant_id=tenant_id, task_id=task_id, after=after
            ):
                yield {"id": str(event["sequence"]), "data": json.dumps(event, ensure_ascii=False)}

        await create_event_source_response(content())(scope, receive, send)

    def _prepare_submission(
        self, db, tenant_id: str, identity_context, headers: dict[str, str],
        params: dict[str, Any], *, nonce: str, correlation: str,
    ) -> dict[str, Any]:
        """提交闸门：内容校验、幂等键、任务归属与信任评估。"""
        message = params.get("message")
        if not isinstance(message, dict):
            raise auth.GatewayError(400, "缺少 message")
        question = _message_text(message)
        if not question:
            raise auth.GatewayError(400, "消息必须包含文本部件")
        if len(question) > MAX_QUESTION_CHARS:
            raise auth.GatewayError(400, f"消息文本超过 {MAX_QUESTION_CHARS} 字符上限")
        skill_id, classification = auth.requested_skill(params)
        if not skill_id:
            raise auth.GatewayError(400, "必须在 metadata.skillId 中指定要执行的技能")
        if classification not in ("public", "internal", "restricted"):
            raise auth.GatewayError(400, f"未知的数据级别：{classification}")

        key = auth.idempotency_key(headers)
        task_id = auth.derive_task_id(
            tenant_id=tenant_id, organization_id=identity_context.organization_id, key=key
        )
        declared = str(message.get("taskId") or "").strip()
        if declared and declared != task_id:
            raise auth.GatewayError(400, "message.taskId 与幂等键派生出的任务 id 不一致")

        existing = tasks.get_task(db, tenant_id, task_id)
        if existing is not None:
            if existing["state"] in tasks.TERMINAL_STATES:
                # 幂等：同一个键重复提交返回同一个任务，而不是报错或重跑。
                return {"short_circuit": _load_task(db, tenant_id, task_id)}
            if existing["state"] == "paused":
                # 暂停中的任务不会新建任何东西：授权判断交给执行器的恢复检查点，
                # 这样撤销能被落成显式状态迁移，而不是让任务永远停在 paused。
                return {
                    "params": {**params, "message": {**message, "taskId": task_id,
                                                      "contextId": existing["context_id"]}},
                    "state": {
                        "idempotency_key": key,
                        "skill_id": skill_id,
                        "data_classification": classification,
                    },
                }
            raise auth.GatewayError(409, "该幂等键对应的任务正在执行")

        decision = authorization.evaluate(
            db, tenant_id=tenant_id, organization_id=identity_context.organization_id,
            agent_id=identity_context.agent_id, skill_id=skill_id,
            data_classification=classification, checkpoint="submission",
        )
        if not decision.allowed:
            raise auth.GatewayError(403, decision.reason, code=-32003)
        if card.resolve_skill(db, tenant_id, skill_id) is None or card.resolve_agent(db, tenant_id, skill_id) is None:
            raise auth.GatewayError(403, "没有可执行该 Skill 的内部 Agent", code=-32003)

        message = {**message, "taskId": task_id}
        context_id = str(message.get("contextId") or "").strip() or auth.derive_context_id(
            tenant_id=tenant_id, organization_id=identity_context.organization_id, key=key
        )
        message = {**message, "contextId": context_id}
        # 任务行必须在交给 SDK 之前建立：SDK 看到 message.taskId 就会先去任务库
        # 找它，找不到直接报 TaskNotFound。建立之后 SDK 认为这是新任务，
        # 执行器再按 nonce 认出「这就是刚才那次提交」。
        tasks.ensure_task(
            db,
            tenant_id=tenant_id,
            task_id=task_id,
            context_id=context_id,
            organization_id=identity_context.organization_id,
            external_agent_id=identity_context.agent_id,
            skill_id=skill_id,
            data_classification=classification,
            idempotency_key=key,
            request_nonce=nonce,
            correlation_id=correlation,
        )
        tasks.seed_protocol_task(db, tenant_id=tenant_id, task_id=task_id, context_id=context_id)
        tasks.append_event(
            db, tenant_id=tenant_id, task_id=task_id, event_type="task.submitted",
            payload={"skill_id": skill_id, "data_classification": classification,
                     "idempotency_key": key, "nonce": nonce},
        )
        db.commit()
        return {
            "params": {**params, "message": message},
            "state": {
                "idempotency_key": key,
                "skill_id": skill_id,
                "data_classification": classification,
            },
        }

    # ------------------------------------------------------------------ #
    # 响应工具
    # ------------------------------------------------------------------ #

    async def _read_body(self, receive, send) -> bytes | None:
        limit = config.max_body_bytes()
        chunks: list[bytes] = []
        total = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return None
            chunk = message.get("body", b"") or b""
            total += len(chunk)
            if total > limit:
                await self._json(send, 413, None, -32013, f"请求体超过 {limit} 字节上限")
                return None
            chunks.append(chunk)
            if not message.get("more_body"):
                return b"".join(chunks)

    async def _short_circuit(self, send, method: str, request_id: Any, task: Task) -> None:
        """幂等命中：直接把落库的任务回给调用方。"""
        if method == "SendStreamingMessage":
            stream_response = proto_utils.to_stream_response(task)
            data = JSONRPC20Response(
                result=MessageToDict(stream_response, preserving_proto_field_name=False),
                _id=request_id,
            ).data

            async def content():
                yield data

            await create_event_source_response(content())(_empty_scope(), _disconnect_receive(), send)
            return
        body = JSONRPC20Response(
            result=MessageToDict(SendMessageResponse(task=task)), _id=request_id
        ).data
        await JSONResponse(body, status_code=200)(_empty_scope(), _unused_receive(), send)

    async def _json(self, send, status: int, request_id: Any, code: int, message: str,
                    extra_headers: dict[str, str] | None = None) -> None:
        body = {
            "jsonrpc": "2.0",
            "id": request_id if isinstance(request_id, (str, int)) and not isinstance(request_id, bool) else None,
            "error": {"code": code, "message": message},
        }
        await JSONResponse(body, status_code=status, headers=extra_headers or {})(
            _empty_scope(), _unused_receive(), send
        )

    async def _not_found(self, send) -> None:
        await JSONResponse({"error": "not found"}, status_code=404)(
            _empty_scope(), _unused_receive(), send
        )


def _message_text(message: dict[str, Any]) -> str:
    """取出消息里的文本，并拒绝本阶段不接受的部件类型。"""
    parts = message.get("parts")
    if not isinstance(parts, list) or not parts:
        return ""
    texts: list[str] = []
    for part in parts:
        if not isinstance(part, dict):
            raise auth.GatewayError(400, "消息部件格式不合法")
        present = [field for field in ALLOWED_PART_FIELDS if part.get(field)]
        other = [
            field for field in ("raw", "url", "data")
            if part.get(field) not in (None, "", {}, [])
        ]
        if other:
            raise auth.GatewayError(400, "本阶段只接受文本部件")
        if present:
            texts.append(str(part["text"]))
    return "\n".join(texts).strip()


def _load_task(db, tenant_id: str, task_id: str) -> Task:
    row = db.execute(
        "SELECT protocol_task FROM a2a_tasks WHERE tenant_id=? AND id=?", (tenant_id, task_id)
    ).fetchone()
    task = Task()
    payload = tasks._json(row["protocol_task"]) if row else None
    if payload:
        ParseDict(payload, task, ignore_unknown_fields=True)
    return task


def _replay(body: bytes, original):
    """把已经读出来的请求体重新喂给下游应用。

    之后的 ``receive`` 必须交还给原始实现：SSE 靠它发现客户端断开，如果这里
    直接回一个 ``http.disconnect``，流会在第一个事件之前就被判定为已断开。
    """
    delivered = False

    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await original()

    return receive


async def _disconnect_receive():
    return {"type": "http.disconnect"}


def _unused_receive():
    """普通响应不会读 receive，返回一个不产生协程的占位实现。"""
    return {"type": "http.disconnect"}


def _empty_scope() -> dict[str, Any]:
    """构造一个最小但完整的 ASGI scope，供网关自己发响应时使用。"""
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": "/",
        "raw_path": b"/",
        "root_path": "",
        "query_string": b"",
        "headers": [],
        "client": None,
        "server": None,
    }


def build_gateway() -> A2AGateway:
    return A2AGateway()
