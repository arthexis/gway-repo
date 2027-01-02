"""Provider metadata export is offline and preserves the existing tool surface."""

import json
import subprocess
import sys

from gway_repo import mcp_stdio, provider_descriptor


def test_descriptor_matches_the_existing_catalog():
    result = mcp_stdio.respond(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    )
    record = provider_descriptor.descriptor()
    assert record == {
        "schema_version": 1,
        "kind": "provider_tool_descriptor",
        "source_id": "repo",
        "tools": result["result"]["tools"],
    }
    scales = {tool["name"]: tool["annotations"] for tool in record["tools"]}
    assert scales["github_workflow_dispatch"]["readOnlyHint"] is False
    assert scales["github_workflow_list"]["readOnlyHint"] is True


def test_module_prints_only_exact_descriptor(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "src")
    result = subprocess.run(
        [sys.executable, "-B", "-m", "gway_repo.provider_descriptor"],
        check=True,
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert not result.stderr
    assert json.loads(result.stdout) == provider_descriptor.descriptor()
