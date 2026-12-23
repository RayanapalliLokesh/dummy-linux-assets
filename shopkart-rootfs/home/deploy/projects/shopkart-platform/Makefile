.PHONY: build test up down lint tf-validate
build:
	docker buildx bake -f docker/docker-bake.hcl --load --set *.platform=linux/amd64
test:
	cd apps/order-service && mvn -B verify
	cd apps/payment-service && go test ./...
	cd apps/recommender && pytest -q
up:
	docker compose -f docker/docker-compose.yml up -d --build
down:
	docker compose -f docker/docker-compose.yml down -v
lint:
	pre-commit run --all-files
tf-validate:
	cd terraform/envs/prod && terraform init -backend=false && terraform validate
