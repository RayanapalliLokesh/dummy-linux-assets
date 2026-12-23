#!/usr/bin/env python3
"""
gen_distributed.py - "a day in the life" of the ShopKart microservices platform on EKS (2026-12-14 UTC).

Every user request is one distributed trace that flows through
  api-gateway -> order-service -> cart-service / inventory-service / fraud-service / payment-service
              -> SNS order-events -> SQS -> notification-service, shipping-worker
  api-gateway -> catalog-service (Redis, Postgres, OpenSearch), auth-service (DynamoDB)

It writes (inside shopkart-rootfs/, i.e. "/"):
  /var/log/otel/traces/traces-2026-12-14.ndjson     one OTel span per line (exported by the collector "file" exporter)
  /var/log/otel/logs/<service>/<service>.log         service logs in each stack's native format, all carrying trace ids
  /var/log/otel/logs/api-gateway/access.log          Envoy-style JSON access log (response_flags UT/UC/RL/...)
  /var/lib/prometheus/backfill/shopkart-2026-12-14.om OpenMetrics file -> `promtool tsdb create-blocks-from openmetrics`
  /srv/observability/metrics/*.csv                   RED + infra + business metrics, one row per minute
  /var/log/alertmanager/alerts-2026-12-14.json       alerts that fired that day
  /srv/aws/sqs/*-dlq-messages.json                   messages that landed in dead-letter queues
and the answer key (outside the rootfs):
  answers/distributed-ground-truth.csv               outcome + scenario + root cause for every trace
"""
import csv
import datetime as dt
import json
import random
import uuid
from collections import defaultdict

R = random.Random(1214)
DAY = dt.datetime(2026, 12, 14)
EPOCH = dt.datetime(1970, 1, 1)
SAMPLING = 20          # traces are a 5% head-based sample; metrics represent 100% of traffic
FS = "shopkart-rootfs"


def T(h, m, s=0):
    return DAY.replace(hour=h, minute=m, second=s)


WIN = {
    "db_pool_exhausted": (T(2, 10), T(2, 40)),
    "dns_failure": (T(7, 42), T(7, 46)),
    "order_heap_leak": (T(8, 30), T(9, 12, 33)),
    "order_oom": (T(9, 12, 29), T(9, 12, 34)),
    "provider_latency": (T(11, 0), T(11, 20)),
    "fraud_slow": (T(13, 5), T(13, 25)),
    "rate_limit": (T(14, 0), T(14, 10)),
    "ses_throttle": (T(15, 0), T(16, 0)),
    "shipping_lag": (T(17, 0), T(17, 40)),
    "redis_down": (T(18, 30), T(18, 45)),
    "inventory_bad_deploy": (T(20, 0), T(20, 15)),
    "carrier_cert_expired": (T(21, 0), T(23, 59, 59)),
    "dynamodb_throttle": (T(22, 0), T(22, 10)),
}
OOM_AT = T(9, 12, 33)
NOISY_IP = "203.0.113.77"
HOUR_W = [2, 1, 1, 1, 1, 2, 3, 5, 7, 8, 9, 9, 10, 9, 9, 9, 9, 10, 12, 13, 12, 9, 6, 4]
RDS = "shopkart-db.cluster-abc123.us-east-1.rds.amazonaws.com"
REDIS = "shopkart-redis.abc123.ng.0001.use1.cache.amazonaws.com"

SERVICES = {
    # name: (style, version, language)
    "api-gateway": ("envoy", "1.32.1", "c++"),
    "order-service": ("spring", "2.4.1", "java"),
    "cart-service": ("spring", "2.3.7", "java"),
    "inventory-service": ("spring", "3.1.4", "java"),
    "auth-service": ("spring", "1.9.2", "java"),
    "fraud-service": ("python", "2026.12.1", "python"),
    "payment-service": ("logfmt", "1.8.3", "go"),
    "shipping-worker": ("logfmt", "0.9.12", "go"),
    "catalog-service": ("pino", "4.2.0", "nodejs"),
    "notification-service": ("pino", "1.4.5", "nodejs"),
}
LOGGER = {"order-service": "c.s.order.service.OrderService", "cart-service": "c.s.cart.service.CartService",
          "inventory-service": "c.s.inventory.service.ReservationService", "auth-service": "c.s.auth.service.LoginService"}


def hexid(n):
    return "".join(R.choice("0123456789abcdef") for _ in range(n))


PODS = {}
for _s in SERVICES:
    rs = hexid(9)
    PODS[_s] = [f"{_s}-{rs}-{hexid(5)}" for _ in range(3)]
PODS["order-service"][0] = "order-service-7c9d8f6b5-x8k2p"   # the pod that gets OOMKilled
INV_BAD_POD = PODS["inventory-service"][1]
USERS = [f"user{n:05d}" for n in range(1, 4001)]
CLIENTS = [f"203.0.113.{i}" for i in range(1, 255) if i not in (66, 77)] + [f"192.0.2.{i}" for i in range(1, 255)]
UAS = ["ShopKart-iOS/5.12.0 (iPhone15,2; iOS 18.1)", "ShopKart-Android/5.12.1 (Pixel 8; Android 15)",
       "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
       "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_7_1) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15"]


def ms(x):
    return dt.timedelta(milliseconds=x)


def ns(t):
    return (t - EPOCH) // dt.timedelta(microseconds=1) * 1000


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


def lat(base, sigma=0.45):
    return base * R.lognormvariate(0, sigma)


def inw(t, k):
    a, b = WIN[k]
    return a <= t <= b


LOGS = defaultdict(list)       # service -> [(t, text)]
ACCESS = []                    # gateway access log [(t, json)]
SPANS = []
TRUTH = []
DLQ = defaultdict(list)
SERVER_SAMPLES = defaultdict(list)   # (service, minute) -> [(dur_ms, is_error, code)]
BUSINESS = defaultdict(lambda: defaultdict(float))  # minute -> metric -> value


# ------------------------------------------------------------------ logging
def log(svc, t, level, msg, tr=None, sid="", stack=None, **kv):
    style = SERVICES[svc][0]
    tid = tr.tid if tr else ""
    pod = tr.pod(svc) if tr else R.choice(PODS[svc])
    kvs = " ".join(f"{k}={v}" for k, v in kv.items())
    if style == "spring":
        th = f"nio-8080-exec-{R.randint(1, 200)}"
        line = (f"{iso(t)} {level:>5} 1 --- [{svc}] [{th:>18}] [{tid}-{sid}] {LOGGER[svc]:<42} : {msg}"
                + (f" {kvs}" if kvs else ""))
        if stack:
            line += "\n" + "\n".join(stack)
    elif style == "logfmt":
        q = msg.replace('"', "'")
        line = f'time={iso(t)} level={level} pod={pod} msg="{q}"' + (f" {kvs}" if kvs else "") + f" trace_id={tid} span_id={sid}"
    elif style == "pino":
        rec = {"level": {"DEBUG": 20, "INFO": 30, "WARN": 40, "ERROR": 50}[level], "time": ns(t) // 1_000_000,
               "pid": 1, "hostname": pod, "service": svc, "trace_id": tid, "span_id": sid, "msg": msg}
        rec.update(kv)
        line = json.dumps(rec, separators=(",", ":"))
    else:  # python
        lvl = {"WARN": "WARNING"}.get(level, level)
        line = (f"{t:%Y-%m-%d %H:%M:%S},{t.microsecond // 1000:03d} {lvl} [{svc}] [{pod}] "
                f"[trace_id={tid} span_id={sid}] {msg}" + (f" {kvs}" if kvs else ""))
        if stack:
            line += "\n" + "\n".join(stack)
    LOGS[svc].append((t, line))


STACKS = {
    "hikari": ["java.sql.SQLTransientConnectionException: HikariPool-1 - Connection is not available, request timed out after 30000ms (total=20, active=20, idle=0, waiting=193)",
               "\tat com.zaxxer.hikari.pool.HikariPool.createTimeoutException(HikariPool.java:686)",
               "\tat com.zaxxer.hikari.pool.HikariPool.getConnection(HikariPool.java:179)",
               "\tat com.shopkart.order.repository.OrderRepository.findByIdempotencyKey(Unknown Source)",
               "\tat com.shopkart.order.service.OrderService.placeOrder(OrderService.java:71)",
               "Caused by: org.postgresql.util.PSQLException: FATAL: remaining connection slots are reserved for roles with the SUPERUSER attribute",
               "\t... 38 common frames omitted"],
    "redis": ["org.springframework.data.redis.RedisConnectionFailureException: Unable to connect to Redis",
              f"Caused by: io.lettuce.core.RedisConnectionException: Unable to connect to {REDIS}/10.0.4.21:6379",
              "Caused by: io.netty.channel.ConnectTimeoutException: connection timed out after 2000 ms: /10.0.4.21:6379",
              "\tat com.shopkart.cart.repository.CartRedisRepository.load(CartRedisRepository.java:44)",
              "\tat com.shopkart.cart.service.CartService.getCart(CartService.java:52)"],
    "npe": ['java.lang.NullPointerException: Cannot invoke "com.shopkart.inventory.model.Warehouse.getRegion()" because "sku.warehouse" is null',
            "\tat com.shopkart.inventory.service.ReservationService.pickWarehouse(ReservationService.java:118)",
            "\tat com.shopkart.inventory.service.ReservationService.reserve(ReservationService.java:64)",
            "\tat com.shopkart.inventory.web.ReservationController.create(ReservationController.java:31)"],
    "paytimeout": ["org.springframework.web.client.ResourceAccessException: I/O error on POST request for \"http://payment-service.shopkart.svc.cluster.local:8080/api/v1/charge\": Read timed out",
                   "\tat com.shopkart.order.client.PaymentClient.charge(PaymentClient.java:47)",
                   "\tat com.shopkart.order.service.OrderService.placeOrder(OrderService.java:112)",
                   "Caused by: java.net.SocketTimeoutException: Read timed out"],
    "fraudpy": ["Traceback (most recent call last):",
                '  File "/app/fraud/api.py", line 61, in score',
                "    proba = model.predict_proba(features)[0][1]",
                '  File "/app/fraud/model.py", line 140, in predict_proba',
                "    return self._booster.inplace_predict(x)",
                "fraud.model.ModelLatencyWarning: inference took 2871ms (budget 300ms) - feature store cache cold after deploy"],
}


