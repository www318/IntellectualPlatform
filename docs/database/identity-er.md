# Identity & organization ER model

```mermaid
erDiagram
  tenants ||--o{ users : owns
  tenants ||--o{ organizations : owns
  organizations ||--o{ departments : contains
  users }o--o{ roles : assigned
  roles }o--o{ permissions : grants
  departments }o--o{ users : members
  tenants ||--o{ audit_logs : records
  tenants ||--o{ api_keys : owns
```

Identifiers are UUIDs; tenant-owned tables include `tenant_id`. User emails are unique per tenant. Passwords and API keys are stored only as adaptive/one-way hashes. Tenant context is transaction-local (`app.tenant_id`) and checked with RLS. See `deployments/postgres/migrations/V001__identity_and_tenant_security.sql`.
