#!/usr/bin/env python3
"""Render the active package and check its configuration and namespace support."""

from collections import Counter
import json
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / "policy/opengrep/sandbox.yaml"


def run(*args, **kwargs):
    return subprocess.check_output(args, cwd=ROOT, text=True, **kwargs)


def documents(text):
    parsed = json.loads(run("uds", "zarf", "tools", "yq", "eval-all", "-o=json", "[.]", "-", input=text))
    return [document for document in parsed if isinstance(document, dict)]


def policy_findings(path):
    report = json.loads(run("opengrep", "scan", "--config", str(RULES),
                            "--no-rewrite-rule-ids", "--no-error", "--json", str(path)))
    assert not report["errors"], report["errors"]
    return Counter(item["check_id"] for item in report["results"])


def check_manifests(manifests, namespace, images, replicas=1, api_cpu="100m", job_cpu="50m"):
    assert Counter(item["kind"] for item in manifests) == {
        "Package": 1, "ConfigMap": 2, "Service": 1, "Deployment": 1, "Job": 1,
    }
    for resource in manifests:
        assert resource["metadata"].get("namespace", namespace) == namespace, resource["metadata"]
    by_kind = {item["kind"]: item for item in manifests}
    deployment = by_kind["Deployment"]
    job = by_kind["Job"]
    service = by_kind["Service"]
    package = by_kind["Package"]
    assert deployment["spec"]["replicas"] == replicas
    assert job["spec"]["backoffLimit"] == 1
    for workload, cpu in ((deployment, api_cpu), (job, job_cpu)):
        pod = workload["spec"]["template"]["spec"]
        assert pod["automountServiceAccountToken"] is False
        assert pod["securityContext"]["runAsNonRoot"] is True
        assert len(pod["containers"]) == 1
        container = pod["containers"][0]
        assert container["image"] in images
        assert container["resources"]["requests"]["cpu"] == cpu
        for category in ("requests", "limits"):
            assert set(container["resources"][category]) == {"cpu", "memory"}
        assert container["securityContext"]["readOnlyRootFilesystem"] is True
        configmaps = {item["metadata"]["name"] for item in manifests if item["kind"] == "ConfigMap"}
        assert all(volume["configMap"]["name"] in configmaps for volume in pod["volumes"])
    api = deployment["spec"]["template"]["spec"]["containers"][0]
    initializer = job["spec"]["template"]["spec"]["containers"][0]
    assert api["command"][-1] == "serve"
    assert initializer["command"][-1] == "initialize"
    assert api["readinessProbe"]["httpGet"]["path"] == "/readyz"
    assert api["livenessProbe"]["httpGet"]["path"] == "/healthz"
    assert service["spec"]["selector"] == deployment["spec"]["template"]["metadata"]["labels"]
    assert service["spec"]["selector"] != job["spec"]["template"]["metadata"]["labels"]
    exposure = package["spec"]["network"]["expose"][0]
    assert exposure["service"] == service["metadata"]["name"]
    assert exposure["port"] == service["spec"]["ports"][0]["port"]
    assert exposure["selector"] == service["spec"]["selector"]
    code = next(item for item in manifests if item["kind"] == "ConfigMap" and "app.py" in item["data"])
    assert code["data"]["app.py"].strip() == (ROOT / "src/pipeline-test/files/app.py").read_text().strip()


def main():
    run("uds", "zarf", "tools", "helm", "lint", "src/pipeline-test", "chart")
    definition = documents((ROOT / "zarf.yaml").read_text())[0]
    assert definition["metadata"]["name"] == "pipeline-test"
    assert definition["metadata"].get("allowNamespaceOverride", True) is True
    images = definition["components"][0]["images"]
    assert len(images) == 1 and "@sha256:" in images[0]
    default = run("uds", "zarf", "dev", "inspect", "manifests", ".")
    check_manifests(documents(default), "pipeline-test", images)
    override = run("uds", "zarf", "dev", "inspect", "manifests", ".", "--set-values",
                   "app.replicas=2,app.resources.requests.cpu=150m,initialization.resources.requests.cpu=75m")
    check_manifests(documents(override), "pipeline-test", images, replicas=2, api_cpu="150m", job_cpu="75m")
    assert not policy_findings(ROOT), "Source package has compatibility findings"

    with tempfile.TemporaryDirectory(prefix="udm-package-check-") as directory:
        workspace = Path(directory)
        for namespace in ("pipeline-test", "sandbox-preview"):
            rendered = "\n---\n".join(
                run("uds", "zarf", "tools", "helm", "template", release, chart, "--namespace", namespace)
                for release, chart in (("pipeline-test-config", "chart"), ("pipeline-test", "src/pipeline-test"))
            )
            check_manifests(documents(rendered), namespace, images)
            path = workspace / f"{namespace}.yaml"
            path.write_text(rendered)
            assert not policy_findings(path), f"Known-good render has findings: {namespace}"

    # CI explicitly targets this ignored file so OpenGrep does not skip it.
    output = ROOT / "rendered/pipeline-test.yaml"
    output.parent.mkdir(exist_ok=True)
    output.write_text(default)
    assert not policy_findings(output)
    print("PASS: package composition, image pins, values overrides, namespace portability,")
    print("      zero good-package findings, and rendered scan output")


if __name__ == "__main__":
    main()
