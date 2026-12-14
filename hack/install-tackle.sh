#!/bin/bash

set -E
set -e
set -x

# Figure out where we are being run from.
# This relies on script being run from:
#  - ${PROJECT_ROOT}/hack/install-tackle.sh
#  - ${PROJECT_ROOT}/bin/install-tackle.sh
__dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
__root="$(cd "$(dirname "${__dir}")" && pwd)"
__repo="$(basename "${__root}")"
__bin_dir="${__root}/bin"
__os="$(uname -s | tr '[:upper:]' '[:lower:]')"
__arch="$(uname -m | sed 's/x86_64/amd64/' | sed 's/aarch64/arm64/')"

# Update PATH for execution of this script
export PATH="${__bin_dir}:${PATH}"

NAMESPACE="${NAMESPACE:-konveyor-tackle}"
OPERATOR_BUNDLE_IMAGE="${OPERATOR_BUNDLE_IMAGE:-quay.io/konveyor/tackle2-operator-bundle:latest}"
HUB_IMAGE="${HUB_IMAGE:-quay.io/konveyor/tackle2-hub:latest}"
UI_IMAGE="${UI_IMAGE:-quay.io/konveyor/tackle2-ui:latest}"
UI_INGRESS_CLASS_NAME="${UI_INGRESS_CLASS_NAME:-nginx}"
ADDON_ANALYZER_IMAGE="${ADDON_ANALYZER_IMAGE:-quay.io/konveyor/tackle2-addon-analyzer:latest}"
JAVA_PROVIDER_IMAGE="${JAVA_PROVIDER_IMAGE:-quay.io/konveyor/java-external-provider:latest}"
C_SHARP_PROVIDER_IMAGE="${C_SHARP_PROVIDER_IMAGE:-quay.io/konveyor/c-sharp-provider:latest}"
IMAGE_PULL_POLICY="${IMAGE_PULL_POLICY:-Always}"
ANALYZER_CONTAINER_REQUESTS_MEMORY="${ANALYZER_CONTAINER_REQUESTS_MEMORY:-0}"
ANALYZER_CONTAINER_REQUESTS_CPU="${ANALYZER_CONTAINER_REQUESTS_CPU:-0}"
FEATURE_AUTH_REQUIRED="${FEATURE_AUTH_REQUIRED:-false}"
TIMEOUT="${TIMEOUT:-15m}"
OLM_VERSION="${OLM_VERSION:-0.28.0}"
DISABLE_MAVEN_SEARCH="${DISABLE_MAVEN_SEARCH:-false}"

if ! command -v kubectl >/dev/null 2>&1; then
  kubectl_bin="${__bin_dir}/kubectl"
  mkdir -p "${__bin_dir}"
  curl -Lo "${kubectl_bin}" "https://dl.k8s.io/release/$(curl -L -s https://dl.k8s.io/release/stable.txt)/bin/${__os}/${__arch}/kubectl"
  chmod +x "${kubectl_bin}"
fi

if ! command -v operator-sdk1 >/dev/null 2>&1; then
  operator_sdk_bin="${__bin_dir}/operator-sdk"
  mkdir -p "${__bin_dir}"

  version=$(curl --silent "https://api.github.com/repos/operator-framework/operator-sdk/releases/latest" | grep '"tag_name":' | sed -E 's/.*"([^"]+)".*/\1/')
  curl -Lo "${operator_sdk_bin}" "https://github.com/operator-framework/operator-sdk/releases/download/${version}/operator-sdk_${__os}_${__arch}"
  chmod +x "${operator_sdk_bin}"
fi

