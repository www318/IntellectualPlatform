.PHONY: run infra-up infra-down

run:
	uvicorn services.api.main:app --reload --host 0.0.0.0 --port 8000

infra-up:
	docker compose -f deployments/compose/compose.yaml up -d

infra-down:
	docker compose -f deployments/compose/compose.yaml down
