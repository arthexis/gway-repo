"""Hermetic MCP stdio and existing GitHub identity contracts."""

import io
import json
import subprocess
import unittest
from unittest.mock import Mock, patch

from gway_repo import mcp_stdio
from gway_repo.auth import github_token


class McpStdioTests(unittest.TestCase):
    def test_initialize_and_catalog(self):
        result = mcp_stdio.respond(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-03-26"},
            }
        )
        self.assertEqual(result["result"]["protocolVersion"], "2025-03-26")
        catalog = mcp_stdio.respond(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
        )["result"]["tools"]
        self.assertEqual(len(catalog), 29)
        self.assertTrue(
            {"map", "files", "symbols", "relations", "impact", "code"}
            <= {t["name"] for t in catalog}
        )
        self.assertEqual(
            {t["name"] for t in catalog if not t["annotations"]["readOnlyHint"]},
            {
                "github_workflow_dispatch",
                "github_workflow_cancel",
                "github_repo_create",
                "github_repo_update",
                "github_repo_change_visibility",
            },
        )
        self.assertEqual(len({t["name"] for t in catalog}), len(catalog))

    def test_bounded_pr(self):
        with patch.object(
            mcp_stdio, "pull_request_state", return_value={"number": 5}
        ) as call:
            response = mcp_stdio.respond(
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "pr",
                        "arguments": {"repository": "arthexis/gway-repo", "number": 5},
                    },
                }
            )
        call.assert_called_once_with(5, repository="arthexis/gway-repo")
        self.assertEqual(
            json.loads(response["result"]["content"][0]["text"]), {"number": 5}
        )

    def test_context_cannot_inspect_files(self):
        with patch.object(mcp_stdio, "context_state", return_value={}) as call:
            mcp_stdio.respond(
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "context",
                        "arguments": {"repository": "arthexis/gway-repo", "number": 5},
                    },
                }
            )
        call.assert_called_once_with(
            pr=5,
            repository="arthexis/gway-repo",
            include_impact=False,
            parallel_live=True,
        )

    def test_context_can_skip_only_workflow_job_details(self):
        args = {
            "repository": "arthexis/gway-repo",
            "number": 5,
            "include_workflow_jobs": False,
        }
        with patch.object(mcp_stdio, "context_state", return_value={}) as call:
            self.assertEqual(mcp_stdio._invoke("context", args), {})
            call.assert_called_once_with(
                pr=5,
                repository="arthexis/gway-repo",
                include_impact=False,
                parallel_live=True,
                job_limit=0,
            )
            call.reset_mock()
            for bad in ({**args, "include_workflow_jobs": 0}, {**args, "path": "/tmp"}):
                with self.assertRaisesRegex(ValueError, "invalid_arguments"):
                    mcp_stdio._invoke("context", bad)
            call.assert_not_called()

    def test_context_sections_skip_unselected_provider_calls(self):
        base = {"repository": "arthexis/gway-repo", "number": 5}
        with (
            patch(
                "gway_repo.context.pull_request_state",
                return_value={"head": {"sha": "a" * 40}},
            ) as pr,
            patch("gway_repo.context.review_state", return_value={}) as reviews,
            patch("gway_repo.context.check_state", return_value={}) as checks,
            patch("gway_repo.context.workflow_state", return_value={}) as workflows,
            patch("gway_repo.context._pr_summary", return_value={}),
        ):
            result = mcp_stdio._invoke("context", {**base, "sections": ["checks"]})
            self.assertEqual(result["included_sections"], ["pull_request", "checks"])
            self.assertIsNone(result["workflows"])
            self.assertIsNone(result["reviews"])
            checks.assert_called_once()
            self.assertEqual(checks.call_args.kwargs["sha"], "a" * 40)
            pr.assert_called_once()
            reviews.assert_not_called()
            workflows.assert_not_called()

            checks.reset_mock()
            metadata = mcp_stdio._invoke("context", {**base, "sections": []})
            self.assertEqual(metadata["included_sections"], ["pull_request"])
            checks.assert_not_called()
            reviews.assert_not_called()
            workflows.assert_not_called()

            picked = mcp_stdio._invoke(
                "context",
                {
                    **base,
                    "sections": ["workflows"],
                    "include_workflow_jobs": False,
                },
            )
            self.assertEqual(picked["included_sections"], ["pull_request", "workflows"])
            self.assertIs(picked["workflows"]["jobs_included"], False)
            self.assertEqual(workflows.call_args.kwargs["job_limit"], 0)

    def test_context_sections_reject_unknown_duplicate_and_non_list_inputs(self):
        base = {"repository": "arthexis/gway-repo", "number": 5}
        with patch.object(mcp_stdio, "context_state") as call:
            for value in (
                None,
                "checks",
                ["impact"],
                ["checks", "checks"],
                [{}],
                [True],
                ["checks", "reviews", "workflows", "impact"],
            ):
                with (
                    self.subTest(value=value),
                    self.assertRaisesRegex(ValueError, "invalid_arguments"),
                ):
                    mcp_stdio._invoke("context", {**base, "sections": value})
            with self.assertRaisesRegex(ValueError, "invalid_arguments"):
                mcp_stdio._invoke("pr", {**base, "sections": ["checks"]})
            call.assert_not_called()

    def test_unauthorized_and_unknown_calls_rejected(self):
        for name, arguments in (
            ("node_deploy", {"repository": "arthexis/gway-repo", "number": 1}),
            ("pr", {"repository": "outside/secret", "number": 1}),
            ("pr", {"repository": "arthexis/gway-repo", "number": True}),
            ("pr", {"repository": "arthexis/gway-repo", "number": 1, "path": "/etc"}),
            ("code", {"repository": "arthexis/gway-repo", "number": 1}),
        ):
            with self.subTest(name=name, arguments=arguments):
                result = mcp_stdio.respond(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": name, "arguments": arguments},
                    }
                )
                self.assertIn("error", result)
        self.assertIsNone(
            mcp_stdio.respond({"jsonrpc": "2.0", "method": "notifications/initialized"})
        )

    def test_upstream_errors_never_leak(self):
        with patch.object(
            mcp_stdio,
            "pull_request_state",
            side_effect=RuntimeError("secret-looking traceback"),
        ):
            result = mcp_stdio.respond(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "pr",
                        "arguments": {"repository": "arthexis/gway-repo", "number": 1},
                    },
                }
            )
        self.assertNotIn("secret-looking", json.dumps(result))

    def test_stdio_exchange(self):
        output = io.StringIO()
        mcp_stdio.serve(
            io.StringIO('{"jsonrpc":"2.0","id":3,"method":"tools/list"}\n'), output
        )
        self.assertEqual(json.loads(output.getvalue())["id"], 3)


