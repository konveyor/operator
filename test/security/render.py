"""Render the tackle role's templates the way Ansible does.

The checks in test_spec_injection.py confirm the controls are declared. These
let the tests assert properties of the *rendered manifests*, which is the only
way to catch a CR value that changes the structure of a generated object
rather than just its own field.

Ansible's template lookup uses trim_blocks and keeps undefined variables
strict, so both are set here. Only the filters the role actually uses are
implemented.
"""

from pathlib import Path
import hashlib
import json
import shlex

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "roles/tackle"
TEMPLATES = ROLE / "templates"

# Synced verbatim from konveyor/agentic-controller by its hack/sync-operator.sh,
# so they are not this repo's to edit; a change here would be overwritten on the
# next RBAC or operand sync. Excluded from the template-wide assertions.
SYNCED = "agentic/"


def role_templates():
    """Every template this repo owns, relative to the templates directory."""
    return sorted(
        p for p in TEMPLATES.rglob("*.j2")
        if SYNCED not in p.relative_to(TEMPLATES).as_posix()
    )


def _to_yaml(value):
    return yaml.safe_dump(value, default_flow_style=True).strip()


def _to_nice_yaml(value, indent=2):
    return yaml.safe_dump(value, default_flow_style=False, indent=indent).strip()


def _bool(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "yes", "on", "1")


def _hash(value, algorithm="sha256"):
    return hashlib.new(algorithm, str(value).encode()).hexdigest()


def _combine(*dicts, recursive=False):
    merged = {}
    for item in dicts:
        for key, value in item.items():
            if (recursive and isinstance(merged.get(key), dict)
                    and isinstance(value, dict)):
                merged[key] = _combine(merged[key], value, recursive=True)
            else:
                merged[key] = value
    return merged


def _dict2items(value, key_name="key", value_name="value"):
    return [{key_name: key, value_name: item} for key, item in value.items()]


def _items2dict(value, key_name="key", value_name="value"):
    return {item[key_name]: item[value_name] for item in value}


def environment(variables=None):
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES)),
        trim_blocks=True,
        undefined=StrictUndefined,
    )
    env.filters["to_yaml"] = _to_yaml
    env.filters["to_nice_yaml"] = _to_nice_yaml
    env.filters["to_json"] = json.dumps
    env.filters["bool"] = _bool
    env.filters["hash"] = _hash
    env.filters["b64encode"] = lambda v: v
    env.filters["b64decode"] = lambda v: v
    env.filters["quote"] = lambda v: shlex.quote(str(v))
    env.filters["combine"] = _combine
    env.filters["dict2items"] = _dict2items
    env.filters["items2dict"] = _items2dict

    def lookup(kind, name, *args, **kwargs):
        # The role only uses lookup('template', ...), for the config checksum
        # annotations. Anything else would be a new dependency worth noticing.
        if kind != "template":
            raise AssertionError(f"unsupported lookup({kind!r}) in a template")
        return env.get_template(name).render(**(variables or {}))

    env.globals["lookup"] = lookup
    return env


def base_vars(**overrides):
    """Role defaults, with the Jinja-valued ones resolved to plausible literals."""
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    resolved = {}
    for key, value in defaults.items():
        if isinstance(value, str) and "{{" in value:
            # defaults/ entries are env lookups or derived strings; the tests
            # care about CR-supplied values, so a literal placeholder is enough.
            resolved[key] = "placeholder-" + key.replace("_", "-")
        else:
            resolved[key] = value
    resolved.update(
        {
            "app_name": "tackle",
            "app_namespace": "konveyor-tackle",
            "ansible_operator_meta": {"namespace": "konveyor-tackle",
                                      "name": "tackle"},
            # Set by tasks/main.yml at run time from cluster state, not from
            # the CR; plausible literals are enough for these tests.
            # Defaults whose value is itself a Jinja expression resolve to a
            # placeholder above, which would hide the real type of the field.
            # The numeric ones are given their actual values so the rendered
            # manifest is type-accurate.
            "hub_port": "8080",
            "ui_port": "8080",
            "hub_uid": 1001,
            "hub_aes_passphrase_b64": "cGFzc3BocmFzZQ==",
            "hub_addon_token_b64": "dG9rZW4=",
            "hub_apikey_secret_b64": "c2VjcmV0",
            "keycloak_detected": False,
            "kai_api_key_secret_status": {"resources": []},
        }
    )
    resolved.update(overrides)
    return resolved


def render_text(template, **overrides):
    variables = base_vars(**overrides)
    return environment(variables).get_template(template).render(**variables)


def render(template, **overrides):
    """Render one template and return the parsed object (or list, if multi-doc)."""
    docs = [d for d in yaml.safe_load_all(render_text(template, **overrides))
            if d is not None]
    return docs[0] if len(docs) == 1 else docs
