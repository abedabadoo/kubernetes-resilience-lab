#!/usr/bin/env bash
# Explicitly isolated local cluster; no current-context mutation commands.
set -euo pipefail
cd "$(dirname "$0")/.."
NAME=resilience-lab
CTX=kind-resilience-lab
k() { kubectl --context "$CTX" "$@"; }
case "${1:-}" in
  setup)
    for c in kind docker kubectl; do command -v "$c" >/dev/null || { echo "missing $c" >&2; exit 1; }; done
    # Refuse to reuse a pre-existing named cluster without an explicit teardown.
    if kind get clusters | grep -Fxq "$NAME"; then
      echo "Cluster $NAME already exists; use teardown or a fresh host." >&2; exit 1
    fi
    kind create cluster --name "$NAME" --config k8s/kind.yaml --wait 180s
    docker build -t resilience-lab:local .
    kind load docker-image resilience-lab:local --name "$NAME"
    for variant in baseline hardened; do
      k apply -k "k8s/overlays/$variant"
      for deployment in recommendations catalog driver; do
        k -n "resilab-$variant" rollout status "deployment/$deployment" --timeout=180s
      done
    done
    ;;
  autoscaling)
    kind get clusters | grep -Fxq "$NAME" || { echo "Named lab cluster missing" >&2; exit 1; }
    # Pinned upstream release; insecure kubelet TLS is scoped to ephemeral kind only.
    k apply -f https://github.com/kubernetes-sigs/metrics-server/releases/download/v0.7.2/components.yaml
    k -n kube-system patch deployment metrics-server --type=json -p='[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]'
    k -n kube-system rollout status deployment/metrics-server --timeout=180s
    k wait --for=condition=Available apiservice/v1beta1.metrics.k8s.io --timeout=120s
    k apply -f k8s/autoscaling.yaml
    # Wait for first nonempty CPU sample, not merely API registration.
    for i in $(seq 1 40); do
      if k -n resilab-hardened top pods --no-headers 2>/dev/null | grep -q catalog; then exit 0; fi
      sleep 3
    done
    echo "No catalog resource metrics" >&2; exit 1
    ;;
  run)
    kind get clusters | grep -Fxq "$NAME" || { echo "Named lab cluster missing" >&2; exit 1; }
    scenario="${2:-outage}"
    case "$scenario" in outage|pod-loss|burst) ;; *) echo "invalid scenario" >&2; exit 1 ;; esac
    mkdir -p evidence
    args=(--rate 15 --warmup 3 --baseline 8 --fault 12 --recovery 15)
    if [ "$scenario" = burst ]; then args=(--rate 15 --warmup 10 --baseline 15 --fault 100 --recovery 20 --burst-rate 100); fi
    for variant in baseline hardened; do
      k -n "resilab-$variant" exec deployment/driver -- python -m resilab.experiment --environment kubernetes --mode "$variant" --scenario "$scenario" "${args[@]}" >"evidence/$scenario-$variant.json"
    done
    extra=()
    if [ "$scenario" = outage ]; then extra=(--require-outage-hypothesis); fi
    python3 -m resilab.compare "evidence/$scenario-baseline.json" "evidence/$scenario-hardened.json" "${extra[@]}" --output "evidence/$scenario-comparison.json"
    ;;
  teardown)
    kind delete cluster --name "$NAME"
    ;;
  *) echo "Usage: $0 setup|autoscaling|run [outage|pod-loss|burst]|teardown" >&2; exit 2 ;;
esac
