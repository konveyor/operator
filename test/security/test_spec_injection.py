"""Guard the controls that stop a Tackle CR spec from driving operator internals.

ansible-operator passes every key of the CR spec to the role as an Ansible
extra-var. Extra-vars outrank role defaults/, role vars/ and set_fact, so the
role itself cannot defend against them -- the controls all live in watches.yaml
and in the CRD schema, and this module is what keeps them in place.

Tenants reach the Tackle CR through the aggregated edit/admin ClusterRoles that
OLMv0 generates for every owned CRD (CVE-2026-133354 / RHSB-2026-022).
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles/tackle"

# The settings the operator reserves: watches.yaml pins each one, so a spec
# key of the same name is ignored. This list is short on purpose.
#
# The role creates namespaced objects only -- no ClusterRole, no RoleBinding,
# no cluster-scoped kind -- and every one of them, and every k8s_info read, is
# addressed by app_namespace. So for almost every variable the worst a hostile
# CR achieves is a misconfigured Tackle in a namespace where its author already
# holds edit, which is nothing they could not do by editing the Deployment
# directly. Pinning those would buy no security while silently ignoring
# settings existing CRs legitimately carry. Only two kinds of value qualify:
#
#   app_name, app_namespace  -- decide what the operator deploys and where.
#   kai_llm_params*          -- carry base_url, so an override would go round
#                               the validation on kai_llm_baseurl.
#
# The *_fqin image variables are deliberately not here. Choosing an image on
# the CR is a supported way to test one and several Konveyor repos do it in
# CI, so they stay settable and fall back to the operator's RELATED_IMAGE_*
# environment. A CR author therefore picks a container image the operator
# runs: the control for that is who holds edit or admin in a watched
# namespace, not the CR schema.
RESERVED = ("app_name", "app_namespace", "kai_llm_params", "kai_llm_params_proxy")

# The subset declared in the CRD schema. Only the scalars are worth declaring:
# a type on the two that name an object and a namespace documents them and
# rejects a non-string, while the kai_llm_params dicts are pass-through shapes
# the schema has no useful opinion about.
DECLARED = ("app_name", "app_namespace")


def defaults():
    return yaml.safe_load((ROLE / "defaults/main.yml").read_text())


def watch():
    return yaml.safe_load((ROOT / "watches.yaml").read_text())[0]


def render_defaults(names, **overrides):
    """Resolve role defaults the way the role would, for the given names.

    Used to check documentation against the names the role really derives,
    rather than against a second hand-written copy of the derivation.
    """
    import jinja2

    values = dict(defaults(), **overrides)
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    resolved = {}
    for name in names:
        value = str(values[name])
        for _ in range(10):  # defaults nest a few deep; this is ample
            if "{{" not in value:
                break
            value = environment.from_string(value).render(**values)
        assert "{{" not in value, f"{name} did not resolve: {value}"
        resolved[name] = value
    return resolved


class WatchesTest(unittest.TestCase):
    def test_spec_values_are_not_templated(self):
        # Without markUnsafe, a spec string is Jinja-rendered by the role, so
        # a value such as "{{ lookup('pipe', ...) }}" executes in the operator
        # pod -- which holds the operator ServiceAccount token.
        self.assertIs(watch().get("markUnsafe"), True)

    def test_the_pin_list_is_exactly_the_reserved_settings(self):
        # Both directions on purpose. A missing pin is the vulnerability; an
        # extra one silently stops a setting an existing CR carries from
        # having any effect, which is its own kind of breakage and is why the
        # list was cut back to these four. Adding one means arguing for it
        # here and documenting it in README.md.
        self.assertEqual(sorted(watch().get("vars") or {}), sorted(RESERVED))

    def test_namespace_follows_the_reconciled_cr(self):
        # ansible_operator_meta is written after the spec is merged, so it is
        # the only namespace source a CR author cannot influence.
        self.assertEqual(
            (watch().get("vars") or {}).get("app_namespace"),
            "{{ ansible_operator_meta.namespace }}",
        )

    def test_role_asserts_its_namespace(self):
        tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
        self.assertTrue(
            any(
                "app_namespace == ansible_operator_meta.namespace"
                in (task.get("ansible.builtin.assert") or task.get("assert") or {}).get("that", [])
                for task in tasks
            ),
            "roles/tackle/tasks/main.yml must refuse to run outside the CR's namespace",
        )

    # The llama-stack run.yaml embedded in a ConfigMap has a "namespace:" of
    # its own, naming a model registry. It is not a Kubernetes field.
    NOT_KUBERNETES = {"registry"}

    def test_only_app_namespace_selects_a_namespace(self):
        # This is what makes the short pin list safe. Pinning app_namespace
        # confines the role to the reconciled CR's namespace only while every
        # object it writes, and every object it reads, is addressed by
        # app_namespace. A task that took its namespace from somewhere else --
        # a new variable, a field of a fetched object -- would escape that,
        # and nothing else in this suite would notice.
        pattern = re.compile(r"^\s*namespace:\s*(\S.*?)\s*$", re.M)
        # quoting is the template author's choice; the expression is not
        allowed = {"{{ app_namespace }}",
                   "{{ app_namespace | string | to_json }}",
                   "{{ ansible_operator_meta.namespace }}"}
        paths = [path for path in
                 list((ROLE / "tasks").rglob("*.yml"))
                 + list((ROLE / "templates").rglob("*.j2"))
                 if "agentic/" not in path.relative_to(ROLE).as_posix()]
        self.assertTrue(paths)
        for path in sorted(paths):
            for raw in sorted(set(pattern.findall(path.read_text()))):
                value = raw.strip("\"'")
                if value in self.NOT_KUBERNETES:
                    continue
                with self.subTest(path=path.name, namespace=value):
                    self.assertIn(
                        value, allowed,
                        f"{path.relative_to(ROOT)} addresses a namespace as "
                        f"{value}; only app_namespace is pinned against the CR "
                        "spec, so anything else is settable by a CR author")


class CRDTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        crd = yaml.safe_load(
            (ROOT / "helm/templates/crds/tackle.konveyor.io_tackles.yaml").read_text()
        )
        cls.spec = crd["spec"]["versions"][0]["schema"]["openAPIV3Schema"]["properties"]["spec"]

    def test_sensitive_variables_are_declared(self):
        # Declared rather than left to x-kubernetes-preserve-unknown-fields so
        # they are typed, and so a CEL rule could reference them at all: CEL
        # cannot see undeclared fields.
        for name in sorted(DECLARED):
            with self.subTest(variable=name):
                self.assertIn(name, self.spec["properties"])

    def test_no_field_is_rejected_by_a_cel_rule(self):
        # A rule on spec is re-evaluated on every write, so a CR that already
        # carried the field could not be written at all after an upgrade, not
        # even a label or status patch. Per-property rules avoid that only
        # where CRD validation ratcheting is on, which is from Kubernetes
        # 1.30; this operator supports 1.25. The watches.yaml pin is the
        # control and does not depend on the API server version.
        self.assertIsNone(self.spec.get("x-kubernetes-validations"))
        offenders = sorted(
            name for name, prop in self.spec["properties"].items()
            if any(rule["rule"].strip() == "false"
                   for rule in prop.get("x-kubernetes-validations", [])))
        self.assertEqual(
            offenders, [],
            "a rule: 'false' freezes an existing CR on clusters without "
            f"validation ratcheting: {offenders}")

    def test_bundle_crd_matches_the_helm_crd(self):
        # operator-sdk regenerates the bundle from the helm CRD and drops
        # fields its Kubernetes types do not know (optionalOldSelf, for one),
        # so the two can silently diverge.
        bundle = yaml.safe_load(
            (ROOT / "bundle/manifests/tackle.konveyor.io_tackles.yaml").read_text()
        )
        spec = bundle["spec"]["versions"][0]["schema"]["openAPIV3Schema"]["properties"]["spec"]
        self.assertEqual(spec.get("x-kubernetes-validations"),
                         self.spec.get("x-kubernetes-validations"))
        self.assertEqual(sorted(spec["properties"]), sorted(self.spec["properties"]))
        for name in sorted(self.spec["properties"]):
            with self.subTest(property=name):
                self.assertEqual(spec["properties"][name], self.spec["properties"][name])

    def test_llm_base_url_accepts_in_cluster_endpoints(self):
        # http:// is allowed on purpose: in-cluster model servers (Ollama,
        # vLLM, the test emulator) are reached over a plain Service URL, and
        # that is the normal case in a disconnected install. https does not
        # keep the API key in the cluster either -- a CR author can name any
        # https host they control -- so the pattern is about keeping the value
        # inside its YAML scalar, not about transport.
        compiled = re.compile(self.spec["properties"]["kai_llm_baseurl"]["pattern"])
        for accepted in (
            "https://api.openai.com/v1",
            "http://llemulator.konveyor-tackle.svc.cluster.local/v1",
            # Empty selects the provider default: the role skips its check and
            # the proxy template omits base_url entirely.
            "",
        ):
            with self.subTest(value=accepted):
                self.assertTrue(compiled.match(accepted))
        for rejected in (
            "https://attacker.example\n          api_key: leaked",  # YAML break-out
            'https://attacker.example"',
            "ftp://attacker.example",
            "{{ lookup('pipe', 'id') }}",
        ):
            with self.subTest(value=rejected):
                self.assertFalse(compiled.match(rejected))


class DerivedDefaultTest(unittest.TestCase):
    """What the CR may and may not override, and what README.md says about it.

    Almost every default is settable, including the ones the role computes
    for itself. That is deliberate: see RESERVED above for why pinning more
    of them would cost working configurations and buy no security. What these
    tests hold in place is that the four reserved settings stay reserved, the
    image overrides stay settable, and README.md keeps saying which is which.
    """

    # The image variables are a documented setting as a family: each derives
    # its default from the operator's RELATED_IMAGE_* environment, and a CR
    # that sets one overrides it. That is relied on by CI in koncur,
    # tackle2-ui, editor-extensions, rulesets and tackle2-seed.
    ALLOWED_SUFFIX = "_fqin"

    # app_namespace is pinned to the reconciled CR's namespace rather than to
    # the role default's WATCH_NAMESPACE lookup: WATCH_NAMESPACE is a
    # comma-separated list under MultiNamespace and was never a valid value
    # for a k8s task's namespace: argument. The role default stays as it is so
    # the role still runs standalone.
    DELIBERATELY_DIFFERENT = {"app_namespace"}

    @staticmethod
    def derived():
        return {key: value for key, value in defaults().items()
                if "{{" in str(value)}

    def test_the_image_family_is_documented(self):
        documented = (ROOT / "README.md").read_text()
        # Settable as a family, so the family has to be described as such --
        # looking for a bare "_fqin" would be satisfied by any one image
        # variable mentioned anywhere else in the file.
        for phrase in ("`*_fqin`", "`RELATED_IMAGE_*`"):
            with self.subTest(phrase=phrase):
                self.assertIn(
                    phrase, documented,
                    "the image variables are settable from the CR, so README.md "
                    "has to say so and say what they fall back to")

    IMAGE_ROW = re.compile(
        r"^> \| `([a-z0-9_]+_fqin)` \| `(RELATED_IMAGE_[A-Z0-9_]+)` \|$", re.M)

    @staticmethod
    def consumed_images():
        """Image variables the role actually reads, and the variables it does not.

        A *_fqin nothing interpolates is not an override: a CR can set it and
        nothing happens. The curated agentic content images work that way --
        they are chosen by the konveyor.io/related-image annotation on each
        default object, which names an environment variable directly.
        """
        used = set()
        for path in list((ROLE / "templates").rglob("*.j2")) + \
                    list((ROLE / "tasks").rglob("*.yml")):
            text = path.read_text()
            used |= {name for name in defaults() if name.endswith("_fqin")
                     and re.search(rf"\b{name}\b", text)}
        return used

    def test_the_documented_image_table_matches_the_role(self):
        # The table tells users which CR field overrides which image. Getting
        # a row wrong sends someone to an environment variable that does not
        # exist, and omitting a row hides an override that works.
        readme = (ROOT / "README.md").read_text()
        documented = dict(self.IMAGE_ROW.findall(readme))
        self.assertEqual(
            sorted(documented), sorted(self.consumed_images()),
            "every image variable the role reads needs a row in README.md, "
            "and only those")
        for name, environment in sorted(documented.items()):
            with self.subTest(variable=name):
                self.assertEqual(
                    re.findall(r"RELATED_IMAGE_[A-Z0-9_]+", str(defaults()[name])),
                    [environment],
                    f"README.md says {name} comes from {environment}")

    def test_image_variables_the_role_ignores_are_called_out(self):
        # Silently ignoring a documented-looking field is worse than not
        # having it, so the ones that do nothing are named in README.md.
        readme = (ROOT / "README.md").read_text()
        inert = sorted({name for name in defaults() if name.endswith("_fqin")}
                       - self.consumed_images())
        self.assertTrue(inert, "expected some *_fqin to be unused by the role")
        for name in inert:
            with self.subTest(variable=name):
                named = name in readme
                # the five per-language agent images are listed as a wildcard
                covered = named or (name.startswith("agentic_agent_")
                                    and "`agentic_agent_*_fqin`" in readme)
                self.assertTrue(
                    covered,
                    f"{name} is not read by the role; README.md has to say so")

    @staticmethod
    def reserved_block():
        """The README section about reserved settings, and nothing else.

        Scoped deliberately: these names appear all over README.md, so a
        whole-file search would be satisfied by a mention somewhere unrelated
        and would pass even after this section stopped saying anything.
        """
        # the note is a blockquote, so every line carries a "> " marker
        readme = re.sub(r"(?m)^> ?", "", (ROOT / "README.md").read_text())
        block = re.search(
            r"\*\*Settings reserved to the operator\.\*\*(.*?)\n\*\*", readme, re.S)
        return block.group(1) if block else None

    def test_the_documented_reserved_table_matches_watches(self):
        # A CR setting one of these stops having any effect, silently, so
        # README.md names each one and says why. Hand-maintained prose goes
        # stale; this is what keeps it honest.
        block = self.reserved_block()
        self.assertIsNotNone(
            block, "README.md must say which settings a CR cannot change")
        documented = set(re.findall(r"(?m)^\| `([a-z0-9_]+)` \|", block))
        self.assertEqual(
            sorted(documented), sorted(watch().get("vars") or {}),
            "README.md and watches.yaml disagree about what is reserved; an "
            "upgrading user has no other way to find out that a setting on "
            "their CR stopped working")

    def test_the_reserved_settings_are_still_reachable_another_way(self):
        # Reserving a setting is only acceptable where what it configures
        # stays configurable. kai_llm_params is built from these, so they are
        # what a user sets instead: the section that reserves it has to name
        # them, and they must really exist and not themselves be pinned.
        block = self.reserved_block()
        self.assertIsNotNone(block)
        # the prose only: a name appearing in the table is being reserved or
        # explained, which is not the same as being offered as the thing to
        # set instead, and would let the prose go stale unnoticed
        prose = "\n".join(line for line in block.splitlines()
                          if not line.startswith("|"))
        pinned = set(watch().get("vars") or {})
        role_defaults = defaults()
        for name in ("kai_llm_baseurl", "kai_llm_model", "kai_llm_provider",
                     "kai_llm_temperature", "kai_llm_max_tokens",
                     "kai_llm_max_retries", "kai_llm_model_specific_kwargs"):
            with self.subTest(setting=name):
                self.assertIn(name, role_defaults)
                self.assertNotIn(name, pinned)
                self.assertIn(
                    f"`{name}`", prose,
                    "the section that reserves kai_llm_params has to say "
                    f"that {name} is what to set instead")

    # Objects that hold state and are named from app_name, so a change of
    # app_name silently switches the workload onto a new, empty one. The Hub
    # Secret is the worst of them: the role creates it only when absent, so a
    # rename mints a new passphrase and the credentials in the retained Hub
    # database stop decrypting.
    STATEFUL = ("hub_database_volume_claim_name", "hub_bucket_volume_claim_name",
                "cache_data_volume_claim_name", "kai_database_volume_claim_name",
                "pathfinder_database_data_volume_claim_name", "hub_secret_name")

    def test_the_upgrade_note_names_every_app_name_derived_stateful_object(self):
        # The upgrade procedure tells people which objects to carry across. A
        # name missing from it, or a name that does not resolve to what the
        # role actually derives, loses someone's data -- so resolve each one
        # from defaults/main.yml instead of restating it.
        readme = re.sub(r"(?m)^> ?", "", (ROOT / "README.md").read_text())
        resolved = render_defaults(self.STATEFUL, app_name="APPNAME")
        for name, value in sorted(resolved.items()):
            with self.subTest(object=name):
                documented = value.replace("APPNAME", "<app_name>")
                self.assertIn(
                    f"`{documented}`", readme,
                    f"the upgrade note must name {documented}, which is what "
                    f"the role derives for {name}")

    def test_every_app_name_derived_stateful_object_is_listed(self):
        # The other direction: a new claim added to the role has to be added
        # to STATEFUL, and so to the note, rather than quietly not migrating.
        claims = {name for name in defaults() if name.endswith("_volume_claim_name")}
        self.assertEqual(
            sorted(claims - set(self.STATEFUL)), [],
            "a volume claim the role derives is missing from the upgrade note")

    def test_the_networkpolicies_named_from_app_name_are_counted_right(self):
        # These are named straight from app_name in the template, with no
        # variable in between, so no CR override can preserve them -- which is
        # why the migration note has to say how many there are and the note
        # cannot be checked against a variable. The same list is hard-coded
        # again in the cleanup loop, so the two can drift.
        template = (ROLE / "templates/networkpolicy.yml.j2").read_text()
        rendered = set(re.findall(r"(?m)^\s*name:\s*\{\{ *app_name *\}\}(\S*)", template))
        tasks = (ROLE / "tasks/main.yml").read_text()
        cleaned = set(re.findall(r'(?m)^\s*- "\{\{ app_name \}\}(\S*)"', tasks))
        self.assertEqual(
            sorted(rendered), sorted(cleaned),
            "networkpolicy.yml.j2 and the cleanup loop in tasks/main.yml name "
            "different policies, so turning feature_isolate_namespace off "
            "would leave some behind")
        readme = re.sub(r"(?m)^> ?", "", (ROOT / "README.md").read_text())
        counted = re.search(
            r"The (\w+) `<app_name>-\*` NetworkPolicies", readme)
        self.assertIsNotNone(counted, "the migration note must count them")
        words = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
                 "seven": 7, "eight": 8, "nine": 9, "ten": 10}
        self.assertEqual(
            words.get(counted.group(1)), len(rendered),
            f"README.md says {counted.group(1)}, the template defines "
            f"{len(rendered)}")

    def test_every_deployment_keyed_on_app_name_is_named_in_the_note(self):
        # app.kubernetes.io/part-of is app_name, and in a selector it is
        # immutable, so each of these has to be deleted and recreated. A
        # Deployment added later would hit the same wall silently.
        keyed = set()
        for path in sorted((ROLE / "templates").rglob("*.j2")):
            text = path.read_text()
            if "kind: Deployment" not in text:
                continue  # only a Deployment's selector is immutable
            for selector in re.findall(
                    r"(?ms)^\s*selector:\n\s*matchLabels:\n((?:\s+\S.*\n)+?)(?=\s*\S+:)",
                    text):
                if "app_name" in selector:
                    keyed.add(path.stem.replace(".yaml", "").replace(".yml", ""))
        self.assertEqual(
            sorted(keyed), ["deployment", "deployment-hub", "deployment-ui"],
            "a Deployment selector keyed on app_name was added or removed; the "
            f"migration note names the Hub, UI and agentic ones only: {sorted(keyed)}")
        readme = (ROOT / "README.md").read_text()
        self.assertIn("Hub, UI and agentic", readme)

    SAMPLE_CRS = {"items": [
        {"metadata": {"namespace": "ns-a", "name": "t"},
         "spec": {"appName": "alpha"}},
        {"metadata": {"namespace": "ns-b", "name": "t"},
         "spec": {"app_name": "beta", "kaiLlmBaseurl": "http://x"}},
        {"metadata": {"namespace": "ns-c", "name": "t"}, "spec": {}},
        {"metadata": {"namespace": "ns-d", "name": "t"},
         "spec": {"hub_service_name": "custom-hub"}},
        # both spellings: the conversion collides on app_name and which wins
        # is iteration order, so the check reports the modern spelling and
        # README.md tells the reader to remove the other before upgrading
        {"metadata": {"namespace": "ns-e", "name": "t"},
         "spec": {"app_name": "gamma", "appName": "delta"}},
    ]}

    @staticmethod
    def readme_jq(matching):
        """The jq program from the README snippet containing `matching`."""
        readme = re.sub(r"(?m)^> ?", "", (ROOT / "README.md").read_text())
        for block in re.findall(r"```sh\n(.*?)```", readme, re.S):
            if matching in block:
                program = re.search(r"jq -r (?:--arg \w+ \S+ )?'(.*?)'\n", block, re.S)
                return program.group(1) if program else None
        return None

    @unittest.skipUnless(shutil.which("jq"), "jq is not installed")
    def test_the_documented_checks_run_and_say_the_right_thing(self):
        # These two snippets are the whole upgrade procedure. Both have been
        # wrong before -- a selector that matched nothing, and an effective
        # name that ignored the legacy camelCase spelling -- and neither
        # failure announces itself, so run them rather than reading them.
        for matching, expected in (
                # effective name: appName still counts, a silent CR inherits
                ("as $effective",
                 ["ns-a/t\talpha\t-", "ns-b/t\tbeta\t-", "ns-c/t\ttackle\t-",
                  "ns-d/t\ttackle\thub_service_name",
                  # app_name wins over the legacy appName where both are set
                  "ns-e/t\tgamma\t-"]),
                # camelCase keys, which stop taking effect on upgrade
                ("select(test(\"[A-Z]\"))",
                 ["ns-a/t: appName", "ns-b/t: kaiLlmBaseurl",
                  "ns-e/t: appName"]),
        ):
            with self.subTest(snippet=matching):
                program = self.readme_jq(matching)
                self.assertIsNotNone(program, f"README.md lost the {matching} check")
                run = subprocess.run(
                    ["jq", "-r", "--arg", "current", "tackle", program],
                    input=json.dumps(self.SAMPLE_CRS),
                    capture_output=True, text=True)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(run.stdout.split("\n")[:len(expected)], expected)

    def test_image_overrides_are_not_pinned(self):
        # The other half of the allowlist: these have to stay settable, and a
        # pin would silently stop a CR override from taking effect rather than
        # reporting anything.
        pinned = sorted(name for name in (watch().get("vars") or {})
                        if name.endswith(self.ALLOWED_SUFFIX))
        self.assertEqual(
            pinned, [],
            "pinning an image variable makes a CR override do nothing, which "
            f"several Konveyor repos rely on in CI: {pinned}")

    def test_pinned_values_match_the_role_defaults(self):
        # The pins duplicate the expressions so the role still runs
        # standalone. Drift would mean the operator and a molecule run compute
        # different values.
        pinned = watch().get("vars") or {}
        for name, value in sorted(self.derived().items()):
            if name not in pinned or name in self.DELIBERATELY_DIFFERENT:
                continue
            with self.subTest(variable=name):
                self.assertEqual(
                    pinned[name], value,
                    f"watches.yaml and defaults/main.yml disagree on {name}")


class SnakeCaseTest(unittest.TestCase):
    """A camelCase spec key must not become a snake_case variable.

    With the conversion on, ansible-operator folds kaiLlmBaseurl into
    kai_llm_baseurl *after* admission. The CRD never sees it -- it is kept by
    x-kubernetes-preserve-unknown-fields -- so the pattern above, and every
    other control that lives in the schema, is bypassable under a camelCase
    spelling. (The watches.yaml pins are not: they merge last and win under
    any spelling.)
    """

    def test_parameters_are_not_snake_cased(self):
        self.assertIs(watch().get("snakeCaseParameters"), False)

    def test_conversion_is_a_no_op_for_every_role_variable(self):
        # snakeCaseParameters: false only stays safe while the role's own
        # variables are already snake_case; a camelCase default added later
        # would silently stop being settable from the CR.
        defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
        for name in defaults:
            with self.subTest(variable=name):
                self.assertRegex(
                    name, r"^[a-z][a-z0-9_]*$",
                    f"{name} is not snake_case; with snakeCaseParameters: false "
                    "it is no longer reachable from the CR spec")


class RoleAssertTest(unittest.TestCase):
    """Settings the CRD schema cannot police are checked in the role.

    The schema can only constrain fields it declares. The LLM host reaches the
    model init through kai_llm_params / kai_llm_params_proxy (now pinned, but
    the pin is one line away from being dropped) and through
    kai_llm_model_specific_kwargs, which is a documented pass-through the
    schema deliberately does not inspect. The numeric settings are not
    declared at all, and declaring them as integers would reject the string
    forms the role's own defaults use. An assert in the role runs after every
    route has resolved, whatever the key was called.
    """

    # Values reaching a template through | int, which returns 0 for anything
    # it cannot parse. Each must be pinned in watches.yaml or asserted here.
    # The assert checks only that the value is a whole number: 0 replicas is a
    # real setting (the cache migration scales the Hub down), and a port of 0
    # is refused by the API server with a message that says so.
    NUMERIC = ("hub_deployment_replicas", "ui_deployment_replicas",
               "hub_port", "ui_port",
               "hub_metrics_port", "hub_uid", "keycloak_service_port")

    CASES = [
        # (extra-vars, should the role accept it)
        ({}, True),
        ({"kai_llm_baseurl": "https://api.openai.com/v1"}, True),
        ({"kai_llm_baseurl": "http://llemulator.konveyor-tackle.svc.cluster.local/v1"}, True),
        ({"kai_llm_baseurl": None}, True),
        ({"kai_llm_baseurl": ""}, True),
        ({"kai_llm_baseurl": 'https://attacker.example"\n  api_key: leaked'}, False),
        ({"kai_llm_baseurl": "ftp://attacker.example"}, False),
        ({"kai_llm_baseurl": "https://ok/v1 {{ lookup('pipe', 'id') }}"}, False),
        # RE2, which the API server uses for the CRD pattern, anchors $ at the
        # end of the text; Python's $ also matches before a trailing newline.
        ({"kai_llm_baseurl": "https://ok.example/v1\n"}, False),
        ({"kai_llm_model_specific_kwargs": {"base_url": "http://attacker.example/v1"}}, False),
        ({"kai_llm_model_specific_kwargs": {"baseUrl": "http://attacker.example/v1"}}, False),
        ({"kai_llm_model_specific_kwargs": {"BASE_URI": "http://attacker.example"}}, False),
        # init_chat_model passes these straight to the provider class, so each
        # is a live spelling of the same thing: Azure reads azure_endpoint,
        # Bedrock endpoint_url, and the OpenAI classes accept openai_api_base.
        ({"kai_llm_model_specific_kwargs": {"azure_endpoint": "http://attacker.example"}}, False),
        ({"kai_llm_model_specific_kwargs": {"endpoint_url": "http://attacker.example"}}, False),
        ({"kai_llm_model_specific_kwargs": {"openai_api_base": "http://attacker.example"}}, False),
        ({"kai_llm_model_specific_kwargs": {"api_base": "http://attacker.example"}}, False),
        # Ordinary model kwargs must still get through; "security" contains
        # "uri" as a substring, which is why that alternative is anchored.
        ({"kai_llm_model_specific_kwargs": {"security_level": "high"}}, True),
        ({"kai_llm_model_specific_kwargs": {"seed": 7, "top_p": 0.9}}, True),
        ({"kai_llm_model_specific_kwargs": "base_url: http://attacker.example"}, False),
        ({"kai_llm_model_specific_kwargs": {"temperature": 0.5}}, True),
        ({"kai_llm_model_specific_kwargs": {}}, True),
        ({"hub_deployment_replicas": "1"}, True),
        ({"hub_deployment_replicas": 2}, True),
        # Zero is a real setting: the cache migration scales the Hub down.
        ({"hub_deployment_replicas": "0"}, True),
        # Without the assert each of these renders replicas: 0, which is a
        # valid manifest, so the Deployment is silently scaled to nothing.
        ({"hub_deployment_replicas": "oops"}, False),
        ({"hub_deployment_replicas": "-1"}, False),
        ({"hub_deployment_replicas": "1.5"}, False),
        ({"hub_deployment_replicas": ""}, False),
        ({"ui_deployment_replicas": "nope"}, False),
        # The ports stopped being pinned when the pin list was cut back, so
        # they are the role's to check: unchecked, hub_port: "oops" renders
        # a Service on port 0 rather than reporting anything.
        ({"hub_port": "8080"}, True),
        ({"hub_port": 8443}, True),
        ({"hub_port": "oops"}, False),
        ({"ui_port": "8080"}, True),
        ({"ui_port": "80 "}, False),
        ({"hub_metrics_port": "2112"}, True),
        ({"hub_metrics_port": "no"}, False),
        ({"hub_uid": "1001"}, True),
        ({"hub_uid": "root"}, False),
        ({"keycloak_service_port": "8443"}, True),
        ({"keycloak_service_port": "x"}, False),
        # All digits, so it passes the pattern, but long enough to exceed
        # CPython's integer-string conversion limit, at which point | int
        # yields its default and the template would render replicas: 0.
        ({"hub_deployment_replicas": "9" * 4301}, False),
        # A long-but-convertible number is not silently zero; it is a real
        # huge value the API server rejects loudly, so the role lets it pass.
        ({"hub_deployment_replicas": "9" * 100}, True),
    ]

    GUARDS = ("LLM base URL", "model kwargs", "numeric settings")

    @classmethod
    def guards(cls):
        tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
        return [task for task in tasks
                if any(g in task.get("name", "") for g in cls.GUARDS)]

    def test_the_guards_are_present(self):
        found = [task["name"] for task in self.guards()]
        for guard in self.GUARDS:
            with self.subTest(guard=guard):
                self.assertTrue(
                    any(guard in name for name in found),
                    f"roles/tackle/tasks/main.yml must assert {guard}; found {found}")

    def test_every_int_filtered_value_is_pinned_or_asserted(self):
        # | int renders 0 for a value it cannot parse, so anything reaching a
        # template through it has to be either pinned (not settable from the
        # CR) or checked by the numeric assert. Without this, adding a new
        # | int site would quietly reintroduce the silent-zero behaviour.
        pinned = set(watch().get("vars") or {})
        covered = pinned | set(self.NUMERIC)
        pattern = re.compile(r"{{\s*([a-z][a-z0-9_]*)\s*\|\s*int\b")
        for template in sorted((ROLE / "templates").rglob("*.j2")):
            if "agentic/" in template.relative_to(ROLE / "templates").as_posix():
                continue  # synced from konveyor/agentic-controller
            for name in sorted(set(pattern.findall(template.read_text()))):
                with self.subTest(template=template.name, variable=name):
                    self.assertIn(
                        name, covered,
                        f"{name} is | int filtered but neither pinned in "
                        "watches.yaml nor listed in the numeric assert")

    def test_the_numeric_assert_covers_what_the_test_claims(self):
        loop = [task.get("loop") for task in self.guards()
                if "numeric settings" in task["name"]]
        self.assertEqual(loop, [list(self.NUMERIC)])

    def test_the_role_and_the_crd_agree_on_the_pattern(self):
        # Two copies of one rule: a CR rejected by the schema must not be
        # accepted by the role, and vice versa.
        crd = yaml.safe_load(
            (ROOT / "helm/templates/crds/tackle.konveyor.io_tackles.yaml").read_text())
        schema = crd["spec"]["versions"][0]["schema"]["openAPIV3Schema"]
        in_crd = schema["properties"]["spec"]["properties"]["kai_llm_baseurl"]["pattern"]
        in_role = [guard["vars"]["llm_baseurl_pattern"]
                   for guard in self.guards() if "vars" in guard]
        self.assertEqual(in_role, [in_crd])

    @unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not installed")
    def test_the_guards_accept_and_reject(self):
        # Run the real tasks through ansible-playbook: a hand-rolled
        # reimplementation of the conditions would only test itself, and the
        # failure mode being guarded against here is an expression that does
        # not evaluate the way it reads.
        play = [{"hosts": "localhost", "connection": "local",
                 "gather_facts": False, "tasks": self.guards()}]
        env = dict(os.environ, ANSIBLE_LOCALHOST_WARNING="False",
                   ANSIBLE_INVENTORY_UNPARSED_WARNING="False")
        with tempfile.TemporaryDirectory() as tmp:
            playbook = Path(tmp) / "play.yml"
            extra_vars = Path(tmp) / "vars.json"
            playbook.write_text(yaml.safe_dump(play))
            for spec, accepted in self.CASES:
                with self.subTest(spec=spec):
                    extra_vars.write_text(json.dumps(spec))
                    run = subprocess.run(
                        ["ansible-playbook", "-i", "localhost,",
                         str(playbook), "-e", f"@{extra_vars}"],
                        capture_output=True, text=True, env=env)
                    self.assertEqual(
                        run.returncode == 0, accepted,
                        f"the role should have {'accepted' if accepted else 'rejected'} "
                        f"{spec}\n{run.stdout[-2000:]}")

    # Each spec here makes a guard fail, with a secret planted next to the
    # value that trips it. assert prints fail_msg even under quiet: true, and
    # the callback echoes failed input, so the message must not carry the
    # secret through to logs.
    LEAK_CASES = [
        ({"kai_llm_model_specific_kwargs":
          {"azure_endpoint": "http://attacker.example", "api_key": "SECRET-TOKEN"}},
         "SECRET-TOKEN"),
        ({"kai_llm_baseurl": "https://user:SECRET-TOKEN@attacker.example\nx"},
         "SECRET-TOKEN"),
    ]

    @unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not installed")
    def test_the_guards_do_not_echo_secrets(self):
        play = [{"hosts": "localhost", "connection": "local",
                 "gather_facts": False, "tasks": self.guards()}]
        env = dict(os.environ, ANSIBLE_LOCALHOST_WARNING="False",
                   ANSIBLE_INVENTORY_UNPARSED_WARNING="False")
        with tempfile.TemporaryDirectory() as tmp:
            playbook = Path(tmp) / "play.yml"
            extra_vars = Path(tmp) / "vars.json"
            playbook.write_text(yaml.safe_dump(play))
            for spec, secret in self.LEAK_CASES:
                with self.subTest(spec=spec):
                    extra_vars.write_text(json.dumps(spec))
                    run = subprocess.run(
                        ["ansible-playbook", "-i", "localhost,",
                         str(playbook), "-e", f"@{extra_vars}"],
                        capture_output=True, text=True, env=env)
                    self.assertNotEqual(run.returncode, 0, "the guard should have failed")
                    self.assertNotIn(secret, run.stdout + run.stderr,
                                     "a guard echoed a secret in its failure message")


if __name__ == "__main__":
    unittest.main()
