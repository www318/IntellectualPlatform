"""A2A 组织身份：合作组织、OAuth 客户端、凭证引用与入站令牌校验。

四层身份里本模块负责持久与校验的部分：组织（谁）、Agent（哪个 Agent 发起）、
委托主体（sub）与令牌受众（aud）。单次任务身份随 Task Runtime 落地。

入站令牌一律按组织登记的 issuer + JWKS 验签，只接受非对称算法。IPX 内部 JWT
是 HS256，在这里必然失败——两条身份路径不会互相冒充。
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any

import jwt

from services.api.secrets import secret

#: 只接受非对称签名。HS256 在这里被显式排除：内部 JWT 用的是 HS256，
#: 允许它就等于允许内部令牌冒充跨组织身份。
ALLOWED_ALGORITHMS = ("RS256", "RS384", "RS512", "ES256", "ES384")

#: 令牌必须携带的声明。缺任何一项都无法完成「谁在调用谁」的判断。
REQUIRED_CLAIMS = ("iss", "sub", "aud", "exp", "iat")

#: 允许的最大有效期。跨组织令牌应当是短期凭证，长期令牌无法及时撤销。
MAX_TOKEN_LIFETIME_SECONDS = 3600


class IdentityError(ValueError):
    """身份校验失败。消息可以直接给调用方看，不含任何密钥材料。"""


@dataclass(frozen=True)
class IdentityContext:
    """一次通过校验的跨组织调用身份。"""

    organization_id: str
    organization_slug: str
    issuer: str
    subject: str
    agent_id: str | None
    scopes: tuple[str, ...] = field(default_factory=tuple)
    token_id: str = ""
    expires_at: int = 0


def create_organization(
    db,
    *,
    tenant_id: str,
    name: str,
    slug: str,
    issuer: str,
    kind: str = "partner",
    jwks: dict[str, Any] | None = None,
    allowed_audiences: list[str] | None = None,
    created_by: str | None = None,
) -> dict[str, Any]:
    """登记一个合作组织。

    登记只是「知道有这么一家」，不产生任何信任：信任由 Trust Center 的策略
    单独授予，且默认拒绝。
    """
    organization_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO a2a_organizations(id,tenant_id,name,slug,kind,issuer,jwks_json,"
        "allowed_audiences,status,created_by) VALUES(?,?,?,?,?,?,?,?,'active',?)",
        (
            organization_id, tenant_id, name, slug, kind, issuer,
            jwks or {}, allowed_audiences or [], created_by,
        ),
    )
    db.commit()
    return get_organization(db, tenant_id, organization_id)


def get_organization(db, tenant_id: str, organization_id: str) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT * FROM a2a_organizations WHERE tenant_id=? AND id=?", (tenant_id, organization_id)
    ).fetchone()
    return _organization(dict(row)) if row else None


def list_organizations(db, tenant_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT * FROM a2a_organizations WHERE tenant_id=? ORDER BY created_at DESC", (tenant_id,)
    ).fetchall()
    return [_organization(dict(row)) for row in rows]


def set_organization_status(db, tenant_id: str, organization_id: str, status: str) -> None:
    """停用或撤销组织。撤销后该组织的所有入站令牌立即失效。"""
    if status not in ("active", "suspended", "revoked"):
        raise IdentityError(f"未知的组织状态：{status}")
    db.execute(
        "UPDATE a2a_organizations SET status=?, updated_at=now() WHERE tenant_id=? AND id=?",
        (status, tenant_id, organization_id),
    )
    db.commit()


def create_oauth_client(
    db,
    *,
    tenant_id: str,
    organization_id: str,
    client_id: str,
    token_endpoint: str,
    scopes: list[str] | None = None,
    created_by: str | None = None,
) -> dict[str, Any]:
    row_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO a2a_oauth_clients(id,tenant_id,organization_id,client_id,token_endpoint,"
        "scopes,status,created_by) VALUES(?,?,?,?,?,?,'active',?)",
        (row_id, tenant_id, organization_id, client_id, token_endpoint, scopes or [], created_by),
    )
    db.commit()
    return {"id": row_id, "client_id": client_id, "token_endpoint": token_endpoint,
            "scopes": scopes or [], "status": "active"}


def store_credential(
    db,
    *,
    tenant_id: str,
    organization_id: str,
    oauth_client_id: str,
    secret_ref: str,
    created_by: str | None = None,
) -> dict[str, Any]:
    """登记一份凭证引用。

    ``secret_ref`` 是环境变量名（``IPX_A2A_PARTNER_B_SECRET`` 这类），真实密钥
    由容器注入；数据库层有 CHECK 约束阻止把密钥原文写进来。
    """
    credential_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO a2a_credentials(id,tenant_id,organization_id,oauth_client_id,secret_ref,"
        "secret_version,status,created_by) VALUES(?,?,?,?,?,1,'active',?)",
        (credential_id, tenant_id, organization_id, oauth_client_id, secret_ref, created_by),
    )
    db.commit()
    return {"id": credential_id, "secret_ref": secret_ref, "status": "active", "secret_version": 1}


def rotate_credential(
    db,
    *,
    tenant_id: str,
    credential_id: str,
    secret_ref: str,
    reason: str = "",
    rotated_by: str | None = None,
) -> dict[str, Any]:
    """换一份新凭证并撤销旧凭证，轮换过程留痕。

    先撤销旧凭证再启用新凭证：任何时刻一个客户端只有一份可用凭证，
    不存在「两份同时有效」的窗口。
    """
    previous = db.execute(
        "SELECT * FROM a2a_credentials WHERE tenant_id=? AND id=?", (tenant_id, credential_id)
    ).fetchone()
    if previous is None:
        raise IdentityError("凭证不存在")
    db.execute(
        "UPDATE a2a_credentials SET status='revoked', revoked_at=now() WHERE tenant_id=? AND id=?",
        (tenant_id, credential_id),
    )
    new_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO a2a_credentials(id,tenant_id,organization_id,oauth_client_id,secret_ref,"
        "secret_version,status,created_by) VALUES(?,?,?,?,?,?,'active',?)",
        (
            new_id, tenant_id, previous["organization_id"], previous["oauth_client_id"],
            secret_ref, int(previous["secret_version"]) + 1, rotated_by,
        ),
    )
    db.execute(
        "INSERT INTO a2a_credential_rotations(id,tenant_id,credential_id,previous_credential_id,"
        "reason,rotated_by) VALUES(?,?,?,?,?,?)",
        (str(uuid.uuid4()), tenant_id, new_id, credential_id, reason, rotated_by),
    )
    db.commit()
    return {"id": new_id, "previous_id": credential_id, "secret_ref": secret_ref,
            "secret_version": int(previous["secret_version"]) + 1, "status": "active"}


def revoke_credential(db, tenant_id: str, credential_id: str) -> None:
    db.execute(
        "UPDATE a2a_credentials SET status='revoked', revoked_at=now() WHERE tenant_id=? AND id=?",
        (tenant_id, credential_id),
    )
    db.commit()


def active_credential(db, tenant_id: str, oauth_client_id: str) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT * FROM a2a_credentials WHERE tenant_id=? AND oauth_client_id=? AND status='active'",
        (tenant_id, oauth_client_id),
    ).fetchone()
    return dict(row) if row else None


def resolve_client_secret(credential: dict[str, Any]) -> str:
    """按引用取真实密钥。取不到就报错，绝不返回空串让调用方带着空凭证去请求。"""
    value = secret(credential["secret_ref"])
    if not value:
        raise IdentityError(f"凭证引用的密钥未注入：{credential['secret_ref']}")
    return value


def validate_access_token(
    db,
    *,
    tenant_id: str,
    token: str,
    audience: str,
    required_scopes: tuple[str, ...] = (),
) -> IdentityContext:
    """校验跨组织入站令牌并解析出身份上下文。

    校验顺序刻意固定：先按未验签的 issuer 找到组织（拿不到密钥就无法验签），
    再验签，再校验声明与组织状态，最后校验 Agent 归属。任何一步失败都拒绝，
    且不向调用方泄露「哪一步」之外的内部细节。
    """
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as error:
        raise IdentityError("令牌格式不合法") from error

    algorithm = header.get("alg", "")
    if algorithm not in ALLOWED_ALGORITHMS:
        raise IdentityError(f"不支持的签名算法：{algorithm or '缺失'}")

    try:
        unverified = jwt.decode(token, options={"verify_signature": False})
    except jwt.PyJWTError as error:
        raise IdentityError("令牌无法解析") from error

    issuer = unverified.get("iss")
    if not issuer:
        raise IdentityError("令牌缺少 iss")
    organization = db.execute(
        "SELECT * FROM a2a_organizations WHERE tenant_id=? AND issuer=?", (tenant_id, issuer)
    ).fetchone()
    if organization is None:
        raise IdentityError("未登记的签发者")
    if organization["status"] != "active":
        raise IdentityError(f"组织已{organization['status']}，拒绝其令牌")

    key = _signing_key(decode_json(organization["jwks_json"]), header.get("kid"))
    try:
        claims = jwt.decode(
            token,
            key=key,
            algorithms=[algorithm],
            audience=audience,
            issuer=issuer,
            options={"require": list(REQUIRED_CLAIMS)},
        )
    except jwt.ExpiredSignatureError as error:
        raise IdentityError("令牌已过期") from error
    except jwt.InvalidAudienceError as error:
        raise IdentityError("令牌受众不匹配") from error
    except jwt.InvalidIssuerError as error:
        raise IdentityError("令牌签发者不匹配") from error
    except jwt.PyJWTError as error:
        raise IdentityError("令牌校验失败") from error

    issued_at, expires_at = int(claims["iat"]), int(claims["exp"])
    if expires_at - issued_at > MAX_TOKEN_LIFETIME_SECONDS:
        raise IdentityError(f"令牌有效期超过 {MAX_TOKEN_LIFETIME_SECONDS} 秒上限")

    audiences = decode_json(organization["allowed_audiences"]) or []
    if audiences and audience not in audiences:
        raise IdentityError("受众不在该组织允许的范围内")

    scopes = _scopes(claims)
    missing = [scope for scope in required_scopes if scope not in scopes]
    if missing:
        raise IdentityError(f"令牌缺少授权范围：{', '.join(missing)}")

    agent_id = claims.get("agent_id")
    if agent_id is not None:
        agent = db.execute(
            "SELECT id FROM a2a_agents WHERE tenant_id=? AND id=? AND organization_id=?",
            (tenant_id, agent_id, organization["id"]),
        ).fetchone()
        if agent is None:
            raise IdentityError("令牌声明的 Agent 不属于该组织")

    return IdentityContext(
        organization_id=organization["id"],
        organization_slug=organization["slug"],
        issuer=issuer,
        subject=str(claims["sub"]),
        agent_id=agent_id,
        scopes=scopes,
        token_id=str(claims.get("jti") or ""),
        expires_at=expires_at,
    )


def _signing_key(jwks: dict[str, Any], kid: str | None):
    keys = jwks.get("keys") or []
    if not keys:
        raise IdentityError("组织未登记验签公钥")
    for entry in keys:
        if kid is None or entry.get("kid") == kid:
            try:
                return jwt.PyJWK(entry).key
            except (jwt.PyJWTError, ValueError, TypeError) as error:
                raise IdentityError("组织的验签公钥不可用") from error
    raise IdentityError("令牌 kid 与组织登记的公钥不匹配")


def _scopes(claims: dict[str, Any]) -> tuple[str, ...]:
    raw = claims.get("scope") or claims.get("scp") or []
    if isinstance(raw, str):
        return tuple(item for item in raw.split() if item)
    return tuple(str(item) for item in raw)


def _organization(row: dict[str, Any]) -> dict[str, Any]:
    row["jwks_json"] = decode_json(row["jwks_json"])
    row["allowed_audiences"] = decode_json(row["allowed_audiences"])
    return row


def decode_json(value: Any) -> Any:
    """jsonb 列由驱动按原文返回字符串，读出去之前必须解析成结构。"""
    if isinstance(value, (str, bytes)):
        return json.loads(value)
    return value
