"""Static catalog must not import GitHub/network or repository analysis."""

import json
import subprocess
import sys


def test_catalog_does_not_import_tool_handlers():
    script = """
import json, sys
from gway_repo.mcp_stdio import respond
init = respond(dict(jsonrpc='2.0', id=1, method='initialize',
                    params={'protocolVersion':'2025-03-26'}))
assert init['result']['capabilities'] == {'tools': {}}
tools = respond(dict(jsonrpc='2.0', id=2, method='tools/list', params={}))['result']['tools']
assert len(tools) == 29
assert sum(t['annotations'].get('readOnlyHint') is False for t in tools) == 5
for name in ('gway_repo.repo_operations','gway_repo.repo_admin','gway_repo.auth_status','gway_repo.mcp_create','gway_repo.mcp_diagnostics','gway_repo.mcp_local','gway_repo.mcp_actions','gway_repo.mcp_workflows',
             'gway_repo.mcp_read','gway_repo.context','gway_repo.impact',
             'gway_repo.github','urllib.request'):
    assert name not in sys.modules, name
print(json.dumps(tools))
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    assert len(json.loads(result.stdout)) == 29


def test_lazy_handler_resolves_only_when_called():
    from unittest.mock import Mock, patch

    from gway_repo.mcp_stdio import _lazy_handler

    module = Mock()
    module.fn.return_value = "called"
    with patch("gway_repo.mcp_stdio.import_module", return_value=module) as loader:
        handler = _lazy_handler(".github", "fn")
        loader.assert_not_called()
        assert handler(repository="arthexis/gway-repo") == "called"
        loader.assert_called_once_with(".github", "gway_repo")
        module.fn.assert_called_once_with(repository="arthexis/gway-repo")
