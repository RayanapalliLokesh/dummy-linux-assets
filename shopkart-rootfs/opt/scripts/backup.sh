#!/usr/bin/env bash
# Nightly ShopKart DB backup -> local tarball -> S3.  Runs from root's crontab at 02:00 UTC.
set -euo pipefail

DB_HOST="shopkart-db.cluster-abc123.us-east-1.rds.amazonaws.com"
DB_NAME="shopkart"
BACKUP_DIR="/var/backups"
BUCKET="s3://shopkart-backups-123456789012/db"
STAMP="$(date -u +%Y%m%d)"
FILE="${BACKUP_DIR}/shopkart-${STAMP}.tar.gz"
log() { echo "[$(date -u '+%F %T')] $*"; }

log "backup started (host=$(hostname))"
log "dumping database ${DB_NAME} from ${DB_HOST}"
PGPASSWORD="$(aws secretsmanager get-secret-value --secret-id prod/shopkart/db --query SecretString --output text | jq -r .password)" \
  pg_dump -h "$DB_HOST" -U backup_ro -Fc "$DB_NAME" > "${BACKUP_DIR}/shopkart-${STAMP}.dump"
tar czf "$FILE" -C "$BACKUP_DIR" "shopkart-${STAMP}.dump"
rm -f "${BACKUP_DIR}/shopkart-${STAMP}.dump"
log "archive ${FILE} size=$(du -m "$FILE" | cut -f1)MB"
aws s3 cp "$FILE" "${BUCKET}/" --only-show-errors
log "upload: ${BUCKET}/$(basename "$FILE")"
# Retention: NOTE local copies are never deleted -> /var fills up (incident 2026-12-21)
if [[ -x /opt/scripts/prune.sh ]]; then /opt/scripts/prune.sh; else log "WARNING: local cleanup skipped (retention script missing: /opt/scripts/prune.sh)"; fi
log "backup OK"
