# Architecture and technical decisions

## ADR 001: Keep meaningful service semantics in the fault experiment

The catalog returns a static product record and optional recommendations. Both
variants execute the same product computation. A baseline frontend propagates
recommendation failure as an HTTP 502. The hardened frontend has a smaller optional
call timeout and semaphore bulkhead and returns the original product with an explicit
degradation marker and empty recommendations. The code contains no order, payment,
persistent database, or retryable mutation. No degraded response may claim that a
missing business operation succeeded.

**Alternative:** count every 200 as a success. Rejected because it masks missing
features. The load agent independently validates the exact core record and schema.

**Trade-off:** quality degrades and users lose the optional feature. The local
benchmark uses 503 responses rather than artificially slow connections, so it does
not establish the benefit of the timeout or bulkhead in isolation. Add a delayed
dependency experiment and one-mechanism-at-a-time controls before making that claim.

## ADR 002: Prefer external open-loop measurements

A continuous request scheduler offers traffic at a fixed interval regardless of
prior completions. A bounded semaphore rejects work at the generator when concurrency
is saturated; a missed arrival contributes to the denominator. End-to-end latency
starts at scheduled offer, not when a worker obtains a connection. Nonzero client
drops are reported explicitly; excessive drops invalidate capacity inference.

**Alternative:** sequential closed-loop benchmark. Rejected because a slow service
reduces its offered load, masking peak demand.

**Limit:** this is Python/thread based and bounded; not a high-throughput distributed
load generator. It measures request-level synthetic HTTP semantics, not actual user
sessions, and socket timeout is per I/O operation rather than a universal absolute
end-to-end deadline. Production benchmarking should use a dedicated driver and
validate independent generator capacity.

## ADR 003: Small failure blast radius plus real control events

The driver runs in its variant namespace with a dedicated identity and explicit
opt-in. It uses only the in-cluster API with a verified CA, restricts scaling to
one named deployment, checks target labels, and deletes a single listed Ready Pod
using a Kubernetes UID precondition, avoiding name-reuse races. Restore is attempted
in finally even when a scale response times out. API failures remain in the report.

**Alternative:** grant cluster-admin or shell out against whatever kube-context the
developer happens to use. Rejected. Namespace-level Pod delete is still powerful;
RBAC cannot constrain the operation to our custom selector. Never reuse this
identity outside the disposable experiment namespace.

## ADR 004: Deployment resilience without false PDB claims

The hardened catalog uses two replicas, a topology-spread preference, separate
liveness/readiness checks, restricted PSS, RollingUpdate limits, and a PDB. Readiness
does not depend on optional recommendations. The same safe container settings apply
to the baseline to isolate its response and redundancy behavior. The Pod-loss
experiment directly deletes a Pod and intentionally bypasses PDB protection. PDBs
apply to voluntary disruptions via eviction, not every failure type.

**Alternative:** simulate complete worker-node failure. Not claimed. Multi-zone
resilience and quorum systems require actual failure-domain tests and a stateful
workload. A soft spread rule on kind is not a guarantee of independent hardware.

## ADR 005: Evidence is not a deployment decision

We distinguish availability budget from full-quality budget. The raw samples,
phase boundaries, configuration, status and invalidity reasons are retained with
each report. The separate SLO Release Gate repository can consume compatible
Prometheus telemetry; immutable labels and concurrent canary traffic must be
established for live release evaluation. The experiment driver never promotes or
rolls back a software version.

**Alternative:** generate a screenshot of a green dashboard only. Rejected. The
quality deficit is a feature of the result and is not suppressed.

## Technical references

- [Kubernetes disruptions and PDBs](https://kubernetes.io/docs/concepts/workloads/pods/disruptions/)
- [Kubernetes HPA](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)
- [kind quick start / loading images](https://kind.sigs.k8s.io/docs/user/quick-start/)
