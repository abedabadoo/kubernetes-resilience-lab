"""Minimal in-cluster Kubernetes API client; no kubeconfig or arbitrary target."""
from __future__ import annotations
import json
import os
import ssl
import time
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler, HTTPSHandler
from urllib.error import HTTPError

SA = Path("/var/run/secrets/kubernetes.io/serviceaccount")
NAMESPACES = {"resilab-baseline", "resilab-hardened"}
LABEL = "app.kubernetes.io/part-of"

class Cluster:
    def __init__(self):
        self.namespace = (SA / "namespace").read_text().strip()
        if self.namespace not in NAMESPACES or os.getenv("RESILAB_ENABLE_FAULTS") != "isolated-lab-only":
            raise RuntimeError("faults require named, explicitly opted-in laboratory namespace")
        host = os.environ["KUBERNETES_SERVICE_HOST"]
        if ":" in host:
            host = "[" + host + "]"
        self.base = f"https://{host}:{os.environ.get('KUBERNETES_SERVICE_PORT_HTTPS','443')}"
        self.opener = build_opener(ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context(cafile=str(SA/"ca.crt"))))
        self.apps = f"/apis/apps/v1/namespaces/{self.namespace}/deployments"
        self.pods = f"/api/v1/namespaces/{self.namespace}/pods"
        self.autoscaling = f"/apis/autoscaling/v2/namespaces/{self.namespace}/horizontalpodautoscalers"
        for name in ("catalog", "recommendations"):
            self.deployment(name)

    def call(self, path, method="GET", data=None, content_type="application/json"):
        headers = {"Authorization": "Bearer " + (SA/"token").read_text().strip(),
                   "Accept": "application/json"}
        payload = None
        if data is not None:
            payload = json.dumps(data).encode()
            headers["Content-Type"] = content_type
        try:
            with self.opener.open(Request(self.base+path, data=payload, headers=headers, method=method), timeout=8) as response:
                return json.loads(response.read(2_000_000))
        except HTTPError as exc:
            raise RuntimeError(f"Kubernetes {method} {path}: HTTP {exc.code}") from exc

    def deployment(self, name):
        if name not in ("catalog", "recommendations"):
            raise ValueError("invalid deployment")
        obj = self.call(self.apps+"/"+name)
        if obj["metadata"].get("labels",{}).get(LABEL) != "resilience-lab":
            raise RuntimeError("refusing unlabelled target")
        return obj

    def scale(self, n):
        self.deployment("recommendations")
        if type(n) is not int or not 0 <= n <= 4:
            raise ValueError("out-of-range experiment replicas")
        return self.call(self.apps+"/recommendations/scale","PATCH",{"spec":{"replicas":n}},"application/merge-patch+json")

    def wait_backend(self, target, seconds=35):
        end = time.monotonic()+seconds
        while time.monotonic()<end:
            d = self.deployment("recommendations")
            status = d.get("status",{})
            if (status.get("observedGeneration",0) >= d["metadata"]["generation"]
                and d["spec"]["replicas"] == target
                and status.get("readyReplicas",0)==target
                and status.get("replicas",0)==target
                and status.get("availableReplicas",0)==target):
                return
            time.sleep(.5)
        raise TimeoutError(f"recommendations did not reach {target} ready replicas")

    def ready_catalog(self):
        pods = self.call(self.pods+"?labelSelector=app%3Dcatalog%2Capp.kubernetes.io%2Fpart-of%3Dresilience-lab")["items"]
        return [p for p in pods if not p["metadata"].get("deletionTimestamp") and
                any(c["type"]=="Ready" and c["status"]=="True" for c in p.get("status",{}).get("conditions",[]))]

    def delete_catalog(self):
        self.deployment("catalog")
        ready = self.ready_catalog()
        if not ready:
            raise RuntimeError("no ready catalog pod to replace")
        pod = sorted(ready,key=lambda p:p["metadata"]["name"])[0]
        meta = pod["metadata"]
        self.call(self.pods+"/"+meta["name"],"DELETE",{"apiVersion":"v1","kind":"DeleteOptions",
                  "gracePeriodSeconds":0,"preconditions":{"uid":meta["uid"]}})
        return meta["uid"],len(ready)

    def wait_replacement(self, uid, count, seconds=75):
        end = time.monotonic()+seconds
        while time.monotonic()<end:
            ready = self.ready_catalog()
            if len(ready)>=count and all(p["metadata"]["uid"]!=uid for p in ready):
                return
            time.sleep(.5)
        raise TimeoutError("replacement did not become Ready")

    def snapshot(self):
        d=self.deployment("catalog")
        return {"desired":d["spec"]["replicas"],"ready":d.get("status",{}).get("readyReplicas",0)}
