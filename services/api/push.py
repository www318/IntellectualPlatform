"""Mobile push notifications.

Approvals and failed runs are pushed to the devices a user registered. The
provider is an abstraction:

* ``noop`` (default) does nothing, so a deployment without push credentials
  behaves exactly as before;
* ``expo`` sends through the Expo Push API and requires ``IPX_PUSH_PROVIDER=expo``
  plus, optionally, ``IPX_PUSH_ACCESS_TOKEN``.

Every failure is logged and swallowed: a notification must never break an
approval or a run.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from services.api.database import set_tenant_context

logger = logging.getLogger("ipx.api.push")

EXPO_PUSH_URL = "https://exp.host/--/api/v2/push/send"
RISK_LABEL = {"CRITICAL": "极高", "HIGH": "高", "MEDIUM": "中", "LOW": "低"}


@dataclass(frozen=True)
class PushMessage:
    token: str
    title: str
    body: str
    data: dict[str, str] = field(default_factory=dict)


class PushProvider(Protocol):
    name: str

    def send(self, messages: list[PushMessage]) -> None: ...


class NoopProvider:
    name = "noop"

    def send(self, messages: list[PushMessage]) -> None:
        return None


class ExpoProvider:
    name = "expo"

    def __init__(self, access_token: str | None = None):
        self.access_token = access_token

    def send(self, messages: list[PushMessage]) -> None:
        if not messages:
            return
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        payload = [
            {
                "to": message.token,
                "title": message.title,
                "body": message.body,
                "data": message.data,
                "sound": "default",
            }
            for message in messages
        ]
        with httpx.Client(timeout=5.0) as client:
            response = client.post(EXPO_PUSH_URL, json=payload, headers=headers)
            response.raise_for_status()


def provider_from_env() -> PushProvider:
    name = (os.getenv("IPX_PUSH_PROVIDER") or "noop").strip().lower()
    if name == "expo":
        return ExpoProvider(os.getenv("IPX_PUSH_ACCESS_TOKEN") or None)
    return NoopProvider()


def _truncate(value: str | None, limit: int = 120) -> str:
    text = " ".join((value or "").split())
    return text[:limit]


def _deliver(
    db,
    *,
    tenant_id: str,
    user_id: str,
    kind: str,
    subject_id: str,
    title: str,
    body: str,
    data: dict[str, str],
) -> None:
    provider = provider_from_env()
    if provider.name == "noop":
        return
    try:
        set_tenant_context(db, tenant_id)
        rows = db.execute(
            "SELECT token,provider FROM mobile_push_devices "
            "WHERE tenant_id=? AND user_id=? AND revoked_at IS NULL",
            (tenant_id, user_id),
        ).fetchall()
        messages = [
            PushMessage(token=str(row["token"]), title=title, body=body, data=data)
            for row in rows
            if str(row["provider"]) == provider.name
        ]
        if not messages:
            return
        inserted = db.execute(
            "INSERT INTO mobile_push_deliveries(id,tenant_id,user_id,kind,subject_id) "
            "VALUES(gen_random_uuid(),?,?,?,?) ON CONFLICT DO NOTHING",
            (tenant_id, user_id, kind, subject_id),
        )
        db.commit()
        if inserted.rowcount == 0:
            return
        provider.send(messages)
    except Exception as error:  # noqa: BLE001 - push must never break the caller
        logger.warning("push delivery failed kind=%s subject=%s: %s", kind, subject_id, error)
        try:
            db.rollback()
        except Exception:
            pass


def notify_approval_created(
    db,
    *,
    tenant_id: str,
    user_id: str,
    approval_id: str,
    tool_name: str,
    risk_level: str | None = None,
) -> None:
    """Tell the assigned approver that a tool call is waiting."""
    if not tenant_id or not user_id or not approval_id:
        return
    level = (risk_level or "").upper()
    body = f"{tool_name or '工具调用'} · 风险 {RISK_LABEL.get(level, '未分级')}"
    _deliver(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        kind="approval",
        subject_id=approval_id,
        title="有工具调用等待审批",
        body=_truncate(body),
        data={"kind": "approval", "id": str(approval_id)},
    )


def notify_question_created(
    db,
    *,
    tenant_id: str,
    user_id: str,
    run_id: str,
    question_id: str,
    question: str,
) -> None:
    """Tell the run owner that an Agent is waiting for their answer."""
    if not tenant_id or not user_id or not run_id or not question_id:
        return
    _deliver(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        kind="question",
        subject_id=question_id,
        title="Agent 需要你的回答",
        body=_truncate(question) or "打开 IPX 回答后继续运行",
        data={"kind": "run", "id": str(run_id)},
    )


def notify_run_failed(
    db,
    *,
    tenant_id: str,
    user_id: str,
    run_id: str,
    error: str | None = None,
) -> None:
    """Tell the run owner that execution stopped with an error."""
    if not tenant_id or not user_id or not run_id:
        return
    _deliver(
        db,
        tenant_id=tenant_id,
        user_id=user_id,
        kind="run_failed",
        subject_id=run_id,
        title="任务运行失败",
        body=_truncate(error) or "打开 IPX 查看运行日志",
        data={"kind": "run", "id": str(run_id)},
    )
