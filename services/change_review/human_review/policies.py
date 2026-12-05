"""人工审核的授权规则。

- 审核任务可能指派给具体用户：被指派人或租户管理员才能提交；
- 未指派时，本租户内任何成员都可以审核；
- 身份一律来自认证上下文，绝不从请求体读取。
"""
from __future__ import annotations

from services.change_review.human_review.exceptions import NotPermitted


def is_tenant_admin(db, tenant_id: str, user_id: str) -> bool:
    return (
        db.execute(
            "SELECT 1 FROM user_roles ur JOIN roles r ON r.id=ur.role_id "
            "WHERE ur.user_id=? AND r.tenant_id=? AND r.name='admin'",
            (user_id, tenant_id),
        ).fetchone()
        is not None
    )


def can_review(db, *, tenant_id: str, user_id: str, assignment) -> bool:
    """非抛出版本的审核权限判断（队列展示用）。"""
    assigned = assignment["assigned_user_id"]
    if assigned is None:
        return True
    if str(assigned) == str(user_id):
        return True
    return is_tenant_admin(db, tenant_id, user_id)


def require_can_review(db, *, tenant_id: str, user_id: str, assignment) -> None:
    if can_review(db, tenant_id=tenant_id, user_id=user_id, assignment=assignment):
        return
    raise NotPermitted("该审核任务已指派给其他用户")


def require_can_assign(db, *, tenant_id: str, user_id: str) -> None:
    # 创建审核任务属于审核流程入口，本租户成员均可发起；
    # 若后续引入更细的角色，在这里收紧即可。
    if not user_id:
        raise NotPermitted("缺少操作人身份")
