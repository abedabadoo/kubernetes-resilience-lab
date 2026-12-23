"""An open-loop workload with explicit client saturation and quality accounting."""
from __future__ import annotations

import concurrent.futures
import json
import math
import threading
import time
from dataclasses import asdict, dataclass
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, ProxyHandler

@dataclass(frozen=True)
class Sample:
    at: float                 # monotonic offered time; not completion time
    latency_ms: float | None  # includes scheduler delay and request duration
    outcome: str             # full, degraded, failed, client_drop
    status: int | None = None

def classify(status, data):
    if status != 200 or not isinstance(data, dict):
        return "failed"
    if data.get("product") != {"id": "sku-001", "name": "Mug", "price_cents": 1200}:
        return "failed"
    if data.get("quality") == "full" and isinstance(data.get("recommendations"), list):
        if data["recommendations"] and all(isinstance(x, str) for x in data["recommendations"]):
            return "full"
    if data.get("quality") == "degraded" and data.get("recommendations") == [] and data.get("warning") == "recommendations_unavailable":
        return "degraded"
    return "failed"

def request(url, offered, timeout=1.4):
    status = None
    try:
        with build_opener(ProxyHandler({})).open(url, timeout=timeout) as r:
            status = r.status
            outcome = classify(status, json.loads(r.read(8192)))
    except HTTPError as e:
        status, outcome = e.code, "failed"
        e.close()
    except (URLError, OSError, ValueError, AttributeError):
        outcome = "failed"
    return Sample(offered, (time.monotonic() - offered) * 1000, outcome, status)

class Load:
    """One scheduler, fixed arrival rate, bounded in-flight work, no hidden queue.

    All scheduled arrivals count against the SLO denominator, including arrivals
    missed because the driver cannot keep pace. Rate changes take effect after the
    currently scheduled arrival, avoiding retroactive generation of traffic.
    """
    def __init__(self, url, rate, max_inflight=64, requester=request):
        if not 0 < rate <= 500 or not 1 <= max_inflight <= 256:
            raise ValueError("invalid rate or in-flight limit")
        self.url, self.rate, self.requester = url, rate, requester
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.samples = []
        self.slots = threading.BoundedSemaphore(max_inflight)
        self.executor = concurrent.futures.ThreadPoolExecutor(max_workers=max_inflight)
        self.thread = None
        self.error = None

    def set_rate(self, rate):
        if not 0 < rate <= 500:
            raise ValueError("invalid rate")
        with self.lock:
            self.rate = rate

    def record(self, sample):
        with self.lock:
            self.samples.append(sample)

    def _work(self, offered):
        try:
            self.record(self.requester(self.url, offered))
        except Exception:
            self.record(Sample(offered, (time.monotonic() - offered)*1000, "failed"))
            raise
        finally:
            self.slots.release()

    def _schedule(self):
        due = time.monotonic()
        try:
            while not self.stop_event.wait(max(0, due - time.monotonic())):
                with self.lock:
                    interval = 1 / self.rate
                # No fictitious catch-up burst when the client is overloaded.
                if time.monotonic() - due > max(.05, interval) or not self.slots.acquire(blocking=False):
                    self.record(Sample(due, None, "client_drop"))
                else:
                    future = self.executor.submit(self._work, due)
                    future.add_done_callback(self._finished)
                due += interval
        except BaseException as exc:
            self.error = str(exc)
            self.stop_event.set()

    def _finished(self, future):
        exc = future.exception()
        if exc:
            self.error = f"request worker error: {exc}"

    def start(self):
        if self.thread is not None:
            raise RuntimeError("load is single-use")
        self.thread = threading.Thread(target=self._schedule)
        self.thread.start()
        return self

    def stop(self):
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join()
        self.executor.shutdown(wait=True)
        return sorted(self.samples, key=lambda s: s.at)

def percentile(values, fraction):
    """Nearest-rank percentile; empty observations remain null, not zero."""
    if not values:
        return None
    values = sorted(values)
    return values[max(0, math.ceil(len(values)*fraction)-1)]

def summarize(samples, latency_slo_ms=300, availability_target=.99, quality_target=.95):
    if not 0 < availability_target < 1 or not 0 < quality_target < 1 or latency_slo_ms <= 0:
        raise ValueError("invalid SLO")
    n = len(samples)
    counts = {key: sum(s.outcome == key for s in samples) for key in ("full", "degraded", "failed", "client_drop")}
    usable = counts["full"] + counts["degraded"]
    timely = sum(s.outcome in ("full", "degraded") and s.latency_ms is not None and s.latency_ms <= latency_slo_ms for s in samples)
    full_timely = sum(s.outcome == "full" and s.latency_ms is not None and s.latency_ms <= latency_slo_ms for s in samples)
    latency = [s.latency_ms for s in samples if s.latency_ms is not None]
    return {"offered": n, **counts, "usable_rate": usable/n if n else None,
            "full_quality_rate": counts["full"]/n if n else None,
            "timely_usable_rate": timely/n if n else None,
            "timely_full_rate": full_timely/n if n else None,
            "availability_burn": ((n-timely)/n)/(1-availability_target) if n else None,
            "quality_burn": ((n-full_timely)/n)/(1-quality_target) if n else None,
            "p50_ms": percentile(latency,.5), "p95_ms": percentile(latency,.95),
            "p99_ms": percentile(latency,.99)}

def window(samples, start, end):
    return [s for s in samples if start <= s.at < end]

def recovery(samples, since, until, *, window_seconds=2, consecutive=3, target=.95, min_samples=5):
    """First completed streak of sufficiently populated full-quality windows.

    Returns time from intervention to end of confirming streak, not an
    extrapolated recovery time. None denotes unobserved/censored recovery.
    """
    if window_seconds <= 0 or consecutive < 1 or min_samples < 1 or not 0 < target <= 1:
        raise ValueError("invalid recovery policy")
    cursor = since
    streak = 0
    while cursor + window_seconds <= until + 1e-9:
        m = summarize(window(samples, cursor, cursor + window_seconds))
        good = m["offered"] >= min_samples and m["timely_full_rate"] >= target
        streak = streak + 1 if good else 0
        if streak == consecutive:
            return round(cursor + window_seconds - since, 3)
        cursor += window_seconds
    return None
