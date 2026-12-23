# Kubernetes Resilience Lab

**Measure what survives, not just what restarts.** A reproducible fault-experiment
platform for a two-service catalog workload, with baseline and hardened deployments,
client-side SLO accounting, failure injection, and machine-readable evidence.

This is an independent engineering reference laboratory. It does not contain employer
source or represent a production deployment. The committed results are a real loopback
HTTP experiment; Kubernetes-specific hypotheses require execution on a real cluster.

## Problem

A container can be Running while a customer-facing request fails. Conversely, a service
can return HTTP 200 while providing an incomplete experience. The experiment separates
availability, correctness, and feature quality and tests whether explicit degradation
reduces customer-visible failure during an optional dependency outage.

```mermaid
flowchart LR
    D["Experiment driver<br/>fixed arrival rate; client-side SLOs"]
    S["Catalog ClusterIP service"]
    P["Catalog pods<br/>readiness + request metrics"]
    R["Recommendations service"]
    B["Optional recommendations pod"]
    K["Kubernetes API<br/>namespace-scoped RBAC"]
    E["Raw samples + phase evidence"]
    M["Prometheus<br/>per-pod metrics"]
    D --> S --> P --> R --> B
    D -->|"scale down / delete one catalog pod"| K
    K -.-> B
    K -.-> P
    D --> E
    P -.-> M
```

The comparison holds the catalog contract and synthetic CPU cost constant. It changes
only the intentionally chosen resilience measures. For dependency failures, the
recommendations service has one replica on both sides; the hardened frontend confines
optional calls to a short socket timeout and 12 concurrent attempts, returns an explicit
degraded state, and never claims the missing recommendations exist.

| Mechanism | Baseline | Hardened |
|---|---|---|
| Catalog replicas | 1 | 2; soft hostname spread |
| Optional dependency | Dependency required for successful response | Bounded call; clearly marked degraded result |
| Deployment updates | Default rolling update | Zero planned unavailable, one surge |
| Voluntary disruption | No PDB | Minimum one available frontend |
| CPU scaling | Fixed | Optional CPU HPA: 2–5 replicas |
| Container security | Non-root, no workload token, restricted PSS | Same |

The combined comparison is not an ablation study; the report cannot isolate the effect
of each mechanism. For the dependency experiment, differences in response contract
are deliberate and degradation is **not** counted as full quality.

## Verified evidence: real local HTTP experiment

The recorded run uses two actual HTTP servers with 15 offered requests per second,
a four-second injected 503 outage, and eight seconds of recovery measurement, with
both variants exercised sequentially. It does not run Kubernetes, kill pods, or
simulate scheduler/controller behavior. The raw observations and comparison are
committed under [results/local-http](results/local-http/).

| Settled outage window | Baseline | Hardened |
|---|---:|---:|
| Offered requests | 60 | 60 |
| Failed responses | 59 | 0 |
| Explicitly degraded responses | 0 | 59 |
| Full-quality responses | 1 | 1 |
| Timely usable (≤300 ms) | 1.67% | 100% |
| Timely full-quality | 1.67% | 1.67% |
| Client drops | 0 | 0 |
| p95 end-to-end request latency | 10.29 ms | 11.68 ms |
| Confirmed full-quality recovery | 6 s | 6 s |

A request offered just before restoration can finish after restoration; phase
assignment uses offered time. The data therefore contains one full-quality request
during each four-second outage window. Recovery is the **end of three consecutive
two-second healthy windows**, not an assertion that restoration took six seconds.

The measured timely-usable improvement is **98.33 percentage points**. The full-quality
SLO remains violated; degrading optional recommendations preserved a usable product
response, not the complete experience. These are descriptive results from one small
controlled run, not a statistically generalizable production SLA.

## Reproduce without Kubernetes

Requirements: Python 3.11+; no third-party Python runtime packages.

```bash
make test
make demo
```

On Windows or without Make:

```bash
python -m unittest discover -s tests -v
python -m resilab.experiment --mode baseline --warmup 1 --baseline 4 --fault 4 --recovery 8 --output evidence/local-baseline.json
python -m resilab.experiment --mode hardened --warmup 1 --baseline 4 --fault 4 --recovery 8 --output evidence/local-hardened.json
python -m resilab.compare evidence/local-baseline.json evidence/local-hardened.json --require-outage-hypothesis
```

A nonzero experiment exit reports invalid/incomplete evidence. A failed hypothesis
is also nonzero when explicitly requested. Do not cherry-pick repeated runs.

## Run on Kubernetes

