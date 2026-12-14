# Early platform compatibility checks

A package can build successfully and still fail when it reaches the sandbox.
OpenGrep checks for a few common causes before you get that far: tools missing
from the installer, hardcoded namespaces, and missing resource settings.

These checks run as part of `udm-scan:opengrep`, alongside application SAST. Results
appear in `opengrep.sarif.json` and are covered by the existing Witness-attested
scan. The rules ship with udm-common, so you don't need to choose or install a
ruleset.

For now, findings **do not fail the scan**. A failed rules download or scanner
error still fails the task.

## What we check

| Rule | What to look for | How to address it |
| --- | --- | --- |
| `udm-zarf-deploy-runtime` | Python, Node, pip/npm, Ruby/Perl, curl/wget, or standalone kubectl/Helm commands in Zarf `onDeploy` actions | The installer provides Bash and UDS CLI, not a development environment. Move build-time work to `onCreate`, run application tasks in a packaged Job, or use `uds zarf tools` where it fits. |
| `udm-manifest-fixed-namespace` | A literal `metadata.namespace` in a YAML resource | Check that the resource follows the namespace chosen at deployment. |
| `udm-helm-fixed-namespace` | A literal namespace in a Helm template, including references such as RoleBinding subjects | Use `.Release.Namespace` or a configurable value. References between application components need to follow the same namespace. |
| `udm-package-creates-namespace` | A `Namespace` resource shipped with the application | The sandbox creates the namespace. Check that the application can run there without creating additional namespaces. |
| `udm-container-resource-requests` | A container or init container missing CPU or memory requests | Set both requests. Namespace quotas can cause Kubernetes to reject workloads that omit them. |
| `udm-container-resource-limits` | A container or init container missing CPU or memory limits | Set limits or document why they're omitted. This is packaging guidance, not a sandbox admission requirement. |

A namespace finding isn't proof that a package is broken. A rendered namespace
may come from a configurable value, and references to platform services can be
intentional. Review those cases rather than replacing every namespace you see.
The rules don't flag Zarf component namespace declarations on their own: the
platform can override those. The concern is hardcoded assumptions that survive
that override.

## Include rendered Helm manifests

Scan the package directory, not just the application source, to include
`zarf.yaml`, charts, and manifests.

Helm templates aren't always valid YAML until they're rendered. We use text
checks for template sources and skip `templates/` directories for structural
checks. To check the resources your chart will actually create, render it with
each configuration you support:

```bash
mkdir -p rendered
helm template example ./chart --namespace sandbox-preview \
  --values values/sandbox.yaml > rendered/application.yaml
uds run udm-scan:security --with opengrep_scan_path=. \
  --with opengrep_rendered_manifests=rendered/application.yaml
```

Use your chart's values files in place of the example. The scan doesn't run Helm
or fetch chart dependencies for you.

`opengrep_rendered_manifests` includes one generated YAML file even if Git ignores
its directory. If that file is missing, the task fails. The rest of the source
scan still follows the usual ignore rules. Our
[pipeline test package](pipeline-test-package.md) checks this behavior in CI.

Rendering with a different namespace helps reveal hardcoded assumptions. If a
rendered namespace is flagged, check the template or value that produced it before
deciding whether it needs to change. Resource checks also need rendered manifests;
they don't infer what a `resources` entry in `values.yaml` will produce.

## What these checks don't tell you

Passing the scan doesn't guarantee a successful deployment:

- The deployment-tool rule checks direct commands. It doesn't follow invoked
  scripts, commands passed as strings to another shell, or downloads inside
  containers.
- Namespace checks don't resolve service DNS names or references across files,
  recognize every way to template a Namespace resource, or prove that overrides
  work throughout the application.
- Resource checks look for missing fields on container entries with `name` and
  `image`. They don't validate quantities or calculate whether workloads fit
  within a quota.
- Remote or packaged charts need to be rendered or extracted before their
  resources can be checked.
- Privilege settings and platform-reserved identities and labels are outside this
  first set of rules.

## Maintaining the rules

The rules live in `policy/opengrep/sandbox.yaml`. Each udm-common release uses its
matching rule file; Release Please updates the download version in
`tasks/scan.yaml`. CI tests the checkout's rules before they're released.

Run the rule tests with:

```bash
uds run test-platform-rules
```

The tests need Python 3 and Linux x86_64 OpenGrep. They cover both patterns that
should be flagged and valid alternatives, including `onCreate` tooling, bundled
UDS tools, configurable namespaces, and containers with complete resource settings.
Add both kinds of examples when changing a rule. `uds run test-package` also
checks broken copies of the real package through Zarf rendering and compares the
expected JSON and SARIF findings. Keep new findings advisory until we've reviewed
how they behave on real packages.

Renovate keeps the OpenGrep defaults together in one update. Run
`uds run test-renovate` to check dependency discovery and grouping; it requires
Docker. See [the package maintenance notes](pipeline-test-package.md#keeping-dependencies-up-to-date)
for the image pins and release workflow.
