#!/usr/bin/env python3
"""Replay /var/log/otel/traces/*.ndjson into any OTLP/HTTP endpoint (OTel Collector, Jaeger, Tempo, ADOT).

  python replay_traces.py                                   # -> http://localhost:4318/v1/traces, original timestamps
  python replay_traces.py --shift-to-now                    # rebase the day so it ends "now" (for UIs with short lookback)
  python replay_traces.py --only-trace 4a6a1969...          # send a single trace
  python replay_traces.py --filter-service payment-service --errors-only
Only the Python standard library is used.
"""
import argparse, json, os, sys, time, urllib.request
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT = os.path.normpath(os.path.join(HERE, *[".."] * 6, "var/log/otel/traces/traces-2026-12-14.ndjson"))
KIND = {"INTERNAL": 1, "SERVER": 2, "CLIENT": 3, "PRODUCER": 4, "CONSUMER": 5}
STATUS = {"UNSET": 0, "OK": 1, "ERROR": 2}


def anyval(v):
    if isinstance(v, bool): return {"boolValue": v}
    if isinstance(v, int): return {"intValue": str(v)}
    if isinstance(v, float): return {"doubleValue": v}
    if isinstance(v, list): return {"arrayValue": {"values": [anyval(x) for x in v]}}
    return {"stringValue": str(v)}


def attrs(d):
    return [{"key": k, "value": anyval(v)} for k, v in d.items()]


def to_otlp(spans, shift):
    by_res = defaultdict(list)
    for s in spans:
        by_res[(s["service"], s.get("serviceVersion", ""), s.get("pod", ""))].append(s)
    out = []
    for (svc, ver, pod), ss in by_res.items():
        res = {"service.name": svc, "service.version": ver, "k8s.pod.name": pod, "k8s.namespace.name": "shopkart",
               "deployment.environment.name": "prod", "cloud.region": "us-east-1"}
        otlp_spans = []
        for s in ss:
            sp = {"traceId": s["traceId"], "spanId": s["spanId"], "name": s["name"], "kind": KIND[s["kind"]],
                  "startTimeUnixNano": str(s["startTimeUnixNano"] + shift), "endTimeUnixNano": str(s["endTimeUnixNano"] + shift),
                  "attributes": attrs(s.get("attributes", {})),
                  "status": {"code": STATUS[s["status"]["code"]], "message": s["status"].get("message", "")}}
            if s.get("parentSpanId"):
                sp["parentSpanId"] = s["parentSpanId"]
            if s.get("events"):
                sp["events"] = [{"name": e["name"], "timeUnixNano": str(e["timeUnixNano"] + shift), "attributes": attrs(e["attributes"])} for e in s["events"]]
            otlp_spans.append(sp)
        out.append({"resource": {"attributes": attrs(res)}, "scopeSpans": [{"scope": {"name": "shopkart-replay"}, "spans": otlp_spans}]})
    return {"resourceSpans": out}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=DEFAULT)
    ap.add_argument("--endpoint", default="http://localhost:4318/v1/traces")
    ap.add_argument("--batch", type=int, default=2000)
    ap.add_argument("--shift-to-now", action="store_true")
    ap.add_argument("--only-trace")
    ap.add_argument("--filter-service")
    ap.add_argument("--errors-only", action="store_true", help="only traces that contain an ERROR span")
    ap.add_argument("--dry-run", action="store_true", help="print the first OTLP payload instead of sending")
    a = ap.parse_args()

    spans = [json.loads(l) for l in open(a.file, encoding="utf-8")]
    if a.only_trace:
        spans = [s for s in spans if s["traceId"] == a.only_trace]
    if a.filter_service or a.errors_only:
        keep = set()
        for s in spans:
            if (not a.filter_service or s["service"] == a.filter_service) and (not a.errors_only or s["status"]["code"] == "ERROR"):
                keep.add(s["traceId"])
        spans = [s for s in spans if s["traceId"] in keep]
    shift = 0
    if a.shift_to_now and spans:
        shift = time.time_ns() - max(s["endTimeUnixNano"] for s in spans)
    print(f"{len(spans)} spans, shift={shift / 1e9 / 86400:.2f} days -> {a.endpoint}")
    sent = 0
    for i in range(0, len(spans), a.batch):
        body = json.dumps(to_otlp(spans[i:i + a.batch], shift)).encode()
        if a.dry_run:
            print(body[:3000].decode() + " ...")
            return
        req = urllib.request.Request(a.endpoint, data=body, headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=30).read()
        except Exception as e:
            sys.exit(f"send failed after {sent} spans: {e}")
        sent += len(spans[i:i + a.batch])
        print(f"\r  sent {sent}/{len(spans)}", end="", flush=True)
    print("\ndone")


if __name__ == "__main__":
    main()
