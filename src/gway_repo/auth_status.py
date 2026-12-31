"""One read-only observation of the provider's selected GitHub identity."""

import json
import re
from datetime import UTC, datetime
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import Request, build_opener

from .auth import _credential
from .mcp_read import MAX_BYTES, _NoRedirect

_EXPIRATION = "GitHub-Authentication-Token-Expiration"


def _expiration(values: list[str], now: datetime) -> dict[str, object]:
    if not values:
        return {"expiry_reason": "absent"}
    if len(values) != 1 or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2} UTC", values[0]
    ):
        return {"expiry_reason": "malformed"}
    try:
        end = datetime.strptime(values[0], "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=UTC)
    except ValueError:
        return {"expiry_reason": "malformed"}
    return {
        "expiry": "expired" if end <= now else "expiring",
        "expiry_reason": "github_header",
        "expires_at": end.isoformat(),
        "days_left": max(0, (end - now).days),
    }


def _failure(code: int) -> dict[str, str]:
    status = {401: "unauthorized", 403: "forbidden", 429: "rate_limited"}
    return {
        "status": status.get(code, "unavailable"),
        "reason": f"http_{code}" if code in status else "unexpected_response",
    }


def _probe(token: str, now: datetime) -> dict[str, object]:
    if not 1 <= len(token) <= 4096 or not token.isascii() or not token.isprintable():
        return {"reason": "invalid_credential"}
    request = Request(
        "https://api.github.com/user",
        method="GET",
        headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with build_opener(_NoRedirect).open(request, timeout=10) as response:
            if response.status != 200:
                return _failure(response.status)
            body = response.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                return {"reason": "invalid_response"}
            user = json.loads(body)
            values = response.headers.get_all(_EXPIRATION, [])
    except HTTPError as exc:
        exc.close()
        return _failure(exc.code)
    except (HTTPException, OSError):
        return {"reason": "network"}
    except (ValueError, RecursionError):
        return {"reason": "invalid_response"}

    if (
        type(user) is not dict
        or type(user.get("id")) is not int
        or type(user.get("login")) is not str
    ):
        return {"reason": "invalid_response"}
    # Same reviewed account as mcp_create. Never disclose a different principal.
    if user["login"] != "arthexis" or user["id"] != 780437:
        return {"reason": "account_mismatch", "status": "unauthorized"}
    return {
        "status": "healthy",
        "reason": "verified",
        "login": user["login"],
        "account_id": user["id"],
        **_expiration(values, now),
    }


def observe() -> dict[str, object]:
    """Report usability separately from issuer evidence about expiration."""
    try:
        source, token = _credential(no_refresh=True)
    except (OSError, RuntimeError):
        source, token = "none", None
    now = datetime.now(UTC)
    result = {
        "source": source,
        "observed_at": now.isoformat(),
        "status": "unavailable",
        "reason": "not_configured" if source == "none" else "credential_unavailable",
        "login": None,
        "account_id": None,
        "expiry": "unknown",
        "expiry_reason": "unverified",
        "expires_at": None,
        "days_left": None,
    }
    if token:
        result.update(_probe(token, now))
    return result


def invoke(args: dict) -> dict[str, object]:
    if type(args) is not dict or args:
        raise ValueError("invalid_arguments")
    return observe()


def main() -> dict[str, object] | None:
    """Return a mapping to GWay and print JSON only for the console script."""
    import sys

    if len(sys.argv) != 1:
        raise SystemExit("auth-status takes no arguments")
    data = observe()
    # GWay invokes zero-parameter project scripts with the module as argv[0].
    if sys.argv[0] == __name__:
        return data
    print(json.dumps(data))
    return None