debug() {
  set +e
  echo "Install Konveyor FAILED!!!"
  echo "What follows is some info that may be useful in debugging the failure"

  if [ "${CI}" == "true" ]; then
    debug_output="/tmp/konveyor-debug"
    mkdir -p "${debug_output}"
    namespace="${debug_output}/namespace.yaml"
    all="${debug_output}/all_resources.yaml"
    operator="${debug_output}/operator_resources.yaml"
    tackle="${debug_output}/tackle.yaml"
    pods="${debug_output}/pod_descriptions.yaml"

    kubectl get namespace "${NAMESPACE}" -o yaml | tee "${namespace}"
    kubectl get --namespace "${NAMESPACE}" all | tee "${all}"
    kubectl get --namespace "${NAMESPACE}" -o yaml \
      subscriptions.operators.coreos.com,catalogsources.operators.coreos.com,installplans.operators.coreos.com,clusterserviceversions.operators.coreos.com | tee "${operator}"
    kubectl get --namespace "${NAMESPACE}" -o yaml tackles.tackle.konveyor.io/tackle | tee "${tackle}"

    for pod in $(kubectl get pods -n "${NAMESPACE}" -o jsonpath='{.items[*].metadata.name}'); do
      kubectl --namespace "${NAMESPACE}" describe pod "${pod}" | tee -a "${pods}"
      kubectl --namespace "${NAMESPACE}" logs "${pod}" | tee "${debug_output}/${pod}.log"
    done
  else
    kubectl get namespace "${NAMESPACE}" -o yaml
    kubectl get --namespace "${NAMESPACE}" all
    kubectl get --namespace "${NAMESPACE}" -o yaml \
      subscriptions.operators.coreos.com,catalogsources.operators.coreos.com,installplans.operators.coreos.com,clusterserviceversions.operators.coreos.com
    kubectl get --namespace "${NAMESPACE}" -o yaml tackles.tackle.konveyor.io/tackle

    for pod in $(kubectl get pods -n "${NAMESPACE}" -o jsonpath='{.items[*].metadata.name}'); do
      kubectl --namespace "${NAMESPACE}" describe pod "${pod}"
    done
  fi

  exit 1
}
trap 'debug' ERR

install_operator() {
  kubectl auth can-i create namespace --all-namespaces
  kubectl create namespace ${NAMESPACE} || true
  operator-sdk run bundle "${OPERATOR_BUNDLE_IMAGE}" --namespace "${NAMESPACE}" --timeout "${TIMEOUT}"

  # If on MacOS, need to install `brew install coreutils` to get `timeout`
  timeout 600s bash -c 'until kubectl get customresourcedefinitions.apiextensions.k8s.io tackles.tackle.konveyor.io; do sleep 30; done' \
  || kubectl get subscriptions.operators.coreos.com --namespace ${NAMESPACE} -o yaml # Print subscription details when timed out
}

kubectl get customresourcedefinitions.apiextensions.k8s.io clusterserviceversions.operators.coreos.com || operator-sdk olm install --version ${OLM_VERSION}
olm_namespace=$(kubectl get clusterserviceversions.operators.coreos.com --all-namespaces | grep packageserver | awk '{print $1}')
kubectl rollout status -w deployment/olm-operator --namespace="${olm_namespace}"
kubectl rollout status -w deployment/catalog-operator --namespace="${olm_namespace}"
kubectl wait --namespace "${olm_namespace}" --for='jsonpath={.status.phase}'=Succeeded clusterserviceversions.operators.coreos.com packageserver
kubectl get customresourcedefinitions.apiextensions.k8s.io tackles.tackle.konveyor.io || install_operator

