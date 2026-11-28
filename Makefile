.PHONY: run infra-up infra-down doctor contracts check proto c ctest cpp cpptest rust java \
        build-mcp-examples test-mcp-examples mcp-examples-python mcp-examples-typescript \
        mcp-examples-go mcp-examples-rust mcp-examples-java mcp-examples-c mcp-examples-cpp

run:
	uvicorn services.api.main:app --reload --host 0.0.0.0 --port 8000

infra-up:
	docker compose --profile core -f deployments/compose/compose.yaml up -d

infra-down:
	docker compose -f deployments/compose/compose.yaml down

doctor:
	./scripts/doctor.sh

contracts:
	python3 scripts/validate_contracts.py

check: contracts
	python3 -m compileall -q services
	cd services/gateway && go test ./...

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

java:
	./scripts/sync_migrations.sh
	cd services/identity-java && mvn test

# ------------------------------------------------------------------
# IPX Multi-Language MCP SDK (WP11.5 / WP11.6)
# ------------------------------------------------------------------

# Build every reference MCP server that needs a compilation step.
# Python and TypeScript run straight from source and are not built here.
build-mcp-examples: mcp-examples-go mcp-examples-rust mcp-examples-java mcp-examples-c mcp-examples-cpp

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
