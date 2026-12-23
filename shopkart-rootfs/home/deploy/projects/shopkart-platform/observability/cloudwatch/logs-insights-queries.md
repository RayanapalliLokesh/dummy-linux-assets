# CloudWatch Logs Insights queries (try them on /srv/observability/snapshots/cloudwatch-logs-export.ndjson after uploading)

## 5xx per 5 minutes
fields @timestamp, status, path
| filter status >= 500
| stats count(*) as errors by bin(5m)

## p99 latency per path
stats pct(latency_ms, 99) as p99, avg(latency_ms) as avg, count(*) as n by path | sort p99 desc

## top users hitting errors
filter level = "ERROR" | stats count(*) as c by userId | sort c desc | limit 10

## Spring stack traces (log group /shopkart/order-service)
fields @timestamp, @message
| filter @message like /Exception/
| parse @message /(?<exception>[a-zA-Z.]+Exception)/
| stats count(*) by exception

## nginx access log parsing
parse @message '* - * [*] "* * *" * * "*" "*" rt=*' as ip, user, ts, method, path, proto, status, bytes, ref, ua, rt
| filter status like /5\d\d/ | stats count(*) by path, status | sort count(*) desc

## SSH brute force (log group /shopkart/os/auth)
filter @message like /Failed password/
| parse @message /from (?<ip>\d+\.\d+\.\d+\.\d+)/
| stats count(*) as attempts by ip | sort attempts desc
