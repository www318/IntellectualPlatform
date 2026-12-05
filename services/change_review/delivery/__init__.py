"""交付授权（E2E-05b）：人工审批通过后，对受控 Apply/Commit 的显式放行记录。

与 Human Review 的边界：
* Human Review 审核单条 Decision（assignment + verdict）；
* 本模块审核**整个会话**是否已经具备交付条件，并把人工的放行/拒绝/豁免
  作为追加式记录冻结下来；
* 授权不修改任何 Decision / Validation / Conflict 行，05c 读取授权 ID 与
  门禁指纹后才执行受控 Apply。
"""
from __future__ import annotations

from services.change_review.delivery.gate import evaluate_gate
from services.change_review.delivery.service import (
    authorize,
    authorization_history,
    can_authorize,
    current_authorization,
    gate_view,
)

__all__ = [
    "authorize",
    "authorization_history",
    "can_authorize",
    "current_authorization",
    "evaluate_gate",
    "gate_view",
]
