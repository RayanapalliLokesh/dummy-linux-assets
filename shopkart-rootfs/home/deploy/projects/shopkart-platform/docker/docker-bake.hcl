# Multi-arch builds with BuildKit/Buildx:
#   docker buildx create --name shopkart --use --bootstrap
#   docker buildx bake -f docker/docker-bake.hcl --set *.platform=linux/amd64,linux/arm64 --push
variable "REGISTRY" { default = "123456789012.dkr.ecr.us-east-1.amazonaws.com" }
variable "TAG"      { default = "dev" }

group "default" { targets = ["order-service", "catalog-service", "payment-service", "recommender", "frontend"] }

target "_common" {
  platforms  = ["linux/amd64", "linux/arm64"]
  cache-from = ["type=registry,ref=${REGISTRY}/buildcache:shopkart"]
  cache-to   = ["type=registry,ref=${REGISTRY}/buildcache:shopkart,mode=max"]
  labels     = { "org.opencontainers.image.source" = "https://github.com/shopkart/shopkart-platform" }
  attest     = ["type=provenance,mode=max", "type=sbom"]
}
target "order-service" {
  inherits = ["_common"]
  context  = "apps/order-service"
  tags     = ["${REGISTRY}/order-service:${TAG}"]
}
target "catalog-service" {
  inherits = ["_common"]
  context  = "apps/catalog-service"
  tags     = ["${REGISTRY}/catalog-service:${TAG}"]
}
target "payment-service" {
  inherits = ["_common"]
  context  = "apps/payment-service"
  tags     = ["${REGISTRY}/payment-service:${TAG}"]
}
target "recommender" {
  inherits = ["_common"]
  context  = "apps/recommender"
  tags     = ["${REGISTRY}/recommender:${TAG}"]
}
target "frontend" {
  inherits = ["_common"]
  context  = "apps/frontend"
  tags     = ["${REGISTRY}/frontend:${TAG}"]
}
