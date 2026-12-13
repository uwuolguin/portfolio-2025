#!/bin/bash
set -e

# =============================================================================
# restart-staggered.sh — restart every workload ONE AT A TIME
#
# Why not `kubectl rollout restart` on everything at once:
# with maxSurge: 1, old and new pods coexist during a rollout, so their memory
# REQUESTS add up. Restarting all 16 workloads in the same second pushed the
# 4GB node past its allocatable memory: pods sat in Pending with
# "Insufficient memory" and dependents (consumer) crashed because Redpanda and
# Temporal were restarting at the same moment.
#
# Here each workload is restarted, then we wait for its rollout to finish
# (new pod Ready, old pod gone) before touching the next one. Order follows
# dependencies: databases first, then the services that use them, nginx last.
# =============================================================================

NAMESPACE="portfolio"
PAUSE=5   # seconds between workloads, lets memory settle after the old pod exits

BLUE='\033[0;34m'; GREEN='\033[0;32m'; RED='\033[0;31m'; NC='\033[0m'
log_info()    { printf '%b\n' "${BLUE}[INFO]${NC} $1"; }
log_success() { printf '%b\n' "${GREEN}[OK]${NC} $1"; }
log_error()   { printf '%b\n' "${RED}[ERROR]${NC} $1"; }

# kind/name:timeout_seconds
WORKLOADS=(
  "statefulset/postgres-primary:240"
  "statefulset/postgres-replica:300"
  "deployment/redis:60"
  "deployment/minio:90"
  "deployment/libretranslate:300"
  "deployment/image-service:180"
  "deployment/temporal:180"
  "deployment/temporal-ui:60"
  "deployment/temporal-worker:120"
  "statefulset/redpanda:180"
  "deployment/consumer:90"
  "deployment/backend:300"
  "statefulset/loki:120"
  "daemonset/alloy:60"
  "deployment/grafana:120"
  "deployment/nginx:60"
)

FAILED=0

for entry in "${WORKLOADS[@]}"; do
  workload="${entry%%:*}"   # everything before the colon
  timeout="${entry##*:}"    # everything after the colon

  log_info "Restarting $workload (max ${timeout}s)..."
  kubectl rollout restart "$workload" -n "$NAMESPACE"

  if kubectl rollout status "$workload" -n "$NAMESPACE" --timeout="${timeout}s"; then
    log_success "$workload restarted"
  else
    # Keep going: one slow workload should not leave the rest un-restarted.
    log_error "$workload did not finish within ${timeout}s"
    kubectl get pods -n "$NAMESPACE" -o wide | grep "${workload#*/}" || true
    FAILED=1
  fi

  sleep "$PAUSE"
done

echo ""
kubectl get pods -n "$NAMESPACE"

if [ "$FAILED" -eq 1 ]; then
  log_error "Some workloads did not finish restarting, see above"
  exit 1
fi

log_success "All workloads restarted one by one"