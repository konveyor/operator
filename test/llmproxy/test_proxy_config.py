"""Render the LLM proxy ConfigMap and exercise the settings checks that guard it."""

import json
import sys
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentic"))

from ansible_test_case import AnsibleTestCase  # noqa: E402

HEADERS = {"x-gateway-auth": "some-token-value", "x-gateway-client": "some-client-id"}


class ProxyConfigTest(AnsibleTestCase):
    def setUp(self):
        super().setUp()
        self.variables.update(
            {
                "kai_llm_proxy_enabled": True,
                "kai_llm_provider": "openai",
                "kai_llm_model": "gpt-4o",
            }
        )

    def render(self, **variables):
        self.variables.update(variables)
        state = self.run_tasks(
            [
                {"include_tasks": str(self.role / "tasks/kai-llm-proxy-validate.yml")},
                {"k8s": {"state": "present", "template": "kai/llm-proxy-configmap.yaml.j2"}},
            ]
        )
        run_yaml = yaml.safe_load(state["objects"]["ConfigMap/llm-proxy"]["data"]["run.yaml"])
        return run_yaml["providers"]["inference"][0]

    def rejected(self, expected, **variables):
        self.variables.update(variables)
        self.run_tasks(
            [{"include_tasks": str(self.role / "tasks/kai-llm-proxy-validate.yml")}],
            success=False,
            failure_text=expected,
        )

    def test_no_headers_leaves_config_untouched(self):
        provider = self.render()
        self.assertEqual(provider["provider_type"], "remote::openai")
        self.assertNotIn("network", provider["config"])

    def test_headers_reach_every_provider_type(self):
        for name, provider_type in (
            ("openai", "remote::openai"),
            ("azure", "remote::azure-openai"),
            ("google", "remote::gemini"),
            ("anthropic", "remote::anthropic"),
            ("ollama", "remote::ollama"),
        ):
            with self.subTest(provider=name):
                provider = self.render(kai_llm_provider=name, kai_llm_proxy_headers=HEADERS)
                self.assertEqual(provider["provider_type"], provider_type)
                self.assertEqual(provider["config"]["network"], {"headers": HEADERS})

    def test_headers_do_not_displace_the_api_key_and_base_url(self):
        provider = self.render(kai_llm_baseurl="http://gateway/v1", kai_llm_proxy_headers=HEADERS)
        self.assertEqual(provider["config"]["api_key"], "${env.OPENAI_API_KEY}")
        self.assertEqual(provider["config"]["base_url"], "http://gateway/v1")
        self.assertEqual(provider["config"]["network"]["headers"], HEADERS)

    def test_custom_headers_kwarg_is_the_default_source(self):
        provider = self.render(kai_llm_model_specific_kwargs={"customHeaders": HEADERS, "top_p": 1})
        self.assertEqual(provider["config"]["network"]["headers"], HEADERS)

    def test_explicit_headers_win_over_the_kwarg(self):
        provider = self.render(
            kai_llm_model_specific_kwargs={"customHeaders": HEADERS},
            kai_llm_proxy_headers={"x-other": "1"},
        )
        self.assertEqual(provider["config"]["network"]["headers"], {"x-other": "1"})

    def test_null_custom_headers_kwarg_means_none(self):
        provider = self.render(kai_llm_model_specific_kwargs={"customHeaders": None})
        self.assertNotIn("network", provider["config"])

    def test_awkward_values_survive_yaml(self):
        headers = {
            "x-colon": "a: b",
            "x-hash": "value # not a comment",
            "x-star": "*literal",
            "x-quote": 'say "hi"',
            "x-env": "${env.GATEWAY_TOKEN}",
            "x-number": 42,
            "x-flag": True,
            "x-empty": "",
        }
        provider = self.render(kai_llm_proxy_headers=headers)
        self.assertEqual(
            provider["config"]["network"]["headers"],
            {**headers, "x-number": "42", "x-flag": "True"},
        )

    def test_known_and_passthrough_providers_are_accepted(self):
        for name in ("openai", "openai_api", "azure_openai", "gemini", "bedrock", "vllm", "ollama", "together-ai", None, ""):
            with self.subTest(provider=name):
                self.render(kai_llm_provider=name)

    def test_unknown_provider_names_are_rejected(self):
        for name in ("ChatGoogleGenerativeAI", "ChatOpenAI", "remote::openai", "open ai", "openai/", "openai\n"):
            with self.subTest(provider=name):
                self.rejected("does not map to an LLM proxy provider", kai_llm_provider=name)

    def test_rejection_message_lists_the_accepted_values(self):
        self.variables.update({"kai_llm_provider": "ChatGoogleGenerativeAI"})
        self.run_tasks(
            [{"include_tasks": str(self.role / "tasks/kai-llm-proxy-validate.yml")}],
            success=False,
            failure_text="anthropic, azure, azure_openai, bedrock, gemini, google, openai, openai_api",
        )

    def test_authorization_header_is_rejected_in_any_case(self):
        for name in ("Authorization", "authorization", "AUTHORIZATION"):
            with self.subTest(header=name):
                self.rejected("Authorization header is not accepted", kai_llm_proxy_headers={name: "Bearer x"})

    def test_malformed_headers_are_rejected(self):
        bad = (
            {"bad name": "x"},
            {"bad:name": "x"},
            {"": "x"},
            {"x-gateway\n": "x"},
            {"x-multi": "line one\nline two"},
            {"x-return": "a\rb"},
            {"x-nested": {"a": "b"}},
            {"x-list": ["a", "b"]},
            {"x-null": None},
        )
        for headers in bad:
            with self.subTest(headers=headers):
                self.rejected("valid HTTP header names", kai_llm_proxy_headers=headers)

    def test_headers_must_be_a_mapping(self):
        self.rejected("valid HTTP header names", kai_llm_proxy_headers=["x-a: b"])

    def test_bedrock_does_not_take_headers(self):
        self.rejected("bedrock provider does not send custom headers", kai_llm_provider="bedrock", kai_llm_proxy_headers=HEADERS)

    def test_reconcile_validates_before_creating_proxy_resources(self):
        tasks = yaml.safe_load((self.role / "tasks/kai.yml").read_text())
        names = [task["name"] for task in tasks if "name" in task]
        check = names.index("Validate LLM Proxy settings")
        self.assertLess(check, names.index("Create LLM Proxy ConfigMap"))
        self.assertLess(check, names.index("Create LLM Proxy Deployment"))
        task = next(t for t in tasks if t.get("name") == "Validate LLM Proxy settings")
        self.assertEqual(task["block"][0]["include_tasks"], "kai-llm-proxy-validate.yml")
        self.assertEqual(task["when"], "kai_llm_proxy_enabled | bool")


