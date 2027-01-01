# gway-repo

Repository introspection utilities for GWay.

Commands return regular Python mappings so GWay can retain them as chain
results, pass values to later commands, or serialize them at an output boundary.
That contract is intentional: small repository queries should compose cleanly
into one-line chains and recipes without parsing terminal prose.

## Local repository info

```console
gway repo info
gway repo info --path ../another-repository
```

`info` reports the repository root, current branch, HEAD commit, configured
remotes, primary remote, GitHub `owner/repo` name when recognizable, and the
best locally-known default branch. Repository discovery does not require a
network request.

## GitHub PR and issue state

```console
gway repo pr 2
gway repo issue 1
gway repo pr 916 --repository arthexis/gway --file-limit 0
gway repo issue 917 --repository arthexis/gway --body-limit 4000
```

When `--repository` is omitted, `gway-repo` infers `owner/repo` from the local
Git remote. Public REST endpoints can be queried anonymously. Set `GH_TOKEN` or
`GITHUB_TOKEN` to authenticate for private repositories, higher API limits, and
GraphQL review-thread resolution state.

`pr` returns normalized refs, mergeability, labels, reviewers, commit/change
counts, linked issue references found in the body, and a bounded changed-file
list. `issue` returns normalized issue metadata and body content. Bodies default
to 12,000 characters and PR file lists to 100 entries; the result reports when
either was truncated. Set `--file-limit 0` when a composition only needs PR
metadata and should avoid the extra changed-files API request.

## Reviews, checks, and workflow state

```console
gway repo reviews 3
gway repo reviews 3 --unresolved-only
gway repo checks 3
gway repo workflows 3
```

`reviews` returns review submissions and a compact review decision. When a token
is configured it also queries GitHub GraphQL for authoritative review-thread
resolution state; `--unresolved-only` requires that authenticated GraphQL path.
Thread and review bodies are bounded independently.

`checks` resolves the PR head SHA and returns normalized check runs, legacy
commit statuses, failed check names, pending check names, and bounded check
summaries. Pass `--sha` when a previous command in a chain already resolved the
head and the extra PR metadata request should be avoided.

`workflows` reports Actions runs for the PR head plus bounded job state. Failed
jobs include the names and conclusions of failed steps without downloading or
dumping full workflow logs. `--run-limit` and `--job-limit` bound the result;
`--sha` similarly avoids another PR lookup when the head is already known.

The low-level operations remain independently composable:

```console
gway repo pr 916 --file-limit 0 - repo reviews 916 --unresolved-only - repo checks 916 - repo workflows 916
```

## Unified context

For the common case, `context` packages the GitHub state and optional local
impact analysis into one bounded result:

```console
gway repo context --pr 916
gway repo context --issue 917
gway repo context --pr 916 --no-include-workflows
gway repo context --pr 916 --no-include-impact
gway repo context --pr 916 --file-limit 25 --thread-limit 20 --run-limit 10
```

Exactly one of `--pr` or `--issue` is required. PR context contains the
normalized pull request plus optional `reviews`, `checks`, `workflows`, and
`impact` sections. It resolves the PR once, reuses the head SHA for checks and
workflows, and passes the already-fetched PR payload into impact analysis rather
than making another PR metadata request.

The top-level PR summary surfaces mergeability, review decision, unresolved
threads, failed/pending checks, failed/running workflows, and compact impact
counts. Issue context uses the same envelope and can add aggregate impact across
PRs linked to that issue.

Live sections can be disabled independently with GWay's boolean flags. Use
`--no-include-impact` when a recipe only needs GitHub state or no suitable local
checkout is available. Local impact unavailability does not erase the ordinary
PR/issue context packet.

## Repository map

`map` provides a deterministic structural view of the local repository without
walking untracked files or build output:

```console
gway repo map
gway repo map --file-limit 100
gway repo map --refresh
gway repo files --kind test
gway repo files --kind workflow
gway repo files --extension py --package gway_repo
```

The map is built from Git's tracked index. Each file is classified as Python,
test, workflow, configuration, documentation, script, migration, asset, or
other. Python package roots are detected for conventional `src/` and flat
package layouts, Python module names are inferred from those roots, and simple
test-to-source relationships are reported when a filename has one unambiguous
match.

Results include HEAD and Git index tree SHAs, package/layout metadata, useful
repository roots, summary counts, bounded file details, blob sizes, and a
conservative generated-file flag. `files` queries the same structural data but
returns a bounded filtered view, avoiding the cost and output size of returning
the full map to recipes that only need one category.

Maps are cached locally in `.git/gway-repo/map.sqlite3` using the HEAD SHA and
index tree SHA. A staged structural change therefore invalidates the cache even
before it is committed, while untracked files remain intentionally invisible.
Use `--refresh` to rebuild the map explicitly. Cache failures are non-fatal, so
read-only or unusual Git environments can still build a map when possible.

