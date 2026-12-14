# CLAUDE.md

Shared instructions for AI coding agents working in this repository. Claude Code reads this file directly; OpenAI Codex and other agents should read [`AGENTS.md`](AGENTS.md), which points here and to the domain glossary in [`CONTEXT.md`](CONTEXT.md).

Agents must preserve existing user changes, keep secrets out of files and output, and verify documentation or code changes with the narrowest relevant checks. Ask before making destructive changes, changing security behavior, or expanding task scope.

## What This Repo Is

Shared task library for ISV onboarding into UDS Proving Ground. Provides reusable Maru/UDS task namespaces that teams include in their own `tasks.yaml` to get a complete supply-chain-security pipeline: lint → scan → build → vouch → publish.

All automation uses **UDS CLI** (task runner). No npm, go, or traditional build systems.

## Commands

```bash
# Lint
uds run lint          # all linting (YAML + shell + tasks dry-run)
uds run yaml          # YAML lint only (yamllint)
uds run shell         # shell script lint only (shellcheck)
uds run tasks         # dry-run all tasks

# Test
uds run test          # integration tests, including the pipeline test package
uds run test-package  # API/Job tests, package rendering, and compatibility fixtures

# Full local pipeline (requires witness key + OLM credentials)
uds run scan-and-vouch
uds run pipeline
```

### Tool setup (first time)
```bash
uds run udm-setup:uds-cli
uds run udm-setup:witness
uds run udm-setup:cosign

# Generate local ED25519 signing key for local runs
openssl genpkey -algorithm ed25519 -out witness-key.pem
openssl pkey -in witness-key.pem -pubout -out witness-pub-key.pem
```

## Architecture

### Pipeline Flow
```
udm-attest:lint  →  udm-scan:security  →  udm-build:zarf-package  →  udm-vouch:package  →  udm-publish:zarf-package
     ↓                ↓                   ↓                    ↓
lint-witness.json  *.sarif.json   zarf-create-witness.json  (submitted to OLM/CAT)
```

Each step produces a signed **in-toto attestation** (`*-witness.json`). In CI, signing uses Sigstore/Fulcio OIDC (keyless). Locally, signing uses an ED25519 key (`--with witness_key_path=...`).

### Task Namespace Design

`tasks.yaml` at root orchestrates and re-exports. All reusable task files live in `tasks/`:

| File | Namespace | Purpose |
|------|-----------|---------|
| `tasks/setup.yaml` | `udm-setup:` | Install UDS CLI, Cosign, Witness, Gitleaks, OpenGrep, OLM |
| `tasks/attest.yaml` | `udm-attest:` | Wrap consumer's `lint` task with Witness attestation |
| `tasks/scan.yaml` | `udm-scan:` | Gitleaks (secrets) + OpenGrep (SAST), produces SARIF |
| `tasks/build.yaml` | `udm-build:` | Build Zarf package with Witness attestation |
| `tasks/vouch.yaml` | `udm-vouch:` | Build + attest + submit to OLM/CAT |
| `tasks/publish.yaml` | `udm-publish:` | OCI registry publish via Zarf |
| `tasks/olm.yaml` | `udm-olm:` | OLM CLI setup |

### How Teams Consume This

Teams add to their own `tasks.yaml`:
```yaml
includes:
  - udm-setup: https://raw.githubusercontent.com/defenseunicorns-udm/udm-common/v0.15.4/tasks/setup.yaml
  - udm-olm: https://raw.githubusercontent.com/defenseunicorns-udm/udm-common/v0.15.4/tasks/olm.yaml
  - udm-attest: https://raw.githubusercontent.com/defenseunicorns-udm/udm-common/v0.15.4/tasks/attest.yaml
  - udm-scan: https://raw.githubusercontent.com/defenseunicorns-udm/udm-common/v0.15.4/tasks/scan.yaml
  - udm-build: https://raw.githubusercontent.com/defenseunicorns-udm/udm-common/v0.15.4/tasks/build.yaml
  - udm-vouch: https://raw.githubusercontent.com/defenseunicorns-udm/udm-common/v0.15.4/tasks/vouch.yaml
  - udm-publish: https://raw.githubusercontent.com/defenseunicorns-udm/udm-common/v0.15.4/tasks/publish.yaml
```

Consumers **must** define a `lint` task — `udm-attest:lint` calls it internally.

For CAT integration, use the exact lowercase Organization slug provisioned for the consumer as `olm_org`. CAT and Chainloop Organization names must match exactly; `registry_org` is a separate registry identifier but should use the same canonical name by convention.

### Key Design Patterns

- Tasks use `--with` parameters for customization (paths, versions, flags)
- Tools install to `$HOME/.local/bin` with idempotency checks
- Local vs CI signing: ED25519 key path param vs Sigstore OIDC (auto-detected)
- `src/pipeline-test/` and `chart/` form the **pipeline test package** (API + initialization Job), not the core library. Read `docs/pipeline-test-package.md` when changing it; `src/nginx/` and `values/` are inactive legacy examples.
- `examples/` contains copy-paste CI workflow templates for consumers

### Version Tracking

Tool versions live as inline comments in `tasks/` files (e.g., `# renovate: datasource=github-releases`). Renovate auto-opens PRs to bump them. Do not hardcode versions without the Renovate comment.

### Release Process

Release Please automates versioning. Merge to main → release-please tags + creates GitHub release. No manual version bumps needed.
