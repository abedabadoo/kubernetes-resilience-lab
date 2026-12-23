# Operator runbook

## Safety before running

The only supported destructive environment is the throwaway kind cluster named
`resilience-lab`, with namespaces `resilab-baseline` and `resilab-hardened`.
Do not change the context or reapply these permissions to production. Setup refuses
an existing cluster with that name. The caller must have Docker/kind permissions;
no cloud account, API keys, or paid provisioned infrastructure is needed.

Use an exclusive lab session. Do not run simultaneous experiments in the same
namespace or reconfigure a deployment during an experiment. The runner records
original dependency replica count, but concurrent manual or GitOps changes could
be overwritten by its restoration.

## If setup fails

```bash
kind get clusters
kubectl --context kind-resilience-lab get nodes
kubectl --context kind-resilience-lab get pods -A
kubectl --context kind-resilience-lab -n resilab-hardened describe pod -l app=catalog
```

ImagePullBackOff: ensure `kind load docker-image resilience-lab:local --name resilience-lab`
succeeded. Image pull policy is Never to avoid accidental remote images. PSS
rejection: inspect events and correct the manifest; do not relax security controls.
Check CPU/memory allocation before increasing traffic.

## If failure restoration does not happen

A controlled fault should restore on completion or handled error. If the driver
process, node or API is killed, its finally block cannot be relied upon. Restore
only this named laboratory (default dependency count one):

```bash
kubectl --context kind-resilience-lab -n resilab-baseline scale deploy/recommendations --replicas=1
kubectl --context kind-resilience-lab -n resilab-hardened scale deploy/recommendations --replicas=1
kubectl --context kind-resilience-lab -n resilab-baseline rollout status deploy/recommendations
kubectl --context kind-resilience-lab -n resilab-hardened rollout status deploy/recommendations
```

If evidence says RESTORE_FAILED, stop subsequent experiments. Save the existing
JSON and events before resetting. Do not use a passing rerun to erase invalid evidence.

## HPA and Prometheus

The optional HPA install pins metrics-server v0.7.2 and disables kubelet TLS
verification in the ephemeral kind metrics-server only, not the API client. This
is a development accommodation, unsuitable for a production deployment. Do not
repeat installation on an old cluster. Inspect `kubectl --context kind-resilience-lab
-n resilab-hardened get hpa` and `top pods` before the burst. CPU requests are
required for utilization-based scaling. HPA needs time to measure CPU and create
Ready replicas; no immediate scale response is expected.

The optional Prometheus manifest has namespaced Pod read RBAC for discovery
rather than cluster-admin. Metrics exclude client drops, miss never-received
requests, and reflect completion-time exposure rather than offered-time windows.
Use the in-cluster driver as the authority for experiment SLIs. Prometheus uses
ephemeral storage; export artifacts if persistence is needed.

## Cleanup

```bash
bash scripts/cluster.sh teardown
```

This deletes the dedicated cluster, not other Docker workloads or Kubernetes
contexts. It does not delete the evidence files. The local image remains cached.
