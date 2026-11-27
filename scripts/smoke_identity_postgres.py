"""HTTP smoke for Java Identity and tenant separation on PostgreSQL.

Run from the API container so the identity hostname resolves in Compose.
"""
import json
import uuid

import httpx


def main() -> None:
    suffix = uuid.uuid4().hex[:10]
    with httpx.Client(base_url="http://identity:8081", timeout=10) as client:
        accounts = []
        for side in ("a", "b"):
            slug = f"ipx-{side}-{suffix}"
            email = f"{side}-{suffix}@example.test"
            response = client.post("/api/v1/auth/register", json={
                "tenantName": f"Tenant {side.upper()}", "tenantSlug": slug,
                "name": f"Owner {side.upper()}", "email": email,
                "password": "local-smoke-password-123",
            })
            response.raise_for_status()
            account = response.json()
            accounts.append((slug, email, account))
            login = client.post("/api/v1/auth/login", json={
                "tenantSlug": slug, "email": email,
                "password": "local-smoke-password-123",
            })
            login.raise_for_status()
            assert login.json()["user"]["tenantId"] == account["user"]["tenantId"]

        token_a = accounts[0][2]["accessToken"]
        token_b = accounts[1][2]["accessToken"]
        headers_a = {"Authorization": f"Bearer {token_a}"}
        headers_b = {"Authorization": f"Bearer {token_b}"}
        created = client.post("/api/v1/knowledge-bases", headers=headers_b,
                              json={"name": "B private knowledge", "description": "Tenant B only"})
        created.raise_for_status()
        kb_id = created.json()["id"]
        listing = client.get("/api/v1/knowledge-bases", headers=headers_a)
        listing.raise_for_status()
        assert all(item["id"] != kb_id for item in listing.json())
        attempted = client.post(f"/api/v1/knowledge-bases/{kb_id}/documents", headers=headers_a,
                                json={"filename": "stolen.txt", "mediaType": "text/plain",
                                      "objectKey": f"{accounts[1][2]['user']['tenantId']}/stolen.txt",
                                      "sha256": "0" * 64, "byteSize": 0})
        assert attempted.status_code in (403, 404), attempted.text
        print(json.dumps({"tenant_a": accounts[0][2]["user"]["tenantId"],
                          "tenant_b": accounts[1][2]["user"]["tenantId"],
                          "cross_tenant_status": attempted.status_code}))


if __name__ == "__main__":
    main()
