#!/usr/bin/env bash
# Validate the Helm chart without a cluster: helm lint (production and kind values), then render it and
# check every manifest against the Kubernetes API schemas with kubeconform. Both run from Docker images.
#   make helm-check
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

HELM_IMAGE=alpine/helm:4.3.2
KUBECONFORM_IMAGE=ghcr.io/yannh/kubeconform:v0.8.0
K8S_VERSION=1.33.0
CHARTS=$(cd deploy/helm && (pwd -W 2>/dev/null || pwd))
export MSYS_NO_PATHCONV=1

# Dummy secret values: only to render the dev Secret template. Nothing is deployed.
SET="secrets.values.postgres-password=x,secrets.values.auth-db-password=x,secrets.values.catalog-db-password=x"
SET="$SET,secrets.values.booking-db-password=x,secrets.values.redis-password=x"
SET="$SET,secrets.values.rabbitmq-user=x,secrets.values.rabbitmq-password=x"

helm() { docker run --rm -v "$CHARTS:/charts" -w /charts "$HELM_IMAGE" "$@"; }

echo "==> helm lint (production values)"
helm lint seatsurge
echo "==> helm lint (kind values)"
helm lint seatsurge -f seatsurge/values-kind.yaml --set "$SET"

for variant in production kind; do
  echo "==> kubeconform ($variant, Kubernetes $K8S_VERSION)"
  if [ "$variant" = kind ]; then extra=(-f seatsurge/values-kind.yaml --set "$SET"); else extra=(); fi
  helm template seatsurge seatsurge "${extra[@]}" \
    | docker run --rm -i "$KUBECONFORM_IMAGE" -strict -summary -kubernetes-version "$K8S_VERSION" -
done