## Python symbols

`symbols` adds AST-derived structure for the Python files identified by the
repository map:

```console
gway repo symbols
gway repo symbols --file src/gway_repo/context.py
gway repo symbols --kind function
gway repo symbols --name context_state
gway repo symbols --name gway_repo.context.context_state
gway repo symbols --package gway_repo --limit 100
gway repo symbols --no-include-imports
```

The result contains bounded symbol, import, and parse-error sections. Classes,
functions, and methods include qualified names and source ranges; callables also
include normalized signatures, return annotations, decorators, and an `async`
flag. Classes report bases and decorators. Import records preserve aliases,
relative-import levels, lexical scope, and their source module.

The Git index is authoritative for symbol parsing. `symbols` reads the tracked
blob with `git cat-file` instead of reading a possibly different working-tree
copy. An unstaged edit therefore does not silently change indexed symbols,
while staging a changed file produces a new blob SHA and reparses only that
blob. Parsed blobs are cached in the same local SQLite database used by the
repository map, keyed by immutable blob SHA and a symbol-cache schema version.

A syntax error in one tracked Python file does not abort the repository index;
it is returned in the bounded `parse_errors` section and other files continue
to index normally. `--refresh` bypasses both map and symbol cache reads.

The symbol index supplies definitions, imports, and cached AST call expressions
to the relationship-analysis layer described below. Dynamic Python behavior is
not guessed at the symbol-index boundary.

## Relationship analysis

`relations` turns the repository map and symbol index into a bounded, queryable
relationship graph:

```console
gway repo relations
gway repo relations --file src/gway_repo/context.py
gway repo relations --symbol gway_repo.context.context_state
gway repo relations --kind import
gway repo relations --kind call
gway repo relations --kind inheritance
gway repo relations --kind tested_by
```

The graph contains `defines`, `import`, `call`, `inheritance`, and `tested_by`
edges. Nodes represent tracked files, Python modules and symbols, plus external
imports when useful. Edges carry source/target paths, source lines, resolution
method, and confidence metadata.

Resolution is intentionally conservative. Direct lexical references and import
bindings that map unambiguously to indexed modules or symbols are marked exact.
Calls or inheritance targets that cannot be established statically remain
explicit unresolved edges instead of being guessed. This keeps downstream
agents and recipes able to distinguish knowledge from uncertainty.

Test relationships use two evidence levels. Imports and calls from test files
produce exact `tested_by` edges to production symbols. The repository map's
unambiguous filename convention can additionally produce file-level
`tested_by` edges with `likely` confidence.

`--symbol` returns both incoming and outgoing edges touching a symbol and puts
the corresponding counts in `summary`. `--file` returns relationships touching
a repository-relative file; `--kind` selects one relation type. `--edge-limit`,
`--node-limit`, and `--error-limit` bound output independently.

The relationship graph follows the Git index just like `map` and `symbols`.
Unstaged worktree edits remain invisible, staged changes invalidate the graph,
and completed graphs are cached in the existing local SQLite database by Git
index tree SHA. Use `--refresh` to bypass map, symbol, and relationship cache
reads.

## Issue-linked pull requests

`prs` discovers pull requests connected to an issue from bounded GitHub issue
timeline evidence:

```console
gway repo prs --issue 917
gway repo prs --issue 917 --limit 10 --event-limit 200
```

Closing references such as `Fixes #917` are reported as `closes` with exact
confidence. Explicit timeline connections are `connected`; ordinary PR
cross-references are retained as weaker `mentions` evidence. Duplicate evidence
for the same PR is collapsed to the strongest relationship. Cross-repository
PRs are preserved in the result rather than silently discarded.

## Change impact

`impact` consumes the map, symbol index, and relationship graph to answer what a
change can affect. Exactly one target is required:

```console
gway repo impact --file src/gway_repo/context.py
gway repo impact --pr 916
gway repo impact --issue 917
gway repo impact --pr 916 --depth 1
gway repo impact --issue 917 --pr-limit 10 --depth 2
```

A changed file seeds the file/module/symbol nodes represented in the current Git
index. Impact then walks resolved incoming `call`, `import`, and `inheritance`
edges up to `--depth`, reports dependent symbols, and collects `tested_by`
evidence plus test-origin dependency edges. Cycles are deduplicated and a visit
limit bounds traversal independently from changed-file, symbol, dependent,
test, and parse-error output limits.

PR impact uses the PR's bounded changed-file list and records the analysis basis:
the local analysis HEAD, index tree, HEAD tree, target PR head, and whether the
repository, head, and index match. If the checkout matches the PR head and the
index matches HEAD, the result is authoritative. A different PR head can still
be projected onto the current graph, but the packet explicitly marks that
projection non-authoritative instead of pretending it describes that historical
revision exactly. Deleted or otherwise absent paths are returned as
`unmapped_files`.

