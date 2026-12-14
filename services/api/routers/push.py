"""Mobile push device registration.

The device token is stored per tenant/user; the provider is recorded so a later
provider (APNs/FCM) can pick the rows it understands. Revoking is scoped to the
caller, so one account cannot remove another account's device.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict

from services.api.database import get_db
from services.api.routers.models import PushDeviceRequest, PushDeviceTokenRequest
from services.api.security import current_user

router = APIRouter()


class PushDeviceRegistered(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    platform: str
    provider: str


@router.post("/api/push/devices", status_code=201, response_model=PushDeviceRegistered, response_model_exclude_unset=True)
def register_device(body: PushDeviceRequest, auth=Depends(current_user), db=Depends(get_db)):
    row = db.execute(
        "INSERT INTO mobile_push_devices(id,tenant_id,user_id,platform,provider,token) "
        "VALUES(gen_random_uuid(),?,?,?,?,?) "
        "ON CONFLICT(tenant_id,user_id,platform,token) DO UPDATE SET "
        "provider=EXCLUDED.provider,updated_at=now(),revoked_at=NULL "
        "RETURNING id,platform,provider",
        (auth["tenant"], auth["sub"], body.platform, body.provider, body.token),
    ).fetchone()
    db.commit()
    return {"id": str(row["id"]), "platform": row["platform"], "provider": row["provider"]}


@router.delete("/api/push/devices", status_code=204)
def unregister_device(body: PushDeviceTokenRequest, auth=Depends(current_user), db=Depends(get_db)):
    db.execute(
        "DELETE FROM mobile_push_devices WHERE tenant_id=? AND user_id=? AND token=?",
        (auth["tenant"], auth["sub"], body.token),
    )
    db.commit()
    return Response(status_code=204)
