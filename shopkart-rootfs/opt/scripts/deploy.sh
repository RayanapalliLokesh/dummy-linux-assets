#!/usr/bin/env bash
# Release on the VM: deploy.sh <version>
set -euo pipefail
VERSION="${1:?usage: deploy.sh <version>}"
REL=/opt/shopkart/releases/$VERSION
ARTIFACT="s3://shopkart-artifacts-123456789012/order-service/order-service-${VERSION}.jar"

mkdir -p "$REL"
aws s3 cp "$ARTIFACT" "$REL/app.jar"
expected="$(aws s3 cp "${ARTIFACT}.sha256" - | cut -d' ' -f1)"
actual="$(sha256sum "$REL/app.jar" | cut -d' ' -f1)"
[[ "$expected" == "$actual" ]] || { echo "checksum mismatch"; exit 1; }
PREV="$(readlink -f /opt/shopkart/current || true)"
ln -sfn "$REL" /opt/shopkart/current
sudo systemctl restart shopkart-order
for i in {1..30}; do
  if curl -fs localhost:8080/actuator/health/readiness >/dev/null; then echo "v$VERSION is healthy"; exit 0; fi
  sleep 2
done
echo "health check failed - rolling back to $PREV"
[[ -n "$PREV" ]] && ln -sfn "$PREV" /opt/shopkart/current && sudo systemctl restart shopkart-order
exit 1
