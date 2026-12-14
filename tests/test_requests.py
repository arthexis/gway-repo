"""Issue creation tests use simulated Git and GitHub only."""

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from gway_repo import requests


def test_split_title_body():
    assert requests.split_issue_text("  Title\n\nDetails ") == ("Title", "Details")
    assert requests.split_issue_text("Title") == ("Title", None)
    with pytest.raises(ValueError):
        requests.split_issue_text("  ")


def test_project_resolution(monkeypatch, tmp_path):
    def fake_run(args, **kwargs):
        assert args == ["gway", "path", "lcd"]
        assert kwargs["timeout"] == 10
        return SimpleNamespace(stdout=str(tmp_path) + "\n")

    monkeypatch.setattr(requests.subprocess, "run", fake_run)
    assert requests.project_path("lcd") == tmp_path
    with pytest.raises(ValueError):
        requests.project_path("--help")


def test_self_resolution(monkeypatch, tmp_path):
    executable = tmp_path / "venv/bin/gway"
    executable.parent.mkdir(parents=True)
    executable.touch()
    (tmp_path / "gway.toml").touch()
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(requests.shutil, "which", lambda _: str(executable))
    assert requests.project_path("gway") == tmp_path


@pytest.mark.parametrize(
    "origin",
    [
        "https://github.com/arthexis/gway-lcd.git",
        "git@github.com:arthexis/gway-lcd.git",
    ],
)
def test_origin(monkeypatch, origin):
    monkeypatch.setattr(
        requests.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=origin)
    )
    assert requests.github_repo(Path("/project")) == "arthexis/gway-lcd"


def test_submit_uses_exact_repository(monkeypatch):
    monkeypatch.setattr(requests, "project_path", lambda _: Path("/repo"))
    monkeypatch.setattr(requests, "github_repo", lambda _: "arthexis/example")
    monkeypatch.setattr(requests.shutil, "which", lambda _: "/usr/bin/gh")

    def fake_run(args, **kwargs):
        assert args == [
            "gh",
            "issue",
            "create",
            "--repo",
            "arthexis/example",
            "--title",
            "Title",
            "--body",
            "Details",
        ]
        assert kwargs["timeout"] == 30
        return SimpleNamespace(stdout="https://github.com/arthexis/example/issues/1\n")

    monkeypatch.setattr(requests.subprocess, "run", fake_run)
    assert requests.submit_issue("example", "Title\nDetails").endswith("/issues/1")


def test_uncertain_result_never_retries(monkeypatch):
    monkeypatch.setattr(requests, "project_path", lambda _: Path("/repo"))
    monkeypatch.setattr(requests, "github_repo", lambda _: "arthexis/example")
    monkeypatch.setattr(requests.shutil, "which", lambda _: "/usr/bin/gh")

    def uncertain(*args, **kwargs):
        raise subprocess.TimeoutExpired("gh", 30)

    def forbidden(*args):
        pytest.fail("must not retry through REST")

    monkeypatch.setattr(requests.subprocess, "run", uncertain)
    monkeypatch.setattr(requests, "_post_issue", forbidden)
    with pytest.raises(RuntimeError, match="result unknown"):
        requests.submit_issue("example", "Title")


def test_rest_fallback(monkeypatch):
    monkeypatch.setattr(requests, "project_path", lambda _: Path("/repo"))
    monkeypatch.setattr(requests, "github_repo", lambda _: "arthexis/example")
    monkeypatch.setattr(requests.shutil, "which", lambda _: None)

    def post(repo, title, body):
        assert (repo, title, body) == ("arthexis/example", "Title", None)
        return "https://github.com/arthexis/example/issues/1"

    monkeypatch.setattr(requests, "_post_issue", post)
    assert requests.submit_issue("example", "Title").endswith("/issues/1")
