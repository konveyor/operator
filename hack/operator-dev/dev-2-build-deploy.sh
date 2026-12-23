#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."

# Build the operator and bundle locally and push to TTL registry (using a network local registry is
# possible, but requires more setup and is not covered here)
UUID=$(uuidgen)
export IMG="ttl.sh/${UUID}:2h"
export BUNDLE_IMG="ttl.sh/${UUID}-bundle:2h"
export CONTAINER_RUNTIME="podman"

make docker-build docker-push
make bundle bundle-build bundle-push

# Inputs for setting up the operator
PROFILE="${PROFILE:-operator-dev}"
KUBECTL="minikube -p $PROFILE kubectl --"
NAMESPACE="${NAMESPACE:-konveyor-tackle}"

# Install the operator (use operator-sdk so we don't need to handle creating a File-Based Catalog)
echo "Installing the Konveyor Operator on namespace ${NAMESPACE}..."

$KUBECTL auth can-i create namespace --all-namespaces
$KUBECTL create namespace "${NAMESPACE}" --dry-run=client -o yaml | $KUBECTL apply -f -
operator-sdk run bundle "${BUNDLE_IMG}" --namespace "${NAMESPACE}" --timeout "15m"

echo "Operator installed successfully!"