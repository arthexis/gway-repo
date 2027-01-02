# Repository management

This revision replaces the old creator under the same name. Direct public
creation and implicit visibility are removed. No compatibility route remains.
Do not roll out mixed provider schemas. Verify the Remote catalog, effective
scope, principal handoff and availability separately before activation.

## Read operations

From a GWay-discovered checkout, run either form of the operation. Use
`-j` for a JSON mapping. The provider accepts structured arguments and
Remote owns the routing parameter.

```console
gway repo inspect-repo arthexis/gway-repo
gway repo inspect-repo --repository arthexis/gway-repo -j
gway repo preview-repo arthexis/example --action create --expected-state absent --visibility private --no-auto-init -j
```

| CLI under gway repo | Federated MCP | Inputs |
| --- | --- | --- |
| inspect-repo | repo__github_repo_inspect | repository |
| preview-repo | repo__github_repo_preview | repository, action and corresponding proposed values below |
| create-repo | repo__github_repo_create | expected_state=absent, visibility=private, optional description and auto_init |
| update-repo | repo__github_repo_update | expected_id, expected_version, description |
| change-visibility | repo__github_repo_change_visibility | expected_id, expected_version, expected_visibility, visibility and explicit accept_consequences |

### Explicit read access

Only inspection and `repo__github_workflow_list` use explicit owner selection
independently of the reviewed inventory. Supply one exact `arthexis/name`.
There is no discovery, wildcard, alternate owner, ref, identity or token
argument. The local CLI retains its existing `--local-gh` identity checks.
MCP relies on its trusted launcher and the existing transport read boundary.
The provider cannot identify a remote human from the GitHub login. Do not
expose unbound stdio to untrusted callers.

Each request selects the existing credential once without refresh, verifies
`GET /user` as arthexis (780437), and requires a successful repository GET
with the exact canonical full name, owner login and ID, positive repository
ID and boolean `permissions.pull=true`. This applies even to inventory members.
The workflow list additionally requires a successful Actions GET with the
same credential and a second repository read confirming identity and access.
The result is one page of metadata. No contents, logs or secrets are requested.
The checks are point-in-time observations. They cannot exclude concurrent
changes or certify any write permission. A 403 or 404 stops the operation
without fallback, retry or inference of absence. The provider emits an INFO
audit event for attempted reads with the operation, target, verified IDs when
available and read outcome. Configure the host log sink for retention and
correlate with operator records at the transport boundary.

Existing-target mutation previews and writes retain their admission rules.
Default run enumeration, workflow runs, dispatch, cancellation, other read
policies and CI Base audit inventory are unchanged. Future Actions admission
requires separately verified operator binding, action-specific risk review,
exact workflow/ref/input approval, bounded receipts and reconciliation of
uncertain outcomes. No change of read eligibility enables those actions.

### Management policy

Creation targets one
explicit arthexis/name under the reviewed personal account. No arbitrary
host, checkout, credential, identity or grant is accepted. The provider
uses the existing credential with refresh suppressed, checks the account
login and numeric ID, rejects redirects and bounds each GET at 256 KiB with
a 10-second socket timeout. Inspection returns only selected metadata and
a version derived from it. No contents or credentials are returned.

Preview action is `create`, `update` or `visibility`. Supply only the
corresponding fields, without acceptance or execution fields. For example
use the numeric id and state_version from inspection for an update.

```json
{"action":"create","repository":"arthexis/example","expected_state":"absent","visibility":"private","auto_init":false}
```

Outside the reviewed list, create previews perform no credential lookup or
GitHub call. The plan reflects only the proposed name and inputs, and
always reports unverified absence and missing authority. For an admitted
target, an observed existing name blocks creation. A 404 leaves absence
uncertain.
A preview shows the before state, proposed values, consequences, unknowns,
blockers, plan_digest and expires_at (Unix seconds, five minutes). It never
queues work, claims a name, records a receipt or grants approval. Default
previews are unbound and cannot authorize execution. Creation defaults to
README initialization. Explicit false requests an empty repository. Only
printable descriptions up to 350 characters are accepted. An empty string
clears the description. Visibility changes are separate.

## Local CLI admission

Use [local GitHub CLI admission](local-gh.md) for description edits only.
The explicit CLI flag selects a separate authority and binds its own
preview to the verified GitHub identity and effective OS user. MCP cannot
select it. Without that flag, previews remain unbound.

## Transport execution boundary

The three write schemas also require repository, request_id (canonical
nonzero UUID), plan_digest and expires_at. The CLI uses hyphenated flags.
MCP declares these operations as writes. Existing OAuth gway:execute,
an explicit authenticated node and current target authority are necessary.
The repo provider lacks verified operator admission today. **MCP and the default CLI deny all three operations before credentials,
receipts or GitHub access.** A transport call cannot opt into a local session. MCP failures carry
isError and bounded repo.* reason codes. CLI failures exit nonzero. GWay
Core can append its own subprocess traceback on stderr and rejects -M
for project scripts, including queries. Do not bypass that rejection.
Supply a repository positionally or by named flag. Reads also accept a
single producer mapping with a repository field, for example
`gway repo inspect-repo arthexis/gway-repo - repo inspect-repo -j`.
Only the repository field is consumed. Multiple targets are rejected.
Write operations never adapt an incoming mapping to an authorization.

The shared executor is tested with offline fixtures only. A separately
reviewed Remote integration must supply a trusted principal and node,
recheck grants and issue operator-bound plans for the exact normalized
inputs, policy, target, state and expiry. Creation also needs independent
absence evidence. A visibility transition requires fresh, single-use,
plan-bound approval in addition to acceptance. The executor rechecks the
operator, node, grant and plan expiry after consuming approval. This does
not lock GitHub or prevent external writers from changing the target
between the check and submission. External concurrency control remains
a prerequisite for publication. Returning to private cannot
recall public forks or copies.

A future transport deployment must provision one protected, durable receipt directory
for the sole writer and account for loss or rollback of its database.
SQLite serializes reservations by case-folded target. The committed pending
record survives process loss. On uncertain submission, unreadable response
or failed independent readback, block new keys too. Reconcile manually
using trusted creation evidence. Do not retry, erase receipts or adopt an
unrelated repository. Replay of a verified create checks the original
fingerprint, repository ID and current private visibility. Creation
readback checks README metadata or the absence of branches. Missing access
to that check leaves an unknown outcome. These checks cannot provide a
transaction across GitHub and other external writers.

Publication is disabled even inside the executor and HTTP adapter. It
requires a separate design review for coverage of refs and history, LFS,
issues, discussions, PRs, wiki, releases, Actions logs and artifacts,
secret and content findings, snapshot freshness, explicit exact approval
and control of concurrent changes. A flag or passing preview is insufficient.
No change here affects Remote, deployment, grants, Actions dispatch or cancel.