# ------------------------------------------------------------------ trace model
class Trace:
    def __init__(self, kind, t0, user, ip):
        self.tid = hexid(32)
        self.kind, self.t0, self.user, self.ip = kind, t0, user, ip
        self.spans, self.pods = [], {}
        self.order_id = ""

    def pod(self, svc):
        if svc not in self.pods:
            if svc == "order-service" and inw(self.t0, "order_oom"):
                self.pods[svc] = PODS[svc][0]
            elif svc == "inventory-service" and inw(self.t0, "inventory_bad_deploy"):
                self.pods[svc] = INV_BAD_POD if R.random() < 0.7 else PODS[svc][0]
            else:
                self.pods[svc] = R.choice(PODS[svc])
        return self.pods[svc]

    def span(self, svc, name, kind, start, end, parent, sid=None, err=None, attrs=None, exc=None, code=None):
        sid = sid or hexid(16)
        a = dict(attrs or {})
        if code is not None:
            a["http.response.status_code"] = code
        sp = {"traceId": self.tid, "spanId": sid, "parentSpanId": parent or "", "name": name, "kind": kind,
              "service": svc, "serviceVersion": SERVICES[svc][1] if svc in SERVICES else "",
              "pod": self.pod(svc) if svc in SERVICES else "",
              "startTimeUnixNano": ns(start), "endTimeUnixNano": ns(end),
              "durationMs": round((end - start).total_seconds() * 1000, 3),
              "status": {"code": "ERROR", "message": err} if err else {"code": "UNSET" if kind != "SERVER" else "OK"},
              "attributes": a}
        if exc:
            sp["events"] = [{"name": "exception", "timeUnixNano": ns(end),
                             "attributes": {"exception.type": exc[0], "exception.message": exc[1]}}]
        self.spans.append(sp)
        if kind in ("SERVER", "CONSUMER") and svc in SERVICES:
            SERVER_SAMPLES[(svc, start.replace(second=0, microsecond=0))].append(
                ((end - start).total_seconds() * 1000, bool(err) or (code or 0) >= 500, code or 0))
        return sid

    def leaf(self, svc, name, kind, start, dur, parent, err=None, attrs=None, exc=None, code=None):
        end = start + ms(dur)
        self.span(svc, name, kind, start, end, parent, err=err, attrs=attrs, exc=exc, code=code)
        return end

    def call(self, caller, parent, callee, method, route, start, handler, timeout_ms):
        """caller CLIENT span + callee SERVER span. handler(start, server_sid) -> (end, code, err, exc)."""
        cid, sid = hexid(16), hexid(16)
        s_start = start + ms(R.uniform(0.3, 1.5))
        s_end, code, err, exc = handler(s_start, sid)
        self.span(callee, f"{method} {route}", "SERVER", s_start, s_end, cid, sid=sid, err=err, exc=exc, code=code,
                  attrs={"http.request.method": method, "http.route": route, "url.scheme": "http",
                         "k8s.namespace.name": "shopkart"})
        back = s_end + ms(R.uniform(0.3, 1.5))
        deadline = start + ms(timeout_ms)
        url = f"http://{callee}.shopkart.svc.cluster.local:8080{route}"
        if back > deadline:
            self.span(caller, method, "CLIENT", start, deadline, parent, sid=cid,
                      err=f"Read timed out after {timeout_ms}ms",
                      exc=("java.net.SocketTimeoutException" if SERVICES[caller][2] == "java" else "TimeoutError", "Read timed out"),
                      attrs={"server.address": callee, "server.port": 8080, "url.full": url, "http.request.method": method})
            return deadline, None, True
        self.span(caller, method, "CLIENT", start, back, parent, sid=cid, code=code,
                  err=f"HTTP {code}" if code >= 400 else None,
                  attrs={"server.address": callee, "server.port": 8080, "url.full": url, "http.request.method": method})
        return back, code, False


def db(stmt, system="postgresql", table="orders"):
    return {"db.system": system, "db.namespace": "shopkart", "db.query.text": stmt, "db.collection.name": table,
            "server.address": RDS, "server.port": 5432}


def redis(op, key):
    return {"db.system": "redis", "db.operation.name": op, "db.query.text": f"{op} {key}", "server.address": REDIS, "server.port": 6379}


def ddb(op, table):
    return {"rpc.system": "aws-api", "rpc.service": "DynamoDB", "rpc.method": op, "aws.dynamodb.table_names": [table],
            "cloud.region": "us-east-1"}


def ext(host, path):
    return {"server.address": host, "server.port": 443, "url.full": f"https://{host}{path}", "http.request.method": "POST",
            "peer.service": host.split(".")[1] if "." in host else host}


def gateway(tr, method, path, route, upstream, start, end, code, flags="-", child_sid=None, upstream_ms=None, extra=None):
    """Root SERVER span at the edge + Envoy-style access log line."""
    gw_sid = child_sid
    tr.span("api-gateway", f"{method} {route}", "SERVER", start, end, None, sid=gw_sid,
            err=f"HTTP {code}" if code >= 500 else None, code=code,
            attrs={"http.request.method": method, "http.route": route, "url.path": path, "client.address": tr.ip,
                   "user_agent.original": tr.ua, "envoy.response_flags": flags, "upstream.cluster": upstream,
                   **(extra or {})})
    ACCESS.append((start, json.dumps({
        "start_time": iso(start), "method": method, "path": path, "protocol": "HTTP/2", "response_code": code,
        "response_flags": flags, "bytes_received": R.randint(0, 900) if method != "GET" else 0,
        "bytes_sent": R.randint(150, 9000) if code < 400 else R.choice([57, 91, 132]),
        "duration": int((end - start).total_seconds() * 1000),
        "upstream_service_time": str(upstream_ms) if upstream_ms is not None else "-",
        "x_forwarded_for": tr.ip, "user_agent": tr.ua, "request_id": str(uuid.UUID(int=R.getrandbits(128))),
        "authority": "api.shop.example.com", "upstream_cluster": upstream,
        "upstream_host": f"10.0.{R.randint(20, 40)}.{R.randint(2, 250)}:8080" if upstream != "-" else "-",
        "trace_id": tr.tid}, separators=(",", ":"))))


def truth(tr, start, end, code, outcome, fclass, scenario, root):
    TRUTH.append([tr.tid, tr.kind, iso(start), int((end - start).total_seconds() * 1000), tr.user, tr.order_id,
                  code, outcome, fclass, scenario, root, len(tr.spans)])
    SPANS.extend(tr.spans)


# ------------------------------------------------------------------ flows
def pick_checkout(t):
    if inw(t, "db_pool_exhausted") and R.random() < 0.85:
        return "DB_POOL_EXHAUSTED"
    if inw(t, "dns_failure") and R.random() < 0.9:
        return "PAYMENT_DNS_FAILURE"
    if inw(t, "provider_latency"):
        return R.choices(["PAYMENT_TIMEOUT_BUT_CHARGED", "PAYMENT_RETRY_OK", "PAYMENT_PROVIDER_5XX", "OK"], [30, 30, 15, 25])[0]
    if inw(t, "fraud_slow") and R.random() < 0.7:
        return "FRAUD_TIMEOUT_FAIL_OPEN"
    if inw(t, "ses_throttle") and R.random() < 0.6:
        return "NOTIFICATION_SES_THROTTLED"
    if inw(t, "shipping_lag") and R.random() < 0.8:
        return "SHIPPING_CONSUMER_LAG"
    if inw(t, "redis_down"):
        return "CART_REDIS_DOWN"
    if inw(t, "inventory_bad_deploy") and R.random() < 0.7:
        return "INVENTORY_NPE_BAD_DEPLOY"
    if inw(t, "carrier_cert_expired"):
        return "SHIPPING_CARRIER_TLS_EXPIRED"
    return R.choices(["OK", "PAYMENT_DECLINED", "OUT_OF_STOCK", "FRAUD_REJECTED", "PAYMENT_RETRY_OK", "DUPLICATE_ORDER",
                      "NOTIFICATION_SES_THROTTLED", "PAYMENT_TIMEOUT_BUT_CHARGED", "FRAUD_TIMEOUT_FAIL_OPEN",
                      "PAYMENT_PROVIDER_5XX", "SHIPPING_CONSUMER_LAG"],
                     [80, 5, 3, 1.5, 3, 1.5, 0.5, 0.3, 0.7, 0.5, 1])[0]


