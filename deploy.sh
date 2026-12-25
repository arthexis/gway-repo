#!/usr/bin/env bash
# Provider-owned immutable build. Execution/receipts belong to GWay Remote.
set -euo pipefail

if [[ "$(id -u)" == 0 ]]; then
    echo "run as the enrolled installation user, never root" >&2
    exit 2
fi

checkout="$(cd -- "$(dirname -- "$0")" && pwd -P)"
root="$HOME/.local/share/gway-repo"
if [[ $# == 0 ]]; then
    # GWay Remote's existing broker invokes an approved runner with zero args.
    # Its protected manifest pins checkout and revision; additionally require
    # this repository to live in the canonical commit-addressed checkout path.
    sha="${checkout##*/}"
    if [[ ! "$sha" =~ ^[0-9a-f]{40}$ || "$checkout" != "$root/checkouts/$sha" ]]; then
        echo "broker runner requires an immutable SHA-named checkout" >&2
        exit 2
    fi
elif [[ $# == 2 && ( "$1" == "--expected-sha" || "$1" == "--held-sha" ) && "$2" =~ ^[0-9a-f]{40}$ ]]; then
    sha="$2"
else
    echo "expected --expected-sha FULL_SHA or pinned broker checkout" >&2
    exit 2
fi
if [[ "$(git -C "$checkout" rev-parse --show-toplevel)" != "$checkout" ||
      "$(git -C "$checkout" rev-parse HEAD)" != "$sha" ]]; then
    echo "checkout does not match the pinned revision" >&2
    exit 2
fi

guard=src/gway_repo/release_guard.py
if ! git -C "$checkout" show "$sha:$guard" | cmp -s - "$checkout/$guard"; then
    echo "release guard differs from pinned checkout" >&2
    exit 2
fi
if [[ "${1:-}" != "--held-sha" ]]; then
    exec /usr/bin/python3 -IB "$checkout/$guard" stage "$sha"
fi
/usr/bin/python3 -IB "$checkout/$guard" verify-stage "$sha"
releases="$root/releases"
release="$releases/$sha"
umask 077
mkdir -p "$releases"

verify() {
    /usr/bin/python3 - "$1" <<'PY'
import json
import subprocess
import sys

result = subprocess.run(
    [sys.argv[1]],
    input='{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n',
    capture_output=True,
    text=True,
    timeout=8,
    check=True,
)
lines = result.stdout.splitlines()
if len(lines) != 1:
    raise SystemExit("invalid MCP stdio response")
tools = json.loads(lines[0])["result"]["tools"]
names = {tool["name"] for tool in tools}
required = {
    "pr", "issue", "checks", "workflows",
    "github_workflow_list", "github_workflow_runs",
    "github_workflow_dispatch", "github_workflow_cancel",
}
if not required.issubset(names):
    raise SystemExit("missing tools")
PY
}

if [[ -e "$release" ]]; then
    if [[ ! -f "$release/bin/gway-repo-mcp" ||
          ! -x "$release/bin/gway-repo-mcp" ]]; then
        echo "existing release is incomplete" >&2
        exit 2
    fi
    verify "$release/bin/gway-repo-mcp"
    printf '{"schema":1,"state":"unchanged","revision":"%s"}\n' "$sha"
    exit 0
fi

tmp="$(mktemp -d "$releases/.stage.XXXXXXXX")"
trap 'rm -rf -- "$tmp"' EXIT
mkdir -p "$tmp/build" "$tmp/bin"
git -C "$checkout" archive --format=tar "$sha" src/gway_repo |
    tar -xf - -C "$tmp/build"
/usr/bin/python3 -m zipapp "$tmp/build/src" \
    -m "gway_repo.mcp_stdio:main" -p "/usr/bin/python3" \
    -o "$tmp/bin/gway-repo-mcp"
chmod 0755 "$tmp/bin/gway-repo-mcp"
verify "$tmp/bin/gway-repo-mcp"
mv -T -- "$tmp" "$release"
printf '{"schema":1,"state":"staged","revision":"%s"}\n' "$sha"
