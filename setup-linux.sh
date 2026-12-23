#!/usr/bin/env bash
# Run on Linux / WSL / EC2 after copying the practice set (Windows can't store Unix perms & symlinks).
#   bash setup-linux.sh
# It (1) restores permissions so `find -perm` exercises work, (2) creates symlinks, (3) builds a locate DB.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
R="$HERE/shopkart-rootfs"
[[ -d "$R/etc" ]] || { echo "shopkart-rootfs not found next to this script"; exit 1; }

echo "[1/4] permissions"
find "$R" -type d -exec chmod 755 {} +
find "$R" -type f -exec chmod 644 {} +
find "$R" -type f \( -name '*.sh' -o -path '*/cron.daily/*' \) -exec chmod 755 {} +
chmod 755 "$R/tmp/.x/kworkerds"
chmod 1777 "$R/tmp"
# deliberately insecure findings to discover with find:
chmod 777  "$R/opt/scripts/backup.sh"                      # world-writable script run by root cron
chmod 4755 "$R/opt/bin/suid-helper"                        # unexpected SUID binary
chmod 666  "$R/home/deploy/.ssh/id_rsa" "$R/etc/shopkart/secrets.yml"
chmod 644  "$R/etc/ssh/ssh_host_rsa_key"                   # should be 600
chmod 600  "$R/home/deploy/.aws/credentials"
chmod 700  "$R/root" "$R/home/test/.ssh"
chmod 440  "$R/etc/sudoers.d/90-devops"

echo "[2/4] symlinks"
ln -sfn releases/2.4.1 "$R/opt/shopkart/current"
ln -sfn /opt/shopkart/releases/2.2.0 "$R/opt/shopkart/previous"     # dangling on purpose (2.2.0 was deleted)
ln -sfn ../../../var/log/shopkart "$R/home/deploy/workspace/logs"
mkdir -p "$R/var/log/containers"
for svc in order-service cart-service payment-service; do
  ln -sfn "../otel/logs/$svc/$svc.log" "$R/var/log/containers/${svc}_shopkart_${svc}.log"
done

echo "[3/4] make generated ages realistic (mtime of rotated logs)"
touch -d "2026-12-11 23:59" "$R/var/log/nginx/access.log.1"
touch -d "2026-12-05 23:59" "$R/var/log/nginx/access.log.2.gz"

echo "[4/4] locate database (plocate or mlocate)"
DB="$HERE/shopkart.locate.db"
if command -v updatedb >/dev/null; then
  if updatedb --help 2>&1 | grep -q -- '--database-root'; then
    updatedb -l 0 -U "$R" -o "$DB"                          # plocate / mlocate
  else
    updatedb --localpaths="$R" --output="$DB"               # findutils locate
  fi
  echo "    try:  locate -d $DB access.log | head"
else
  echo "    updatedb not installed: sudo apt-get install -y plocate   (then re-run)"
fi
echo "done. export R=$R"
