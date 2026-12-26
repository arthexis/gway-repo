"""Only run the exact read-only preflight task in a disposable owner home."""

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import yaml

from gway_repo import release_guard as guard


def main():
    rev = "a" * 40
    play = yaml.safe_load(Path("ansible/provider.yml").read_text())[0]
    task = play["tasks"][1]
    assert task["ansible.builtin.command"] == {
        "argv": [
            "/usr/bin/python3",
            "-IB",
            "{{ playbook_dir }}/../src/gway_repo/release_guard.py",
            "verify-publish",
            "{{ repo_revision }}",
        ]
    }
    assert task["tags"] == "always" and task["check_mode"] is False
    assert set(task) == {
        "name",
        "ansible.builtin.command",
        "changed_when",
        "check_mode",
        "tags",
    }
    stage = next(
        t
        for t in play["tasks"]
        if t["name"] == "Build and verify pinned owner-managed release"
    )
    assert stage["ansible.builtin.command"]["argv"] == [
        "/bin/bash",
        "{{ repo_checkout }}/deploy.sh",
        "--held-sha",
        "{{ repo_revision }}",
    ]
    with tempfile.TemporaryDirectory() as td:
        home = Path(td)
        root = home / ".local/share/gway-repo"
        helper = home / "src/gway_repo/release_guard.py"
        helper.parent.mkdir(parents=True)
        shutil.copyfile(guard.__file__, helper)
        test = home / "ansible/test.yml"
        test.parent.mkdir()
        test.write_text(
            json.dumps(
                [
                    {
                        "hosts": "localhost",
                        "connection": "local",
                        "gather_facts": False,
                        "tasks": [task],
                    }
                ]
            )
        )
        env = {"HOME": td, "PATH": os.environ["PATH"], "ANSIBLE_NOCOLOR": "1"}

        def run(sha):
            p = subprocess.run(
                [
                    "ansible-playbook",
                    "-i",
                    "localhost,",
                    str(test),
                    "-e",
                    "repo_revision=" + sha,
                ],
                check=False,
                env=env,
                cwd=home,
                capture_output=True,
                text=True,
                timeout=45,
            )
            output = p.stdout + p.stderr
            if p.returncode:
                assert "Release busy, interrupted or unverifiable" in output, output
            else:
                assert "failed=0" in output, output
            return p.returncode

        assert run(rev) != 0
        with guard.writer(root, "publish", rev):
            assert run(rev) == 0
            assert run("b" * 40) != 0
        with guard.writer(root, "stage", rev):
            assert run(rev) != 0
        assert not (root / "releases").exists()


def rollback_checks():
    """Run only the production assertions against synthetic stat facts."""
    play = yaml.safe_load(Path("ansible/provider.yml").read_text())[0]
    block = next(t for t in play["tasks"] if "rescue" in t)
    checks = [t for t in block["rescue"] if "ansible.builtin.assert" in t]
    assert len(checks) == 2 and all(
        set(t) <= {"name", "ansible.builtin.assert", "no_log"} for t in checks
    )
    import hashlib

    with tempfile.TemporaryDirectory() as td:
        home = Path(td)
        test = home / "checks.yml"
        for changed, restored in [(False, True), (True, True), (False, False)]:
            meta = {
                "exists": True,
                "isreg": True,
                "mode": "0644",
                "uid": 0,
                "gid": 0,
                "nlink": 1,
            }
            facts = {
                "repo_manifest_written": {"changed": True},
                "repo_manifest": {"schema": 1},
                "repo_existing": {"results": [{}, {}, {"stat": {"exists": False}}]},
                "repo_failed": {
                    "stat": {
                        **meta,
                        "checksum": hashlib.sha256(
                            b'{\n    "schema": 1\n}\n' if not changed else b"other"
                        ).hexdigest(),
                    }
                },
                "repo_restored": {"stat": {"exists": not restored}},
            }
            test.write_text(
                json.dumps(
                    [
                        {
                            "hosts": "localhost",
                            "gather_facts": False,
                            "vars": facts,
                            "tasks": checks,
                        }
                    ]
                )
            )
            p = subprocess.run(
                ["ansible-playbook", "-i", "localhost,", str(test)],
                check=False,
                cwd=home,
                env={"HOME": td, "PATH": os.environ["PATH"]},
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert p.returncode == (0 if restored and not changed else 2), (
                p.stdout + p.stderr
            )


if __name__ == "__main__":
    main()
    rollback_checks()