class ExistingGithubIdentityTests(unittest.TestCase):
    @patch("gway_repo.auth.subprocess.run")
    def test_reuse_gh_login(self, run):
        run.return_value = Mock(returncode=0, stdout="existing-token\n")
        with (
            patch.dict("os.environ", {}, clear=True),
            patch("gway_repo.auth.Path.is_file", return_value=True),
        ):
            self.assertEqual(github_token(), "existing-token")
        self.assertEqual(run.call_args.args[0][-3:], ["token", "-h", "github.com"])

    @patch("gway_repo.auth.subprocess.run")
    def test_environment_preferred(self, run):
        with patch.dict("os.environ", {"GH_TOKEN": "existing-token"}):
            self.assertEqual(github_token(), "existing-token")
        run.assert_not_called()

    @patch("gway_repo.auth.subprocess.run")
    def test_login_timeout_not_leaked(self, run):
        run.side_effect = subprocess.TimeoutExpired("gh", 3)
        with (
            patch.dict("os.environ", {}, clear=True),
            patch("gway_repo.auth.Path.is_file", return_value=True),
        ):
            self.assertIsNone(github_token())


if __name__ == "__main__":
    unittest.main()


def test_review_summary_is_explicit_and_legacy_stays_unchanged():
    args = {"repository": "arthexis/demo", "number": 4}
    with (
        patch.object(mcp_stdio, "review_state") as full,
        patch.object(mcp_stdio, "review_summary_state") as summary,
    ):
        assert mcp_stdio._invoke("reviews", args) is full.return_value
        assert (
            mcp_stdio._invoke("reviews", {**args, "summary_only": False})
            is full.return_value
        )
        assert (
            mcp_stdio._invoke("reviews", {**args, "summary_only": True})
            is summary.return_value
        )
        summary.assert_called_once_with(4, repository="arthexis/demo")
        with unittest.TestCase().assertRaisesRegex(ValueError, "invalid_arguments"):
            mcp_stdio._invoke("reviews", {**args, "summary_only": 1})
