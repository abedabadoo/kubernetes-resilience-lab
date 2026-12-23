"""Compare compatible experiment evidence; don't conflate availability with quality."""
from __future__ import annotations
import argparse
import json
from pathlib import Path

def compare(baseline,hardened):
    for key,value in (("baseline",baseline),("hardened",hardened)):
        if value.get("schema_version")!=1 or value.get("variant")!=key or not value.get("valid"):
            raise ValueError(f"{key} experiment is invalid or missing")
    for field in ("environment","experiment","configuration"):
        if baseline[field]!=hardened[field]:
            raise ValueError(f"incompatible evidence: {field}")
    scenario=baseline["experiment"]
    phase = "recovery" if scenario=="pod-loss" else "fault"
    b,h=baseline["phases"][phase],hardened["phases"][phase]
    if min(b["offered"],h["offered"]) < 20:
        raise ValueError("insufficient observations")
    result={"environment":baseline["environment"],"experiment":scenario,"phase":phase,
            "baseline":b,"hardened":h,"baseline_recovery_s":baseline["confirmed_full_recovery_s"],
            "hardened_recovery_s":hardened["confirmed_full_recovery_s"],
            "usable_delta_pp":round(100*(h["timely_usable_rate"]-b["timely_usable_rate"]),2),
            "full_quality_delta_pp":round(100*(h["timely_full_rate"]-b["timely_full_rate"]),2),
            "baseline_peak_desired":max((x["desired"] for x in baseline["infrastructure"]),default=None),
            "hardened_peak_desired":max((x["desired"] for x in hardened["infrastructure"]),default=None)}
    # A positive result needs actual evidence of the dependency outage, useful
    # fallback responses, and a separately visible quality deficit.
    result["outage_hypothesis_supported"]=(b["failed"]>0 and h["degraded"]>0 and
        h["timely_usable_rate"]>b["timely_usable_rate"] and h["timely_full_rate"]<.95) if scenario=="outage" else None
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("baseline",type=Path)
    p.add_argument("hardened",type=Path)
    p.add_argument("--require-outage-hypothesis",action="store_true")
    p.add_argument("--output",type=Path)
    args=p.parse_args()
    try:
        result=compare(json.loads(args.baseline.read_text()),json.loads(args.hardened.read_text()))
    except (ValueError, KeyError, TypeError, OSError) as exc:
        p.exit(2,f"INVALID COMPARISON: {exc}\n")
    output=json.dumps(result,indent=2,allow_nan=False)+"\n"
    if args.output: args.output.write_text(output)
    print(output,end="")
    return 2 if args.require_outage_hypothesis and result["outage_hypothesis_supported"] is not True else 0

if __name__=="__main__":
    raise SystemExit(main())
