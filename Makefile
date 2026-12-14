.PHONY: run infra-up infra-down doctor contracts check proto c ctest cpp cpptest rust java \
        native native-test edge-reload scale-api backup restore secrets certs prod-up prod-down k8s-validate \
        web web-dev check-acl-approval \
        build-mcp-examples test-mcp-examples mcp-examples-python mcp-examples-typescript \
        mcp-examples-go mcp-examples-rust mcp-examples-java mcp-examples-c mcp-examples-cpp \
        capacity-smoke context-eval unit plugin-e2e

run:
	uvicorn services.api.main:app --reload --host 0.0.0.0 --port 8000

# End-to-end smoke against the running Compose edge (core profile + Qdrant).
e2e-smoke:
	python3 scripts/e2e_smoke.py --load 30 --concurrency 5

# 1k 文档容量基线。必须在 API 容器内跑：同步会等到全部文档索引完成，
# edge 的 120s 读超时不够；容器内还能直接取 Qdrant / ES 的租户级指标。
DOCUMENTS ?= 1000
QUERIES ?= 30
CONCURRENCY ?= 5
capacity-smoke:
	docker compose $(COMPOSE_ENV) -f deployments/compose/compose.yaml exec -T api \
		python - --documents $(DOCUMENTS) --queries $(QUERIES) --concurrency $(CONCURRENCY) < scripts/capacity_smoke.py

# 插件平台端到端主链（PLG-13）：注册→打包→安装→配置→工具同步→dispatch→
# 市场上架→启停→卸载。需重建 api 镜像（examples/ 与 PYTHONPATH 是新依赖）。
plugin-e2e:
	docker compose $(COMPOSE_ENV) -f deployments/compose/compose.yaml up -d --build --wait api
	docker compose $(COMPOSE_ENV) -f deployments/compose/compose.yaml exec -T api \
		python - < scripts/e2e_plugin_flow.py

# 规则抽取 golden 集：精确率/召回率与必需用例（不连数据库）。
context-eval:
	python3 scripts/evaluate_context_facts.py

# 纯内存单元测试：共享内核（事件、策略、IR、双时态、状态机、连接器、技能、可观测）。
# 不依赖 PostgreSQL / Kafka / Qdrant，可在任意机器上秒级跑完。
# 不能在 tests/unit 下用 conftest 覆盖数据库 fixture：同名 session fixture
# 会被初始化两次，第二次 DROP 掉整个测试库，导致其余测试随机失败。
unit:
	IPX_UNIT_ONLY=1 python3 -m pytest tests/unit -q

# --- web workspace (React + TypeScript, built into services/api/static) ---
web:
	cd web && npm ci --no-audit --no-fund && npm run build

# Hot reload against the Compose edge (18000) or a bare `make run` (8000):
#   IPX_API_ORIGIN is documented in web/vite.config.ts
web-dev:
	cd web && npm run dev

# Manual acceptance for document ACL + four-eyes tool approval (needs Compose).
check-acl-approval:
	docker compose -f deployments/compose/compose.yaml --env-file .env --profile core --profile workflow \
	  exec -T -e PYTHONPATH=/app -w /app api python /app/scripts/check_acl_and_approval.py

# Compose 的项目目录是 deployments/compose，不会自动读取仓库根的 .env；
# 不显式传入时，真实模型/嵌入配置会被静默忽略并退回摘录模式。
COMPOSE_ENV := $(if $(wildcard .env),--env-file .env,)

infra-up:
	docker compose $(COMPOSE_ENV) --profile core -f deployments/compose/compose.yaml up -d

infra-down:
	docker compose $(COMPOSE_ENV) -f deployments/compose/compose.yaml down

# The API has no host port; nginx is the public entrance and balances replicas.
# After `make scale-api N=3` reload nginx so it re-resolves the service name.
edge-reload:
	docker compose $(COMPOSE_ENV) -f deployments/compose/compose.yaml exec -T edge nginx -s reload

scale-api:
	docker compose $(COMPOSE_ENV) -f deployments/compose/compose.yaml --profile core up -d --scale api=$(N) api
	docker compose $(COMPOSE_ENV) -f deployments/compose/compose.yaml exec -T edge nginx -s reload

# --- operations ----------------------------------------------------------
backup:
	IPX_PG_CONTAINER=$${IPX_PG_CONTAINER:-ipx-postgres-1} ./scripts/backup_postgres.sh

