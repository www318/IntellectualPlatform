.PHONY: run infra-up infra-down doctor contracts check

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
