#!/usr/bin/env python3
"""Regression-test managed rules with real OpenGrep; no Python packages required."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/opengrep"
RULES = ROOT / "policy/opengrep/sandbox.yaml"


def test_scan_command():
    """Exercise task shell wiring without downloads, signing, or registry access."""
    task_file = json.loads(subprocess.check_output([
        "uds", "zarf", "tools", "yq", "-o=json", ".", str(ROOT / "tasks/scan.yaml"),
    ]))
    task = next(item for item in task_file["tasks"] if item["name"] == "opengrep")
    inputs = {key: str(value["default"]) for key, value in task["inputs"].items()}
    inputs["enable_sigstore"] = "false"
    command = task["actions"][-1]["cmd"]
    security = next(item for item in task_file["tasks"] if item["name"] == "security")
    scan_action = next(item for item in security["actions"] if item.get("task") == "opengrep")
    assert scan_action["with"]["opengrep_rules"] == "${{ .inputs.opengrep_rules }}"

    with tempfile.TemporaryDirectory(prefix="udm-policy-task-") as directory:
        workspace = Path(directory)
        binary_dir = workspace / ".local/bin"
        binary_dir.mkdir(parents=True)
        for name, script in {
            "opengrep": (
                "import json, os, sys\n"
                "from pathlib import Path\n"
                "Path(os.environ['SCAN_ARGS']).write_text(json.dumps(sys.argv[1:]))\n"
                "sys.exit(int(os.environ.get('SCAN_EXIT', '0')))\n"
            ),
            "curl": (
                "import json, os, shutil, sys\n"
                "from pathlib import Path\n"
                "Path(os.environ['CURL_ARGS']).write_text(json.dumps(sys.argv[1:]))\n"
                "if os.environ.get('CURL_FAIL'): sys.exit(22)\n"
                "shutil.copyfile(os.environ['RULE_SOURCE'], sys.argv[sys.argv.index('-o') + 1])\n"
            ),
        }.items():
            executable = binary_dir / name
            executable.write_text("#!/usr/bin/env python3\n" + script)
            executable.chmod(0o755)
        env = dict(os.environ, HOME=str(workspace), RULE_SOURCE=str(RULES),
                   SCAN_ARGS=str(workspace / "scan.json"), CURL_ARGS=str(workspace / "curl.json"))

        def run(overrides=None, environment=None):
            values = dict(inputs, **(overrides or {}))
            rendered = re.sub(r"\$\{\{ \.inputs\.(\w+) }}", lambda m: values[m[1]], command)
            return subprocess.run(["bash", "-c", rendered], cwd=workspace,
                                  env=dict(env, **(environment or {})), capture_output=True)

        assert run().returncode == 0
        args = json.loads((workspace / "scan.json").read_text())
        assert args.count("--config") == 2 and "auto" in args
        assert "--no-error" in args and "--error" not in args
        assert "--sarif-output" in args and ".fulcio-token" in args
        downloaded = args[args.index("--config", args.index("--config") + 1) + 1]
        assert not Path(downloaded).exists(), "Temporary policy download was not cleaned up"
        version = re.search(r'POLICY_VERSION="([^"]+)"', command)[1]
        assert f"/v{version}/policy/opengrep/sandbox.yaml" in " ".join(
            json.loads((workspace / "curl.json").read_text()))

        local_pack = workspace / "candidate pack.yaml"
        shutil.copyfile(RULES, local_pack)
        (workspace / "curl.json").unlink()
        assert run({"opengrep_rules": local_pack.name}).returncode == 0
        assert not (workspace / "curl.json").exists(), "Override unexpectedly downloaded rules"
        assert str(local_pack) in json.loads((workspace / "scan.json").read_text())
        rendered_manifests = workspace / "rendered manifests.yaml"
        rendered_manifests.write_text("kind: Pod\n")
        assert run({"opengrep_rendered_manifests": rendered_manifests.name}).returncode == 0
        assert str(rendered_manifests) in json.loads((workspace / "scan.json").read_text())
        assert run({"opengrep_rendered_manifests": "missing.yaml"}).returncode != 0
        assert run({"opengrep_rules": "missing.yaml"}).returncode != 0
        assert run(environment={"CURL_FAIL": "true"}).returncode != 0
        assert run(environment={"SCAN_EXIT": "7"}).returncode == 7
        print("PASS: managed download, local override, cleanup, advisory flags, and failure propagation")


def main():
    test_scan_command()
    expected = set()
    for path in FIXTURES.rglob("*"):
        if not path.is_file():
            continue
        for line_number, line in enumerate(path.read_text().splitlines(), 1):
            annotation = re.search(r"# ruleid: (.*)", line)
            if annotation:
                for rule in annotation.group(1).split(","):
                    expected.add((rule.strip(), str(path.relative_to(FIXTURES)), line_number + 1))

    # OpenGrep's built-in ignore list skips tests/. Copy out so tests exercise
    # the same language/path selection as a real consumer's package sources.
    with tempfile.TemporaryDirectory(prefix="udm-policy-") as directory:
        workspace = Path(directory)
        shutil.copytree(FIXTURES, workspace / "package")
        result = subprocess.run(
            [
                "opengrep", "scan", "--config", str(RULES),
                "--no-rewrite-rule-ids", "--no-error", "--json",
                "--output", str(workspace / "results.json"),
                str(workspace / "package"),
            ],
            check=True,
        )
        assert result.returncode == 0  # Findings must remain report-only.
        report = json.loads((workspace / "results.json").read_text())
        assert not report["errors"], report["errors"]
        actual = {
            (
                item["check_id"],
                str(Path(item["path"]).relative_to(workspace / "package")),
                item["start"]["line"],
            )
            for item in report["results"]
        }
        assert expected, "No fixture expectations found"
        assert actual == expected, (
            f"Missing findings: {sorted(expected - actual)}\n"
            f"Unexpected findings: {sorted(actual - expected)}"
        )
        print(f"PASS: {len(actual)} expected findings; no unexpected findings or parse errors")


if __name__ == "__main__":
    main()