def checkout(t0, sc):
    tr = Trace("checkout", t0, R.choice(USERS), R.choice(CLIENTS))
    tr.ua = R.choice(UAS)
    tr.order_id = f"ORD-{R.randint(10 ** 6, 10 ** 7 - 1)}"
    amount = R.randint(500, 90000)
    gw_sid, o_sid = hexid(16), hexid(16)
    o_start = t0 + ms(R.uniform(0.5, 2.5))
    cur = o_start + ms(R.uniform(0.2, 1))
    ikey = str(uuid.UUID(int=R.getrandbits(128)))
    O = "order-service"

    def finish(end, code, outcome, fclass, root, err=None, exc=None, gw_code=None, flags="-", gw_end=None, lost=False):
        if lost:   # pod died: everything buffered in its BatchSpanProcessor is gone -> broken trace
            tr.spans = [s for s in tr.spans if s["service"] != O]
        else:
            tr.span(O, "POST /api/v1/orders", "SERVER", o_start, end, gw_sid, sid=o_sid, err=err, exc=exc, code=code,
                    attrs={"http.request.method": "POST", "http.route": "/api/v1/orders", "enduser.id": tr.user,
                           "app.order.id": tr.order_id, "app.order.amount_cents": amount, "app.idempotency_key": ikey})
        ge = gw_end or end + ms(R.uniform(0.3, 1))
        gc = gw_code or code
        gateway(tr, "POST", "/api/v1/orders", "/api/v1/orders", "order-service", t0, ge, gc, flags,
                child_sid=gw_sid, upstream_ms=None if flags != "-" else int((end - o_start).total_seconds() * 1000))
        return ge, gc

    def release(at, why):
        def h(s, sid):
            e = tr.leaf("inventory-service", "DELETE shopkart.reservations", "CLIENT", s + ms(0.3), lat(2.5), sid,
                        attrs=db("DELETE FROM reservations WHERE order_id = ?", table="reservations"))
            log("inventory-service", e, "INFO", f"Reservation released orderId={tr.order_id} reason={why}", tr, sid)
            return e + ms(0.5), 204, None, None
        e, _, _ = tr.call(O, o_sid, "inventory-service", "DELETE", "/internal/reservations/{orderId}", at, h, 2000)
        log(O, e, "INFO", f"Compensation: inventory released orderId={tr.order_id} reason={why}", tr, o_sid)
        return e

    # 1. idempotency lookup (needs a DB connection)
    if sc == "DB_POOL_EXHAUSTED":
        cur = tr.leaf(O, "HikariPool.getConnection", "INTERNAL", cur, 30000 + R.uniform(0, 40), o_sid,
                      err="Connection is not available, request timed out after 30000ms",
                      exc=("java.sql.SQLTransientConnectionException", "HikariPool-1 - Connection is not available, request timed out after 30000ms"))
        log(O, cur, "ERROR", f"Failed to place order orderId={tr.order_id} userId={tr.user}", tr, o_sid, stack=STACKS["hikari"])
        ge, gc = finish(cur, 503, "FAILED", "infrastructure", "RDS shopkart-db connection slots exhausted (order-service Hikari pool timeout)",
                        err="HTTP 503", gw_code=504, flags="UT", gw_end=t0 + ms(15000))
        return truth(tr, t0, ge, gc, "FAILED", "infrastructure", sc, "rds/order-service: DB connections exhausted")
    cur = tr.leaf(O, "SELECT shopkart.orders", "CLIENT", cur, lat(1.8), o_sid,
                  attrs=db("SELECT id, status FROM orders WHERE idempotency_key = ?"))
    if sc == "DUPLICATE_ORDER":
        log(O, cur, "WARN", f"Duplicate submission, returning existing order idempotencyKey={ikey} orderId={tr.order_id}", tr, o_sid)
        ge, gc = finish(cur + ms(1), 409, "FAILED", "client", "duplicate submission (idempotency key reused)")
        return truth(tr, t0, ge, gc, "FAILED", "client", sc, "client retried a completed checkout")

    # 2. cart
    def cart_h(s, sid):
        c = s + ms(0.4)
        if sc == "CART_REDIS_DOWN":
            d = 2000 if R.random() < 0.5 else R.uniform(0.5, 3)
            e = tr.leaf("cart-service", "HGETALL", "CLIENT", c, d, sid, attrs=redis("HGETALL", f"cart:{tr.user}"),
                        err=f"Unable to connect to {REDIS}:6379",
                        exc=("io.lettuce.core.RedisConnectionException", f"Unable to connect to {REDIS}/10.0.4.21:6379"))
            log("cart-service", e, "ERROR", f"Cannot load cart userId={tr.user}", tr, sid, stack=STACKS["redis"])
            return e + ms(1), 503, "RedisConnectionFailureException", ("org.springframework.data.redis.RedisConnectionFailureException", "Unable to connect to Redis")
        e = tr.leaf("cart-service", "HGETALL", "CLIENT", c, lat(0.7), sid, attrs=redis("HGETALL", f"cart:{tr.user}"))
        log("cart-service", e, "INFO", f"Cart loaded userId={tr.user} items={R.randint(1, 6)}", tr, sid)
        return e + ms(lat(1.5)), 200, None, None
    cur, code, _ = tr.call(O, o_sid, "cart-service", "GET", "/internal/carts/{userId}", cur, cart_h, 3000)
    if code != 200:
        log(O, cur, "ERROR", f"Cart unavailable for userId={tr.user}, aborting checkout orderId={tr.order_id}", tr, o_sid)
        ge, gc = finish(cur + ms(1), 503, "FAILED", "dependency", "cart-service -> ElastiCache Redis unreachable", err="HTTP 503")
        return truth(tr, t0, ge, gc, "FAILED", "dependency", sc, "elasticache redis down -> cart-service 503")

    # 3. inventory reservation
    def inv_h(s, sid):
        c = tr.leaf("inventory-service", "SELECT shopkart.inventory", "CLIENT", s + ms(0.3), lat(2), sid,
                    attrs=db("SELECT sku, available, warehouse_id FROM inventory WHERE sku IN (?)", table="inventory"))
        bad = sc == "INVENTORY_NPE_BAD_DEPLOY" and tr.pods.get("inventory-service") == INV_BAD_POD
        if sc == "INVENTORY_NPE_BAD_DEPLOY" and not bad:
            tr.pods["inventory-service"] = INV_BAD_POD
            bad = True
        if bad:
            log("inventory-service", c, "ERROR", f"Unhandled exception POST /internal/reservations orderId={tr.order_id} version=3.2.0", tr, sid, stack=STACKS["npe"])
            return c + ms(1), 500, "NullPointerException", ("java.lang.NullPointerException", STACKS["npe"][0].split(": ", 1)[1])
        if sc == "OUT_OF_STOCK":
            log("inventory-service", c, "WARN", f"Insufficient stock orderId={tr.order_id} sku=SKU-{R.randint(1, 200):05d} requested=2 available=0", tr, sid)
            return c + ms(0.5), 409, None, None
        c = tr.leaf("inventory-service", "UPDATE shopkart.inventory", "CLIENT", c, lat(3), sid,
                    attrs=db("UPDATE inventory SET reserved = reserved + ? WHERE sku = ? AND available - reserved >= ?", table="inventory"))
        c = tr.leaf("inventory-service", "INSERT shopkart.reservations", "CLIENT", c, lat(2), sid,
                    attrs=db("INSERT INTO reservations (order_id, sku, qty, expires_at) VALUES (?, ?, ?, now() + interval '15 minutes')", table="reservations"))
        log("inventory-service", c, "INFO", f"Reserved stock orderId={tr.order_id} lines={R.randint(1, 4)}", tr, sid)
        return c + ms(0.5), 201, None, None
    cur, code, _ = tr.call(O, o_sid, "inventory-service", "POST", "/internal/reservations", cur, inv_h, 2000)
    if code == 409:
        log(O, cur, "WARN", f"Checkout rejected: out of stock orderId={tr.order_id}", tr, o_sid)
        ge, gc = finish(cur + ms(1), 409, "FAILED", "business", "out of stock")
        return truth(tr, t0, ge, gc, "FAILED", "business", sc, "inventory: insufficient stock")
    if code != 201:
        log(O, cur, "ERROR", f"Inventory reservation failed status={code} orderId={tr.order_id}", tr, o_sid)
        ge, gc = finish(cur + ms(1), 500, "FAILED", "application", "inventory-service 3.2.0 NullPointerException", err="HTTP 500")
        return truth(tr, t0, ge, gc, "FAILED", "application", sc, f"inventory-service bad deploy v3.2.0 on pod {INV_BAD_POD}")

    # 4. fraud
    degraded_root = None

    def fraud_h(s, sid):
        c = tr.leaf("fraud-service", "DynamoDB.GetItem", "CLIENT", s + ms(0.5), lat(4), sid, attrs=ddb("GetItem", "user-risk-profiles"))
        slow = sc == "FRAUD_TIMEOUT_FAIL_OPEN"
        d = R.uniform(1500, 4200) if slow else lat(28)
        c = tr.leaf("fraud-service", "model.predict_proba", "INTERNAL", c, d, sid, attrs={"ml.model.name": "xgb-fraud", "ml.model.version": "2026.12.1"})
        decision = "REJECT" if sc == "FRAUD_REJECTED" else "APPROVE"
        if slow:
            log("fraud-service", c, "WARN", f"slow inference {int(d)}ms user={tr.user}", tr, sid, stack=STACKS["fraudpy"])
        log("fraud-service", c, "INFO", f"scored order={tr.order_id} score={R.uniform(0.85, 0.99) if decision == 'REJECT' else R.uniform(0.01, 0.3):.3f} decision={decision}", tr, sid)
        return c + ms(1), 200, None, None
    cur, code, to = tr.call(O, o_sid, "fraud-service", "POST", "/v1/score", cur, fraud_h, 800)
    if to:
        log(O, cur, "WARN", f"fraud-service timed out after 800ms; CircuitBreaker 'fraud' fallback=FAIL_OPEN, continuing orderId={tr.order_id}", tr, o_sid)
        degraded_root = "fraud-service slow inference -> fail-open (order accepted without fraud score)"
    elif sc == "FRAUD_REJECTED":
        cur = release(cur, "FRAUD_REJECTED")
        log(O, cur, "WARN", f"Order rejected by fraud check orderId={tr.order_id} userId={tr.user}", tr, o_sid)
        ge, gc = finish(cur + ms(1), 403, "FAILED", "business", "fraud rejected")
        return truth(tr, t0, ge, gc, "FAILED", "business", sc, "fraud-service decision=REJECT (inventory compensated)")

    # 5. payment
    charge_id = f"ch_{hexid(24)}"
    charged = [False]

    def pay_h(s, sid):
        P = "payment-service"
        c = tr.leaf(P, "SETNX", "CLIENT", s + ms(0.3), lat(0.6), sid, attrs=redis("SETNX", f"idem:{ikey}"))
        host = "api.stripe-sim.example"
        if sc == "PAYMENT_DNS_FAILURE":
            e = tr.leaf(P, "POST", "CLIENT", c, R.uniform(2, 6), sid, attrs=ext(host, "/v1/charges"),
                        err=f"dial tcp: lookup {host} on 172.20.0.10:53: no such host")
            log(P, e, "ERROR", "provider call failed", tr, sid, err=f'"dial tcp: lookup {host} on 172.20.0.10:53: no such host"', provider="stripe-sim")
            return e + ms(1), 502, "provider unreachable", None
        if sc == "PAYMENT_PROVIDER_5XX":
            for a in range(1, 4):
                c = tr.leaf(P, "POST", "CLIENT", c, lat(120), sid, attrs=ext(host, "/v1/charges"), code=503, err="HTTP 503")
                log(P, c, "WARN", "provider returned 503, retrying", tr, sid, attempt=f"{a}/3", backoff_ms=100 * 2 ** a)
                c += ms(100 * 2 ** a)
            log(P, c, "ERROR", "charge failed after retries", tr, sid, order_id=tr.order_id, attempts=3)
            return c, 502, "provider unavailable", None
        if sc == "PAYMENT_DECLINED":
            e = tr.leaf(P, "POST", "CLIENT", c, lat(280), sid, attrs=ext(host, "/v1/charges"), code=402, err="HTTP 402")
            log(P, e, "WARN", "charge declined", tr, sid, order_id=tr.order_id, decline_code=R.choice(["card_declined", "insufficient_funds", "expired_card"]), amount_cents=amount)
            return e + ms(1), 402, None, None
        if sc == "PAYMENT_RETRY_OK":
            c = tr.leaf(P, "POST", "CLIENT", c, 1200, sid, attrs=ext(host, "/v1/charges"), err="context deadline exceeded")
            log(P, c, "WARN", "provider timeout, retrying with same idempotency key", tr, sid, attempt="1/3", timeout_ms=1200)
            c += ms(200)
        d = R.uniform(3300, 5200) if sc == "PAYMENT_TIMEOUT_BUT_CHARGED" else (lat(900) if inw(s, "provider_latency") else lat(260))
        c = tr.leaf(P, "POST", "CLIENT", c, d, sid, attrs=ext(host, "/v1/charges"), code=200)
        c = tr.leaf(P, "INSERT shopkart.payments", "CLIENT", c, lat(2.5), sid, attrs=db("INSERT INTO payments (order_id, charge_id, amount_cents, status) VALUES (?, ?, ?, 'CAPTURED')", table="payments"))
        charged[0] = True
        log(P, c, "INFO", "charge processed", tr, sid, order_id=tr.order_id, charge_id=charge_id, amount_cents=amount, status=200,
            duration_ms=int((c - s).total_seconds() * 1000))
        return c + ms(0.5), 200, None, None
    cur, code, to = tr.call(O, o_sid, "payment-service", "POST", "/api/v1/charge", cur, pay_h, 3000)

    def reconcile():
        rt = cur + dt.timedelta(minutes=R.randint(15, 30))
        rsid = hexid(16)
        log("payment-service", rt, "WARN", "reconciler: captured charge has no matching order", tr, rsid, order_id=tr.order_id, charge_id=charge_id, amount_cents=amount)
        log("payment-service", rt + ms(400), "INFO", "reconciler: refund issued", tr, rsid, order_id=tr.order_id, charge_id=charge_id, refund_id=f"re_{hexid(24)}")
        BUSINESS[rt.replace(second=0, microsecond=0)]["refunds_orphan_charge"] += SAMPLING

    if to:
        log(O, cur, "ERROR", f"Payment call failed, marking order FAILED orderId={tr.order_id}", tr, o_sid, stack=STACKS["paytimeout"])
        cur = release(cur, "PAYMENT_TIMEOUT")
        ge, gc = finish(cur + ms(1), 504, "PARTIAL", "dependency", "payment timeout", err="HTTP 504")
        reconcile()
        return truth(tr, t0, ge, gc, "PARTIAL", "dependency", sc,
                     "payment provider latency > order-service 3s timeout: customer CHARGED but order FAILED (refunded by reconciler)")
    if code == 402:
        cur = release(cur, "PAYMENT_DECLINED")
        ge, gc = finish(cur + ms(1), 402, "FAILED", "business", "payment declined")
        BUSINESS[t0.replace(second=0, microsecond=0)]["payments_declined"] += SAMPLING
        return truth(tr, t0, ge, gc, "FAILED", "business", sc, "card declined (inventory compensated)")
    if code != 200:
        cur = release(cur, "PAYMENT_ERROR")
        log(O, cur, "ERROR", f"Payment service error status={code} orderId={tr.order_id}", tr, o_sid)
        ge, gc = finish(cur + ms(1), 502, "FAILED", "dependency", "payment error", err="HTTP 502")
        rc = "CoreDNS/NodeLocal DNS failure resolving payment provider" if sc == "PAYMENT_DNS_FAILURE" else "payment provider returning 503"
        return truth(tr, t0, ge, gc, "FAILED", "dependency", sc, rc)
    if sc == "PAYMENT_RETRY_OK":
        degraded_root = "payment provider timeout, succeeded on retry (high latency)"

    # 6. pod OOM-killed mid-flight
    if sc == "ORDER_POD_OOMKILLED":
        ge, gc = finish(OOM_AT, 0, "", "", "", lost=True, gw_code=503, flags="UC", gw_end=max(cur, OOM_AT) + ms(2))
        reconcile()
        return truth(tr, t0, ge, gc, "PARTIAL", "infrastructure", sc,
                     f"order-service pod {PODS[O][0]} OOMKilled after payment: customer CHARGED, no order row, order-service spans lost")

    # 7. persist + publish
    cur = tr.leaf(O, "INSERT shopkart.orders", "CLIENT", cur, lat(4), o_sid,
                  attrs=db("INSERT INTO orders (id, user_id, total_cents, status, idempotency_key) VALUES (?, ?, ?, 'PAID', ?)"))
    pub = hexid(16)
    pub_end = cur + ms(lat(14))
    tr.span(O, "order-events publish", "PRODUCER", cur, pub_end, o_sid, sid=pub,
            attrs={"messaging.system": "aws_sns", "messaging.destination.name": "order-events", "messaging.operation.type": "publish",
                   "messaging.message.id": str(uuid.UUID(int=R.getrandbits(128)))})
    cur = pub_end
    log(O, cur, "INFO", f"Order placed orderId={tr.order_id} userId={tr.user} amountCents={amount}", tr, o_sid)
    ge, gc = finish(cur + ms(1), 201, "", "", "")
    m = t0.replace(second=0, microsecond=0)
    BUSINESS[m]["orders_created"] += SAMPLING
    BUSINESS[m]["revenue_cents"] += amount * SAMPLING

    outcome, fclass, root, end = "SUCCESS", "", "", ge
    if degraded_root:
        outcome, fclass, root = "DEGRADED", "dependency", degraded_root

    # 8. async: notification
    N = "notification-service"
    nstart = pub_end + ms(R.uniform(40, 1500))
    if sc == "NOTIFICATION_SES_THROTTLED":
        for a in range(1, 4):
            nsid = hexid(16)
            e = tr.leaf(N, "SES.SendEmail", "CLIENT", nstart + ms(2), lat(40), nsid, attrs={"rpc.system": "aws-api", "rpc.service": "SES", "rpc.method": "SendEmail"},
                        err="Throttling: Maximum sending rate exceeded.")
            tr.span(N, "notification-queue process", "CONSUMER", nstart, e + ms(1), pub, sid=nsid, err="Throttling: Maximum sending rate exceeded.",
                    attrs={"messaging.system": "aws_sqs", "messaging.destination.name": "notification-queue", "messaging.sqs.receive_count": a})
            log(N, e, "ERROR", "failed to send order confirmation", tr, nsid, orderId=tr.order_id, attempt=a, error="Throttling: Maximum sending rate exceeded.")
            nstart = e + dt.timedelta(seconds=30)
        log(N, nstart, "ERROR", "message exceeded maxReceiveCount=3, moved to notification-dlq", tr, nsid, orderId=tr.order_id)
        DLQ["notification-dlq"].append({"MessageId": str(uuid.UUID(int=R.getrandbits(128))), "Attributes": {"ApproximateReceiveCount": "3", "SentTimestamp": str(ns(pub_end) // 1_000_000)},
                                        "MessageAttributes": {"traceparent": {"DataType": "String", "StringValue": f"00-{tr.tid}-{pub}-01"}},
                                        "Body": json.dumps({"type": "OrderPlaced", "orderId": tr.order_id, "userId": tr.user, "amountCents": amount})})
        outcome, fclass, root = "PARTIAL", "dependency", "SES throttling: order placed but confirmation email never sent (message in notification-dlq)"
    else:
        nsid = hexid(16)
        e = tr.leaf(N, "SES.SendEmail", "CLIENT", nstart + ms(2), lat(45), nsid, attrs={"rpc.system": "aws-api", "rpc.service": "SES", "rpc.method": "SendEmail"})
        tr.span(N, "notification-queue process", "CONSUMER", nstart, e + ms(1), pub, sid=nsid,
                attrs={"messaging.system": "aws_sqs", "messaging.destination.name": "notification-queue", "messaging.sqs.receive_count": 1})
        log(N, e, "INFO", "order confirmation sent", tr, nsid, orderId=tr.order_id, template="order-confirmation-v3")

    # 9. async: shipping
    S = "shipping-worker"
    delay = R.uniform(20, 45) * 60000 if sc == "SHIPPING_CONSUMER_LAG" else R.uniform(80, 3000)
    sstart = pub_end + ms(delay)
    if sc == "SHIPPING_CARRIER_TLS_EXPIRED":
        for a in range(1, 4):
            ssid = hexid(16)
            e = tr.leaf(S, "DynamoDB.GetItem", "CLIENT", sstart + ms(1), lat(4), ssid, attrs=ddb("GetItem", "shipments"))
            e = tr.leaf(S, "POST", "CLIENT", e, lat(30), ssid, attrs=ext("api.carrier-sim.example", "/v2/labels"),
                        err="tls: failed to verify certificate: x509: certificate has expired or is not yet valid: current time "
                            f"{sstart:%Y-%m-%dT%H:%M:%SZ} is after 2026-12-14T21:00:00Z")
            tr.span(S, "shipping-queue process", "CONSUMER", sstart, e + ms(1), pub, sid=ssid, err="x509: certificate has expired",
                    attrs={"messaging.system": "aws_sqs", "messaging.destination.name": "shipping-queue", "messaging.sqs.receive_count": a})
            log(S, e, "ERROR", "create label failed", tr, ssid, order_id=tr.order_id, carrier="carrier-sim", attempt=a,
                err='"x509: certificate has expired or is not yet valid"')
            sstart = e + dt.timedelta(seconds=60)
        DLQ["shipping-dlq"].append({"MessageId": str(uuid.UUID(int=R.getrandbits(128))), "Attributes": {"ApproximateReceiveCount": "3"},
                                    "MessageAttributes": {"traceparent": {"DataType": "String", "StringValue": f"00-{tr.tid}-{pub}-01"}},
                                    "Body": json.dumps({"type": "OrderPlaced", "orderId": tr.order_id})})
        outcome, fclass, root = "PARTIAL", "dependency", "carrier API TLS certificate expired at 21:00Z: order paid but no shipping label (shipping-dlq)"
    else:
        ssid = hexid(16)
        e = tr.leaf(S, "DynamoDB.PutItem", "CLIENT", sstart + ms(1), lat(6), ssid, attrs=ddb("PutItem", "shipments"))
        e = tr.leaf(S, "POST", "CLIENT", e, lat(180), ssid, attrs=ext("api.carrier-sim.example", "/v2/labels"), code=201)
        tr.span(S, "shipping-queue process", "CONSUMER", sstart, e + ms(1), pub, sid=ssid,
                attrs={"messaging.system": "aws_sqs", "messaging.destination.name": "shipping-queue", "messaging.sqs.receive_count": 1})
        log(S, e, "INFO", "label created", tr, ssid, order_id=tr.order_id, carrier="carrier-sim", queue_lag_ms=int(delay))
        if sc == "SHIPPING_CONSUMER_LAG" and outcome == "SUCCESS":
            outcome, fclass, root = "DEGRADED", "capacity", "shipping-worker consumer lag (KEDA/HPA max replicas reached): label created 20-45 min late"
        end = max(end, e)
    truth(tr, t0, ge, gc, outcome, fclass, sc if sc != "OK" else "OK", root)


def browse(t0):
    tr = Trace("browse", t0, R.choice(USERS), R.choice(CLIENTS))
    tr.ua = R.choice(UAS)
    C = "catalog-service"
    pid = R.randint(1000, 9999)
    gw, cs = hexid(16), hexid(16)
    s = t0 + ms(R.uniform(0.4, 2))
    c = s + ms(0.3)
    outcome, fclass, sc, root, code, err = "SUCCESS", "", "OK", "", 200, None
    if inw(t0, "redis_down"):
        c = tr.leaf(C, "GET", "CLIENT", c, R.uniform(1, 3), cs, attrs=redis("GET", f"product:{pid}"), err="connect ECONNREFUSED 10.0.4.21:6379")
        log(C, c, "WARN", "cache unavailable, falling back to database", tr, cs, productId=pid, err="connect ECONNREFUSED 10.0.4.21:6379")
        hit = False
        outcome, fclass, sc, root = "DEGRADED", "dependency", "CATALOG_CACHE_DOWN_DB_FALLBACK", "Redis down: served from Postgres (slow)"
    else:
        hit = R.random() < 0.86
        c = tr.leaf(C, "GET", "CLIENT", c, lat(0.6), cs, attrs=redis("GET", f"product:{pid}"))
    if not hit:
        if inw(t0, "db_pool_exhausted"):
            c = tr.leaf(C, "pg.connect", "INTERNAL", c, 5000, cs, err="timeout exceeded when trying to connect",
                        exc=("Error", "timeout exceeded when trying to connect"))
            log(C, c, "ERROR", "request errored", tr, cs, productId=pid, err="timeout exceeded when trying to connect")
            code, err = 503, "HTTP 503"
            outcome, fclass, sc, root = "FAILED", "infrastructure", "CATALOG_DB_UNAVAILABLE", "RDS connections exhausted (cache miss could not be served)"
        else:
            c = tr.leaf(C, "SELECT shopkart.products", "CLIENT", c, lat(6 if sc == "OK" else 25), cs,
                        attrs=db("SELECT * FROM products WHERE id = $1", table="products"))
            if R.random() < 0.03:
                code, outcome, fclass, sc, root = 404, "FAILED", "client", "PRODUCT_NOT_FOUND", "product id does not exist"
            elif sc == "OK":
                c = tr.leaf(C, "SET", "CLIENT", c, lat(0.5), cs, attrs=redis("SET", f"product:{pid}"))
    e = c + ms(lat(1.2))
    tr.span(C, "GET /api/v1/products/:id", "SERVER", s, e, gw, sid=cs, err=err, code=code,
            attrs={"http.request.method": "GET", "http.route": "/api/v1/products/:id", "app.cache.hit": hit})
    log(C, e, "INFO" if code < 400 else ("WARN" if code < 500 else "ERROR"), "request completed", tr, cs,
        req={"method": "GET", "url": f"/api/v1/products/{pid}"}, res={"statusCode": code}, responseTime=round((e - s).total_seconds() * 1000, 2))
    ge = e + ms(0.5)
    gateway(tr, "GET", f"/api/v1/products/{pid}", "/api/v1/products/{id}", "catalog-service", t0, ge, code, child_sid=gw,
            upstream_ms=int((e - s).total_seconds() * 1000))
    truth(tr, t0, ge, code, outcome, fclass, sc, root)


def search(t0):
    tr = Trace("search", t0, R.choice(USERS), R.choice(CLIENTS))
    tr.ua = R.choice(UAS)
    C = "catalog-service"
    q = R.choice(["laptop", "iphone case", "running shoes", "headphones", "air fryer", "usb-c cable", "yoga mat", "4k monitor"])
    gw, cs = hexid(16), hexid(16)
    s = t0 + ms(R.uniform(0.4, 2))
    slow = R.random() < 0.04
    d = R.uniform(2500, 7000) if slow else lat(38)
    c = tr.leaf(C, "POST /products/_search", "CLIENT", s + ms(0.5), d, cs,
                attrs={"db.system": "opensearch", "db.operation.name": "search", "db.query.text": '{"query":{"multi_match":{"query":"?","fields":["name^3","description"]}}}',
                       "server.address": "vpc-shopkart-search-abc123.us-east-1.es.amazonaws.com"})
    e = c + ms(lat(2))
    tr.span(C, "GET /api/v1/products/search", "SERVER", s, e, gw, sid=cs, code=200,
            attrs={"http.request.method": "GET", "http.route": "/api/v1/products/search", "app.search.query": q})
    if slow:
        log(C, e, "WARN", "slow search", tr, cs, q=q, took_ms=int(d), shards_queried=5, hint="wildcard on description field")
    log(C, e, "INFO", "request completed", tr, cs, req={"method": "GET", "url": f"/api/v1/products/search?q={q.replace(' ', '+')}"},
        res={"statusCode": 200}, responseTime=round((e - s).total_seconds() * 1000, 2))
    ge = e + ms(0.5)
    gateway(tr, "GET", f"/api/v1/products/search?q={q.replace(' ', '+')}", "/api/v1/products/search", "catalog-service", t0, ge, 200,
            child_sid=gw, upstream_ms=int((e - s).total_seconds() * 1000))
    truth(tr, t0, ge, 200, "DEGRADED" if slow else "SUCCESS", "performance" if slow else "", "SEARCH_SLOW_QUERY" if slow else "OK",
          "OpenSearch slow query (leading wildcard)" if slow else "")


def login(t0):
    tr = Trace("login", t0, R.choice(USERS), R.choice(CLIENTS))
    tr.ua = R.choice(UAS)
    A = "auth-service"
    gw, asid = hexid(16), hexid(16)
    s = t0 + ms(R.uniform(0.4, 2))
    c = tr.leaf(A, "DynamoDB.GetItem", "CLIENT", s + ms(0.4), lat(5), asid, attrs=ddb("GetItem", "users"))
    c = tr.leaf(A, "bcrypt.verify", "INTERNAL", c, lat(75, 0.1), asid, attrs={"bcrypt.cost": 10})
    outcome, fclass, sc, root, code = "SUCCESS", "", "OK", "", 200
    if R.random() < 0.08:
        code, outcome, fclass, sc, root = 401, "FAILED", "client", "LOGIN_INVALID_CREDENTIALS", "wrong password"
        log(A, c, "WARN", f"Login failed userId={tr.user} reason=BAD_CREDENTIALS ip={tr.ip}", tr, asid)
    else:
        if inw(t0, "dynamodb_throttle"):
            for a in range(1, 3):
                c = tr.leaf(A, "DynamoDB.PutItem", "CLIENT", c, lat(8), asid, attrs={**ddb("PutItem", "sessions"), "aws.request.retry_attempt": a},
                            err="ProvisionedThroughputExceededException: The level of configured provisioned throughput for the table was exceeded.")
                log(A, c, "WARN", f"DynamoDB throttled table=sessions attempt={a}, backing off {50 * 2 ** a}ms", tr, asid)
                c += ms(50 * 2 ** a)
            outcome, fclass, sc, root = "DEGRADED", "capacity", "LOGIN_DYNAMODB_THROTTLED", "sessions table provisioned WCU exceeded (retries succeeded)"
        c = tr.leaf(A, "DynamoDB.PutItem", "CLIENT", c, lat(7), asid, attrs=ddb("PutItem", "sessions"))
        log(A, c, "INFO", f"Login ok userId={tr.user} mfa={R.choice(['true', 'false'])}", tr, asid)
    e = c + ms(lat(1))
    tr.span(A, "POST /api/v1/auth/login", "SERVER", s, e, gw, sid=asid, code=code,
            attrs={"http.request.method": "POST", "http.route": "/api/v1/auth/login", "enduser.id": tr.user})
    ge = e + ms(0.5)
    gateway(tr, "POST", "/api/v1/auth/login", "/api/v1/auth/login", "auth-service", t0, ge, code, child_sid=gw,
            upstream_ms=int((e - s).total_seconds() * 1000))
    truth(tr, t0, ge, code, outcome, fclass, sc, root)


def edge_reject(t0, kind):
    tr = Trace("edge", t0, R.choice(USERS), NOISY_IP if kind == "RATE_LIMITED" else R.choice(CLIENTS))
    tr.ua = "python-requests/2.32.3" if kind == "RATE_LIMITED" else R.choice(UAS)
    gw = hexid(16)
    if kind == "RATE_LIMITED":
        e = tr.leaf("api-gateway", "local_ratelimit", "INTERNAL", t0 + ms(0.05), 0.08, gw)
        gateway(tr, "GET", f"/api/v1/products?page={R.randint(1, 400)}", "/api/v1/products", "-", t0, e + ms(0.05), 429, "RL", child_sid=gw)
        truth(tr, t0, e, 429, "FAILED", "client", "RATE_LIMITED", f"scraper {NOISY_IP} exceeded 100 req/s local rate limit")
    else:
        e = tr.leaf("api-gateway", "jwt_authn", "INTERNAL", t0 + ms(0.05), 0.3, gw, err="Jwt is expired")
        gateway(tr, "GET", "/api/v1/users/me", "/api/v1/users/me", "-", t0, e + ms(0.05), 401, "UAEX", child_sid=gw)
        truth(tr, t0, e, 401, "FAILED", "client", "JWT_EXPIRED", "client sent expired access token")


# ------------------------------------------------------------------ metrics
def minutes():
    t = DAY
    while t < DAY + dt.timedelta(days=1):
        yield t
        t += dt.timedelta(minutes=1)


def q(vals, p):
    if not vals:
        return 0.0
    v = sorted(vals)
    return v[min(len(v) - 1, int(p * len(v)))]


def build_metrics(root):
    red_rows = [["timestamp", "service", "requests_per_min", "errors_per_min", "error_rate_pct", "p50_ms", "p95_ms", "p99_ms"]]
    infra_rows = [["timestamp", "metric", "labels", "value"]]
    om = defaultdict(list)    # (family, type, help) -> [(name, labels, value, ts)]
    cum = defaultdict(float)
    base_lat = {"api-gateway": 40, "order-service": 450, "cart-service": 4, "inventory-service": 9, "auth-service": 90,
                "fraud-service": 35, "payment-service": 300, "shipping-worker": 200, "catalog-service": 6, "notification-service": 50}

    def add(fam, typ, hlp, name, labels, val, t):
        om[(fam, typ, hlp)].append((name, labels, val, int((t - EPOCH).total_seconds())))
        infra_rows.append([iso(t), name, labels, round(val, 4)])

    heap_max = 1024 * 1024 * 1024
    restarts = 0
    for t in minutes():
        ts = int((t - EPOCH).total_seconds())
        for svc in SERVICES:
            smp = SERVER_SAMPLES.get((svc, t), [])
            nreq = len(smp) * SAMPLING + (R.randint(0, SAMPLING // 2) if smp else 0)
            nerr = sum(1 for d, e, c in smp if e) * SAMPLING
            durs = [d for d, e, c in smp] or [lat(base_lat[svc]) for _ in range(5)]
            p50, p95, p99 = q(durs, 0.5), q(durs, 0.95), q(durs, 0.99)
            red_rows.append([iso(t), svc, nreq, nerr, round(100 * nerr / nreq, 2) if nreq else 0, round(p50, 2), round(p95, 2), round(p99, 2)])
            for code_class in ("2xx", "4xx", "5xx"):
                k = sum(1 for d, e, c in smp if (c // 100 == int(code_class[0])) or (code_class == "5xx" and e and c < 500)) * SAMPLING
                cum[(svc, code_class)] += k
                lbl = f'service="{svc}",status_class="{code_class}"'
                om[("http_server_requests", "counter", "Total HTTP requests handled")].append(("http_server_requests_total", lbl, cum[(svc, code_class)], ts))
            for qn, v in (("0.5", p50), ("0.95", p95), ("0.99", p99)):
                om[("http_server_request_duration_seconds", "gauge", "Request latency quantiles over the last minute")].append(
                    ("http_server_request_duration_seconds", f'service="{svc}",quantile="{qn}"', round(v / 1000, 6), ts))
            cpu = 0.05 + nreq / 4000 + R.uniform(0, 0.03)
            if svc == "fraud-service" and inw(t, "fraud_slow"):
                cpu = 1.9 + R.uniform(0, 0.1)
            add("container_cpu_usage_cores", "gauge", "CPU cores used (sum over pods)", "container_cpu_usage_cores", f'service="{svc}"', cpu, t)

        # order-service heap leak -> OOM
        if inw(t, "order_heap_leak"):
            frac = (t - WIN["order_heap_leak"][0]) / (OOM_AT - WIN["order_heap_leak"][0])
            heap = 0.45 * heap_max + frac * 0.55 * heap_max
        else:
            heap = (0.35 + 0.15 * ((t.minute % 7) / 7)) * heap_max
        add("jvm_memory_used_bytes", "gauge", "JVM heap used", "jvm_memory_used_bytes",
            f'service="order-service",pod="{PODS["order-service"][0]}",area="heap"', heap, t)
        if t == OOM_AT.replace(second=0):
            restarts += 1
        om[("kube_pod_container_status_restarts", "counter", "Container restarts")].append(
            ("kube_pod_container_status_restarts_total", f'namespace="shopkart",pod="{PODS["order-service"][0]}",container="order-service"', restarts, ts))
        add("kube_pod_container_status_last_terminated_reason", "gauge", "1 if last termination reason matches", "kube_pod_container_status_last_terminated_reason",
            f'namespace="shopkart",pod="{PODS["order-service"][0]}",reason="OOMKilled"', 1 if t >= OOM_AT.replace(second=0) else 0, t)

        dbp = inw(t, "db_pool_exhausted")
        add("hikaricp_connections_active", "gauge", "Active JDBC connections", "hikaricp_connections_active", 'service="order-service",pool="HikariPool-1"', 20 if dbp else R.randint(2, 9), t)
        add("hikaricp_connections_pending", "gauge", "Threads waiting for a connection", "hikaricp_connections_pending", 'service="order-service",pool="HikariPool-1"', R.randint(150, 200) if dbp else 0, t)
        add("aws_rds_database_connections", "gauge", "RDS DatabaseConnections (CloudWatch)", "aws_rds_database_connections", 'dbinstance="shopkart-db-instance-1"',
            R.randint(395, 405) if dbp else R.randint(60, 120), t)
        add("aws_rds_cpu_utilization_percent", "gauge", "RDS CPUUtilization", "aws_rds_cpu_utilization_percent", 'dbinstance="shopkart-db-instance-1"',
            R.uniform(92, 99) if (dbp or WIN["db_pool_exhausted"][0] - dt.timedelta(minutes=5) <= t <= WIN["db_pool_exhausted"][0]) else R.uniform(15, 40), t)
        add("redis_up", "gauge", "Redis reachable", "redis_up", f'instance="{REDIS}"', 0 if inw(t, "redis_down") else 1, t)
        add("redis_keyspace_hit_ratio", "gauge", "Cache hit ratio", "redis_keyspace_hit_ratio", 'cluster="shopkart-redis"', 0 if inw(t, "redis_down") else R.uniform(0.82, 0.9), t)
        add("resilience4j_circuitbreaker_state", "gauge", "1 if breaker is in this state", "resilience4j_circuitbreaker_state",
            'service="order-service",name="fraud",state="open"', 1 if T(13, 8) <= t <= T(13, 25) else 0, t)
        add("payment_provider_latency_p99_seconds", "gauge", "Provider API latency p99", "payment_provider_latency_p99_seconds", 'provider="stripe-sim"',
            R.uniform(3.5, 5.5) if inw(t, "provider_latency") else R.uniform(0.3, 0.6), t)
        add("coredns_dns_responses_nxdomain_per_min", "gauge", "CoreDNS NXDOMAIN/SERVFAIL responses per minute", "coredns_dns_responses_nxdomain_per_min", 'server="dns://:53"',
            R.randint(3000, 6000) if inw(t, "dns_failure") or (T(7, 41) <= t <= T(7, 47)) else R.randint(0, 20), t)

        # queues
        ses = inw(t, "ses_throttle")
        add("aws_sqs_approximate_number_of_messages_visible", "gauge", "SQS ApproximateNumberOfMessagesVisible", "aws_sqs_approximate_number_of_messages_visible",
            'queue="notification-queue"', R.randint(300, 2500) if ses else R.randint(0, 15), t)
        lag = inw(t, "shipping_lag")
        lagv = int(((t - WIN["shipping_lag"][0]).total_seconds() / 60) * 180) if lag else R.randint(0, 20)
        if inw(t, "carrier_cert_expired"):
            lagv = R.randint(50, 400)
        add("aws_sqs_approximate_number_of_messages_visible", "gauge", "", "aws_sqs_approximate_number_of_messages_visible", 'queue="shipping-queue"', lagv, t)
        add("aws_sqs_approximate_age_of_oldest_message_seconds", "gauge", "SQS ApproximateAgeOfOldestMessage", "aws_sqs_approximate_age_of_oldest_message_seconds",
            'queue="shipping-queue"', (t - WIN["shipping_lag"][0]).total_seconds() if lag else R.uniform(1, 10), t)
        cum["ndlq"] += sum(1 for m in DLQ["notification-dlq"] if t <= (EPOCH + dt.timedelta(milliseconds=int(m["Attributes"]["SentTimestamp"]))) < t + dt.timedelta(minutes=1)) * SAMPLING
        add("aws_sqs_approximate_number_of_messages_visible", "gauge", "", "aws_sqs_approximate_number_of_messages_visible", 'queue="notification-dlq"', cum["ndlq"], t)
        add("aws_sqs_approximate_number_of_messages_visible", "gauge", "", "aws_sqs_approximate_number_of_messages_visible", 'queue="shipping-dlq"',
            int((t - WIN["carrier_cert_expired"][0]).total_seconds() / 60 * 4) if inw(t, "carrier_cert_expired") else 0, t)
        add("kube_deployment_status_replicas", "gauge", "Replicas", "kube_deployment_status_replicas", 'deployment="shipping-worker"', 10 if lag else R.choice([2, 2, 3]), t)
        add("kube_hpa_status_desired_replicas", "gauge", "HPA desired replicas", "kube_hpa_status_desired_replicas", 'hpa="shipping-worker"', 24 if lag else R.choice([2, 2, 3]), t)
        add("aws_ses_send_throttled_per_min", "gauge", "SES throttling errors per minute", "aws_ses_send_throttled_per_min", 'region="us-east-1"',
            R.randint(200, 900) if ses else 0, t)
        add("aws_dynamodb_throttled_requests_per_min", "gauge", "DynamoDB ThrottledRequests", "aws_dynamodb_throttled_requests_per_min", 'table="sessions"',
            R.randint(500, 1500) if inw(t, "dynamodb_throttle") else 0, t)
        add("envoy_ratelimited_requests_per_min", "gauge", "429s issued at the edge", "envoy_ratelimited_requests_per_min", 'route="/api/v1/products"',
            R.randint(5000, 6500) if inw(t, "rate_limit") else R.randint(0, 3), t)
        add("probe_ssl_earliest_cert_expiry", "gauge", "Unix time the earliest cert in chain expires (blackbox_exporter)", "probe_ssl_earliest_cert_expiry",
            'instance="https://api.carrier-sim.example"', int((T(21, 0) - EPOCH).total_seconds()), t)
        add("probe_success", "gauge", "Blackbox probe result", "probe_success", 'instance="https://api.carrier-sim.example"', 0 if inw(t, "carrier_cert_expired") else 1, t)
        add("kube_deployment_spec_template_image_version", "gauge", "Info: deployed image (1 = current)", "kube_deployment_spec_template_image_version",
            'deployment="inventory-service",version="3.2.0"', 1 if inw(t, "inventory_bad_deploy") else 0, t)
        add("node_filesystem_avail_bytes", "gauge", "Filesystem bytes available", "node_filesystem_avail_bytes",
            f'node="ip-10-0-31-77.ec2.internal",mountpoint="/var/lib/containerd"', max(0.0, 4.2e10 - (t - DAY).total_seconds() * 3.9e5), t)

        b = BUSINESS.get(t, {})
        for k in ("orders_created", "payments_declined", "refunds_orphan_charge", "revenue_cents"):
            cum["b_" + k] += b.get(k, 0)
            om[(f"shopkart_{k}", "counter", f"Business metric {k}")].append((f"shopkart_{k}_total", 'env="prod"', cum["b_" + k], ts))
            infra_rows.append([iso(t), f"shopkart_{k}_total", 'env="prod"', cum["b_" + k]])

    p = root / FS / "srv/observability/metrics"
    p.mkdir(parents=True, exist_ok=True)
    with open(p / "red-metrics-per-minute.csv", "w", newline="", encoding="utf-8") as f:
        csv.writer(f, lineterminator="\n").writerows(red_rows)
    with open(p / "infra-business-metrics-per-minute.csv", "w", newline="", encoding="utf-8") as f:
        csv.writer(f, lineterminator="\n").writerows(infra_rows)

    # OpenMetrics (families contiguous, series contiguous, timestamps ascending)
    merged = {}
    for (fam, typ, hlp), samples in om.items():
        key = (fam, typ)
        merged.setdefault(key, {"help": hlp, "s": []})
        if hlp:
            merged[key]["help"] = hlp
        merged[key]["s"].extend(samples)
    lines = []
    for (fam, typ), d in merged.items():
        lines.append(f"# HELP {fam} {d['help'] or fam}")
        lines.append(f"# TYPE {fam} {typ}")
        for name, labels, val, ts in sorted(d["s"], key=lambda x: (x[0], x[1], x[3])):
            lines.append(f"{name}{{{labels}}} {val} {ts}")
    lines.append("# EOF")
    bp = root / FS / "var/lib/prometheus/backfill"
    bp.mkdir(parents=True, exist_ok=True)
    (bp / "shopkart-2026-12-14.om").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return len(red_rows), len(infra_rows), len(lines)


def build_alerts(root):
    A = [("RDSConnectionsNearMax", "critical", "aws-rds", WIN["db_pool_exhausted"], "RDS shopkart-db DatabaseConnections > 95% of max_connections"),
         ("HikariPoolPendingHigh", "critical", "order-service", WIN["db_pool_exhausted"], "order-service threads waiting for DB connections > 50"),
         ("High5xxRate", "critical", "api-gateway", WIN["db_pool_exhausted"], "5xx rate at the edge > 5% for 2m"),
         ("CoreDNSErrorsHigh", "warning", "coredns", WIN["dns_failure"], "CoreDNS NXDOMAIN/SERVFAIL spike"),
         ("JvmHeapHigh", "warning", "order-service", (T(8, 58), OOM_AT), "order-service heap > 90% for 5m"),
         ("KubePodOOMKilled", "warning", "order-service", (OOM_AT, OOM_AT + dt.timedelta(minutes=10)), f"pod {PODS['order-service'][0]} OOMKilled"),
         ("PaymentProviderLatencyHigh", "warning", "payment-service", WIN["provider_latency"], "stripe-sim p99 > 2s"),
         ("OrphanChargesDetected", "critical", "payment-service", (T(11, 18), T(11, 55)), "reconciler found captured charges without orders"),
         ("CircuitBreakerOpen", "warning", "order-service", (T(13, 8), T(13, 25)), "CircuitBreaker 'fraud' OPEN"),
         ("EdgeRateLimiting", "info", "api-gateway", WIN["rate_limit"], f"> 1000 req/min rate limited from {NOISY_IP}"),
         ("SQSQueueBacklog", "warning", "notification-service", WIN["ses_throttle"], "notification-queue visible messages > 200"),
         ("DLQNotEmpty", "critical", "notification-service", (T(15, 2), T(23, 59)), "notification-dlq has messages"),
         ("SQSOldestMessageAge", "warning", "shipping-worker", (T(17, 10), T(17, 45)), "shipping-queue oldest message > 10m"),
         ("KubeHpaMaxedOut", "warning", "shipping-worker", WIN["shipping_lag"], "HPA shipping-worker desired 24 > max 10"),
         ("RedisDown", "critical", "elasticache", WIN["redis_down"], "redis_up == 0"),
         ("High5xxRate", "critical", "inventory-service", WIN["inventory_bad_deploy"], "inventory-service 5xx > 5% (after deploy 3.2.0)"),
         ("SSLCertExpiringSoon", "warning", "blackbox", (T(0, 0), T(21, 0)), "api.carrier-sim.example certificate expires in < 24h"),
         ("BlackboxProbeFailed", "critical", "blackbox", WIN["carrier_cert_expired"], "probe to https://api.carrier-sim.example failing"),
         ("DLQNotEmpty", "critical", "shipping-worker", (T(21, 3), T(23, 59)), "shipping-dlq has messages"),
         ("DynamoDBThrottling", "warning", "auth-service", WIN["dynamodb_throttle"], "sessions table throttled"),
         ("NodeDiskWillFillIn24h", "warning", "node", (T(16, 0), T(23, 59)), "ip-10-0-31-77 /var/lib/containerd predicted full within 24h")]
    out = []
    for name, sev, svc, (a, b), summ in A:
        out.append({"status": "resolved" if b < T(23, 59) else "firing",
                    "labels": {"alertname": name, "severity": sev, "service": svc, "cluster": "shopkart-prod", "namespace": "shopkart"},
                    "annotations": {"summary": summ, "runbook_url": f"https://runbooks.shopkart.example/{name}"},
                    "startsAt": iso(a + dt.timedelta(minutes=2)), "endsAt": iso(b + dt.timedelta(minutes=3)) if b < T(23, 59) else "0001-01-01T00:00:00Z",
                    "fingerprint": hexid(16)})
    out.sort(key=lambda x: x["startsAt"])
    p = root / FS / "var/log/alertmanager"
    p.mkdir(parents=True, exist_ok=True)
    (p / "alerts-2026-12-14.json").write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8", newline="\n")


# ------------------------------------------------------------------ main
def run(root, scale, stats):
    n = int(12000 * scale)
    days = []
    for _ in range(n):
        h = R.choices(range(24), HOUR_W)[0]
        days.append(DAY.replace(hour=h, minute=R.randrange(60), second=R.randrange(60), microsecond=R.randrange(1_000_000)))
    # make sure every incident window has traffic
    for k, (a, b) in WIN.items():
        if k in ("order_heap_leak", "carrier_cert_expired"):
            continue
        span = (b - a).total_seconds()
        for _ in range(max(15, int(span / 20 * scale))):
            days.append(a + dt.timedelta(seconds=R.random() * span))
    days.sort()
    for t in days:
        k = R.random()
        if inw(t, "rate_limit") and R.random() < 0.5:
            edge_reject(t, "RATE_LIMITED")
        elif k < 0.30:
            checkout(t, pick_checkout(t))
        elif k < 0.70:
            browse(t)
        elif k < 0.83:
            search(t)
        elif k < 0.95:
            login(t)
        else:
            edge_reject(t, "JWT_EXPIRED")
    for i in range(14):   # requests in flight on the pod when it was OOM-killed
        checkout(OOM_AT - ms(R.uniform(200, 4000)), "ORDER_POD_OOMKILLED")

    base = root / FS
    tp = base / "var/log/otel/traces"
    tp.mkdir(parents=True, exist_ok=True)
    SPANS.sort(key=lambda s: s["startTimeUnixNano"])
    with open(tp / "traces-2026-12-14.ndjson", "w", encoding="utf-8", newline="\n") as f:
        for s in SPANS:
            f.write(json.dumps(s, separators=(",", ":")) + "\n")
    stats.append((f"{FS}/var/log/otel/traces/traces-2026-12-14.ndjson (spans)", len(SPANS)))

    for svc, lines in LOGS.items():
        lines.sort(key=lambda x: x[0])
        lp = base / "var/log/otel/logs" / svc
        lp.mkdir(parents=True, exist_ok=True)
        with open(lp / f"{svc}.log", "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(l for _, l in lines) + "\n")
        stats.append((f"{FS}/var/log/otel/logs/{svc}/{svc}.log", len(lines)))
    ACCESS.sort(key=lambda x: x[0])
    lp = base / "var/log/otel/logs/api-gateway"
    lp.mkdir(parents=True, exist_ok=True)
    with open(lp / "access.log", "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(l for _, l in ACCESS) + "\n")
    stats.append((f"{FS}/var/log/otel/logs/api-gateway/access.log", len(ACCESS)))

    sq = base / "srv/aws/sqs"
    sq.mkdir(parents=True, exist_ok=True)
    for q_, msgs in DLQ.items():
        (sq / f"{q_}-messages.json").write_text(json.dumps({"Messages": msgs}, indent=2) + "\n", encoding="utf-8", newline="\n")

    r1, r2, r3 = build_metrics(root)
    stats.append((f"{FS}/srv/observability/metrics/red-metrics-per-minute.csv", r1))
    stats.append((f"{FS}/srv/observability/metrics/infra-business-metrics-per-minute.csv", r2))
    stats.append((f"{FS}/var/lib/prometheus/backfill/shopkart-2026-12-14.om", r3))
    build_alerts(root)

    ap = root / "answers"
    ap.mkdir(parents=True, exist_ok=True)
    TRUTH.sort(key=lambda x: x[2])
    with open(ap / "distributed-ground-truth.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["trace_id", "type", "start", "duration_ms", "user", "order_id", "http_status", "outcome", "failure_class", "scenario", "root_cause", "spans"])
        w.writerows(TRUTH)
    stats.append(("answers/distributed-ground-truth.csv (transactions)", len(TRUTH)))
    summ = defaultdict(int)
    for r in TRUTH:
        summ[(r[7], r[9])] += 1
    with open(ap / "distributed-scenario-summary.txt", "w", encoding="utf-8", newline="\n") as f:
        for (o, s), c in sorted(summ.items()):
            f.write(f"{o:<9} {s:<32} {c}\n")
