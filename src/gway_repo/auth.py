"""Reuse the installing user's existing GitHub identity."""

import os
import subprocess
from pathlib import Path


def github_token():
    """Use existing environment or gh login; never maintain a second token."""
    return _credential(no_refresh=False)[1]


def _credential(*, no_refresh: bool) -> tuple[str, str | None]:
    """Use identical selection for observations, but never refresh on a probe."""
    for key in ("GH_TOKEN", "GITHUB_TOKEN"):
        token = os.environ.get(key)
        if token:
            return key, token
    executable = Path.home() / ".local/bin/gh"
    if not executable.is_file():
        return "none", None
    command = [str(executable), "auth", "token", "-h", "github.com"]
    if no_refresh:
        command.append("--no-refresh")
    try:
        result = subprocess.run(
            command, check=False, capture_output=True, text=True, timeout=3
        )
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        return "gh", None
    token = result.stdout.strip()
    if result.returncode != 0 or not 10 <= len(token) <= 4096:
        return "gh", None
    return "gh", token
