# Preview private repository initializers

Use `gway repo preview-initializers` to compare a **simulated** private repository
snapshot with an ordered list of reviewed initializers. This operation has no
GitHub client, filesystem adapter, credential resolver or apply mode. Inputs
are hypothetical. A matching result grants no authority. Existing creation
defaults, receipt handling and MCP admission remain independent.

Save this example as `example.json` and run the command below. GWay treats
brackets as references, so encode the JSON before passing it as one flag.
Base64 provides no secrecy. Use synthetic, non-sensitive values only.

```json
{
  "initializers": [
    "ci-base@pr-only-v1",
    "ansibler@consumer-v1"
  ],
  "profile": "python-service",
  "provider": "demo",
  "snapshot": {
    "repository": "example/demo",
    "id": 12,
    "visibility": "private",
    "branch": "main",
    "head": null,
    "origin": "created",
    "creation": {
      "source": "local_receipt",
      "status": "created",
      "recorded_id": 12,
      "repository": "example/demo",
      "verify_before_retry": false
    },
    "files": {},
    "permissions": [
      "contents:read"
    ],
    "prerequisites": [
      "posix"
    ]
  }
}
```

```sh
gway repo preview-initializers --specification "$(base64 < example.json | tr -d '\n')" -j
```

The Python entry point is `gway_repo.initializers.plan`. The CLI accepts up
to 100000 encoded characters. Unknown options and duplicate selectors fail.
List order is significant. Repeating the same input gives the same digest.

## Snapshot and comparison

- For an existing private repository set origin to `existing` and omit creation.
  For a newly created target supply the local receipt projection shown above.
  Unknown outcomes, mismatched IDs or `uncertain: true` block planning.
  Independent identity and receipt verification will be required for live use.
- The branch is the simulated default branch (simple names only). Head is
  the 40 digit lowercase commit SHA under evaluation or null for an empty repo.
  Files are a complete map of relevant Git leaves, including blocking ancestors.
  Use Git mode strings and SHA-256 of file bytes, e.g.
  `{"mode":"100644","sha256":"…"}`. Include UTF-8 `text` for the two
  provider-specific files to check substitutions against the template hash.
  Missing template evidence stays unknown. Custom bytes, conflicting modes,
  symlinks and occupied parents require manual review. Other paths stay untouched.
- Steps show prerequisites, missing permissions, conflicts and partial matches.
  File creation would need contents write and workflow changes additionally
  need workflows write. Read access is modeled separately. No grants are requested.
  Repeat with fresh evidence to model recovery after partial provisioning.

## Reviewed resources

