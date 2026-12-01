"""Streaming Agent runs over Server-Sent Events.

The blocking endpoint (``POST /api/knowledge-bases/{kb_id}/agent``) answers with
the finished result. This one answers *while* the run happens: the plan, every
step as it starts and finishes, then the answer with its citations.

Two decisions worth knowing:

* **The connection belongs to the runner, not to the request.** The run opens its
  own database connection and closes it when it ends, so a client that
  disconnects mid-run can never leave the Agent writing to a closed connection.
* **Events are flushed before the next blocking tool call.** Writing to the
  queue does not switch tasks, so the sink yields once; otherwise the events
  produced so far would sit in the queue until the whole run finished, which
  is exactly the behaviour this endpoint exists to remove.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from services.api.database import connect
from services.api.routers.agent import execute_agent_run
from services.api.routers.models import QueryRequest
from services.api.security import current_user

router = APIRouter()

logger = logging.getLogger("ipx.agent_stream")

#: A silent connection is dropped by proxies and load balancers; a comment
#: frame keeps it open without confusing an SSE client.
HEARTBEAT_SECONDS = 15.0


def _frame(event: dict[str, Any]) -> str:
    """Render one event as an SSE frame."""
    name = str(event.get("type") or "message")
    payload = json.dumps(event, ensure_ascii=False, default=str)
    return f"event: {name}\ndata: {payload}\n\n"


@router.post("/api/knowledge-bases/{kb_id}/agent/stream")
async def stream_agent_run(kb_id: str, body: QueryRequest, auth=Depends(current_user)):
    """Run an Agent turn and stream its progress as Server-Sent Events."""
    return _stream_run(kb_id, body, auth)


@router.post("/api/agent/chat/stream")
async def stream_agent_chat(body: QueryRequest, auth=Depends(current_user)):
    """Stream a workspace chat turn that does not use a knowledge base."""
    return _stream_run(None, body, auth)


def _stream_run(kb_id: str | None, body: QueryRequest, auth):
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    async def emit(event: dict[str, Any]) -> None:
        await queue.put(event)
        # 让出一次控制权：写入队列不会切换任务，不这样做的话，下一步阻塞式的
        # 工具调用会把已经产生的事件一起堵住，直到整轮跑完才发得出去。
        await asyncio.sleep(0)

    async def runner() -> None:
        db = None
        try:
            db = connect(auth["tenant"])
            await execute_agent_run(kb_id, body, auth, db, on_event=emit)
        except asyncio.CancelledError:
            raise
        except HTTPException as error:
            await queue.put({"type": "error", "detail": error.detail})
        except Exception as error:  # noqa: BLE001 - the stream must not die silently
            logger.exception("agent stream failed")
            await queue.put({"type": "error", "detail": str(error)[:500]})
        finally:
            if db is not None:
                db.close()
            # The queue is unbounded, so this never suspends and therefore also
            # works while the task is being cancelled.
            await queue.put(None)

    task = asyncio.create_task(runner())

    async def events() -> AsyncIterator[str]:
        try:
            yield "retry: 3000\n\n"
            while True:
                if task.done():
                    # Drain whatever the runner produced in its last breath.
                    while not queue.empty():
                        event = queue.get_nowait()
                        if event is not None:
                            yield _frame(event)
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SECONDS)
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                if event is None:
                    break
                yield _frame(event)
        finally:
            if not task.done():
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001 - cleanup only
                    pass

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            # nginx buffers proxied responses by default, which would turn the
            # stream into one long answer at the end.
            "X-Accel-Buffering": "no",
        },
    )