restore:
	IPX_PG_CONTAINER=$${IPX_PG_CONTAINER:-ipx-postgres-1} ./scripts/restore_postgres.sh $(FILE)

secrets:
	./scripts/bootstrap_secrets.sh

certs:
	./scripts/gen_dev_certs.sh

prod-up:
	docker compose --env-file .env -f deployments/compose/compose.yaml -f deployments/compose/compose.prod.yaml \
		--profile core --profile observability up -d --remove-orphans

prod-down:
	docker compose --env-file .env -f deployments/compose/compose.yaml -f deployments/compose/compose.prod.yaml \
		--profile core --profile observability down

# 校验 deployments/k8s 的最小自洽清单集（不需要 docker / kubectl / kubeconform）。
#  1) 迁移 ConfigMap 与 deployments/postgres/migrations 的生成器漂移检查；
#  2) scripts/validate_k8s.py：严格 YAML、镜像固定、compose 版本基线、ConfigMap/Secret/
#     PVC/Service/DNS 引用、探针/资源/安全上下文、备份与迁移契约、内联文件防漂移；
#  3) 若本机装有 kubeconform 则追加一次严格 schema 校验（可选，不强制；没有会打印提示）。
# 只做静态校验，不连接集群、不 apply；部署步骤见 deployments/k8s/README.md。
k8s-validate:
	python3 scripts/sync_k8s_migrations.py --check
	python3 scripts/validate_k8s.py
	@if command -v kubeconform >/dev/null 2>&1; then \
		echo "kubeconform: running optional strict schema validation"; \
		kubeconform -strict -summary deployments/k8s; \
	else \
		echo "note: kubeconform not installed; skipped optional Kubernetes schema validation (python checks passed)"; \
	fi

doctor:
	./scripts/doctor.sh

contracts:
	python3 scripts/validate_contracts.py

check: contracts
	python3 -m compileall -q services
	cd services/gateway && go test ./...
	cd services/feishu-connector && go test ./...

proto:
	./scripts/generate_proto.sh

c:
	cmake -S engines/c-core -B build/c && cmake --build build/c

ctest: c
	ctest --test-dir build/c --output-on-failure

cpp:
	cmake -S engines/cpp-search -B build/cpp && cmake --build build/cpp

cpptest: cpp
	ctest --test-dir build/cpp --output-on-failure

rust:
	cd engines/rust-executor && cargo test

# Build the shared libraries consumed by services/api/native.py (ctypes).
native:
	./scripts/build_native.sh

native-test: native
	python3 -m pytest tests/test_native_engines.py -q

java:
	./scripts/sync_migrations.sh
	cd services/identity-java && mvn test

# ------------------------------------------------------------------
# IPX Multi-Language MCP SDK (WP11.5 / WP11.6)
# ------------------------------------------------------------------

# Build every reference MCP server that needs a compilation step.
# Python and TypeScript run straight from source and are not built here.
build-mcp-examples: mcp-examples-go mcp-examples-rust mcp-examples-java mcp-examples-c mcp-examples-cpp

# BRT-03: install the pinned chrome-devtools-mcp used by the desktop
# ChromeDevToolsProvider (Apache-2.0, version fixed in provider_chrome.rs).
chrome-mcp:
	mkdir -p vendor/chrome-devtools-mcp
	cd vendor/chrome-devtools-mcp && npm install chrome-devtools-mcp@1.15.0 --no-audit --no-fund

mcp-examples-go:
	cd examples/mcp/go && go build -o server .

mcp-examples-rust:
	cd examples/mcp/rust && cargo build --release --quiet

mcp-examples-java:
	cd examples/mcp/java && mvn -B package -DskipTests

mcp-examples-c:
	cd examples/mcp/c && cc -O2 -Wall -Wextra $(shell pkg-config --cflags json-c) -o server server.c $(shell pkg-config --libs json-c)

mcp-examples-cpp:
	cd examples/mcp/cpp && c++ -std=c++20 -O2 -Wall -Wextra $(shell pkg-config --cflags json-c) -o server server.cpp $(shell pkg-config --libs json-c)

# Run the cross-language conformance suite against all seven implementations.
test-mcp-examples: build-mcp-examples
	python3 scripts/test_mcp_consistency.py