- [CI Base #29](https://github.com/arthexis/ci-base/tree/883d51552a22ac404782893d3968f143baaedf36/templates/workflows)
  supplies four Python workflows for python-library and python-service.
  SHA-256 pins cover each template after removing the single
  `  workflow_dispatch:` line including its LF. Only pull_request remains.
  Require python_package and tests before bootstrap. Skip the legacy Ansible
  workflow because it assumes a different inventory and installer layout.
  Existing aggregate workflows and deployment scaffolds require separate review.
- [Ansibler A4b #23](https://github.com/arthexis/ansibler/tree/574af61f672311f259b8875f87ae0d51da038d84/src/ansibler/templates/consumer-v1)
  supplies the POSIX python-service consumer contract. The planner maps the
  official resources to a single executable deploy.sh, documentation,
  release declaration and three pairs of phase hooks. Only README and
  release.yml substitute the provider. No templates are copied or run.

## Rules and bootstrap

Model a complete normalized ruleset list in `rulesets` with administration:read.
Omission means unknown. Only ci-base-v1 is compared. Duplicate names, custom
settings or drift block replacement. The proposal covers the default branch
with strict checks, no exclusions and no bypass for administrators.
Keep unrelated rules, protections and third-party checks in place.

After matching files, simulate a PR against that branch. Supply checks:read
and a normalized `run` containing repository_id, head, event (pull_request),
base and checks. Each check has name, app_id (GitHub Actions 15368) and
conclusion (success). Use exactly the ordered projection python / Quality,
python / Package, python / Python compatibility, Clean Install. Omitted,
renamed, ambiguous or stale checks block review. The shared Quality gate job
is deliberately excluded. A missing rule needs administration:write for
separate review. Existing matching rules require only read access.

Before live provisioning, verify operator, target, feature availability,
complete inventories, workflow provenance and actual emitted check names.
Detect overlapping protections and duplicate contexts across workflows.
Require explicit approval of a conditional, atomic file commit and a
separate rules decision after the first successful PR. Persist per-step
reservations and attributed receipts, recheck concurrent changes and read
back every result. Never repeat an uncertain write. Publication, service
installation, dispatch and deployment remain outside this operation.

## Two-read evidence simulation

The original snapshot format remains available. To exercise revalidation,
pass a versioned envelope through the same Base64 flag. This example
builds a fresh fixture in memory and repeats the review with its receipt.
Only synthetic data belongs on the command line.

```python
import base64
import json
import subprocess
import time

target = {"repository": "example/demo", "id": 12, "branch": "main", "head": None}
request = {
    "target": target,
    "initializers": ["ansibler@consumer-v1"],
    "profile": "python-service",
    "provider": "demo",
}
snapshot = {
    **target,
    "origin": "existing",
    "visibility": "private",
    "files": {},
    "permissions": ["contents:read", "administration:read", "contents:write"],
    "prerequisites": ["posix"],
}


def observe():
    return {
        "observed_at": int(time.time()),
        "complete": True,
        "snapshot": snapshot,
        "policies": [],
    }


def preview(**extra):
    data = {
        "schema": "initializer-observation/v1",
        "request": request,
        "reads": [observe(), observe()],
        **extra,
    }
    spec = base64.b64encode(json.dumps(data).encode()).decode()
    return json.loads(
        subprocess.check_output(
            ["gway", "repo", "preview-initializers", "--specification", spec, "-j"]
        )
    )


first = preview()
assert preview(previous=first["receipt"]) == first
assert first["authorized"] is False and first["changed"] is False
```

The Python boundary is `initializer_evidence.review(reader, request, previous)`.
A Reader has only a read method. Each read must cover the requested private
target, complete Git leaf inventory (mode and lowercase SHA-256), permissions,
prerequisites, PR evidence when available and the full repository and
inherited policy inventory. Report incomplete on pagination gaps, truncated
trees, unreadable protections or ambiguous branch applicability. Set head
to null only for a verified empty repository. Keep the creation evidence
from the example above for a newly created target.

Use policies instead of snapshot.rulesets. Each policy carries a positive
unique integer id, source (repository, organization or enterprise), nonempty
version string, effective boolean for this default branch, and normalized
definition including name, enforcement and rules. Include inactive policies.
The simulator takes applicability as input and compares the exact local
definition independently. It flags overlapping effective controls for manual
review and blocks inherited namesakes and ineffective baseline policies.
No rule is removed, installed or bypassed. Read privileges and hypothetical
write prerequisites are separate. No additional credentials are requested.

Both reads must agree exactly apart from nondecreasing Unix observation
seconds. Use stable list order. The simulation uses a five-minute freshness
window, checked again after planning. Stale, incomplete, drifting or conflicting
evidence yields no receipt. Case aliases of shared parent directories count
as conflicts even for siblings. A blocked rules bootstrap can return a
files-only receipt when pending files are otherwise eligible. The outer
status and blockers govern the review, including when the nested legacy
preview considers the local definition matching.

The receipt binds the original timestamp, target, request, normalized evidence
and versioned plan to deterministic digests. Pass it as previous with two
fresh reads immediately before a hypothetical application. Revalidation
never extends the original expiry. Receipts are unsigned comparison records,
stored only by the caller. They confer no authority or proof of provenance.
There is no live reader, durable ledger or executor here. A future adapter
must verify ownership and access before reading, validate the actual branch
and effective controls, authenticate stored receipts, require separate
approval and use conditional writes to address races after the last read.