Requirements: Docker, kind, kubectl, Python, Bash; three-node kind cluster
(control plane plus two workers). A machine with approximately 4 CPUs and 8 GB
available to Docker is a practical starting point, not a measured minimum.
The command intentionally refuses to reuse an existing named lab cluster.

```bash
bash scripts/cluster.sh setup
bash scripts/cluster.sh run outage
bash scripts/cluster.sh run pod-loss

# Optional: dedicated local metrics-server and burst experiment
bash scripts/cluster.sh autoscaling
bash scripts/cluster.sh run burst

bash scripts/cluster.sh teardown
```

The driver runs **inside** the cluster and calls the ClusterIP Service, not a
port-forward that pins requests to a single Pod. The driver uses the same clock for
control events and request-offer timestamps, avoids hidden executor queues, and
stores counts for requests dropped by the measurement client. The script leaves
results in `evidence/`.

| Scenario | Intervention | Hypothesis | Evidence |
|---|---|---|---|
| `outage` | Scale recommendations to zero; restore original replica count | Hardened catalog preserves the core product response but loses full feature quality | Fault, recovery, and post-ready samples; both error budgets |
| `pod-loss` | Delete one Ready catalog Pod using its UID as a precondition | Replica redundancy reduces client-visible disruption | Offered requests during the replacement and confirming recovery window; new Ready replica |
| `burst` | Raise offered request rate from 15 to 100 RPS for 100 seconds | HPA may add capacity with measurable scaling lag | Client latency, failures, drops, requested/ready replica series, comparison |

A Pod deletion models a controlled Pod loss rather than a PDB-respecting eviction
or node crash. HPA scale-up is an empirical question; if CPU never reaches its
target, no scale-up is demonstrated. A client-limited run is invalid rather than
evidence of infrastructure saturation. Restore behavior, load limits, and
interpretation are detailed in [the experiment protocol](docs/experiment-protocol.md).

## SLO specification

- **Availability SLI:** timely usable responses / all offered requests.
- **Quality SLI:** timely full-quality responses / all offered requests.
- **Targets:** 99% availability, 95% full quality; latency boundary 300 ms.
- **Burn rate:** observed bad fraction divided by allowed bad fraction (1% or
  5%). This is a phase-level normalized burn, not a production paging rule.
- **Recovery:** at least 95% timely full-quality in each of three consecutive
  two-second windows, each containing at least five offered requests.
- **Validity:** require a healthy baseline, adequate samples, recovery observed,
  and no more than 1% client drops; otherwise return invalid evidence.

See [the methodology](docs/experiment-protocol.md) for missing data, sample
classification and limitations. The controller preserves raw data to support
independent review.

## Prometheus and release safety

Server metric names match [SLO Release Gate](https://github.com/abedabadoo/slo-release-gate):
`http_requests_total` (status and quality dimensions) and
`http_request_duration_seconds` (classic histogram). The optional monitoring
manifest discovers individual catalog Pods using a namespaced read-only identity.

```bash
kubectl --context kind-resilience-lab apply -f k8s/observability.yaml
kubectl --context kind-resilience-lab -n resilab-observe rollout status deploy/prometheus
kubectl --context kind-resilience-lab -n resilab-observe port-forward svc/prometheus 9090:9090
```

[examples/release-policy.json](examples/release-policy.json) is compatible with
Release Gate's policy schema and treats degraded responses as failures of **full
quality**, even with HTTP 200. It is an illustrative starting point; a live promotion
needs concurrent stable and canary traffic, immutable revision identifiers, adequate
scrape and traffic windows, and deployment-orchestrator enforcement. The sequential
experiment is **not** a live canary evaluation. Client-side drops are not visible in
server counters, so keep the external SLI as an independent gate.

## CI and verification boundary

- 35 local tests passing: response contracts, live HTTP failure and recovery,
  client saturation, SLO accounting, recovery streaks, invalid comparisons and
  Kubernetes API safety guards.
- YAML parsed locally; Kubernetes resource admission and runtime behavior require
  cluster execution. The code includes a CI workflow that builds and loads the
  container, starts kind, runs outage and Pod-loss experiments, records artifacts,
  and tears down. Optional HPA experiment runs via workflow dispatch.
- The workflow is configured, **not represented as having passed** until verified
  from hosted execution. Docker/kind were not available in the authoring environment.
- Monitoring deployment and release-gate policy were statically reviewed; the policy
  schema was validated against the actual Release Gate parser. They were not run
  against a live Prometheus cluster here.

## Design notes

- [Architecture decisions and trade-offs](docs/architecture.md)
- [Experiment protocol and measurement semantics](docs/experiment-protocol.md)
- [Operator runbook and safety boundaries](docs/runbook.md)

This repository is MIT licensed.
