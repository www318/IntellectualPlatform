.PHONY: run infra-up infra-down doctor contracts check proto c ctest cpp cpptest rust java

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
