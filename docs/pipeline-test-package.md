# Pipeline test package

The package we build in CI is `pipeline-test`: a small HTTP API and a separate
initialization Job. It replaces nginx so we can test more than whether an image
makes it through the pipeline. The application is test code, not a production API
or a recommended application architecture.

## What's in the package

The API serves `/healthz`, `/readyz`, and `/api/config`. A Kubernetes Job runs its
`initialize` command to validate the same configuration. Both workloads use one
version- and digest-pinned Python image, with their code and non-secret
configuration mounted from ConfigMaps.

The chart includes CPU and memory requests and limits, non-root execution,
read-only container filesystems, API probes, and a Service. A UDS Package exposes
the API at `pipeline-test.<platform-domain>`.

Python runs **inside the packaged containers**, not in Zarf `onDeploy` actions.
Keeping the source in the chart avoids adding a separate application-image build
and registry workflow just for this test package.

The Job only validates configuration. It doesn't migrate a database, write
persistent state, or hold the API in a startup wait. Its name includes the Helm
release revision so later upgrades can create a new Job. It also has a deadline,
bounded retries, and a cleanup TTL.

## Run the tests

```bash
uds run test-package
```

You'll need Linux x86_64, Python 3, and UDS CLI. The task installs OpenGrep.
It runs the application tests, Helm lint, Zarf rendering, and compatibility-rule
tests.

We check that:

- The API responds correctly, picks up configuration changes, and reports itself
  as not ready when configuration is missing or invalid.
- Initialization succeeds with valid configuration and fails without it.
- The package includes the expected charts and pinned image, workloads have
  resource settings, and ConfigMap references point to resources that exist.
- The Service selects the API but not the Job, and the UDS exposure points to
  that Service.
- Zarf values change replicas and resource requests as expected, while the values
  schema rejects invalid replica counts.
- Both charts render for `pipeline-test` and `sandbox-preview` without hardcoded
  foreign namespaces or compatibility findings.

Five tests each start with a copy of the real package and introduce one
problem: a Python deployment action, a hardcoded namespace, an extra Namespace,
missing requests, or missing limits. Each copy is scanned and rendered through
Zarf. The tests check the exact findings and severity in both JSON and SARIF, and
fail if a rule stops catching its example or reports something unexpected. A
sixth test checks that invalid package values fail rendering with a schema error.

The scanner still exits successfully for advisory findings; the regression test
fails when the findings are wrong. These broken copies stay in temporary test
directories and aren't included in the package we publish.

These are local application and packaging checks. They don't replace a deployment
test for UDS Core admission, routing, or namespace overrides. Workers, backing
services, secrets, and bundle deployment aren't covered yet.

## How CI uses the rendered output

After the tests pass, `rendered/pipeline-test.yaml` contains the package's rendered
manifests. Git ignores that generated directory. CI scans the repository and names
the rendered file explicitly so OpenGrep won't skip it:

```bash
uds run udm-scan:security \
  --with opengrep_scan_path=. \
  --with opengrep_rendered_manifests=rendered/pipeline-test.yaml
```

Source and rendered findings go into the same SARIF report and are covered by the
same Witness-attested scan. CI runs the package tests before scanning, building,
vouching, and publishing. A failed test stops CI; a compatibility finding in a
normal package scan is still advisory.

`uds run test` includes these checks too, along with the existing tool-installation
and attestation integration tests.

## Changing the package configuration

`zarf-values.yaml` holds the defaults, and `zarf-values.schema.json` defines which
values can be changed:

| Path | Purpose |
| --- | --- |
| `app.replicas` | API replicas, from 1 through 3 |
| `app.resources` | API CPU/memory requests and limits |
| `initialization.resources` | Job CPU/memory requests and limits |

For example, after building the package, substitute its version in this command
to deploy two API replicas:

```bash
uds zarf package deploy zarf-package-pipeline-test-amd64-<version>.tar.zst \
  --set-values app.replicas=2
```

Images, security settings, ports, and UDS exposure aren't exposed as package
values. The active package uses no legacy Zarf variables. Its application
resources leave out explicit namespaces so Helm's release namespace controls
where they're installed.

## Keeping dependencies up to date

Renovate updates the Python image in `zarf.yaml` and the Helm values together.
The Helm tag includes its digest so both parts are tracked. The chart's
`appVersion` describes the test application, not its Python runtime.

All three OpenGrep defaults are annotated for Renovate and updated together too.
Both groups require review rather than auto-merge. Package tests check that the
Zarf image and rendered workloads still agree after an update.

To validate the Renovate configuration and check what it discovers:

```bash
uds run test-renovate
```

This needs Docker and UDS CLI. It runs the pinned Renovate image from CI against a
small, read-only copy of the test inputs, without credentials or network access
after the image is pulled. It uses Renovate's own extractors and package-rule
matcher, not a second implementation of our regular expressions. CI runs the same
checks in a separate job. The test image is also tracked by Renovate.

These checks verify discovery and grouping, not live registry lookups or PR
creation. When upgrading Renovate, run this test too: it deliberately uses the
installed version's extractor modules, so changes to those APIs need review.

Release Please, rather than Renovate, updates the managed rule file's download
version. Consumers get new rules when they update their udm-common task includes;
their repositories need their own Renovate configuration to recognize those pins.

## Moving on from nginx

The package name changes from `nginx` to `pipeline-test`. Before publishing, check
any CAT, registry, or other automation that expects the old name. Existing nginx
artifacts remain separate. The package version still follows udm-common's Release
Please version, not the Python image or Helm chart version.

The old `src/nginx/` chart and `values/` files are still present, but the active
package no longer references them. We can remove those in a separate cleanup.
