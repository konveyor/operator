"""Guard the controls that stop a Tackle CR spec from driving operator internals.

ansible-operator passes every key of the CR spec to the role as an Ansible
extra-var. Extra-vars outrank role defaults/, role vars/ and set_fact, so the
role itself cannot defend against them -- the controls all live in watches.yaml
and in the CRD schema, and this module is what keeps them in place.

Tenants reach the Tackle CR through the aggregated edit/admin ClusterRoles that
OLMv0 generates for every owned CRD (CVE-2026-133354 / RHSB-2026-022).
"""

import re
from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles/tackle"

# Variables that choose a namespace, an object name, or a container image. A CR
# that sets one of these picks what the operator deploys and where, using the
# operator's own credentials.
SENSITIVE = ("app_name", "app_namespace")


def defaults():
    return yaml.safe_load((ROLE / "defaults/main.yml").read_text())


def watch():
    return yaml.safe_load((ROOT / "watches.yaml").read_text())[0]


def sensitive_names():
    return set(SENSITIVE) | {key for key in defaults() if key.endswith("_fqin")}


class WatchesTest(unittest.TestCase):
    def test_spec_values_are_not_templated(self):
        # Without markUnsafe, a spec string is Jinja-rendered by the role, so
        # a value such as "{{ lookup('pipe', ...) }}" executes in the operator
        # pod -- which holds the operator ServiceAccount token.
        self.assertIs(watch().get("markUnsafe"), True)

    def test_every_sensitive_variable_is_pinned(self):
        pinned = watch().get("vars") or {}
        for name in sorted(sensitive_names()):
            with self.subTest(variable=name):
                self.assertIn(
                    name,
                    pinned,
                    f"{name} is settable from the CR spec; pin it in watches.yaml vars:",
                )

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


class CRDTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        crd = yaml.safe_load(
            (ROOT / "helm/templates/crds/tackle.konveyor.io_tackles.yaml").read_text()
        )
        cls.spec = crd["spec"]["versions"][0]["schema"]["openAPIV3Schema"]["properties"]["spec"]

    def test_sensitive_variables_are_declared_and_rejected(self):
        # CEL cannot see fields hidden behind x-kubernetes-preserve-unknown-fields,
        # so each one has to be declared before a rule can reject it.
        rules = " ".join(rule["rule"] for rule in self.spec["x-kubernetes-validations"])
        for name in sorted(sensitive_names()):
            with self.subTest(variable=name):
                self.assertIn(name, self.spec["properties"])
                self.assertIn(f"!has(self.{name})", re.sub(r"\s+", "", rules).replace("&&", " && "))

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


if __name__ == "__main__":
    unittest.main()
