#!/usr/bin/env bash
# SeatSurge on a local kind cluster: create the cluster, ingress-nginx and metrics-server, load the images,
# install the Helm chart with dev data stores, seed, and smoke-test through the Ingress.
#
#   make kind-up        # needs kind, kubectl and helm on PATH (see docs/kubernetes.md)
#   make kind-down      # delete the cluster
#
# The app is then at http://localhost:8088 (the Compose stack keeps :8080).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
# shellcheck source=lib/python.sh
source scripts/lib/python.sh   # sets PY

CLUSTER=seatsurge
NAMESPACE=seatsurge
INGRESS_NGINX_VERSION=controller-v1.14.1
METRICS_SERVER_VERSION=v0.8.0
IMAGES=(auth catalog booking worker frontend)
BASE=http://localhost:8088

for tool in kind kubectl helm docker; do
  command -v "$tool" >/dev/null || { echo "ERROR: $tool not found on PATH (see docs/kubernetes.md)" >&2; exit 1; }
done
say() { printf '\n\033[1m%s\033[0m\n' "$*"; }

say "1. kind cluster '$CLUSTER'"
kind get clusters | grep -qx "$CLUSTER" || kind create cluster --config deploy/kind/cluster.yaml --wait 120s
# Every kubectl/helm call below passes --context explicitly as well: this script must never touch whatever
# cluster the shell happens to point at (e.g. a cloud cluster in ~/.kube/config).
CTX="kind-$CLUSTER"
kubectl config get-contexts -o name | grep -qx "$CTX" || { echo "ERROR: context $CTX not found" >&2; exit 1; }
kubectl() { command kubectl --context "$CTX" "$@"; }
helm() { command helm --kube-context "$CTX" "$@"; }

say "2. ingress-nginx $INGRESS_NGINX_VERSION and metrics-server $METRICS_SERVER_VERSION"
kubectl apply -f "https://raw.githubusercontent.com/kubernetes/ingress-nginx/$INGRESS_NGINX_VERSION/deploy/static/provider/kind/deploy.yaml" >/dev/null
kubectl apply -f "https://github.com/kubernetes-sigs/metrics-server/releases/download/$METRICS_SERVER_VERSION/components.yaml" >/dev/null
# kind's kubelets use self-signed certificates.
kubectl -n kube-system patch deployment metrics-server --type=json \
  -p '[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]' >/dev/null || true
kubectl -n ingress-nginx wait --for=condition=available deployment/ingress-nginx-controller --timeout=180s

say "3. Build and load images"
docker compose --env-file .env -f deploy/compose/docker-compose.yml --profile core build "${IMAGES[@]}" >/dev/null
for image in "${IMAGES[@]}"; do kind load docker-image "seatsurge/$image:dev" --name "$CLUSTER" >/dev/null; done

say "4. Helm install (dev data stores, generated secrets)"
kubectl get namespace "$NAMESPACE" >/dev/null 2>&1 || kubectl create namespace "$NAMESPACE" >/dev/null
# Reuse the release's secrets on re-runs; otherwise generate fresh random ones (never printed).
if kubectl -n "$NAMESPACE" get secret seatsurge-secrets >/dev/null 2>&1; then
  secret_args=(--reuse-values)
else
  secret_args=()
  for key in postgres-password auth-db-password catalog-db-password booking-db-password redis-password \
             rabbitmq-password; do
    secret_args+=(--set "secrets.values.$key=$("${PY[@]}" -c 'import secrets; print(secrets.token_urlsafe(24))')")
  done
  secret_args+=(--set "secrets.values.rabbitmq-user=seatsurge")
fi
helm upgrade --install seatsurge deploy/helm/seatsurge -n "$NAMESPACE" \
  -f deploy/helm/seatsurge/values-kind.yaml "${secret_args[@]}" --wait --timeout 10m

say "5. Seed and smoke test through the Ingress"
kubectl -n "$NAMESPACE" exec deploy/seatsurge-catalog -- python -m app.seed
curl -sf "$BASE/api/catalog/healthz" >/dev/null && echo "   catalog healthz OK"
curl -sf "$BASE/api/catalog/events?city=Hyderabad&size=1" | "${PY[@]}" -c "import sys, json; print('   events:', json.load(sys.stdin)['total'])"
[ "$(curl -s -o /dev/null -w '%{http_code}' "$BASE/api/booking/readyz")" != 200 ] && echo "   /readyz not public: OK"
[ "$(curl -s -o /dev/null -w '%{http_code}' "$BASE/")" = 200 ] && echo "   frontend OK"
BASE_URL="$BASE/api" ./scripts/booking-demo.sh

say "Done: http://localhost:8088   (kubectl -n $NAMESPACE get pods,hpa,pdb)"
