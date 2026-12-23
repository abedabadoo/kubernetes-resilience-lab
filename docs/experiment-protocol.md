# Experimental protocol

## Reproducibility and comparison

Choose a fresh named kind cluster and fixed image content, identical resource
requests/limits, rate, timing and measurement capacity. Use the same host conditions
and comparable server versions. Run baseline and hardened sequentially to avoid
competition for CPU. Retain the raw evidence and compare only identical
configurations, environments and scenarios. Repeat with alternating order to study
host drift, ten or more independent repetitions if formal comparisons are needed,
and report dispersion/confidence intervals rather than cherry-picking.

The included short local run is one reproducibility checkpoint, not a power analysis.
A local failure is a backend 503; a cluster failure scales the backend to zero.
Do not combine these populations or treat them as equivalent network failure modes.

## Phases and clocks

Events are monotonic offsets from the driver start. A warmup period is excluded from
comparisons. After the baseline observation, the driver records fault intent,
confirmation, restoration intent, readiness, and end. The fault window starts
only after the controller confirms the scale change. For Pod loss, the recovery
window begins at delete intent because the Deployment controller immediately
handles replacement. For burst, restoration is a return to normal offered rate,
not a promise all HPA replicas have scaled down.

Requests are assigned to half-open intervals by offered time. A late completion
may occur just beyond its phase boundary. This avoids hiding in-flight work but
introduces small boundary effects. Client-side classification is authoritative.
The command response time after fault intent is counted as injection/transition
rather than silently included in a steady outage. The experiment continues to
offer requests through injection and restoration.

## Evidence and calculations

Each sample includes the monotonic offer offset, measured latency (or null for a
client drop), HTTP status when received, and outcome:

- full: 200 and exact product fields plus nonempty recommendation list.
- degraded: 200 and exact product fields plus explicit warning and empty feature.
- failed: any non-200, malformed contract, transport failure, or worker error.
- client_drop: scheduler missed an arrival or exhausted concurrency budget;
  no fictitious latency is assigned.

Quantiles use nearest rank over all completed request latencies, including errors,
and exclude only client drops. A fast error may improve p95; latency alone is not a
reliability measure. Both error budgets use all offered arrivals and a 300 ms
latency condition. A successful response above this limit is bad for both relevant
budgets. Recovery windows require five samples each and 95% timely full-quality,
with three consecutive windows needed. Recovery is censored if not confirmed by
the end, rather than reporting zero.

A run is invalid when control actions or restoration fail, the baseline has fewer
than 20 offered requests or less than 95% timely full quality, the settled fault
phase has too few observations, measurement saturates above 1% client drops, or
full recovery was not observed. The runner still returns available raw evidence
for postmortem analysis.

## Hypotheses and limits

H1 (dependency outage): baseline fails at least one request, hardened produces
explicitly degraded results, hardened timely-usable rate exceeds baseline, and
hardened full-quality rate remains below 95%. A test can fail H1 without invalidating
the underlying measurement. CI asserts H1 when running the outage experiment.

H2 (catalog Pod loss): compare recovery-phase timely usability and latency along
with replacement confirmation. Pod scheduling and traffic routing introduce real
variance; no forced numerical pass threshold is claimed for H2.

H3 (burst): compare higher-load timely usability, dropped requests, peak desired
replicas, ready replicas, and normal-rate recovery. A flat HPA desired replica series
is evidence of no observed scale-up, not a test success. CPU values are not stored
as time series; HPA/status dumps are supplementary diagnostics. A stronger
capacity evaluation would capture node saturation, actual CPU samples, queue depth,
autoscaler conditions and multiple load steps.

A production study would add repeated experiments, load distribution verification,
real persistence, state correctness, trace propagation, regional failure modeling,
and historical SLO design. None is claimed by this repository.
