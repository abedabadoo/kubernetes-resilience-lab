"""Synthetic catalog + optional recommendations dependency.

The catalog itself is intentionally synthetic and read-only. No order or
payment is accepted or represented as successful by a fallback.
"""
from __future__ import annotations

import hashlib
import json
import os
import signal
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import ProxyHandler, build_opener
from urllib.error import URLError
from socket import timeout

BUCKETS = (.01, .025, .05, .1, .2, .3, .5, 1, 2, float("inf"))

class Metrics:
    def __init__(self):
        self.lock = threading.Lock()
        self.count = Counter({(200, "full"): 0, (200, "degraded"): 0,
                              (503, "unavailable"): 0, (502, "unavailable"): 0})
        self.buckets = Counter({b: 0 for b in BUCKETS})
        self.total = 0.0

    def record(self, status, quality, seconds):
        with self.lock:
            self.count[status, quality] += 1
            self.total += seconds
            for b in BUCKETS:
                if seconds <= b:
                    self.buckets[b] += 1

    def render(self):
        with self.lock:
            lines = ["# TYPE http_requests_total counter"]
            lines.extend(f'http_requests_total{{status="{s}",quality="{q}"}} {n}'
                         for (s, q), n in sorted(self.count.items()))
            lines += ["# TYPE http_request_duration_seconds histogram"]
            lines.extend(f'http_request_duration_seconds_bucket{{le="{b if b != float("inf") else "+Inf"}"}} {n}'
                         for b, n in self.buckets.items())
            lines += [f"http_request_duration_seconds_sum {self.total}",
                      f"http_request_duration_seconds_count {sum(self.count.values())}"]
            return ("\n".join(lines) + "\n").encode()

class LabServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    def __init__(self, address, role, mode, backend, cpu_iterations=12000):
        if role not in ("catalog", "recommendations") or mode not in ("baseline", "hardened"):
            raise ValueError("invalid role or mode")
        self.role, self.mode, self.backend = role, mode, backend
        self.metrics = Metrics()
        self.bulkhead = threading.BoundedSemaphore(12)
        self.active = True
        self.backend_healthy = True  # local experiment control only; no HTTP mutation endpoint
        self.cpu_iterations = cpu_iterations
        super().__init__(address, Handler)

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *args):
        pass

    def write_response(self, status, body, content_type="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        s = self.server
        if self.path == "/healthz":
            return self.write_response(200, {"healthy": True})
        if self.path == "/readyz":
            return self.write_response(200 if s.active else 503, {"ready": s.active})
        if self.path == "/metrics":
            return self.write_response(200, s.metrics.render(), "text/plain; version=0.0.4")
        if self.path == "/recommendations" and s.role == "recommendations":
            if not s.backend_healthy:
                return self.write_response(503, {"error": "simulated_dependency_unavailable"})
            return self.write_response(200, {"recommendations": ["tea", "coffee"]})
        if self.path != "/catalog" or s.role != "catalog":
            return self.write_response(404, {"error": "not_found"})
        start = time.monotonic()
        status, quality = 200, "full"
        body = {"product": {"id": "sku-001", "name": "Mug", "price_cents": 1200}}
        # Identical bounded CPU cost in both variants, making CPU load observable.
        hashlib.pbkdf2_hmac("sha256", b"synthetic-workload", b"lab", s.cpu_iterations)
        acquired = False
        try:
            if s.mode == "hardened":
                acquired = s.bulkhead.acquire(blocking=False)
                if not acquired:
                    raise OSError("optional dependency concurrency budget exhausted")
            deadline = .12 if s.mode == "hardened" else .8
            with build_opener(ProxyHandler({})).open(s.backend + "/recommendations", timeout=deadline) as response:
                data = json.loads(response.read(4096))
            rec = data.get("recommendations")
            if not isinstance(rec, list) or not all(isinstance(x, str) for x in rec):
                raise ValueError("invalid response")
            body["recommendations"] = rec
        except (URLError, OSError, timeout, ValueError, AttributeError, TypeError):
            if s.mode == "hardened":
                quality = "degraded"
                body.update(recommendations=[], warning="recommendations_unavailable")
            else:
                status, quality = 502, "unavailable"
                body = {"error": "dependency_unavailable"}
        finally:
            if acquired:
                s.bulkhead.release()
        body["quality"] = quality
        s.metrics.record(status, quality, time.monotonic() - start)
        self.write_response(status, body)

def main():
    s = LabServer(("0.0.0.0", 8080), os.getenv("ROLE", "catalog"),
                  os.getenv("MODE", "hardened"),
                  os.getenv("BACKEND_URL", "http://recommendations:8080"))
    def drain(*_):
        s.active = False
        threading.Thread(target=s.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, drain)
    signal.signal(signal.SIGINT, drain)
    s.serve_forever(poll_interval=.1)
    s.server_close()

if __name__ == "__main__":
    main()