Issue impact first discovers connected PRs with `prs`, fetches bounded changed
files for same-repository PRs, and aggregates them into one deduplicated impact
packet. Changed symbols, dependents, and tests keep `pull_requests` provenance so
a caller can see which PRs contributed each result. Per-PR summaries are also
retained. Because one checkout usually cannot equal several historical PR heads,
issue impact explicitly reports whether every linked PR head matches the current
analysis graph. Cross-repository links are surfaced but are not guessed against
the local graph.

`context --pr` and `context --issue` include this impact packet by default when
requested local analysis is available. Use `--no-include-impact` for the cheaper
GitHub-only context path.

The project roadmap is tracked in
[issue #1](https://github.com/arthexis/gway-repo/issues/1).


## MCP federation (current architecture)

`gway-repo` remains a repository-intelligence library, not an HTTP service.
The former `repo.arthexis.com`/GWay Web API design in issue #11 is superseded
by GWay Remote's existing node-owned MCP federation. No extra bearer-token
system, TLS endpoint, SSH path or independent API service is added.

The package now includes a bounded stdio entry point, `gway-repo-mcp`,
intended for a pinned release installed under the existing node identity.
Initially it offers GitHub PR/issue/review/check/workflow/context **read-only**
operations for `arthexis/*` repositories; caller-provided checkout paths and
local source reads are explicitly unavailable through MCP.

The GitHub client reuses the installing user's `gh auth` login when no
`GH_TOKEN` or `GITHUB_TOKEN` is supplied. No credentials are copied or stored.
GWay Remote owns tool discovery and the effective `read`/`execute` boundary.

The Actions and repository-control adapters are now staged in a separate migration PR: workflow listing, paginated runs, workflow health, per-run jobs/errors, branch-effective rules, commit checks, manual dispatch and cancellation. The provider retains initial parity with the explicitly reviewed legacy repository set. Live federation, per-tool execute scope and deployment lifecycle are still separate acceptance stages.
**Do not retire existing GWay Remote GitHub builtins until live parity is
verified and an operator-approved rollback is available.**


### CI Base audit exception

Workflow listing retains the [explicit owner checks](docs/repository-management.md#explicit-read-access).
Explicit Actions runs, health and status queries admit only the additional
repository `arthexis/ci-base`. Default run fan-out, owner-scoped diagnostics,
branch rules, commit checks and repository administration keep their existing
policies. Cancellation remains denied for CI Base.

Use the numeric ID returned by `repo__github_workflow_list` for the active
`.github/workflows/audit-triggers.yml`. Only `ref=main` with omitted or empty
inputs is eligible for `repo__github_workflow_dispatch`. The existing execute
boundary and GitHub credential selection still apply. With that same credential
the provider verifies repository ID 1360205041, canonical name, default branch,
active workflow ID and path, and the reviewed main commit
`7983b3304ceaaa8a9b177c560b9ca2bd6673b16a` (CI Base #30). Missing read access
or a changed head blocks submission. Review any pin update separately.

The single POST uses the fixed workflow filename. GitHub dispatch takes a
branch name and offers no atomic head precondition. A concurrent change after
preflight remains possible. Acceptance does not confirm execution. Check the
resulting run and head SHA before relying on the report. Never automatically
retry an uncertain submission.

Availability on gway-001 requires a separately approved release and official
deployment of the pinned GWay Repo provider. Verify the installed revision and
read-only listing before considering an independently authorized dispatch.
No direct node edits, credential expansion or new scopes are required by this
catalog change.

### Read-only workflow query errors

`repo__github_workflow_runs` accepts a page size of 1–20 (default 10)
and pages 1–50. Use the advertised filters and pagination metadata; a bounded
page is not evidence that no other runs exist. Invalid input and known GitHub
API failures return MCP tool errors (`isError: true`) with fixed reason codes
such as `invalid_number`, `repository_not_allowed` or `github_http_403`.
They never return a successful empty list, expose upstream response bodies or
retry automatically. Workflow dispatch and cancellation semantics are unchanged.

### Diagnose workflow failures without build logs

`repo__github_workflow_errors` accepts a repository, workflow run ID, optional
job ID, and optional limit (1–30). It reads the observed run attempt and up to
five failed jobs, following only their verified GitHub check-run references.
The job ID is selected before the five-job cap. A job with no reported steps
can still have check output or annotations revealing a startup failure.

The response includes fixed diagnostic reason codes, their evidence sources,
annotation counts, and explicit completeness or access errors. Diagnostic
codes describe **reported** evidence, not independently verified causes;
unrecognized messages are not exported, and absence of a code is not proof
that there is no infrastructure problem. Raw logs and annotation text are
withheld because they can include secrets and other untrusted content.
Requests are limited to 12 GitHub GETs and 256 KiB per response; longer
annotation lists are reported as partial. The provider reuses its existing
GitHub identity, which must already have Actions and Checks read access.

This diagnostic operation follows the existing owner-scoped `arthexis/*`
PR/issue/check read policy, subject to GitHub's existing token permissions.
Workflow mutation and other repository policies are unchanged. Deploy and verify the provider pin through GWay Remote before
relying on the new response fields.

### Select sections in MCP pull-request context

`repo__context` includes pull-request metadata, reviews, checks, and workflows
by default, as before. To fetch just checks alongside the pull-request metadata:

```json
{"repository":"arthexis/gway-repo","number":20,"sections":["checks"]}
```

Select any combination of `reviews`, `checks`, and `workflows`. An empty array
fetches the pull-request metadata alone. Unselected sections are not fetched;
their response fields remain `null`, and `included_sections` records what was
included. If selecting workflows, `include_workflow_jobs: false` keeps the run
summaries without fetching job details.

For MCP, `repo__reviews` accepts optional `summary_only: true`. This
returns the review decision and counts from at most 50 review threads, not
the list of reviews or comments. `threads_truncated` means the unresolved
count describes the sampled page only. Without GraphQL identity, the
decision can come from REST submissions and the unresolved count is null.
Omitting the option or supplying false keeps the full legacy response.

## Explicit issue creation

The former gway-request operation is available as:

```console
gway repo create-issue lcd-sound "Review LCD behavior"
```

The first line becomes the title and remaining lines the body. The operation
resolves the installed project's Git origin (including the GWay checkout
itself), uses existing GitHub authentication, and returns the issue URL.
An ambiguous submission result must be reconciled before retrying; it is never
retried automatically. Existing read-only issue queries and the MCP catalog
are unchanged. Use the new command instead of the old request adapter.

### Repository creation and check annotations

GWay Remote discovers these tools from the pinned provider catalog after a
separate rollout. They use the existing node GitHub credential and fixed
GitHub API endpoints. Neither accepts shell commands, URLs or tokens.

* `repo__github_repo_create` now requires explicit private visibility and a
  reviewed plan. **MCP administration writes remain blocked.** The standalone
  CLI supports explicitly confirmed [local description edits](docs/local-gh.md)
  with the stored GitHub CLI identity and no Remote installation. This intentionally breaks the old creator.
  See [repository management](docs/repository-management.md) before rollout.
* `repo__github_check_annotations` is read-only. For example,
  `{"repository":"arthexis/example","check_run_id":123,"page":1,"limit":20}`
  returns indexed levels and diagnostic codes for one check, including
  checks that failed before runner allocation. Use the check ID from the
  job's check_run_url. Pages start at 1 and support up to 50 items each.
  Raw paths, messages and logs stay private. An empty code list means
  unclassified. Treat matches as reported symptoms, including on third-party
  checks. The combined payment/spending code cannot identify which applies.

## GitHub credential health

Run `gway repo auth-status` in a discovered GWay Repo project, or add
`-j` for JSON. Through GWay Remote, call the read-only
`repo__github_auth_status` with normal node routing and no provider
arguments. The local stdio name is `github_auth_status`. Each result
describes the environment of the process running the operation. A local
CLI result cannot establish the identity of a different node or service.
GWay versions that wrap project scripts as potentially mutating may refuse
`-M` before invocation. The operation itself only observes.

The source is the first nonempty `GH_TOKEN`, then `GITHUB_TOKEN`, then
the existing `gh` login, or `none`. Only this probe adds `--no-refresh`
to `gh auth token -h github.com`. Failure, including an unsupported flag,
stops there. No other credential is tried. One GET of GitHub's authenticated
user endpoint checks the selected credential with a 10-second socket
timeout, 256 KiB response limit and no redirects. There is no polling,
rotation, storage of credentials or change to existing grants.

* `observed_at` is the UTC probe time. Only a successful response matching
  the reviewed account returns `healthy`, `login` and `account_id`.
  This checks the user endpoint only. It cannot certify write permissions.
  A GitHub App installation credential may work for a repository even if
  this endpoint rejects it.
* `unauthorized` (401 or account mismatch), `forbidden` (403),
  `rate_limited` (429) and `unavailable` have bounded reason codes.
  They establish no expiration date. Inspect the result's `status`.
* Only a single valid `GitHub-Authentication-Token-Expiration` header
  (YYYY-MM-DD HH:MM:SS UTC) from that verified response supplies
  `expires_at` and `days_left` (whole days remaining, minimum zero).
  `expiry` is `expiring` for a future date or `expired` at or past it,
  independently of request success. Absent, duplicate, malformed or
  unverified evidence gives `unknown` with null date and days. See
  `expiry_reason`. Unknown never establishes a non-expiring credential.

See [offline initializer previews](docs/initializers.md) for private repository planning.
