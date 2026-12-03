#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."

PROFILE="${PROFILE:-operator-dev}"
KUBECTL="minikube -p $PROFILE kubectl --"

NAMESPACE="${NAMESPACE:-konveyor-tackle}"
TACKLE_CR="${TACKLE_CR:-$(cat <<EOF

kind: Tackle
apiVersion: tackle.konveyor.io/v1alpha1
metadata:
  name: tackle
spec:
  feature_auth_required: ${FEATURE_AUTH_REQUIRED:-false}
  ui_ingress_class_name: ${UI_INGRESS_CLASS_NAME:-nginx}
  ui_image_fqin: ${UI_IMAGE:-quay.io/konveyor/tackle2-ui:latest}
  hub_image_fqin: ${HUB_IMAGE:-quay.io/konveyor/tackle2-hub:latest}
  hub_bucket_volume_size: ${HUB_BUCKET_VOLUME_SIZE:-100Gi}
  hub_database_volume_size: ${HUB_DATABASE_VOLUME_SIZE:-10Gi}
  analyzer_fqin: ${ADDON_ANALYZER_IMAGE:-quay.io/konveyor/tackle2-addon-analyzer:latest}
  analyzer_container_requests_memory: ${ANALYZER_CONTAINER_REQUESTS_MEMORY:-0}
  analyzer_container_requests_cpu: ${ANALYZER_CONTAINER_REQUESTS_CPU:-0}

EOF
)}"

echo "Make sure the Tackle Operator is available"
$KUBECTL rollout status \
  --namespace "${NAMESPACE}" \
  --timeout=600s \
  -w deployment/tackle-operator

echo "Create a Tackle CR"
echo "${TACKLE_CR}" | $KUBECTL apply --namespace "${NAMESPACE}" -f -

# Log to see in GitHub logs what we just created
echo "Created CR:"
$KUBECTL get --namespace "${NAMESPACE}" -o yaml tackles.tackle.konveyor.io/tackle

echo ""
echo "Waiting for the deployment to be ready (reconcile successful, all pods available)"

$KUBECTL wait \
  --namespace "${NAMESPACE}" \
  --timeout=600s \
  --for=condition=Successful \
  tackles.tackle.konveyor.io/tackle

$KUBECTL wait \
  --namespace "${NAMESPACE}" \
  --timeout=600s \
  --selector="app.kubernetes.io/part-of=tackle" \
  --for=condition=Available \
  deployments.apps

echo "Deployment ready!"
echo "  http://$(minikube ip -p $PROFILE)"
