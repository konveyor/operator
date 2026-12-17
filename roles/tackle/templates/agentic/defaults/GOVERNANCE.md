# Agentic Defaults Governance

The `*.yaml` files in this folder are not edited here. They are authored in
konveyor/agentic-controller under `config/defaults/` and copied in verbatim by
that repo's `hack/sync-operator.sh`, which deletes and rewrites every `*.yaml`
in this folder on each sync. A hand edit here is lost on the next sync. See
`roles/tackle/tasks/agentic-defaults.yml`.

Changes to the default Agents, workflows and SkillCards, and to the prompt
content they carry, are reviewed and approved in agentic-controller, under
its
[PROMPT_GOVERNANCE.md](https://github.com/konveyor/agentic-controller/blob/main/PROMPT_GOVERNANCE.md).
That is the evidence for ISO/IEC 42001 A.6.1.3.

Review here is review of the sync PR:

- **It matches upstream.** The files are a verbatim copy of `config/defaults/`
  at an agentic-controller commit that has merged. Nothing else changed in
  them.
- **Every image binding resolves.** The operator resolves each
  `konveyor.io/related-image` annotation at install time
  (`roles/tackle/tasks/agentic-default.yml`). It must name a `RELATED_IMAGE_*`
  variable set in the operator deployment, in both
  `helm/templates/deployment.yaml` and the CSV, or that default is skipped and
  reported as an image-binding error. A sync that adds a new annotation needs
  the variable added in the same PR. The midstream build pins images through
  these same variables.
- **Tests pass.** `test/agentic/test_default_images.py` runs the real
  defaults tasks against these files in PR CI.

The sync PR needs an approving review from an owner in
[`.github/CODEOWNERS`](../../../../../.github/CODEOWNERS).
