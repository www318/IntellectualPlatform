"""官方 ``AgentExecutor`` 的 IPX 实现：A2A Task → 内部 Run。

外部 Agent 不能直接调用内部 Python 函数或 Agent Runtime。它只能提交一个协议
任务，由这里映射成一次内部 Run：选 Agent、复用 Tool Registry 与 Enterprise
Guard、把运行时事件翻译成协议状态与 Artifact，Run / Trace / Cost Ledger 全部
沿用现有链路。

授权不在这里只做一次：入队前、真正开跑前、恢复时、以及执行需要新的高风险
权限（进入审批暂停）时都会重新评估；执行期间还有周期性复查，撤销后按策略
立即取消或等到步骤边界安全停止。
"""
from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.tasks.task_updater import TaskUpdater
from a2a.types.a2a_pb2 import Message, Part, Role, Task, TaskState

from services.a2a import identity, trust
from services.a2a.server import authorization, card, config, events, tasks

logger = logging.getLogger("ipx.a2a.executor")

#: 增量文本每积累这么多字符发一次 Artifact 分片。既让对方看到进度，
#: 又不至于每个 token 写一次库。
DELTA_FLUSH_CHARS = 200

#: Artifact 名称。跨组织结果只有一条主产物，名字固定便于对方消费。
ANSWER_ARTIFACT = "answer"