# Container images are operator configuration rather than CR configuration:
# the *_fqin fields are pinned in watches.yaml and rejected by the Tackle CRD,
# so setting them on the CR no longer selects an image. Put them on the
# Subscription instead, which is the supported OLM way to add environment to
# the operator Deployment; OLM rolls the Deployment out again with them.
configure_operator_images() {
  # operator-sdk run bundle derives the Subscription name from the CSV, so it
  # is not a fixed string -- for this bundle it is konveyor-operator-v99-0-0-sub.
  # Look it up rather than guessing, or the patch 404s and the ERR trap exits
  # before the Tackle CR is ever created.
  # Matched on the package (spec.name) rather than on the object name, which
  # the CSV version is folded into.
  local subscription
  subscription=$(kubectl get subscriptions.operators.coreos.com \
    --namespace "${NAMESPACE}" \
    -o jsonpath='{range .items[?(@.spec.name=="konveyor-operator")]}{.metadata.name}{"\n"}{end}' \
    | head -1)
  if [ -z "${subscription}" ]; then
    echo "no konveyor-operator Subscription in ${NAMESPACE}:" \
         "cannot configure operator images" >&2
    kubectl get subscriptions.operators.coreos.com --namespace "${NAMESPACE}" >&2 || true
    return 1
  fi
  echo "Configuring operator images on Subscription ${subscription}"

  # spec.config.env is a plain list, so a merge patch would replace it whole
  # and drop anything already there -- a RELATED_IMAGE_* the README told the
  # user to put on the Subscription, or an entry using valueFrom. Read the
  # current list, replace only the five entries this script owns, and send the
  # result back.
  local patch
  patch=$(kubectl get subscriptions.operators.coreos.com "${subscription}" \
            --namespace "${NAMESPACE}" -o json |
          HUB_IMAGE="${HUB_IMAGE}" \
          UI_IMAGE="${UI_IMAGE}" \
          ADDON_ANALYZER_IMAGE="${ADDON_ANALYZER_IMAGE}" \
          JAVA_PROVIDER_IMAGE="${JAVA_PROVIDER_IMAGE}" \
          C_SHARP_PROVIDER_IMAGE="${C_SHARP_PROVIDER_IMAGE}" \
          python3 -I -c '
import json, os, sys

managed = {
    "RELATED_IMAGE_TACKLE_HUB": os.environ["HUB_IMAGE"],
    "RELATED_IMAGE_TACKLE_UI": os.environ["UI_IMAGE"],
    "RELATED_IMAGE_ADDON_ANALYZER": os.environ["ADDON_ANALYZER_IMAGE"],
    "RELATED_IMAGE_PROVIDER_JAVA": os.environ["JAVA_PROVIDER_IMAGE"],
    "RELATED_IMAGE_PROVIDER_C_SHARP": os.environ["C_SHARP_PROVIDER_IMAGE"],
}
subscription = json.load(sys.stdin)
env = subscription.get("spec", {}).get("config", {}).get("env") or []
kept = [entry for entry in env if entry.get("name") not in managed]
merged = kept + [{"name": name, "value": value} for name, value in managed.items()]
json.dump({"spec": {"config": {"env": merged}}}, sys.stdout)
')

  kubectl patch subscriptions.operators.coreos.com "${subscription}" \
    --namespace "${NAMESPACE}" \
    --type merge \
    --patch "${patch}"

  # OLM propagates the Subscription config into the Deployment asynchronously.
  # Waiting on the rollout alone would pass immediately against the old, still
  # ready Deployment, and the install would quietly use the old images, so
  # wait for the environment to actually arrive first.
  echo "Waiting for the operator Deployment to pick up the image environment..."
  local deadline=$((SECONDS + 300))
  local env_values missing image
  while :; do
    env_values=$(kubectl get deployment/tackle-operator --namespace "${NAMESPACE}" \
      -o jsonpath='{range .spec.template.spec.containers[0].env[*]}{.value}{"\n"}{end}' \
      2>/dev/null || true)
    missing=0
    for image in "${HUB_IMAGE}" "${UI_IMAGE}" "${ADDON_ANALYZER_IMAGE}" \
                 "${JAVA_PROVIDER_IMAGE}" "${C_SHARP_PROVIDER_IMAGE}"; do
      grep -qxF "${image}" <<<"${env_values}" || missing=1
    done
    [ "${missing}" -eq 0 ] && break
    if [ "${SECONDS}" -ge "${deadline}" ]; then
      echo "operator Deployment did not pick up the image environment" >&2
      return 1
    fi
    sleep 5
  done

  kubectl rollout status -w deployment/tackle-operator \
    --namespace "${NAMESPACE}" --timeout=300s
}

configure_operator_images

# Create, and wait for, tackle
kubectl wait \
  --namespace ${NAMESPACE} \
  --for=condition=established \
  customresourcedefinitions.apiextensions.k8s.io/tackles.tackle.konveyor.io
cat <<EOF | kubectl apply -f -
kind: Tackle
apiVersion: tackle.konveyor.io/v1alpha1
metadata:
  name: tackle
  namespace: ${NAMESPACE}
spec:
  feature_auth_required: ${FEATURE_AUTH_REQUIRED}
  ui_ingress_class_name: ${UI_INGRESS_CLASS_NAME}
  image_pull_policy: ${IMAGE_PULL_POLICY}
  analyzer_container_requests_memory: ${ANALYZER_CONTAINER_REQUESTS_MEMORY}
  analyzer_container_requests_cpu: ${ANALYZER_CONTAINER_REQUESTS_CPU}
  disable_maven_search: ${DISABLE_MAVEN_SEARCH}
EOF
# Wait for reconcile to finish
kubectl wait \
  --namespace ${NAMESPACE} \
  --for=condition=Successful \
  --timeout=600s \
  tackles.tackle.konveyor.io/tackle \
|| kubectl get \
  --namespace ${NAMESPACE} \
  -o yaml \
  tackles.tackle.konveyor.io/tackle # Print tackle debug when timed out

# Now wait for all the tackle deployments
kubectl wait \
  --namespace ${NAMESPACE} \
  --selector="app.kubernetes.io/part-of=tackle" \
  --for=condition=Available \
  --timeout=600s \
  deployments.apps \
|| kubectl get \
  --namespace ${NAMESPACE} \
  --selector="app.kubernetes.io/part-of=tackle" \
  --field-selector=status.phase!=Running  \
  -o yaml \
  pods # Print not running tackle pods when timed out
