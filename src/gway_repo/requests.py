"""Explicit issue submission; separate from read-only repository queries."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .auth import github_token
from .discovery import github_repository

_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_PROJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
_UNKNOWN = "issue result unknown; reconcile before retrying"


def project_path(project: str) -> Path:
    if not _PROJECT.fullmatch(project):
        raise ValueError("invalid project name")
    if project == "gway":
        executable = shutil.which("gway")
        if executable:
            for parent in Path(executable).resolve().parents:
                if (parent / "gway.toml").is_file() and (parent / ".git").exists():
                    return parent
        raise ValueError("cannot locate active GWay checkout")
    result = subprocess.run(
        ["gway", "path", project],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    lines = result.stdout.strip().splitlines()
    if len(lines) != 1:
        raise ValueError("project path is ambiguous")
    path = Path(lines[0]).expanduser()
    if not path.is_absolute() or not path.is_dir():
        raise ValueError("project did not resolve to an absolute checkout")
    return path


def github_repo(path: Path) -> str:
    result = subprocess.run(
        ["git", "-C", str(path), "remote", "get-url", "origin"],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    repo = github_repository(result.stdout.strip())
    if (
        not repo
        or not _REPO.fullmatch(repo)
        or any(part in (".", "..") for part in repo.split("/"))
    ):
        raise ValueError("origin is not a supported GitHub repository")
    return repo


def split_issue_text(text: str) -> tuple[str, str | None]:
    lines = text.strip().splitlines()
    if not lines:
        raise ValueError("issue text cannot be empty")
    title = lines[0].strip()
    body = "\n".join(lines[1:]).strip() or None
    if len(title) > 256 or len(body or "") > 65536:
        raise ValueError("issue text exceeds GitHub limits")
    return title, body


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _post_issue(repo: str, title: str, body: str | None) -> str:
    token = github_token()
    if not token:
        raise RuntimeError("GitHub authentication required")
    request = Request(
        f"https://api.github.com/repos/{repo}/issues",
        data=json.dumps({"title": title, "body": body or ""}).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/vnd.github+json",
        },
        method="POST",
    )
    try:
        with build_opener(_NoRedirect).open(request, timeout=20) as response:
            if response.getcode() != 201:
                raise RuntimeError(_UNKNOWN)
            return json.load(response)["html_url"]
    except (URLError, OSError, ValueError, KeyError, TypeError):
        raise RuntimeError(_UNKNOWN) from None


def submit_issue(project: str, text: str) -> str:
    title, body = split_issue_text(text)
    repo = github_repo(project_path(project))
    if shutil.which("gh"):
        try:
            result = subprocess.run(
                [
                    "gh",
                    "issue",
                    "create",
                    "--repo",
                    repo,
                    "--title",
                    title,
                    "--body",
                    body or "",
                ],
                check=True,
                capture_output=True,
                text=True,
                timeout=30,
            )
            url = result.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            raise RuntimeError(_UNKNOWN) from None
    else:
        url = _post_issue(repo, title, body)
    if not isinstance(url, str) or not re.fullmatch(
        rf"https://github\.com/{re.escape(repo)}/issues/[1-9][0-9]*",
        url,
        re.IGNORECASE,
    ):
        raise RuntimeError(_UNKNOWN)
    return url