class IpxAgentExecutor(AgentExecutor):
    """把一次 A2A 任务落到 IPX 的 Agent Team 上执行。"""

    def __init__(self, connect, run_agent) -> None:
        self._connect = connect
        self._run_agent = run_agent

    # ------------------------------------------------------------------ #
    # 执行
    # ------------------------------------------------------------------ #

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        state = context.call_context.state
        tenant_id = str(state.get("tenant_id") or "")
        identity_context = state.get("identity")
        task_id = str(context.task_id or "")
        context_id = str(context.context_id or "")
        skill_id = str(state.get("skill_id") or "")
        classification = str(state.get("data_classification") or "public")
        if not tenant_id or identity_context is None or not task_id:
            raise RuntimeError("调用上下文不完整，拒绝执行")

        db = self._connect(tenant_id)
        journal = events.EventJournal(self._connect, tenant_id=tenant_id, task_id=task_id)
        try:
            existing = tasks.get_task(db, tenant_id, task_id)
            nonce = str(state.get("request_nonce") or "")
            # 网关在交给 SDK 之前就建立了任务行；同一个 nonce 说明这就是那次提交，
            # 不是「对已有任务再次发消息」。
            fresh = existing is not None and existing["state"] == "submitted" and existing["request_nonce"] == nonce
            if existing is None:
                tasks.ensure_task(
                    db,
                    tenant_id=tenant_id,
                    task_id=task_id,
                    context_id=context_id,
                    organization_id=identity_context.organization_id,
                    external_agent_id=identity_context.agent_id,
                    skill_id=skill_id,
                    data_classification=classification,
                    idempotency_key=str(state.get("idempotency_key") or ""),
                    request_nonce=nonce,
                    correlation_id=str(state.get("correlation_id") or ""),
                )
                fresh = True
            # 协议事件在进 SDK 队列之前先落库：事件流是持久化的，跨副本与重启之后
            # 仍然可以按序号恢复，而不是只活在当前进程的内存里。
            journal.__enter__()
            queue = events.JournalingEventQueue(event_queue, journal)
            if existing is not None and existing["state"] in tasks.TERMINAL_STATES:
                # 任务已经结束：把落库的协议任务原样回放，不重新执行。
                await _replay_terminal(queue, db, tenant_id, task_id)
                return
            if existing is not None and existing["state"] == "paused":
                # 内部审批或内部提问尚未解决：外部消息不能推进它。但「暂停」不等于
                # 「授权还在」——恢复之前必须重新评估一次，暂停期间被撤销的信任
                # 不能因为任务还在等内部处理就被继续保留。
                updater = TaskUpdater(queue, task_id, context_id)
                await self._resume_paused(
                    db, updater, tenant_id, task_id, context_id,
                    identity_context, skill_id, classification,
                )
                return
            if existing is not None and not fresh:
                # 任务在别的请求里还在执行：并发提交已经被网关挡住，这里是防御性
                # 分支，绝不能再起一次 Run。
                raise RuntimeError("任务正在执行，拒绝重复执行")

            updater = TaskUpdater(queue, task_id, context_id)
            if existing is None:
                # 网关正常情况下已经写好初始协议任务；这里只是兜底：任务行不存在
                # 时必须先发一个完整的 Task，否则后续状态更新无处可落。
                await _enqueue_initial_task(queue, task_id, context_id)
            await self._run_lifecycle(
                db, updater, context, tenant_id, identity_context, task_id, context_id,
                skill_id, classification, resume=not fresh,
            )
        finally:
            journal.__exit__()
            db.close()

    async def _run_lifecycle(
        self, db, updater: TaskUpdater, context: RequestContext, tenant_id: str,
        identity_context, task_id: str, context_id: str, skill_id: str, classification: str,
        resume: bool,
    ) -> None:
        organization = identity.get_organization(db, tenant_id, identity_context.organization_id)
        if organization is None:
            await self._refuse(db, updater, tenant_id, task_id, "rejected", "组织不存在")
            return
        if not resume:
            tasks.transition(db, tenant_id=tenant_id, task_id=task_id, state="authenticated")
            tasks.append_event(
                db, tenant_id=tenant_id, task_id=task_id, event_type="identity.verified",
                payload={
                    "organization_id": identity_context.organization_id,
                    "agent_id": identity_context.agent_id,
                    "issuer": identity_context.issuer,
                    "subject": identity_context.subject,
                    "token_id": identity_context.token_id,
                    "scopes": list(identity_context.scopes),
                },
            )
            db.commit()

        # 提交闸门在网关已经执行过一次；这里再执行一次是 defense in depth：
        # 网关与执行器之间可能隔着排队与进程重启。
        decision = authorization.evaluate(
            db, tenant_id=tenant_id, organization_id=identity_context.organization_id,
            agent_id=identity_context.agent_id, skill_id=skill_id,
            data_classification=classification,
            checkpoint="resume" if resume else "submission",
        )
        self._audit_decision(db, tenant_id, task_id, decision)
        if not decision.allowed:
            await self._refuse(db, updater, tenant_id, task_id, decision.kind, decision.reason)
            return
        if not resume:
            tasks.transition(
                db, tenant_id=tenant_id, task_id=task_id, state="trust_checked",
                trust_policy_id=decision.policy_id,
            )

        skill = card.resolve_skill(db, tenant_id, skill_id)
        agent = card.resolve_agent(db, tenant_id, skill_id) if skill else None
        if skill is None or agent is None:
            await self._refuse(db, updater, tenant_id, task_id, "rejected", "没有可执行该 Skill 的内部 Agent")
            return

        policy = trust.get_policy(db, tenant_id, decision.policy_id) if decision.policy_id else None
        limits = tasks.limits_of(policy)

        # 入队检查点：并发与日配额都是授权的一部分，超限即拒绝。
        queue_decision = authorization.evaluate(
            db, tenant_id=tenant_id, organization_id=identity_context.organization_id,
            agent_id=identity_context.agent_id, skill_id=skill_id,
            data_classification=classification, checkpoint="queue",
        )
        self._audit_decision(db, tenant_id, task_id, queue_decision)
        if not queue_decision.allowed:
            await self._refuse(db, updater, tenant_id, task_id, queue_decision.kind, queue_decision.reason)
            return
        if tasks.active_count(db, tenant_id=tenant_id, organization_id=identity_context.organization_id) >= limits["max_concurrent_tasks"]:
            await self._refuse(
                db, updater, tenant_id, task_id, "rejected",
                f"并发任务数已达上限 {limits['max_concurrent_tasks']}",
            )
            return
        if tasks.daily_count(db, tenant_id=tenant_id, organization_id=identity_context.organization_id) >= limits["max_daily_tasks"]:
            await self._refuse(
                db, updater, tenant_id, task_id, "rejected",
                f"当日任务数已达上限 {limits['max_daily_tasks']}",
            )
            return
        if not resume:
            tasks.transition(db, tenant_id=tenant_id, task_id=task_id, state="queued")

        # 领取检查点：真正开始执行之前再评估一次。授权与撤销之间的时间窗就靠
        # 这个节点收窄。
        claim_decision = authorization.evaluate(
            db, tenant_id=tenant_id, organization_id=identity_context.organization_id,
            agent_id=identity_context.agent_id, skill_id=skill_id,
            data_classification=classification, checkpoint="claim",
        )
        self._audit_decision(db, tenant_id, task_id, claim_decision)
        if not claim_decision.allowed:
            await self._refuse(db, updater, tenant_id, task_id, claim_decision.kind, claim_decision.reason)
            return
        tasks.transition(db, tenant_id=tenant_id, task_id=task_id, state="execution_check")

        bridge_user_id = authorization.ensure_bridge_user(db, tenant_id=tenant_id, organization=organization)
        await self._drive(
            db, updater, context, tenant_id, identity_context, task_id, context_id,
            skill, agent, bridge_user_id, limits, classification,
        )

    async def _drive(
        self, db, updater: TaskUpdater, context: RequestContext, tenant_id: str,
        identity_context, task_id: str, context_id: str, skill: dict[str, Any],
        agent: dict[str, Any], bridge_user_id: str, limits: dict[str, Any],
        classification: str,
    ) -> None:
        from services.api.routers.models import QueryRequest, SkillSelectionRequest

        question = context.get_user_input().strip()
        body = QueryRequest(
            question=question,
            agent_id=str(agent["id"]),
            permission_mode=limits["permission_mode"] if limits["permission_mode"] in ("default", "read_only") else "default",
            skill_selection=SkillSelectionRequest(mode="explicit", skill_ids=[str(skill["id"])]),
        )
        tool_policy = {
            "allowed_tools": [],
            "max_risk_level": limits["max_risk_level"],
            "exclude_approval_required": limits["exclude_approval_required"],
        }
        auth = {"tenant": tenant_id, "sub": bridge_user_id}

        stream = _EventBridge(updater, task_id, on_run_id=self._attach_run(tenant_id, task_id))
        run_task = asyncio.create_task(
            self._run_agent(None, body, auth, db, on_event=stream.handle, tool_policy=tool_policy)
        )
        revoked = asyncio.Event()
        watcher = asyncio.create_task(
            self._watch_revocation(
                tenant_id, identity_context, skill["name"], classification,
                limits["revocation_mode"], run_task, stream, revoked,
            )
        )
        tasks.transition(db, tenant_id=tenant_id, task_id=task_id, state="running")
        try:
            result = await run_task
        except asyncio.CancelledError:
            # 两种来源：撤销监控取消了内部 Run，或者调用方取消了整个任务。
            # 前者要落成 revoked；后者由 SDK 随后调用的 cancel() 落成 canceled。
            run_task.cancel()
            if revoked.is_set():
                await self._finish_revoked(db, updater, tenant_id, task_id, stream, revoked)
                return
            raise
        except Exception as error:  # 内部执行失败：协议上必须是失败，而不是悬挂
            logger.exception("a2a task %s failed", task_id)
            tasks.transition(db, tenant_id=tenant_id, task_id=task_id, state="failed", reason=str(error)[:500])
            await updater.failed(updater.new_agent_message([Part(text=f"内部执行失败：{error}")]))
            return
        finally:
            watcher.cancel()
            try:
                await watcher
            except asyncio.CancelledError:
                pass
            except Exception:
                # 撤销监控自己出错不能被静默吞掉：那样任务会在「没人复查授权」
                # 的状态下继续跑，等于把撤销时间窗放大到任务结束。
                logger.exception("a2a task %s 撤销监控异常，任务按撤销处理", task_id)
                revoked.set()
                stream.revoked_reason = "授权复查失败，出于安全终止任务"

        if revoked.is_set():
            await self._finish_revoked(db, updater, tenant_id, task_id, stream, revoked)
            return

        run_id = str(result.get("run_id") or stream.run_id or "")
        if run_id and not stream.attached:
            tasks.attach_run(db, tenant_id=tenant_id, task_id=task_id, internal_run_id=run_id)
        status = str(result.get("status") or "")
        if status == "waiting_approval":
            await self._pause(
                db, updater, tenant_id, identity_context, task_id, skill["name"], classification,
                "任务等待内部审批，外部调用方无法推进；审批由 IPX 内部负责人处理。",
                internal_run_id=run_id,
            )
            return
        if status == "waiting_input":
            await self._pause(
                db, updater, tenant_id, identity_context, task_id, skill["name"], classification,
                str(result.get("question") or "任务需要补充信息，由 IPX 内部负责人回答。"),
                internal_run_id=run_id,
            )
            return
        if status == "completed":
            await stream.flush(final=True)
            tasks.transition(db, tenant_id=tenant_id, task_id=task_id, state="completed", internal_run_id=run_id or None)
            await updater.complete()
            return
        if status == "cancelled":
            tasks.transition(db, tenant_id=tenant_id, task_id=task_id, state="canceled", internal_run_id=run_id or None)
            await updater.cancel()
            return
        reason = str(result.get("error") or result.get("answer") or "内部执行未完成")[:500]
        tasks.transition(db, tenant_id=tenant_id, task_id=task_id, state="failed", reason=reason, internal_run_id=run_id or None)
        await updater.failed(updater.new_agent_message([Part(text=reason)]))

    # ------------------------------------------------------------------ #
    # 撤销监控与终态
    # ------------------------------------------------------------------ #

    async def _watch_revocation(
        self, tenant_id: str, identity_context, skill_id: str, classification: str,
        mode: str, run_task: asyncio.Task, stream: "_EventBridge", revoked: asyncio.Event,
    ) -> None:
        """执行期间周期性复查授权；撤销后按策略取消内部 Run。

        监控用独立连接：内部 Run 正在用主连接写事件，两条协程共用一个 psycopg
        连接会互相踩事务。
        """
        interval = config.recheck_interval_seconds()
        db = self._connect(tenant_id)
        try:
            while not run_task.done():
                await asyncio.sleep(interval)
                if run_task.done():
                    return
                if not self._still_authorized(db, tenant_id, identity_context, skill_id, classification):
                    revoked.set()
                    stream.revoked_reason = "信任已撤销"
                    if mode == "immediate":
                        run_task.cancel()
                        return
                    # safe_stop：等下一个步骤边界，让正在执行的工具调用走完；
                    # 一直没有边界时由硬上限兜底。
                    try:
                        await asyncio.wait_for(stream.boundary.wait(), config.safe_stop_timeout_seconds())
                    except TimeoutError:
                        pass
                    run_task.cancel()
                    return
        finally:
            db.close()

    def _still_authorized(self, db, tenant_id: str, identity_context, skill_id: str, classification: str) -> bool:
        decision = authorization.evaluate(
            db, tenant_id=tenant_id, organization_id=identity_context.organization_id,
            agent_id=identity_context.agent_id, skill_id=skill_id,
            data_classification=classification, checkpoint="claim",
        )
        return decision.allowed

    def _attach_run(self, tenant_id: str, task_id: str):
        """内部 Run 一出现就把映射落库。

        映射必须尽早建立：任务中途失败或进程重启时，审计仍然要能回答
        「这次跨组织调用在内部跑的是哪一次 Run」。这里用独立连接，
        因为主连接正在被内部 Run 使用。
        """

        def attach(run_id: str) -> None:
            db = self._connect(tenant_id)
            try:
                tasks.attach_run(db, tenant_id=tenant_id, task_id=task_id, internal_run_id=run_id)
            except Exception:
                logger.exception("a2a task %s 内部 Run 映射写入失败", task_id)
                db.rollback()
            finally:
                db.close()

        return attach

    async def _finish_revoked(self, db, updater: TaskUpdater, tenant_id: str, task_id: str,
                              stream: "_EventBridge", revoked: asyncio.Event) -> None:
        reason = stream.revoked_reason or "信任已撤销"
        try:
            tasks.transition(db, tenant_id=tenant_id, task_id=task_id, state="revoked", reason=reason)
        except tasks.TaskStateError:
            logger.warning("a2a task %s 无法迁移到 revoked", task_id)
        await updater.failed(updater.new_agent_message([Part(text=f"任务被终止：{reason}")]))

    async def _pause(
        self, db, updater: TaskUpdater, tenant_id: str, identity_context, task_id: str,
        skill_id: str, classification: str, message: str, internal_run_id: str = "",
    ) -> None:
        """任务停在内部审批或内部提问上。

        这是「执行需要新的高风险权限」的检查点：暂停的瞬间再评估一次授权，
        已经撤销的信任不会因为「反正已经暂停了」而被放过。
        """
        decision = authorization.evaluate(
            db, tenant_id=tenant_id, organization_id=identity_context.organization_id,
            agent_id=identity_context.agent_id, skill_id=skill_id,
            data_classification=classification, checkpoint="high_risk",
        )
        self._audit_decision(db, tenant_id, task_id, decision)
        if not decision.allowed:
            await self._refuse(db, updater, tenant_id, task_id, decision.kind, decision.reason)
            return
        tasks.transition(
            db, tenant_id=tenant_id, task_id=task_id, state="paused",
            internal_run_id=internal_run_id or None,
        )
        await updater.requires_input(updater.new_agent_message([Part(text=message)]))

    async def _resume_paused(
        self, db, updater: TaskUpdater, tenant_id: str, task_id: str, context_id: str,
        identity_context, skill_id: str, classification: str,
    ) -> None:
        """暂停中的任务收到外部消息：重新评估授权，然后重申等待状态。

        外部调用方不能推进内部审批或内部提问，所以这里不会重新起一次 Run；
        恢复执行由内部负责人解决审批后触发（跨组织恢复链路属于 A2A-09）。
        """
        decision = authorization.evaluate(
            db, tenant_id=tenant_id, organization_id=identity_context.organization_id,
            agent_id=identity_context.agent_id, skill_id=skill_id,
            data_classification=classification, checkpoint="resume",
        )
        self._audit_decision(db, tenant_id, task_id, decision)
        if not decision.allowed:
            await self._refuse(db, updater, tenant_id, task_id, decision.kind, decision.reason)
            return
        message = Message(
            role=Role.ROLE_AGENT,
            task_id=task_id,
            context_id=context_id,
            parts=[Part(text="任务仍在等待 IPX 内部处理（审批或补充信息），外部调用方无法推进。")],
        )
        await updater.requires_input(message)

    async def _refuse(self, db, updater: TaskUpdater, tenant_id: str, task_id: str,
                      kind: str, reason: str) -> None:
        state = "revoked" if kind == "revoked" else "rejected"
        try:
            tasks.transition(db, tenant_id=tenant_id, task_id=task_id, state=state, reason=reason)
        except tasks.TaskStateError:
            logger.warning("a2a task %s 无法迁移到 %s", task_id, state)
        await updater.reject(updater.new_agent_message([Part(text=reason)]))

    def _audit_decision(self, db, tenant_id: str, task_id: str, decision) -> None:
        try:
            tasks.append_event(
                db, tenant_id=tenant_id, task_id=task_id, event_type="authorization.checked",
                payload={
                    "checkpoint": decision.checkpoint,
                    "allowed": decision.allowed,
                    "reason": decision.reason,
                    "policy_id": decision.policy_id,
                    "kind": decision.kind,
                },
            )
            db.commit()
        except Exception:  # 审计失败不能放行已经做出的判断，但也不能让任务挂掉
            logger.exception("a2a task %s 授权审计写入失败", task_id)
            db.rollback()

    # ------------------------------------------------------------------ #
    # 取消
    # ------------------------------------------------------------------ #

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        state = context.call_context.state
        tenant_id = str(state.get("tenant_id") or "")
        task_id = str(context.task_id or "")
        context_id = str(context.context_id or "")
        db = self._connect(tenant_id)
        journal = events.EventJournal(self._connect, tenant_id=tenant_id, task_id=task_id)
        try:
            journal.__enter__()
            updater = TaskUpdater(
                events.JournalingEventQueue(event_queue, journal), task_id, context_id
            )
            current = tasks.get_task(db, tenant_id, task_id)
            if current is not None and current["state"] not in tasks.TERMINAL_STATES:
                tasks.transition(
                    db, tenant_id=tenant_id, task_id=task_id, state="canceled",
                    reason="调用方取消",
                )
            await updater.cancel()
        finally:
            journal.__exit__()
            db.close()


