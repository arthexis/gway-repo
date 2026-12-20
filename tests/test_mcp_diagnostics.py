"""Hermetic tests for bounded check-run diagnostics."""

import json
import unittest
from unittest.mock import patch

from gway_repo import mcp_actions, mcp_diagnostics, mcp_workflows

REPO = "arthexis/diagnostic-fixture"
SHA = "a" * 40
RUN = 42
ATTEMPT = "actions/runs/42/attempts/2/jobs"
BILLING = (
    "The job was not started because recent account payments have failed "
    "or your spending limit needs to be increased. Please check your settings."
)


def job(number=8, **changes):
    return {
        "id": number,
        "run_id": RUN,
        "run_attempt": 2,
        "head_sha": SHA,
        "conclusion": "failure",
        "status": "completed",
        "steps": [],
        "check_run_url": (
            f"https://api.github.com/repos/{REPO}/check-runs/{number + 100}"
        ),
        **changes,
    }


def check(number=108, count=1, **changes):
    return {
        "id": number,
        "head_sha": SHA,
        "app": {"slug": "github-actions"},
        "output": {"title": "", "summary": "", "annotations_count": count},
        **changes,
    }


class DiagnosticsTests(unittest.TestCase):
    def fetch(self, jobs=None, responses=None, **args):
        jobs = [job()] if jobs is None else jobs
        responses = {} if responses is None else responses
        routes = {
            "actions/runs/42": {"id": RUN, "run_attempt": 2},
            ATTEMPT: {"total_count": len(jobs), "jobs": jobs},
            "check-runs/108": check(),
            "check-runs/108/annotations": [
                {"message": BILLING, "path": "secret", "raw_details": "secret"}
            ],
            **responses,
        }

        def get(repository, path, params=None):
            self.assertEqual(repository, REPO)
            value = routes[path]
            if isinstance(value, Exception):
                raise value
            return value

        with patch.object(mcp_diagnostics, "_get_authorized", side_effect=get) as api:
            result = mcp_workflows.errors({"repository": REPO, "run_id": RUN, **args})
        return result, api

    def test_no_steps_billing_annotation(self):
        result, api = self.fetch()
        failure = result["failures"][0]
        self.assertFalse(failure["steps_reported"])
        self.assertEqual(failure["failed_steps"], [])
        self.assertFalse(result["logs_available"])
        self.assertEqual(result["run_attempt"], 2)
        diagnosis = failure["diagnostics"]
        self.assertEqual(
            diagnosis["reported_reason_codes"], ["account_payment_or_spending_limit"]
        )
        self.assertEqual(diagnosis["evidence_status"], "complete")
        self.assertEqual(
            diagnosis["reason_sources"],
            {"account_payment_or_spending_limit": ["annotation"]},
        )
        self.assertNotIn("secret", json.dumps(result))
        self.assertNotIn(BILLING, json.dumps(result))
        self.assertEqual(api.call_count, 4)

    def test_missing_steps_still_look_up_check(self):
        missing = job()
        del missing["steps"]
        for record in (job(steps=None), missing):
            result, api = self.fetch(jobs=[record])
            self.assertFalse(result["failures"][0]["steps_reported"])
            self.assertEqual(api.call_count, 4)

    def test_check_output_when_there_are_no_annotations(self):
        result, api = self.fetch(
            responses={
                "check-runs/108": check(
                    output={"summary": BILLING, "annotations_count": 0}
                )
            }
        )
        diagnosis = result["failures"][0]["diagnostics"]
        self.assertEqual(diagnosis["annotations_examined"], 0)
        self.assertFalse(diagnosis["annotations_truncated"])
        self.assertEqual(
            diagnosis["reason_sources"],
            {"account_payment_or_spending_limit": ["check_output"]},
        )
        self.assertEqual(api.call_count, 3)

    def test_unknown_and_truncated_annotation(self):
        result, api = self.fetch(
            responses={
                "check-runs/108": check(count=8),
                "check-runs/108/annotations": [{"message": "arbitrary secret"}],
            },
            limit=1,
        )
        diagnosis = result["failures"][0]["diagnostics"]
        self.assertEqual(diagnosis["reported_reason_codes"], [])
        self.assertEqual(diagnosis["annotation_count"], 8)
        self.assertEqual(diagnosis["annotations_examined"], 1)
        self.assertEqual(diagnosis["evidence_status"], "partial")
        self.assertTrue(diagnosis["annotations_truncated"])
        self.assertNotIn("arbitrary secret", json.dumps(result))
        api.assert_called_with(
            REPO, "check-runs/108/annotations", {"per_page": 1, "page": 1}
        )

    def test_missing_foreign_and_invalid_check_links_do_not_fetch(self):
        for link in (
            None,
            "https://api.github.com/repos/other/repository/check-runs/108",
            f"https://api.github.com/repos/{REPO}/check-runs/108?secret=1",
            f"https://evil.example/repos/{REPO}/check-runs/108",
        ):
            with self.subTest(link=link):
                result, api = self.fetch(jobs=[job(check_run_url=link)])
                diagnosis = result["failures"][0]["diagnostics"]
                self.assertEqual(diagnosis["evidence_status"], "unavailable")
                self.assertEqual(api.call_count, 2)

    def test_inaccessible_annotations_preserve_available_output(self):
        result, _ = self.fetch(
            responses={
                "check-runs/108": check(
                    output={"summary": BILLING, "annotations_count": 1}
                ),
                "check-runs/108/annotations": mcp_workflows.WorkflowError(
                    "github_http_403"
                ),
            }
        )
        diagnosis = result["failures"][0]["diagnostics"]
        self.assertEqual(diagnosis["evidence_status"], "partial")
        self.assertEqual(diagnosis["error"], "github_http_403")
        self.assertEqual(
            diagnosis["reported_reason_codes"], ["account_payment_or_spending_limit"]
        )
        self.assertIsNone(diagnosis["annotations_truncated"])

    def test_check_identity_head_and_app_mismatch(self):
        for check_payload in (
            check(number=999),
            check(head_sha="b" * 40),
            check(app={"slug": "another-app"}),
        ):
            with self.subTest(payload=check_payload):
                result, api = self.fetch(responses={"check-runs/108": check_payload})
                self.assertEqual(
                    result["failures"][0]["diagnostics"]["evidence_status"],
                    "unavailable",
                )
                self.assertEqual(api.call_count, 3)

    def test_filter_job_before_cap_and_maximum_calls(self):
        jobs = [job(number) for number in range(1, 8)]
        result, api = self.fetch(
            jobs=jobs,
            responses={
                "check-runs/107": check(number=107, count=0),
            },
            job_id=7,
        )
        self.assertEqual(result["failures"][0]["job"]["id"], 7)
        self.assertEqual(api.call_count, 3)
        responses = {
            path: value
            for number in range(1, 6)
            for path, value in (
                (f"check-runs/{number + 100}", check(number=number + 100)),
                (f"check-runs/{number + 100}/annotations", [{"message": "unknown"}]),
            )
        }
        result, api = self.fetch(jobs=jobs, responses=responses)
        self.assertTrue(result["failures_truncated"])
        self.assertEqual(result["failed_job_count"], 7)
        self.assertEqual(api.call_count, 12)

    def test_reject_wrong_attempt_job_and_incomplete_list(self):
        with self.assertRaisesRegex(
            mcp_workflows.WorkflowError, "github_job_not_in_run_attempt"
        ):
            self.fetch(job_id=99)
        with self.assertRaisesRegex(
            mcp_workflows.WorkflowError, "github_invalid_job_identity"
        ):
            self.fetch(jobs=[job(run_id=99)])
        with self.assertRaisesRegex(
            mcp_workflows.WorkflowError, "github_jobs_truncated"
        ):
            self.fetch(responses={ATTEMPT: {"total_count": 2, "jobs": [job()]}})

    def test_read_only_allowlist_does_not_expand_mutation(self):
        for repository in (REPO, "arthexis/gway-box"):
            self.assertEqual(mcp_diagnostics._allow(repository), repository)
            with self.assertRaisesRegex(ValueError, "repository_not_allowed"):
                mcp_workflows._allowed(repository)
            with self.assertRaisesRegex(ValueError, "repository_not_allowed"):
                mcp_actions.workflow_cancel({"repository": repository, "run_id": RUN})
        with patch.object(mcp_diagnostics, "_get_authorized") as api:
            for repository in ("other/private", "arthexis/..", "arthexis/a/b"):
                with self.assertRaisesRegex(ValueError, "repository_not_allowed"):
                    mcp_diagnostics.errors({"repository": repository, "run_id": RUN})
            api.assert_not_called()


if __name__ == "__main__":
    unittest.main()
