#!/usr/bin/env bash
# Called every 5 minutes by ec2-user's crontab. Restarts the service after 3 consecutive failures.
STATE=/var/tmp/healthcheck.fails
URL="http://127.0.0.1:8080/actuator/health"
if curl -fsS --max-time 5 "$URL" | grep -q '"status":"UP"'; then
  echo 0 > "$STATE"
  exit 0
fi
fails=$(( $(cat "$STATE" 2>/dev/null || echo 0) + 1 ))
echo "$fails" > "$STATE"
logger -t healthcheck "order-service unhealthy (consecutive=$fails)"
if (( fails >= 3 )); then
  logger -t healthcheck "restarting shopkart-order"
  sudo systemctl restart shopkart-order && echo 0 > "$STATE"
fi
