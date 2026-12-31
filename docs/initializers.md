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
