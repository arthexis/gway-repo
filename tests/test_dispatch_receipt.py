import json
import unittest
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError

from gway_repo import mcp_actions, mcp_stdio


class DispatchReceipt(unittest.TestCase):
    def send(self, **changes):
        args = {
            "repository": "arthexis/gway-remote",
            "workflow_id": 450675363,
            "ref": "main",
            "inputs": {"preview_only": "true"},
            **changes,
        }
        return mcp_stdio.respond(
            {
                "jsonrpc": "2.0",
                "method": "tools/call",
                "id": 5,
                "params": {"name": "github_workflow_dispatch", "arguments": args},
            }
        )

    def test_reject_before_auth_or_network(self):
        with patch.object(mcp_actions, "github_token") as token:
            for args in (
                {"repository": "outside/repo"},
                {"workflow_id": True},
                {"workflow_id": 0},
                {"workflow_id": "../dispatches"},
                {"ref": "feature"},
                {"node": "destination"},
                {"inputs": {"bad name": "x"}},
                {"inputs": {"x": True}},
                {"inputs": {"x": "a" * 201}},
                {"inputs": {f"k{i}": "x" for i in range(11)}},
            ):
                with self.subTest(args=args):
                    self.assertEqual(self.send(**args)["error"]["code"], -32602)
            token.assert_not_called()

    def test_not_configured(self):
        with (
            patch.object(mcp_actions, "github_token", return_value=None),
            patch.object(mcp_actions, "build_opener") as opener,
        ):
            result = self.send()["result"]
            self.assertTrue(result["isError"])
            self.assertEqual(
                json.loads(result["content"][0]["text"])["outcome"], "not_submitted"
            )
            opener.assert_not_called()

    def test_single_submission_and_private_error(self):
        for error, expected in (
            (HTTPError("private", 403, "private", {}, BytesIO(b"private")), "rejected"),
            (TimeoutError("private"), "unknown"),
            (None, "accepted"),
        ):
            with (
                self.subTest(expected=expected),
                patch.object(mcp_actions, "github_token", return_value="private"),
                patch.object(mcp_actions, "build_opener") as opener,
            ):
                submit = opener.return_value.open
                submit.side_effect = error
                submit.return_value.__enter__.return_value.getcode.return_value = 204
                result = self.send(inputs={"example": "private"})["result"]
                submit.assert_called_once()
                req = submit.call_args.args[0]
                self.assertEqual(req.method, "POST")
                self.assertEqual(
                    req.full_url,
                    "https://api.github.com/repos/arthexis/gway-remote/actions/workflows/450675363/dispatches",
                )
                self.assertEqual(
                    json.loads(req.data),
                    {"ref": "main", "inputs": {"example": "private"}},
                )
                self.assertNotIn("private", json.dumps(result))
                receipt = json.loads(result["content"][0]["text"])
                self.assertFalse(receipt["execution_verified"])
                if error:
                    self.assertTrue(result["isError"])
                    self.assertEqual(receipt["outcome"], expected)
                    self.assertFalse(receipt["retry_automatically"])
                    if expected == "rejected":
                        self.assertEqual(receipt["error"], "github_http_403")
                        self.assertIs(receipt["accepted"], False)
                    else:
                        self.assertIsNone(receipt["accepted"])
                else:
                    self.assertTrue(receipt["accepted"])
                    self.assertFalse(result.get("isError", False))