class ReconcileOrderTest(AnsibleTestCase):
    """Run kai.yml and the agentic tasks the way main.yml does, with settings the proxy rejects."""

    BAD = {"authorization": "Bearer nope"}

    def setUp(self):
        super().setUp()
        self.variables.update(
            {
                "kai_llm_proxy_enabled": True,
                "kai_solution_server_enabled": False,
                "kai_llm_provider": "openai",
                "kai_llm_model": "gpt-4o",
                "kai_llm_proxy_headers": self.BAD,
                "agentic_enabled": False,
                "agentic_sandbox_crd_present": False,
            }
        )
        self.state = json.loads(self.state_file.read_text())
        for kind, name in (
            ("Deployment", "kai-api"),
            ("Service", "kai-solution-server"),
            ("Deployment", "agentic-controller"),
        ):
            self.state["objects"][kind + "/" + name] = {
                "kind": kind,
                "metadata": {"name": name, "namespace": "test"},
            }
        self.state["objects"]["Secret/kai-db-secret"] = {
            "kind": "Secret",
            "metadata": {"name": "kai-db-secret", "namespace": "test"},
            "data": {"POSTGRESQL_PASSWORD": "cGFzc3dvcmQ="},
        }
        self.state_file.write_text(json.dumps(self.state))

    def reconcile(self, success):
        main = yaml.safe_load((self.role / "tasks/main.yml").read_text())
        closing = main[-1]
        self.assertEqual(closing["name"], "Fail on rejected LLM Proxy settings")
        return self.run_tasks(
            [
                {"import_tasks": str(self.role / "tasks/kai.yml")},
                {"import_tasks": str(self.role / "tasks/agentic.yml")},
                closing,
            ],
            success=success,
            failure_text="must be a mapping of valid HTTP header names",
        )

    def test_rejected_proxy_settings_do_not_block_teardown(self):
        state = self.reconcile(success=False)
        objects = state["objects"]
        self.assertNotIn("Deployment/kai-api", objects)
        self.assertNotIn("Service/kai-solution-server", objects)
        self.assertNotIn("Deployment/agentic-controller", objects)
        self.assertNotIn("Deployment/llm-proxy", objects)
        self.assertNotIn("ConfigMap/llm-proxy", objects)

    def test_valid_settings_reconcile_cleanly(self):
        self.variables["kai_llm_proxy_headers"] = HEADERS
        state = self.reconcile(success=True)
        self.assertIn("x-gateway-auth", state["objects"]["ConfigMap/llm-proxy"]["data"]["run.yaml"])
        self.assertIn("Deployment/llm-proxy", state["objects"])
        self.assertNotIn("Deployment/kai-api", state["objects"])

    def test_disabling_the_proxy_removes_its_config(self):
        self.variables["kai_llm_proxy_headers"] = HEADERS
        self.reconcile(success=True)
        self.variables["kai_llm_proxy_enabled"] = False
        state = self.reconcile(success=True)
        self.assertNotIn("ConfigMap/llm-proxy", state["objects"])
        self.assertNotIn("Deployment/llm-proxy", state["objects"])

    def test_disabling_the_proxy_ignores_unusable_header_values(self):
        for bad in (["x-a: b"], None, "x-a: b", {}):
            with self.subTest(headers=bad):
                self.variables["kai_llm_proxy_enabled"] = True
                self.variables["kai_llm_proxy_headers"] = HEADERS
                self.reconcile(success=True)
                self.variables["kai_llm_proxy_enabled"] = False
                self.variables["kai_llm_proxy_headers"] = bad
                state = self.reconcile(success=True)
                self.assertNotIn("ConfigMap/llm-proxy", state["objects"])
                self.assertNotIn("Deployment/llm-proxy", state["objects"])

    def proxy_condition(self, state):
        return [c for c in state["conditions"] if c["type"] == "LLMProxyReady"][-1]

    def test_rejected_settings_are_reported_on_the_condition(self):
        self.variables["kai_llm_proxy_headers"] = HEADERS
        self.reconcile(success=True)
        self.assertEqual(self.proxy_condition(json.loads(self.state_file.read_text()))["reason"], "DeploymentReady")
        self.variables["kai_llm_proxy_headers"] = self.BAD
        state = self.reconcile(success=False)
        # The earlier Deployment is kept, so it still reports ready, but the settings are not applied.
        self.assertIn("Deployment/llm-proxy", state["objects"])
        condition = self.proxy_condition(state)
        self.assertEqual(condition["status"], "False")
        self.assertEqual(condition["reason"], "SettingsRejected")
        self.assertNotIn("Bearer", condition["message"])
        self.assertNotIn("nope", condition["message"])


if __name__ == "__main__":
    unittest.main()
