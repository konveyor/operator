# Konveyor Operator

[![License](http://img.shields.io/:license-apache-blue.svg)](http://www.apache.org/licenses/LICENSE-2.0.html) [![contributions welcome](https://img.shields.io/badge/contributions-welcome-brightgreen.svg?style=flat)](https://github.com/konveyor/tackle2-operator/pulls) [![OpenSSF Best Practices](https://bestpractices.coreinfrastructure.org/projects/7355/badge)](https://bestpractices.coreinfrastructure.org/projects/7355)

The Konveyor Operator fully manages the deployment and life cycle of Konveyor on Kubernetes and OpenShift.

## Prerequisites

Please ensure the following requirements are met prior installation.

* [__k8s v1.25+__](https://kubernetes.io/) or [__OpenShift 4.12+__](https://www.openshift.com/)
* [__Persistent Storage__](https://kubernetes.io/docs/concepts/storage/persistent-volumes/)
* [__Operator Lifecycle Manager (OLM) support__](https://olm.operatorframework.io/)
* [__Ingress support__](https://kubernetes.io/docs/concepts/services-networking/ingress/)
* [__Network policy support__](https://kubernetes.io/docs/concepts/services-networking/network-policies/)

### Installing OLM support

We strongly suggest OLM support for Tackle deployments, in some production Kubernetes clusters, OLM might already be present. If not, see the following examples on how to add OLM support to Minikube or standard Kubernetes clusters below:

#### Minikube:

`$ minikube addons enable olm`

`$ minikube addons enable ingress`

#### Kubernetes:

`$ kubectl apply -f https://raw.githubusercontent.com/operator-framework/operator-lifecycle-manager/master/deploy/upstream/quickstart/crds.yaml`

`$ kubectl apply -f https://raw.githubusercontent.com/operator-framework/operator-lifecycle-manager/master/deploy/upstream/quickstart/olm.yaml`

For detailed and official instructions on adding OLM support to Kubernetes and customizing your installation, refer to [here](https://github.com/operator-framework/operator-lifecycle-manager/blob/master/doc/install/install.md).

**Note:** Please wait a few minutes for OLM support to become available if this is a new deployment.

#### Kubernetes Network Policies

Tackle can provide namespace network isolation if a supported CNI, such as [Calico](https://minikube.sigs.k8s.io/docs/handbook/network_policy/#further-reading), is installed.

`$ minikube start --network-plugin=cni --cni=calico`

When `feature_isolate_namespace` is enabled (the default), the operator applies a
default-deny NetworkPolicy in the application namespace plus an allow-list. Egress
from **every pod in the namespace — including addon/task pods launched by the hub —**
is restricted to:

* Cluster DNS.
* Traffic within the application namespace (ui ↔ hub, hub ↔ kai/llm-proxy, etc.).
* Outbound TCP on ports **80, 443, 6443, 8443, 8081, and 8082** to any destination.
  80/443 cover analyzer package-repo pulls and external LLM providers; 6443/8443 (plus
  443) cover the host-networked Kubernetes API server, whose port varies by distribution
  (443 managed Kubernetes, 6443 OpenShift, 8443 minikube/k3s); 8081/8082 cover self-hosted
  Maven artifact repositories on their default ports (Sonatype Nexus 8081, JFrog
  Artifactory 8081/8082).

**Reaching external systems on non-standard ports.** Because the allow-list is
port-based, any pod that must reach an external or on-prem system on a port other
than 80/443/6443/8443 will have its connection dropped by the default-deny policy.
This is not just an addon edge case — it affects several supported configurations:

* A hub **Proxy** configured on a non-standard port (the proxy port is free-form).
* Analyzing an application whose git repository URL uses a non-standard port.
* Addons reaching an internal Cloud Foundry / Tanzu Application Service API or UAA
  fronted on a custom port, an internal artifact repository on a port other than the
  Nexus/Artifactory defaults (8081/8082) that are already allowed, LDAP, a database,
  or git over SSH.

These ports are user-defined and cannot be enumerated in the operator's allow-list.
NetworkPolicies are additive, so rather than editing the operator's policies,
add your **own** supplemental NetworkPolicy in the application namespace allowing the
specific destination and port. The operator does not manage or remove policies it did
not create, so a supplemental policy survives reconciliation:

```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: allow-egress-pcf
  namespace: konveyor-tackle   # your application namespace
spec:
  podSelector: {}              # or narrow to the addon's pod labels
  policyTypes:
  - Egress
  egress:
  - to:
    - ipBlock:
        cidr: 10.0.0.0/24      # your PCF/system CIDR
    ports:
    - protocol: TCP
      port: 8443               # the non-standard port your system uses
```

Alternatively, set `feature_isolate_namespace: false` to disable namespace isolation
entirely (all-or-nothing); the operator then removes the policies it created.

## Konveyor Operator Installation on k8s

### Installing _released versions_

Released (or public betas) of Konveyor are installable on Kubernetes via [OperatorHub](https://operatorhub.io/operator/konveyor-operator).

### Installing _latest_

Deploy Konveyor using manifest:

`$ kubectl apply -f https://raw.githubusercontent.com/konveyor/tackle2-operator/main/tackle-k8s.yaml`

This step will create the konveyor-tackle namespace, catalogsource, and other OLM-related objects.

### Installing _beta_ (or special branches)

If you need to deploy a beta release (or special branch), please replace the *main* branch in the URL with the desired beta branch (i.e v2.0.0-beta.0):

`$ kubectl apply -f https://raw.githubusercontent.com/konveyor/tackle2-operator/v2.0.0-beta.0/tackle-k8s.yaml`

**Note:** Upgrades between beta releases are **not guaranteed**. Once installed, we strongly suggest editing your subscription and switching to Manual upgrade mode for beta releases: `$ kubectl edit subscription` -> installPlanApproval: Manual

### Creating a _Tackle_ CR

**Note:** Tackle **requires** a storage class that supports RWX volumes. Please review storage requirements **prior** to creating the Tackle CR, in case you need to adjust settings.

Use the following command to create the CR:

```
$ cat << EOF | kubectl apply -f -
kind: Tackle
apiVersion: tackle.konveyor.io/v1alpha1
metadata:
  name: tackle
  namespace: <your-tackle-namespace>
spec:
EOF
```

Once the CR is created, the operator will deploy the hub, UI and configure the rest of the required components.

### Verify _Tackle_ Deployment

Depending on your hardware, it should take around 1-3 minutes to deploy Tackle, below is a sample output of a successful deployment

```
$ kubectl get pods
NAME                                                           READY   STATUS      RESTARTS   AGE
c4af2f0f9eab63b6ac49c81b0e517eb37c2efe1bb2ede02e8642cd--1-ghq  0/1     Completed   0          134m
konveyor-tackle-rm6jb                                          1/1     Running     0          134m
tackle-hub-6b6ff674dd-c6xbr                                    1/1     Running     0          130m
tackle-operator-6b65fccb7f-q9lpf                               1/1     Running     0          133m
tackle-ui-5f694bddcb-scbh5                                     1/1     Running     0          130m
```
You can access the Konveyor UI in your browser through the `$(minikube ip)` IP.

If you're looking to install Konveyor operator on macOS, follow the guide [here](docs/installation-macos.md).

### Enabling the agentic controller (alpha)

The agentic controller is an opt-in, alpha operand. Turn it on by setting
`agentic_enabled: true` in the Tackle CR spec:

```
spec:
  agentic_enabled: true
```

The agentic controller currently requires the operator's installation namespace.
Helm/OLM creates the controller and metrics-reader ServiceAccounts there, so
`app_namespace`, the controller Deployment, and the metrics token Secret must
use that same namespace. Deploying this operand into a different namespace is
not currently supported.

Use the controller image supplied for the operator release. If you override
`agentic_fqin` or `RELATED_IMAGE_AGENTIC_CONTROLLER`, use a matching controller
build: older images may lack the diagnostics flags passed by this operator and
fail to start with an unknown-flag error.

Set `agentic_verification_image` in the Tackle CR spec to override the image used
by Gateway connectivity verification Jobs, for example with a mirrored image.
The default is an empty string, which uses the controller's built-in image default.

Set the controller's CPU and memory requests and limits in the Tackle CR spec.
The defaults are limits of `500m` CPU and `400Mi` memory, and requests of `10m`
CPU and `64Mi` memory. For example, raise the memory limit to `512Mi`:

```yaml
spec:
  agentic_enabled: true
  agentic_container_limits_memory: "512Mi"
```

The other resource settings retain their defaults unless overridden with
`agentic_container_limits_cpu`, `agentic_container_requests_cpu`, or
`agentic_container_requests_memory`. Values use Kubernetes resource quantities.
These settings apply to the controller's `manager` container; agent workload
pods have separate resource settings.

The operator enables authenticated HTTPS metrics. It creates a ServiceMonitor
once the ServiceMonitor CRD exists and the metrics CA ConfigMap contains a
non-empty `service-ca.crt`. It waits for CA injection or provisioning before
creating the monitor, and removes an existing monitor if that CA entry becomes
empty or disappears. OpenShift supplies the serving certificate and trusted
service CA; other Kubernetes installations must supply the
`agentic-controller-metrics-tls` Secret and the matching CA in
`agentic-controller-metrics-ca` (`service-ca.crt`).

Prometheus can run in a different namespace. Its `serviceMonitorSelector` and
`serviceMonitorNamespaceSelector` must include this ServiceMonitor and its
namespace. Prometheus Operator must watch that namespace and have permission to
read the ServiceMonitor, token Secret, and CA ConfigMap there; it resolves the
credential and CA references in the ServiceMonitor's namespace. Prometheus also
needs Kubernetes service-discovery permissions for the monitored namespace.
See the [Prometheus Operator discovery guide](https://prometheus-operator.dev/docs/platform/troubleshooting/#has-my-servicemonitor-been-picked-up-by-prometheus).

When namespace isolation is enabled, the controller's metrics NetworkPolicy
allows TCP port 8443 from any source, without requiring OpenShift namespace
labels. Reading metrics still requires HTTPS and an authorized bearer token.
This policy opens only the metrics port on the controller; profiling remains
bound to loopback.

On non-OpenShift installations, create the TLS Secret before starting the
controller. If the controller started without the certificate files, restart it
after creating the Secret so it loads the supplied certificate; it otherwise
continues serving the self-signed certificate created at startup.

The controller also writes structured memory samples to its logs at startup
and every 30 seconds, independently of Prometheus. Configure the interval with
`agentic_memory_log_interval` (`"0"` disables samples). Profiling is disabled
by default; enable it temporarily with
`agentic_pprof_bind_address: "127.0.0.1:6060"` and use port-forward to collect
heap and goroutine profiles. Profiling accepts only loopback listeners and has
no Service port. `agentic_metrics_enabled: false` disables the metrics endpoint
and removes its scrape resources. See the controller's
[memory diagnostics guide](https://github.com/konveyor/agentic-controller/blob/main/docs/controller-diagnostics.md)
for capture commands and interpretation.

The agentic controller requires [Agent Sandbox](https://github.com/kubernetes-sigs/agent-sandbox)
to be installed in the cluster first: it watches and owns `Sandbox`
(`sandboxes.agents.x-k8s.io`) objects, so the operator only deploys it once that
CRD is present. Until then the operator posts an `AgenticControllerReady`
condition with reason `AgentSandboxMissing` and does not deploy the controller.
Agent Sandbox is a separate project, not an operator-managed operand; install it
either by applying an upstream [release manifest](https://github.com/kubernetes-sigs/agent-sandbox/releases)
or from its operator (available on [OperatorHub](https://operatorhub.io/) and in
the OpenShift catalog).

For local development, `hack/install-konveyor.sh` can install the Agent Sandbox
prerequisite and enable the controller in one step:

```
INSTALL_AGENT_SANDBOX=true AGENTIC_ENABLED=true ./hack/install-konveyor.sh
```

## Konveyor Operator Installation on OKD/OpenShift

### Installing _released versions_

Released (or public betas) of Konveyor are installable on OpenShift via community operators which appear in [OCP](https://openshift.com/) and [OKD](https://www.okd.io/).

1. Visit the OpenShift Web Console.
2. Navigate to _Operators => OperatorHub_.
3. Search for _Konveyor_.
4. Install the desired _Konveyor_ version.

### Installing _latest_

Installing the latest version is almost identical to installing released versions but requires creating a new catalog source.

1. `oc apply -f https://raw.githubusercontent.com/konveyor/tackle2-operator/main/konveyor-operator-catalog.yaml`

2. Visit the OpenShift Web Console.
3. Navigate to _Operators => OperatorHub_.
4. Search for _Konveyor_.
5. There should be two _Konveyor_ available for installation now.
6. Select the _Konveyor_ version **without** the _community_ tag.
7. Proceed to install the latest version using the _development_ channel during the subscription step.

### Tackle CR Creation

1. Visit the OpenShift Web Console, navigate to _Operators => Installed Operators_.
2. Select _Konveyor_.
3. Locate _Konveyor_ in the top menu and click on it.
4. Adjust settings if desired and click "Create instance".

## Tackle CR Settings

If operator defaults need to be altered, the Tackle CR spec can be customized to meet desired needs, see the table below for some of the most significant settings:

> **Settings reserved to the operator.** Four settings are fixed by the
> operator and ignored if a Tackle CR sets them. Nothing rejects them, so a CR
> that carries one is still accepted; the value simply has no effect.
>
> | Setting | Why it is reserved |
> | --- | --- |
> | `app_name` | Supplied through the operator Deployment's `APP_NAME`. Names what the operator deploys, using the operator's own credentials. |
> | `app_namespace` | Always the namespace of the CR being reconciled, so what a Tackle CR produces lands in that CR's own namespace and cannot be redirected to another one. This is not a restriction to the operator's own namespace: under a multi-namespace install the operator reconciles CRs elsewhere, and each is confined to its own namespace. |
> | `kai_llm_params` | Built from the individual `kai_llm_*` settings. It carries `base_url`, so replacing the whole dict would go round the validation on `kai_llm_baseurl` and send the provider API key to an arbitrary host. |
> | `kai_llm_params_proxy` | The same, for the LLM proxy. |
>
> Everything the individual settings reach is still settable: use
> `kai_llm_baseurl`, `kai_llm_model`, `kai_llm_provider`,
> `kai_llm_temperature`, `kai_llm_max_tokens` and `kai_llm_max_retries`, and
> `kai_llm_model_specific_kwargs` for anything provider-specific. A kwarg that
> names an endpoint is rejected, for the reason in the table.
>
> Nothing else is reserved. In particular object names, volume claim names,
> in-cluster URLs and ports stay settable: the role creates namespaced objects
> only, all of them in the CR's own namespace, so the worst a bad value does
> is misconfigure a Tackle in a namespace its author already administers.
>
> **Container images** are *not* reserved. Each of these defaults to the
> `RELATED_IMAGE_*` shown and a Tackle CR that sets the field overrides it,
> which is how CI pipelines test a pull request's image:
>
> | CR field | Environment |
> | --- | --- |
> | `hub_image_fqin` | `RELATED_IMAGE_TACKLE_HUB` |
> | `ui_image_fqin` | `RELATED_IMAGE_TACKLE_UI` |
> | `analyzer_fqin` | `RELATED_IMAGE_ADDON_ANALYZER` |
> | `language_discovery_fqin` | `RELATED_IMAGE_ADDON_DISCOVERY` |
> | `platform_fqin` | `RELATED_IMAGE_ADDON_PLATFORM` |
> | `provider_java_image_fqin` | `RELATED_IMAGE_PROVIDER_JAVA` |
> | `provider_c_sharp_image_fqin` | `RELATED_IMAGE_PROVIDER_C_SHARP` |
> | `provider_go_image_fqin` | `RELATED_IMAGE_PROVIDER_GO` |
> | `provider_python_image_fqin` | `RELATED_IMAGE_PROVIDER_PYTHON` |
> | `provider_nodejs_image_fqin` | `RELATED_IMAGE_PROVIDER_NODEJS` |
> | `kai_fqin` | `RELATED_IMAGE_KAI` |
> | `kai_database_image_fqin` | `RELATED_IMAGE_TACKLE_POSTGRES` |
> | `kai_llm_proxy_image_fqin` | `RELATED_IMAGE_LIGHTSPEED_STACK` |
> | `agentic_fqin` | `RELATED_IMAGE_AGENTIC_CONTROLLER` |
>
> Because this lets a CR author choose an image the operator runs with its own
> credentials, install the operator into a namespace no untrusted user holds
> `edit` or `admin` in, as below.
>
> The remaining `*_fqin` variables — `kantra_fqin`, `agentic_skills_fqin` and
> the five `agentic_agent_*_fqin` — are **not** read by the role, so setting
> them on a CR does nothing. The curated agentic content images are selected
> by the `konveyor.io/related-image` annotation on each default object, which
> names the `RELATED_IMAGE_*` variable to read, so they can only be changed
> through the operator's environment.
>
> **Upgrading an existing install.** Image overrides on a CR are unaffected,
> no write to a CR is refused, and every setting but the four above keeps
> working. An `app_namespace` already on a CR simply stops taking effect; it
> was only ever valid as the CR's own namespace. A CR that set `kai_llm_params`
> or `kai_llm_params_proxy` wholesale needs its values moved to the individual
> `kai_llm_*` settings and `kai_llm_model_specific_kwargs`.
>
> Reconciliation now fails, with a message naming the setting, where it used to
> carry on with a silently wrong value: a `kai_llm_baseurl` that is not an
> `http(s)` URL, an endpoint smuggled into `kai_llm_model_specific_kwargs`, and
> a replica count, UID or port that is not a whole number (which previously
> rendered as `0`).
>
> **If a CR sets `app_name`, plan this before you upgrade.** Object names are
> derived from `app_name`, so once `app_name` comes from `APP_NAME` instead of
> the CR, different names are derived. Two kinds of object hold state and are
> *not* recreated from what is already there:
>
> * **The five volume claims** — `<app_name>-hub-database-volume-claim`,
>   `<app_name>-hub-bucket-volume-claim`, `<app_name>-cache-volume-claim`,
>   `<app_name>-hub-kai-database-volume-claim` and
>   `<app_name>-pathfinder-postgresql-volume-claim`. Under a new name the
>   operator creates a fresh PersistentVolumeClaim and the workload starts
>   against empty storage. The old claims are left intact, but nothing mounts
>   them.
> * **The Hub Secret**, `<app_name>-hub`. It holds `passphrase` and
>   `addon_token`, and the role creates it only when a Secret of that name is
>   absent — so under a new name it mints new values rather than reusing the
>   old ones. `passphrase` is the AES key the Hub reads as
>   `ENCRYPTION_PASSPHRASE`, so losing it leaves the credentials stored in the
>   retained Hub database undecryptable. Keeping the database without keeping
>   this Secret is worse than not keeping either.
>
> (`kai-db-secret` and `kai-api-keys` are fixed names and are unaffected, as
> are the TLS serving certificates, which are reissued.)
>
> What matters is each CR's *effective* `app_name`: its own `app_name`, or a
> legacy camelCase `appName` (which the current operator still folds into
> `app_name`, and this one does not — see below), or the operator's current
> `APP_NAME` where the CR sets neither. A CR that is silent today is still
> pinned to a name, so leave it out of the comparison and you will change it.
> Read the operator's current value, then list every CR against it:
>
> ```sh
> # by name, not by label: the Deployment carries no labels of its own, so a
> # label selector silently matches nothing and the check below would then
> # compare every CR against the wrong name. Stop here if this command fails.
> APP_NAME=$(kubectl get deploy tackle-operator -n <operator-namespace> \
>   -o jsonpath='{.spec.template.spec.containers[*].env[?(@.name=="APP_NAME")].value}') &&
> echo "operator APP_NAME: ${APP_NAME:-<unset, so tackle>}" &&
> kubectl get tackle -A -o json | jq -r --arg current "${APP_NAME:-tackle}" '
>   .items[]
>   | (.spec.app_name // .spec.appName // $current) as $effective
>   | [.spec | to_entries[]
>      | select(.key | test("_name$") and (. != "app_name")) | .key] as $set
>   | "\(.metadata.namespace)/\(.metadata.name)\t\($effective)\t\(if ($set|length) == 0 then "-" else ($set|join(",")) end)"'
> ```
>
> The second column is the effective name. The third lists every object name
> the CR already sets for itself — a claim, a Secret, or a root such as
> `hub_service_name` that others derive from. Those stay settable and keep
> their current values, so leave them alone; it is only the names the CR does
> *not* set that follow `app_name`.
>
> If every effective name is the same, set `APP_NAME` to it on the operator
> Deployment or Subscription before upgrading and every derived name stays as
> it is:
>
> ```sh
> kubectl patch subscription <subscription> -n <namespace> --type merge \
>   -p '{"spec":{"config":{"env":[{"name":"APP_NAME","value":"<the effective app_name>"}]}}}'
> ```
>
> A merge patch replaces `spec.config.env` whole, so include any entries
> already there.
>
> If the effective names differ — possible under `MultiNamespace`, where one
> operator reconciles CRs in several namespaces while `APP_NAME` is a single
> operator-wide setting — then no one `APP_NAME` preserves them all, and
> setting it to one of them renames everything in every other installation.
>
> There is no per-CR way out of this. Naming the objects on the CR gets the
> volume claims and the Hub Secret back, but `app_name` itself is reserved and
> several things are built from it directly, with no setting in between:
>
> * The six `<app_name>-*` NetworkPolicies. Old and new would both exist, and
>   turning `feature_isolate_namespace` off later deletes only the new set.
> * The Keycloak realm in the IdentityProvider issuer,
>   `.../auth/realms/<app_name>`, and its `clientId`, `<app_name>-ui`. Both
>   would point at a realm that does not exist, so logins fail.
> * `app.kubernetes.io/part-of`, which is in the Hub, UI and agentic
>   Deployment `spec.selector.matchLabels`. A selector is immutable, so those
>   updates are refused with `field is immutable` until each Deployment is
>   deleted and recreated.
>
> Split them into separate operator installations instead — one per namespace,
> in `OwnNamespace` or `SingleNamespace` mode, each with its own `APP_NAME` set
> to that installation's effective name. Every name is then preserved and
> nothing above applies.
>
> Either way, check the names against what is really in the namespace rather
> than deriving them, and confirm afterwards that the Hub pod mounts the claims
> you expect and that the Hub Secret still carries its original `passphrase`.
>
> **Convert any camelCase setting to snake_case before upgrading.** The
> current operator folds a camelCase spec key into the snake_case variable of
> the same name, so `appName` has been working as `app_name` and
> `kaiLlmBaseurl` as `kai_llm_baseurl`. That conversion runs *after* admission,
> which is what lets a camelCase spelling walk past every control in the CRD
> schema, so this release turns it off. The cost is that a camelCase key that
> was taking effect now does nothing, silently. Find them:
>
> ```sh
> kubectl get tackle -A -o json | jq -r '
>   .items[]
>   | [.spec | keys[] | select(test("[A-Z]"))] as $camel
>   | select($camel | length > 0)
>   | "\(.metadata.namespace)/\(.metadata.name): \($camel | join(" "))"'
> ```
>
> Rename each key printed to its snake_case form — `appName` to `app_name`,
> `kaiLlmBaseurl` to `kai_llm_baseurl` — and do it before upgrading, while
> both spellings still mean the same thing. An `appName` left in place also
> makes the effective-name check above report the wrong name.
>
> If a CR carries *both* spellings of one setting, delete the camelCase one
> first and confirm the installation still looks right. The conversion makes
> them collide on the same variable and which of the two survives is not
> defined, so the value in use today may be either; the check above assumes
> the snake_case one.
>
> Values in the CR spec are no longer evaluated as Jinja templates either, so
> a setting containing `{{ ... }}` is now taken literally rather than rendered
> inside the operator pod. `kai_llm_baseurl` accepts `http://` and `https://`;
> prefer `https://` for anything outside the cluster, since the provider API
> key is sent to that host.
>
> **Who may write a Tackle CR.** OLMv0 adds this CRD's rules to the
> aggregated `edit`/`admin` ClusterRoles, so every user holding `edit` or
> `admin` in any namespace can create a Tackle there
> ([RHSB-2026-022](https://access.redhat.com/security/vulnerabilities/RHSB-2026-022)).
> A RoleBinding only grants within its own namespace, and only CRs in a
> namespace this operator watches are reconciled, so what matters is who can
> write a CR in a *watched* namespace. Writing one means choosing a container
> image the operator then runs with its own credentials.
>
> So the requirement is not just the installation namespace: **no untrusted
> user should hold `edit` or `admin` in any namespace this operator watches.**
> Under `OwnNamespace` that is the installation namespace alone. Under
> `SingleNamespace` or `MultiNamespace` it is every namespace listed in the
> OperatorGroup's `spec.targetNamespaces`, which you can check with:
>
> ```sh
> kubectl get operatorgroup -n <namespace> -o jsonpath='{.items[*].spec.targetNamespaces}'
> ```
>
> If a watched namespace has untrusted users in it, either drop it from
> `targetNamespaces` or remove those grants.

Name | Default | Description
--- | --- | ---
feature_auth_required | true | Require authentication for UI and Hub API (true) or allow unauthenticated access (false)
idp_primary | N/A | Set to true to mark auto-discovered IdentityProvider as primary (automatically redirects users to IdP for authentication)
feature_isolate_namespace | true | Enable namespace isolation via network policies
feature_analysis_archiver | true | If enabled, automatically archives old analysis reports when a new one is created
rwx_supported: | true | Whether or not RWX volumes are supported in the cluster
hub_database_volume_size | 5Gi | Size requested for Hub database volume
hub_bucket_volume_size | 100gi | Size requested for Hub bucket volume
cache_data_volume_size | 100Gi | Size requested for Tackle Cache volume
cache_storage_class | N/A | Storage class requested for Tackle Cache volume
hub_bucket_storage_class | N/A | Storage class requested for Tackle Hub Bucket volume
rwo_storage_class | N/A | Storage class requested for RWO database volumes
hub_apikey_lifespan | 87600 (hours) | API key lifespan in hours (default: 10 years)
hub_auth_cache_lifespan | 5 (minutes) | Auth cache lifespan in minutes
hub_ldap_auth_lifespan | 5 (minutes) | LDAP auth lifespan in minutes
hub_oidc_token_lifespan | 300 (seconds) | OIDC token lifespan in seconds (default: 5 minutes)
hub_oidc_refresh_token_lifespan | 172800 (seconds) | OIDC refresh token lifespan in seconds (default: 2 days)
hub_oidc_key_rotation | 90 (days) | OIDC key rotation period in days

## Tackle CR Customize Settings

Custom settings can be applied by editing the `Tackle` CR.

`oc edit tackle -n <your-tackle-namespace>`

## Authentication

When `feature_auth_required` is set to `true` (the default), both the UI and Hub API require authentication. The operator will automatically detect and configure an IdentityProvider CR for any existing Keycloak (SSO) or Red Hat Build of Keycloak (RHBK) deployment found in the namespace.

If you have a Keycloak/RHBK deployment and need to access its admin credentials:
`oc -n konveyor-tackle extract secret/tackle-keycloak-sso --to=-`

To configure the auto-discovered IdentityProvider as the primary authentication method (automatically redirect users to the IdP):
```yaml
spec:
  feature_auth_required: true
  idp_primary: true
```

## Enable KAI (Solution Server)

KAI is an optional, experimental “solution server” that integrates with the Hub. To enable it:

1. Update the Tackle CR to enable KAI

```
kind: Tackle
apiVersion: tackle.konveyor.io/v1alpha1
metadata:
  name: tackle
  namespace: konveyor-tackle
spec:
  kai_solution_server_enabled: true
```

2. Create a credentials secret named `kai-api-keys` in the same namespace. Choose the provider you will use:

- OpenAI-compatible
```
kubectl create secret generic kai-api-keys -n konveyor-tackle \
  --from-literal=OPENAI_API_BASE='https://api.openai.com/v1' \
  --from-literal=OPENAI_API_KEY='<YOUR_OPENAI_KEY>'
```
- Google
```
kubectl create secret generic kai-api-keys -n konveyor-tackle \
  --from-literal=GOOGLE_API_KEY='<YOUR_GOOGLE_API_KEY>'
```

3. Set the provider in the Tackle CR to match your secret

- OpenAI-compatible: `spec.kai_llm_provider: openai`
- Google: `spec.kai_llm_provider: google`

Example (OpenAI-compatible):
```
kind: Tackle
apiVersion: tackle.konveyor.io/v1alpha1
metadata:
  name: tackle
  namespace: konveyor-tackle
spec:
  kai_solution_server_enabled: true
  kai_llm_provider: openai
  # optional, pick a suitable model for your provider
  kai_llm_model: gpt-4o-mini
```

4. (Optional) Force a reconcile so the operator picks up the secret immediately
```
kubectl patch tackle tackle -n konveyor-tackle --type=merge -p \
'{"metadata":{"annotations":{"konveyor.io/force-reconcile":"'"$(date +%s)"'"}}}'
```

5. Verify KAI resources
```
kubectl get deploy,svc -n konveyor-tackle | grep -E 'kai-(api|db)'
```

6. Access KAI

**Option A: Port-forward**
```
kubectl -n konveyor-tackle port-forward services/tackle-ui 8080:8080
# Solution server should be accessible at localhost:8080/api
```

**Option B: Ingress resource**
An ingress resource is also created for external access to the solution server.

Advanced configuration: you can override defaults by setting fields on the `Tackle` CR under `spec`, for example:

```
spec:
  kai_solution_server_enabled: true
  kai_api_key_secret_name: my-kai-secret
  kai_llm_provider: openai
  kai_llm_model: gpt-4o-mini
  kai_enable_demo_mode: "false"
  kai_enable_trace: "true"
```

### Supported LLM Providers and Models

The following table shows popular provider/model combinations (not exhaustive):

| Provider (`kai_llm_provider`) | Model (`kai_llm_model`) |
|----------|----------------|
| `openai` | `gpt-4`, `gpt-4o`, `gpt-4o-mini`, `gpt-3.5-turbo` |
| `azure_openai` | `gpt-4`, `gpt-35-turbo` |
| `bedrock` | `anthropic.claude-3-5-sonnet-20241022-v2:0`, `meta.llama3-1-70b-instruct-v1:0` |
| `google` | `gemini-2.0-flash-exp`, `gemini-1.5-pro` |
| `ollama` | `llama3.1`, `codellama`, `mistral` |
| `groq` | `llama-3.1-70b-versatile`, `mixtral-8x7b-32768` |
| `anthropic` | `claude-3-5-sonnet-20241022`, `claude-3-haiku-20240307` |

When `kai_llm_proxy_enabled` is true, `kai_llm_provider` must be a lowercase provider name.
The operator fails the reconcile with a message naming the value instead of starting a proxy
that crash-loops, so values copied from a VSIX `provider-settings.yaml`, such as
`ChatGoogleGenerativeAI`, are rejected.

### Sending extra headers to the LLM provider

Deployments that put an internal gateway in front of the LLM API can add headers to every
request the LLM proxy makes to the provider with `kai_llm_proxy_headers`:

```yaml
spec:
  kai_llm_proxy_enabled: true
  kai_llm_provider: openai
  kai_llm_baseurl: https://llm-gateway.example.com/v1
  kai_llm_proxy_headers:
    x-gateway-auth: ${env.GATEWAY_TOKEN}
    x-gateway-client: konveyor
```

When `kai_llm_proxy_headers` is not set, the operator uses
`kai_llm_model_specific_kwargs.customHeaders`, so the value from a VSIX provider settings file
works unchanged. Every key of the `kai-api-keys` secret is available to the proxy as
`${env.NAME}`, so a token can stay in the secret instead of the Tackle CR. Header names must be
valid HTTP tokens and values must be single-line text.
`Authorization` is not accepted because the proxy builds it from the `kai-api-keys` secret, and
the `bedrock` provider does not support custom headers.

## Konveyor Storage Requirements

Konveyor requires a total of 3 persistent volumes (PVs): 1 RWO and 2 RWX. When
`kai_solution_server_enabled: true` is enabled, an additional RWO volume is required
for the Kai database.

Name | Default Size | Access Mode | Description
--- | --- | --- | ---
hub database | 5Gi | RWO | Hub DB
hub bucket | 100Gi | RWX | Hub file storage
cache | 100Gi | RWX | cache repository
kai database | 5Gi | RWO | Kai DB (when kai_solution_server_enabled: true)

### Konveyor Storage Custom Settings Example

The example below requests a custom hub bucket volume size and RWX storage class

```
kind: Tackle
apiVersion: tackle.konveyor.io/v1alpha1
metadata:
  name: tackle
  namespace: <your-konveyor-namespace>
spec:
  hub_bucket_volume_size: "50Gi"
  cache_storage_class: "nfs"
```

## Backing up Konveyor on OpenShift
See [oadp-backups](docs/oadp-backups.md)

## Development

See [development.md](docs/development.md) for details in how to contribute to Tackle operator.

## Konveyor Documentation

See the [Konveyor Documentation](https://konveyor.github.io/konveyor/) for detailed installation instructions as well as how to use Konveyor.

## Code of Conduct
Refer to Konveyor's Code of Conduct [here](https://github.com/konveyor/community/blob/main/CODE_OF_CONDUCT.md).