class _EventBridge:
    """把内部运行时事件翻译成协议状态与 Artifact。

    只翻译对外有意义的事件：规划、步骤、增量文本、最终答案、错误与提问。
    Token 级 ``delta`` 累积到一定长度才发一次 Artifact 分片，避免把数据库写爆。
    """

    def __init__(self, updater: TaskUpdater, task_id: str, on_run_id=None) -> None:
        self._updater = updater
        self._task_id = task_id
        self._on_run_id = on_run_id
        self._artifact_id = f"answer-{task_id}"
        self._buffer = ""
        self._started = False
        self._terminal = False
        self.run_id = ""
        self.attached = False
        self.boundary = asyncio.Event()
        self.revoked_reason = ""

    async def handle(self, event: dict[str, Any]) -> None:
        if self._terminal:
            return
        kind = str(event.get("type") or "")
        try:
            if kind == "run":
                run_id = str(event.get("run_id") or "")
                if run_id and not self.attached:
                    self.run_id = run_id
                    self.attached = True
                    if self._on_run_id is not None:
                        self._on_run_id(run_id)
                await self._status(TaskState.TASK_STATE_WORKING, {"phase": "run"})
            elif kind in ("plan", "replan"):
                steps = event.get("steps") or []
                await self._status(
                    TaskState.TASK_STATE_WORKING,
                    {"phase": "plan", "steps": len(steps) if isinstance(steps, list) else 0},
                )
            elif kind == "step_started":
                self.boundary.clear()
                await self._status(
                    TaskState.TASK_STATE_WORKING,
                    {"phase": "step_started", "tool": str(event.get("tool") or "")[:120]},
                )
            elif kind == "step_finished":
                # 步骤边界：safe_stop 在这里取消，已经开始的工具调用已经结束。
                self.boundary.set()
                await self._status(
                    TaskState.TASK_STATE_WORKING,
                    {
                        "phase": "step_finished",
                        "tool": str(event.get("tool") or "")[:120],
                        "status": str(event.get("status") or "")[:40],
                    },
                )
            elif kind == "delta":
                text = str(event.get("text") or event.get("delta") or "")
                if text:
                    self._buffer += text
                    if len(self._buffer) >= DELTA_FLUSH_CHARS:
                        await self.flush(final=False)
            elif kind == "answer":
                answer = str(event.get("answer") or "")
                # 增量已经发过分片时不再用完整答案覆盖，避免同一段文本被发两遍。
                if answer and not self._started and not self._buffer:
                    self._buffer = answer
                await self.flush(final=True)
            elif kind == "error":
                await self._status(
                    TaskState.TASK_STATE_WORKING,
                    {"phase": "error", "error": str(event.get("detail") or event.get("error") or "")[:200]},
                )
        except RuntimeError:
            # 任务已经进入终态：后续事件不再翻译，避免协议状态被改写。
            self._terminal = True

    async def flush(self, *, final: bool) -> None:
        if not self._buffer:
            if final:
                self._terminal = True
            return
        chunk, self._buffer = self._buffer, ""
        await self._updater.add_artifact(
            [Part(text=chunk, media_type="text/plain")],
            artifact_id=self._artifact_id,
            name=ANSWER_ARTIFACT,
            append=self._started,
            last_chunk=final,
        )
        self._started = True
        if final:
            self._terminal = True

    async def _status(self, state: TaskState, metadata: dict[str, Any]) -> None:
        await self._updater.update_status(state, metadata=metadata)


async def _enqueue_initial_task(event_queue: EventQueue, task_id: str, context_id: str) -> None:
    """协议要求第一个事件必须是完整的 Task，否则后续状态更新无处可落。"""
    task = Task(id=task_id, context_id=context_id)
    task.status.state = TaskState.TASK_STATE_SUBMITTED
    task.status.timestamp.FromDatetime(datetime.now(UTC))
    await event_queue.enqueue_event(task)


async def _replay_terminal(event_queue: EventQueue, db, tenant_id: str, task_id: str) -> None:
    row = db.execute(
        "SELECT protocol_task FROM a2a_tasks WHERE tenant_id=? AND id=?", (tenant_id, task_id)
    ).fetchone()
    if row is None:
        return
    from google.protobuf.json_format import ParseDict

    from services.a2a.server.tasks import _json

    task = Task()
    payload = _json(row["protocol_task"])
    if payload:
        ParseDict(payload, task, ignore_unknown_fields=True)
    await event_queue.enqueue_event(task)
