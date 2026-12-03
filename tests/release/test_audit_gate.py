"""The audit gate of a v* release (scripts/audit_gate.py, .github/workflows/audit.yml): an accepted advisory has a
reason and an expiry, a line past its expiry turns the job red, a critical advisory of the web fails and a high one
is an annotation, and release.yml and images.yml publish only after the audit."""

import json
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[2]
GATE = ROOT / "scripts" / "audit_gate.py"
WORKFLOWS = ROOT / ".github" / "workflows"
TODAY = "2026-12-04"


def gate(*args: str, ignore: str = "") -> subprocess.CompletedProcess[str]:
    """The gate on TODAY, with the repository's ignore file unless `ignore` names another."""
    options = ["--file", ignore] if ignore else []
    command = [sys.executable, str(GATE), *options, "--today", TODAY, *args]
    return subprocess.run(command, capture_output=True, text=True, check=False)


def test_the_repository_ignore_file_has_no_line_expired_or_malformed():
    result = gate("check")
    assert result.returncode == 0, result.stdout


def test_a_line_past_its_expiry_or_without_a_reason_turns_the_gate_red(tmp_path):
    ignore = tmp_path / "audit-ignore.txt"
    ignore.write_text("GHSA-abcd-efgh-ijkm 2027-01-31 lumen-parser: no fix released yet\n")
    assert gate("check", ignore=str(ignore)).returncode == 0
    assert gate("pip-args", ignore=str(ignore)).stdout.split() == ["--ignore-vuln", "GHSA-abcd-efgh-ijkm"]

    ignore.write_text("GHSA-abcd-efgh-ijkm 2026-12-03 lumen-parser: no fix released yet\n")
    expired = gate("check", ignore=str(ignore))
    assert (
        expired.returncode == 1
        and "::error file=audit-ignore.txt,line=1::GHSA-abcd-efgh-ijkm expired" in expired.stdout
    )
    assert gate("pip-args", ignore=str(ignore)).stdout.strip() == "", "an expired line ignores nothing"

    ignore.write_text("CVE-2026-1234 2027-01-31\n")
    assert gate("check", ignore=str(ignore)).returncode == 1, "a line without a reason"


def _report(tmp_path, *advisories: tuple[str, str]) -> str:
    path = tmp_path / "audit.json"
    entries = {
        str(n): {"github_advisory_id": ghsa, "severity": severity, "module_name": "lumen-ui", "title": "t", "url": "u"}
        for n, (ghsa, severity) in enumerate(advisories)
    }
    path.write_text(json.dumps({"advisories": entries, "metadata": {}}))
    return str(path)


def test_a_critical_web_advisory_fails_a_high_one_is_an_annotation_and_an_ignored_one_a_notice(tmp_path):
    high = gate("web", _report(tmp_path, ("GHSA-aaaa-bbbb-cccc", "high")))
    assert high.returncode == 0 and "::warning title=web advisory::GHSA-aaaa-bbbb-cccc (high)" in high.stdout

    critical = _report(tmp_path, ("GHSA-dddd-eeee-ffff", "critical"))
    failed = gate("web", critical)
    assert failed.returncode == 1 and "::error title=web advisory::GHSA-dddd-eeee-ffff" in failed.stdout
    assert gate("web", critical, "--annotate-only").returncode == 0

    ignore = tmp_path / "audit-ignore.txt"
    ignore.write_text("GHSA-dddd-eeee-ffff 2027-01-31 lumen-ui: the hub serves no route that reaches it\n")
    accepted = gate("web", critical, ignore=str(ignore))
    assert accepted.returncode == 0 and "::notice" in accepted.stdout

    (tmp_path / "error.json").write_text(json.dumps({"error": {"code": "ERR_PNPM_AUDIT_NO_LOCKFILE"}}))
    assert gate("web", str(tmp_path / "error.json")).returncode == 1, "no report is no pass"


def test_release_and_images_publish_only_after_the_audit_which_runs_on_no_pull_request_or_main():
    audit = yaml.safe_load((WORKFLOWS / "audit.yml").read_text())
    assert set(audit[True]) == {"workflow_call", "workflow_dispatch"}  # yaml reads the key `on` as True
    steps = "\n".join(step.get("run", "") for step in audit["jobs"]["audit"]["steps"])
    assert "uv lock --check" in steps and "uv export --frozen --all-extras" in steps and "pip-audit" in steps
    assert "pnpm audit --prod --audit-level=critical" in steps and "audit_gate.py check" in steps

    release = yaml.safe_load((WORKFLOWS / "release.yml").read_text())["jobs"]
    assert release["audit"]["uses"] == "./.github/workflows/audit.yml"
    assert "audit" in release["build"]["needs"] and release["publish"]["needs"] == "build"
    images = yaml.safe_load((WORKFLOWS / "images.yml").read_text())["jobs"]
    assert images["audit"]["uses"] == "./.github/workflows/audit.yml" and images["publish"]["needs"] == "audit"
