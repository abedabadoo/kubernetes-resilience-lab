"""Failure orchestration and evidence, independent of wall-clock alignment."""
from __future__ import annotations
import argparse
import json
import os
import platform
import sys
import threading
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from .measurement import Load, recovery, summarize, window
from .service import LabServer

def stamp():
    return datetime.now(timezone.utc).isoformat()

class Local:
    """Real loopback HTTP workload; dependency returns 503 during the fault.
    Local mode deliberately does not emulate Kubernetes or assert cluster results.
    """
    def __init__(self, mode):
        self.backend=LabServer(("127.0.0.1",0),"recommendations",mode,"",0)
        self.catalog=LabServer(("127.0.0.1",0),"catalog",mode,f"http://127.0.0.1:{self.backend.server_port}")
        for s in (self.backend,self.catalog):
            threading.Thread(target=s.serve_forever,daemon=True).start()
        self.url=f"http://127.0.0.1:{self.catalog.server_port}/catalog"

    def down(self):
        self.backend.backend_healthy=False

    def up(self):
        self.backend.backend_healthy=True

    def close(self):
        for s in (self.catalog,self.backend):
            s.shutdown()
            s.server_close()

def run(mode, scenario="outage", environment="local-http", rate=15, warmup=3, baseline=8,
        fault_duration=12, recovery_duration=12, burst_rate=100, max_inflight=64):
    for value in (warmup, baseline, fault_duration, recovery_duration):
        if not 1 <= value <= 300:
            raise ValueError("phase duration must be 1–300 seconds")
    if baseline < 2 or recovery_duration < 6 or not 0 < rate <= 500 or not 0 < burst_rate <= 500:
        raise ValueError("invalid measurement configuration")
    if mode not in ("baseline","hardened") or scenario not in ("outage","pod-loss","burst"):
        raise ValueError("invalid experiment")
    if environment == "local-http":
        if scenario != "outage":
            raise ValueError("Pod and autoscaling experiments require a real cluster")
        target=Local(mode)
        url=target.url
    elif environment == "kubernetes":
        from .kube import Cluster
        target=Cluster()
        if target.namespace != "resilab-"+mode:
            raise RuntimeError("mode must match service account namespace")
        url="http://catalog:8080/catalog"
    else:
        raise ValueError("invalid environment")
    origin=time.monotonic()
    events={}
    infrastructure=[]
    errors=[]
    original=None
    changed=False
    started=stamp()
    load=Load(url,rate,max_inflight=max_inflight).start()
    try:
        events["load_start"]=time.monotonic()
        time.sleep(warmup)
        events["baseline_start"]=time.monotonic()
        time.sleep(baseline)
        events["fault_start"]=time.monotonic()
        if scenario=="outage":
            if environment=="kubernetes":
                d=target.deployment("recommendations")
                original=d["spec"]["replicas"]
                if original<1:
                    raise RuntimeError("dependency already unavailable")
                target.wait_backend(original)
                # Mark as changed BEFORE mutation: an API response may be lost.
                changed=True
                target.scale(0)
                target.wait_backend(0)
            else:
                changed=True
                target.down()
            events["fault_confirmed"]=time.monotonic()
            time.sleep(fault_duration)
            events["restore_start"]=time.monotonic()
            if environment=="kubernetes":
                target.scale(original)
                target.wait_backend(original,seconds=60)
            else:
                target.up()
            changed=False
            events["restored_ready"]=time.monotonic()
        elif scenario=="pod-loss":
            infrastructure.append({"offset_s":time.monotonic()-origin,**target.snapshot()})
            old_uid, count=target.delete_catalog()
            events["fault_confirmed"]=time.monotonic()
            events["restore_start"]=events["fault_start"] # controller initiates healing without operator intervention
            target.wait_replacement(old_uid,count)
            events["restored_ready"]=time.monotonic()
            infrastructure.append({"offset_s":time.monotonic()-origin,**target.snapshot(),"deleted_uid":old_uid})
        else:
            load.set_rate(burst_rate)
            events["fault_confirmed"]=time.monotonic()
            end=time.monotonic()+fault_duration
            while time.monotonic()<end:
                infrastructure.append({"offset_s":time.monotonic()-origin,**target.snapshot()})
                time.sleep(min(2,max(0,end-time.monotonic())))
            events["restore_start"]=time.monotonic()
            load.set_rate(rate)
            events["restored_ready"]=time.monotonic()
        time.sleep(recovery_duration)
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
    finally:
        if changed:
            try:
                if environment=="kubernetes":
                    target.scale(original)
                    target.wait_backend(original,seconds=60)
                else:
                    target.up()
            except Exception as exc:
                errors.append(f"RESTORE_FAILED: {exc}")
        events["end"]=time.monotonic()
        samples=load.stop()
        if load.error:
            errors.append(load.error)
        if environment=="local-http":
            target.close()
    phase={}
    for label, a, b in (("baseline","baseline_start","fault_start"),
                        ("injection","fault_start","fault_confirmed"),
                        ("fault","fault_confirmed","restore_start"),
                        ("recovery","restore_start","end"),
                        ("post_ready","restored_ready","end")):
        if a in events and b in events and events[b]>=events[a]:
            phase[label]=summarize(window(samples,events[a],events[b]))
    if "baseline" not in phase or phase["baseline"]["offered"] < 20 or (phase["baseline"]["timely_full_rate"] or 0)<.95:
        errors.append("baseline did not establish healthy full-quality service")
    # A saturated measurement agent invalidates an inference about system capacity.
    measured = window(samples, events.get("baseline_start",origin),events["end"])
    if not measured or sum(s.outcome=="client_drop" for s in measured)/len(measured)>.01:
        errors.append("client saturation or missing samples; capacity inference invalid")
    if scenario in ("outage","burst") and (phase.get("fault",{}).get("offered",0)<20):
        errors.append("insufficient settled fault-phase observations")
    recover=None
    if "restore_start" in events:
        recover=recovery(samples,events["restore_start"],events["end"])
    if recover is None:
        errors.append("full-quality recovery not observed within measurement horizon")
    return {"schema_version":1,"experiment":scenario,"variant":mode,"environment":environment,
            "started_utc":started,"completed_utc":stamp(),"system":platform.platform(),
            "configuration":{"rate_rps":rate,"burst_rps":burst_rate,"max_inflight":max_inflight,
                             "warmup_s":warmup,"baseline_s":baseline,"fault_s":fault_duration,"recovery_s":recovery_duration,
                             "latency_slo_ms":300,"availability_target":.99,"quality_target":.95,
                             "recovery_window_s":2,"recovery_streak_windows":3,"recovery_min_samples":5},
            "valid":not errors,"errors":errors,
            "events":{k:round(v-origin,6) for k,v in events.items()},
            "phases":phase,"confirmed_full_recovery_s":recover,"infrastructure":infrastructure,
            "samples":[{**asdict(s),"at":round(s.at-origin,6)} for s in samples]}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--environment",choices=["local-http","kubernetes"],default="local-http")
    p.add_argument("--mode",choices=["baseline","hardened"],required=True)
    p.add_argument("--scenario",choices=["outage","pod-loss","burst"],default="outage")
    p.add_argument("--rate",type=float,default=15)
    p.add_argument("--warmup",type=float,default=3)
    p.add_argument("--baseline",type=float,default=8)
    p.add_argument("--fault",type=float,default=12)
    p.add_argument("--recovery",type=float,default=12)
    p.add_argument("--burst-rate",type=float,default=100)
    p.add_argument("--max-inflight",type=int,default=64)
    p.add_argument("--output",type=Path)
    args=p.parse_args()
    result=run(args.mode,args.scenario,args.environment,args.rate,args.warmup,args.baseline,args.fault,args.recovery,args.burst_rate,args.max_inflight)
    output=json.dumps(result,allow_nan=False,separators=(",",":"))+"\n"
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        temp=args.output.with_suffix(".tmp")
        temp.write_text(output)
        os.replace(temp,args.output)
    else:
        sys.stdout.write(output)
    if not result["valid"]:
        print("INVALID: "+"; ".join(result["errors"]),file=sys.stderr)
        return 2
    return 0

if __name__=="__main__":
    raise SystemExit(main())
