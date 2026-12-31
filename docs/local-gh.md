# Local GitHub CLI admission

Local admission supports **description edits and private creation**, on a POSIX
workstation with an interactive foreground terminal. No GWay Remote
installation, OAuth grant from Remote or node registration is involved.
Use a trusted checkout, interpreter and PATH. Only the existing reviewed
personal account (arthexis, GitHub ID 780437) and the existing nine reviewed
targets are eligible for editing. Creation has a separate personal namespace policy below. This does not expand GitHub rights.

## Review and submit

Run from a discovered GWay Repo project with the intended local user and
its existing github.com login. The examples use placeholders for the
values returned by the preceding step. Do not put credentials in arguments.

1. Inspect. Copy the numeric id and state_version.

   ```console
   gway repo inspect-repo arthexis/gway-repo --local-gh -j
   ```

2. Preview the exact description. An empty string requests clearing it.
   The read does not initialize receipts or authorize any write.

   ```console
   gway repo preview-repo arthexis/gway-repo --local-gh --action update --expected-id ID --expected-version VERSION --description "Reviewed text" -j
   ```

3. Review account, before, proposed, blockers and expiry. Supply the exact
   same inputs plus the returned UUID, digest and Unix expiry. The digest
   binds the local user, verified GitHub identity, policy, target, normalized
   values, observed state and five-minute window. It is not a secret.

   ```console
   gway repo update-repo arthexis/gway-repo --local-gh --expected-id ID --expected-version VERSION --description "Reviewed text" --request-id UUID --plan-digest DIGEST --expires-at EPOCH -j
   ```

4. Check the independently displayed account, repository ID, current
   visibility, text change, request ID, digest and expiry. Type the exact
   challenge on the controlling terminal to authorize one update. Any other
   response cancels. No piped confirmation, environment approval, unattended
   override or remote tool can grant this approval. The project script does
   not continue if GWay refuses execution under --no-mutate.

Only the CLI recognizes --local-gh. No MCP declaration accepts it. The
local accessor invokes gh auth token -h github.com --no-refresh, suppresses
prompts and refuses GH_TOKEN and GITHUB_TOKEN overrides. It resolves gh
from an absolute PATH entry or the user's .local/bin and fails closed on
unsupported versions. Identity comes from authenticated GET /user.
After confirmation the executor obtains the credential again, checks
identity and re-reads owner, repository ID, version, admin permission and
archived state under a per-target reservation. GitHub can still deny a
restricted credential. No scopes are requested. For description edits the only submission is a
single description PATCH followed by an independent GET.

## Receipts and reconciliation

The first confirmed update initializes a private .gway-repo-local directory
under the effective user's system account home. SQLite stores the UUID,
case-folded target, request fingerprint, outcome and verified ID. No token
or description is stored. The receipt lookup needs no gh call.

```console
gway repo receipt-status arthexis/gway-repo --request-id UUID -j
```

A local record is historical evidence. Check current state independently
using inspect-repo. Identical successful replays require a matching live
ID and description and never resubmit. A changed payload with a used key
conflicts. Unknown or pending means stop, including under a different
request ID. Gather the original plan and trusted GitHub audit evidence for
manual reconciliation. A matching description alone does not establish
which writer made the change. There is deliberately no automatic unlock,
retry or rollback. Never delete a pending record to retry.

The ledger only accepts the original table layout and primary key. Unknown
schema versions, extra indexes, triggers or altered columns stop admission.
The executor verifies the exact committed pending row on a fresh connection
before submission. It never migrates an existing database. A missing
database in an existing directory or an unsafe ledger fails closed. Keep the whole directory intact. Losing or restoring the entire
directory cannot be distinguished reliably from first use. Local SQLite
coordinates writers sharing that ledger only. It cannot exclude another
user, another host, a direct GitHub edit or a concurrent rename between GET
and PATCH. Use a single writer and reconcile unexpected readback.

## Follow-up boundaries

Visibility
transitions require a separate approval policy and concurrency review.
Publication remains disabled, including in the HTTP adapter. Do not expand
the target list, use local confirmation for a service, or infer transport
authority from the local login. Automated reconciliation, shared writer
coordination and broader account policies require separate review.

## Recover a verified response after an interrupted readback

Run `gway repo reconcile-update --local-gh` with the original repository,
description, expected ID, expected version, request UUID, digest and expiry.
The original expiry identifies the request. It never authorizes a retry.
Review the fresh five-minute terminal challenge to close the local receipt.
This operation has no GitHub write path.

After a validated PATCH response the trusted local writer durably binds
the returned repository ID and state version to the pending request
fingerprint, which covers the account, user, target and exact arguments.
The directory lock excludes another cooperating writer during submission
and recovery. Reconciliation requires this marker and two matching live
reads around fresh confirmation. A guarded transaction closes only that
same pending row. This assumes an intact user-owned ledger and cannot
exclude external writers. A timeout before acknowledgment, older receipt,
missing evidence, changed ID, conflicting state or 404 cannot establish
attribution. Leave it pending. Neither a matching description nor operator
confirmation alone is sufficient.

## Private creation

Only the reviewed personal account can create an exact arthexis/name.
Creation never grants follow-up editing, deployment, workflow or MCP rights.
Use the same options on both calls. Explicit private visibility and the
absent precondition are required. README initialization is the default.
Add --no-auto-init to both calls for an empty repository.

```console
gway repo preview-repo arthexis/example --local-gh --action create --expected-state absent --visibility private -j
gway repo create-repo arthexis/example --local-gh --expected-state absent --visibility private --request-id UUID --plan-digest DIGEST --expires-at EPOCH -j
```

The local preview, pre-confirmation check and final reserved check require
an existing gh credential with the exact repo entry in GitHub's OAuth
scope response, authenticated owner totals before and after listing, and a
duplicate-free, owner-only inventory matching both public and private counts.
Each traversal is bounded at 1000 repositories, ten per page. Missing
counts, restricted tokens, missing scope evidence, incomplete pages,
colliding names or any failed check block creation. A direct lookup must
also return 404. Inventory contents and headers are never returned or
persisted. There is no permission upgrade. This is point-in-time evidence,
not a namespace lock. The one create-only POST is decisive for races.

A verified 201 must match the account, name, description, admin authority
and private visibility. Verify the immutable ID with a fresh GET and check
README metadata or an empty branches list. Replay requires the original
receipt and same live private ID. A 409, 422, timeout or unverifiable
submission remains pending and cannot be adopted, retried or converted
to an edit. Only a captured valid 201 followed by interrupted verification
can be reconciled with `gway repo reconcile-create --local-gh` using the
original arguments, two live observations, initialization check and fresh
terminal confirmation. No new POST occurs during reconciliation.
