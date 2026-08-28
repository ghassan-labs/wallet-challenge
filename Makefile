.PHONY: up down logs ps test test-down migrate seed-support

up:
	docker compose up --build

down:
	docker compose down

logs:
	docker compose logs -f api

ps:
	docker compose ps

# Run the whole test suite in Docker against throwaway Postgres/Redis.
test:
	docker compose -f docker-compose.test.yml run --build --rm tests; \
	status=$$?; \
	docker compose -f docker-compose.test.yml down -v --remove-orphans; \
	exit $$status

migrate:
	docker compose exec api python -m scripts.migrate

# Promote a registered user to the support role:
#   make seed-support HANDLE=alice
seed-support:
	docker compose exec api python -m scripts.grant_support --handle $(HANDLE)
