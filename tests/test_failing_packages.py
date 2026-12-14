#!/usr/bin/env python3
"""Render broken copies of the real package and check their JSON/SARIF findings."""

from collections import Counter
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / "policy/opengrep/sandbox.yaml"
PACKAGE_FILES = ("zarf.yaml", "common", "chart", "src/pipeline-test",
                 "zarf-values.yaml", "zarf-values.schema.json")


def copy_package(workspace):
    package = workspace / "package"
    for item in PACKAGE_FILES:
        source, target = ROOT / item, package / item
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copyfile(source, target)
    return package


def replace_once(path, old, new):
    content = path.read_text()
    assert content.count(old) == 1, f"Update the failing-package fixture for {path}"
    path.write_text(content.replace(old, new))


def scan(path, sarif_path):
    result = subprocess.run(
        ["opengrep", "scan", "--config", str(RULES), "--no-rewrite-rule-ids",
         "--no-error", "--json", "--sarif-output", str(sarif_path), str(path)],
        capture_output=True, text=True,
    )
    # A finding stays advisory; a scanner/configuration error must fail the test.
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert not report["errors"], report["errors"]
    findings = Counter(item["check_id"] for item in report["results"])
    sarif = json.loads(sarif_path.read_text())
    assert sarif["version"] == "2.1.0"
    results = [item for run in sarif["runs"] for item in run["results"]]
    rules = {rule["id"]: rule for run in sarif["runs"] for rule in run["tool"]["driver"]["rules"]}
    assert Counter(item["ruleId"] for item in results) == findings
    for item in results:
        expected_level = "note" if item["ruleId"] == "udm-container-resource-limits" else "warning"
        default_level = rules[item["ruleId"]].get("defaultConfiguration", {}).get("level", "warning")
        assert item.get("level", default_level) == expected_level, item
    return findings


class FailingPackageTests(unittest.TestCase):
    def check_package(self, edit, source_findings, rendered_findings):
        with tempfile.TemporaryDirectory(prefix="udm-failing-package-") as directory:
            workspace = Path(directory)
            package = copy_package(workspace)
            edit(package)
            self.assertEqual(scan(package, workspace / "source.sarif.json"), source_findings)
            rendered = subprocess.check_output(
                ["uds", "zarf", "dev", "inspect", "manifests", str(package)], text=True,
            )
            manifests = workspace / "rendered.yaml"
            manifests.write_text(rendered)
            self.assertEqual(scan(manifests, workspace / "rendered.sarif.json"), rendered_findings)

    def test_invalid_package_values_fail_rendering(self):
        with tempfile.TemporaryDirectory(prefix="udm-invalid-package-") as directory:
            package = copy_package(Path(directory))
            result = subprocess.run(
                ["uds", "zarf", "dev", "inspect", "manifests", str(package),
                 "--set-values", "app.replicas=0"], capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("app.replicas", result.stderr)
            self.assertIn("validation failed", result.stderr)

    def test_deployment_action_requires_unavailable_runtime(self):
        def edit(package):
            replace_once(package / "zarf.yaml", "    required: true\n", """    required: true
    actions:
      onDeploy:
        before:
          - cmd: python3 migrate.py
""")
        self.check_package(edit, {"udm-zarf-deploy-runtime": 1}, {})

    def test_chart_hardcodes_a_namespace(self):
        def edit(package):
            replace_once(package / "src/pipeline-test/templates/deployment.yaml",
                         "metadata:\n  name:", "metadata:\n  namespace: vendor-fixed\n  name:")
        self.check_package(edit, {"udm-helm-fixed-namespace": 1},
                           {"udm-manifest-fixed-namespace": 1})

    def test_chart_creates_an_extra_namespace(self):
        def edit(package):
            (package / "src/pipeline-test/templates/namespace.yaml").write_text(
                "apiVersion: v1\nkind: Namespace\nmetadata:\n  name: vendor-extra\n")
        expected = {"udm-package-creates-namespace": 1}
        self.check_package(edit, expected, expected)

    def check_missing_resources(self, omitted, rule):
        def edit(package):
            remaining = "limits" if omitted == "requests" else "requests"
            for template, values in (("deployment.yaml", ".Values.resources"),
                                     ("job.yaml", ".Values.initialization.resources")):
                replace_once(
                    package / "src/pipeline-test/templates" / template,
                    "          resources:\n"
                    f"            {{{{- toYaml {values} | nindent 12 }}}}",
                    "          resources:\n"
                    f"            {remaining}:\n"
                    f"              {{{{- toYaml {values}.{remaining} | nindent 14 }}}}",
                )
        self.check_package(edit, {}, {rule: 2})

    def test_api_and_job_omit_resource_requests(self):
        self.check_missing_resources("requests", "udm-container-resource-requests")

    def test_api_and_job_omit_resource_limits(self):
        self.check_missing_resources("limits", "udm-container-resource-limits")


if __name__ == "__main__":
    unittest.main()
