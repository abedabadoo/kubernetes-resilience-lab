import json
import unittest
import threading
from urllib.request import urlopen
from urllib.error import HTTPError
from resilab.experiment import Local
from resilab.measurement import request
from resilab.service import Metrics
import time

class ServiceTests(unittest.TestCase):
    def test_baseline_http_dependency_failure(self):
        local=Local("baseline")
        try:
            self.assertEqual(request(local.url,time.monotonic()).outcome,"full")
            local.down()
            response=request(local.url,time.monotonic())
            self.assertEqual((response.status,response.outcome),(502,"failed"))
            local.up()
            self.assertEqual(request(local.url,time.monotonic()).outcome,"full")
        finally: local.close()

    def test_hardened_degrades_and_recovers(self):
        local=Local("hardened")
        try:
            local.down()
            self.assertEqual(request(local.url,time.monotonic()).outcome,"degraded")
            local.up()
            self.assertEqual(request(local.url,time.monotonic()).outcome,"full")
        finally: local.close()

    def test_readiness_does_not_cascade_optional_failure(self):
        local=Local("hardened")
        try:
            local.down()
            url=local.url.removesuffix("/catalog")+"/readyz"
            with urlopen(url) as r: self.assertEqual(r.status,200)
            local.catalog.active=False
            with self.assertRaises(HTTPError) as caught: urlopen(url)
            self.assertEqual(caught.exception.code,503)
        finally: local.close()

    def test_metrics_include_explicit_quality_and_histogram(self):
        m=Metrics()
        m.record(200,"degraded",.04)
        m.record(502,"unavailable",.8)
        rendered=m.render().decode()
        self.assertIn('http_requests_total{status="200",quality="degraded"} 1',rendered)
        self.assertIn('http_request_duration_seconds_bucket{le="+Inf"} 2',rendered)
        self.assertIn("http_request_duration_seconds_count 2",rendered)
        self.assertIn('http_request_duration_seconds_bucket{le="0.05"} 1',rendered)

    def test_metrics_are_thread_safe(self):
        m=Metrics()
        threads=[threading.Thread(target=lambda:[m.record(200,"full",.01) for _ in range(100)]) for _ in range(4)]
        for t in threads: t.start()
        for t in threads: t.join()
        self.assertIn('http_requests_total{status="200",quality="full"} 400',m.render().decode())

    def test_local_mode_does_not_claim_pod_loss(self):
        from resilab.experiment import run
        with self.assertRaises(ValueError): run("baseline","pod-loss","local-http")

if __name__=="__main__": unittest.main()
