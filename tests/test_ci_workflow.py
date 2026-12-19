"""Verify that the single CI check cannot silently omit critical suites."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
COMPONENTS = {
    "quality.yml",
    "package.yml",
    "python-compatibility.yml",
    "clean-install.yml",
    "provider-ansible.yml",
}


def test_one_ci_entrypoint_and_complete_gate():
    ci = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    assert ci.startswith("name: CI\n")
    assert "\n  pull_request:\n" in ci
    assert "\n    name: CI\n" in ci
    assert "\n    if: always()\n" in ci
    assert "if job.get('result') != 'success'" in ci
    for filename in COMPONENTS:
        assert f"uses: ./.github/workflows/{filename}" in ci


def test_components_only_run_through_ci():
    for filename in COMPONENTS:
        workflow = (WORKFLOWS / filename).read_text(encoding="utf-8")
        assert "\non:\n  workflow_call:\n" in workflow
        assert "\n  pull_request:" not in workflow
        assert "\n  push:" not in workflow


def test_runtime_matrix_and_manual_forward_coverage():
    required = (WORKFLOWS / "python-compatibility.yml").read_text(encoding="utf-8")
    assert """default: '["3.11", "3.12"]'""" in required
    assert "fromJSON(inputs.test-python-versions)" in required
    assert "needs: [quality, tests]" in required
    exploratory = (WORKFLOWS / "python-forward-compatibility.yml").read_text(
        encoding="utf-8"
    )
    assert "\non:\n  workflow_dispatch:\n" in exploratory
    assert "\n  pull_request:" not in exploratory
    assert "\n  push:" not in exploratory
    assert """test-python-versions: '["3.13", "3.14"]'""" in exploratory
