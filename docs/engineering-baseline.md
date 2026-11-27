# IPX Engineering Baseline v1.0

Date: 2026-11-28. This baseline governs implementation; changes require a short ADR in `docs/adr/`.

## Service boundaries

| Component | Language | Responsibility | Protocol |
|---|---|---|---|
| Web | TypeScript | Workspace and administration | HTTPS JSON / OpenAPI |
| Gateway | Go | Routing, rate limiting, trace propagation | HTTP |
| Identity / enterprise core | Java | Tenants, users, organizations, RBAC, audit | HTTP + gRPC |
| Knowledge / Agent | Python | Connectors, parsing, RAG, agent loop | HTTP + AMQP + gRPC |
| Retrieval | Rust | Full text, vector fusion and reranking | gRPC |
| Core engine | C17 | Stable native data structure ABI | C ABI |
| Search engine | C++20 | Vector kernels and indexing experiments | C ABI / gRPC adapter |

PostgreSQL is the system of record. RustFS stores source objects through its S3-compatible API. RabbitMQ carries durable document jobs. Qdrant stores embeddings; Elasticsearch supplies BM25. Redis is a cache, never the source of truth. All tenant-owned SQL rows carry `tenant_id` and PostgreSQL RLS enforces it. Internal RPC uses versioned protobuf. External REST and async messages have versioned OpenAPI and JSON Schema contracts.

```mermaid
flowchart LR
  TS[Web · TypeScript] --> GO[Gateway · Go]
  GO --> JAVA[Identity · Java]
  GO --> PY[Knowledge and Agent · Python]
  PY --> RUST[Retrieval · Rust]
  PY --> MQ[RabbitMQ]
  JAVA --> PG[(PostgreSQL)]
  PY --> PG
  PY --> OBJ[(RustFS S3 API)]
  RUST --> Q[(Qdrant)]
  RUST --> ES[(Elasticsearch)]
  C[C17 Core] --> CPP[C++ Search Engine]
```

Every service must provide health endpoints, structured logs, trace propagation, bounded request size/timeouts, unit tests, and a container image. CI validates contracts, compiles all languages, runs unit tests and PostgreSQL cross-tenant integration tests. Compose defines local development dependencies; Kubernetes is a later deployment target.

**Status:** target architecture. Components not yet implemented are not implied to be complete.
