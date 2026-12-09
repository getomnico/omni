#!/usr/bin/env bash
# Installs the chart on a throwaway kind cluster with the published images at
# the chart's appVersion, then upgrades it. Checks that every pod becomes
# Ready, that web answers on /health, and that the upgrade runs the migrator
# again. Needs docker, kind, kubectl and helm.
#
# Usage: infra/helm/omni/ci/install-test.sh
# Set KEEP_CLUSTER=1 to leave the cluster running afterwards.
set -euo pipefail

CHART="$(cd "$(dirname "$0")/.." && pwd)"
CLUSTER="${CLUSTER:-omni-chart-test}"
RELEASE=omni
TIMEOUT="${TIMEOUT:-20m}"
CONTEXT="kind-$CLUSTER"
# Not 3000, which a local dev stack usually holds.
LOCAL_PORT="${LOCAL_PORT:-18080}"
PF_PID=

for tool in docker kind kubectl helm; do
  command -v "$tool" >/dev/null || { echo "$tool is required" >&2; exit 1; }
done

if kind get clusters | grep -qx "$CLUSTER"; then
  echo "kind cluster $CLUSTER already exists; delete it or set CLUSTER" >&2
  exit 1
fi

k() { kubectl --context "$CONTEXT" "$@"; }

show_state() {
  k get all,pvc,events -o wide || true
  for pod in $(k get pods -o name); do
    echo "--- $pod"
    k describe "$pod" || true
    k logs "$pod" --all-containers --tail=100 || true
  done
}

cleanup() {
  local status=$?
  [ -n "$PF_PID" ] && kill "$PF_PID" 2>/dev/null || true
  if [ "$status" -ne 0 ]; then
    echo "install test failed; cluster state:" >&2
    show_state >&2
  fi
  if [ "${KEEP_CLUSTER:-0}" = 1 ]; then
    echo "keeping cluster $CLUSTER (kind delete cluster --name $CLUSTER)"
  else
    kind delete cluster --name "$CLUSTER"
  fi
  exit "$status"
}

kind create cluster --name "$CLUSTER" --wait 120s
trap cleanup EXIT

echo "== helm install"
helm --kube-context "$CONTEXT" install "$RELEASE" "$CHART" \
  --wait --wait-for-jobs --timeout "$TIMEOUT" \
  --set encryption.key="$(openssl rand -base64 48)" \
  --set encryption.salt="$(openssl rand -hex 16)" \
  --set postgresql.auth.password="$(openssl rand -hex 16)"

echo "== waiting for every pod to be Ready"
k wait pod --for=condition=Ready --timeout=300s \
  -l app.kubernetes.io/instance="$RELEASE" \
  --field-selector=status.phase!=Succeeded
k get pods -o wide

echo "== checking web /health"
web_port="$(k get svc "$RELEASE-web" -o jsonpath='{.spec.ports[0].port}')"
k port-forward "svc/$RELEASE-web" "$LOCAL_PORT:$web_port" >/dev/null 2>&1 &
PF_PID=$!
healthy=
for _ in $(seq 1 30); do
  if curl -sf "http://localhost:$LOCAL_PORT/health"; then
    echo
    healthy=1
    break
  fi
  sleep 2
done
kill "$PF_PID" 2>/dev/null || true
PF_PID=
[ -n "$healthy" ] || { echo "web did not answer on /health" >&2; exit 1; }

echo "== helm upgrade"
helm --kube-context "$CONTEXT" upgrade "$RELEASE" "$CHART" \
  --reuse-values --set config.logLevel=debug \
  --wait --wait-for-jobs --timeout "$TIMEOUT"

# The Job name carries the release revision, so the upgrade replaces r1 with
# r2: Helm deletes r1 because it is no longer in the manifest.
k get jobs -l app.kubernetes.io/component=migrator
k wait --for=condition=Complete --timeout=60s "job/$RELEASE-migrator-r2"

echo "install test passed"
