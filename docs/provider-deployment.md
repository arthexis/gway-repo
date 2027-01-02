# Immutable MCP provider deployment

`gway-repo` stages its own reviewed, immutable MCP stdio release. It never
creates a new HTTP service, SSH route, credential store, root policy, or timer.

For first-time staging, an operator invokes the checkout-local
`deploy.sh --expected-sha FULL_SHA`
as the enrolled node's installation user. Its output is an executable zipapp
at `.local/share/gway-repo/releases/FULL_SHA/bin/gway-repo-mcp` under that
user home. Only committed Git blobs from that SHA are packaged; no network
package installer or unaudited untracked sources are used. Repeated stages
verify the exact release and return an unchanged result.

GWay Remote continues to own the transport, discovery, execute/read scopes
and node-side deployment ledger. After staging and review, an operator-owned
Ansible provisioner uses its existing `become` boundary to publish a pinned,
root-owned `/etc/gway-mcp-providers/repo.json` manifest:

```json
{
  "source_id": "repo",
  "revision": "FULL_SHA",
  "executable": "ABSOLUTE_RELEASE_PATH/bin/gway-repo-mcp",
  "argv": ["ABSOLUTE_RELEASE_PATH/bin/gway-repo-mcp"],
  "deployment": {
    "schema": 1,
    "checkout": "ABSOLUTE_REVIEWED_CHECKOUT",
    "runner": "ABSOLUTE_REVIEWED_CHECKOUT/deploy.sh",
    "revision": "FULL_SHA"
  }
}
```

The approved `checkout` must be an immutable, commit-named Git working tree at
`/home/arthe/.local/share/gway-repo/checkouts/FULL_SHA`. The existing broker
invokes the runner with **zero arguments**; this installer derives the SHA only
from that canonical path and independently verifies Git HEAD. Calls from an
unrecognized path fail closed.

Existing `mcp_installed_providers` validates the registration, and
`mcp_deployment_broker` handles provider preview/run/status receipts.
No second deployment channel is needed; the first manifest provisioning
still requires explicit operator-reviewed bootstrap and live verification.

Only after read/write scope, GitHub operation parity, live health and rollback
are verified may GWay Remote's old GitHub builtins be retired.

## Release writer exclusion for Remote #1250 and #1251

The installation user owns the release tree in this repository. Direct
staging and the zero-argument broker entrypoint use the same Linux flock
on the private, persistent `.deploy.lock` inside the provider root.
The publication supervisor must be run from the reviewed checkout as the
enrolled user, with the full reviewed revision:

    /usr/bin/python3 -IB src/gway_repo/release_guard.py publish FULL_SHA

This wraps Ansible from before checkout through manifest verification or
rollback. The existing playbook still owns privileged manifest writes.
Standalone playbook entry now requires proof of the enclosing publisher.
Nested staging verifies a matching intent, ancestor PID, UID and kernel
write lock on the same inode. Never skip the owner check, start partway
through the play or invoke old checkouts concurrently. Review all external
callers before rollout. A process with independent filesystem privileges
can still write without cooperating.

A writer fsyncs its exclusive intent before starting work. On interruption
or error the intent remains, including when a child survives its parent.
Do not infer success from an absent process, a release directory or the age
of the intent. A stale intent blocks every new writer. Review the original
owner operation, checkouts, builds, manifest, rollback, running children and
publication state before any separate recovery. There is no automatic
recovery, deletion, pruning command or authorization to clear evidence.
There is currently no prune entrypoint in the repository. Any future one
must use the same writer context with operation `prune` before selection,
pin checks or deletion and keep it through durable completion.

### Read-only operator observation

    /usr/bin/python3 -IB src/gway_repo/release_guard.py inventory

The reader requires the pre-existing lock. It creates no lock, directory
or marker. It reports the pending operation, staging directory count and
structurally complete release count without paths. A busy or unsafe tree
returns a nonzero exit. Treat it as unavailable. A non-null pending field
or nonzero staging count requires owner investigation.

For continuous observation a trusted owner adapter must keep
`inventory(root)` open and call its yielded sample function inside the
context. A CLI snapshot expires immediately. A future Remote adapter must
avoid double locking this inode, bind the reviewed owner and lock identity,
and verify active manifest and rollback consistency independently. This
interface does not attest Git workspace writers, legacy runners, direct
privileged writes, external pruning or detached work. It never grants
backup admission or changes historical broker evidence.

### Caller migration before rollout

The repository workflow invokes the playbook directly for syntax only.
The broker continues to call deploy.sh with zero arguments for staging.
Direct staging still accepts --expected-sha. For publication replace any
operator invocation of ansible-playbook against ansible/provider.yml with
the supervised publish command above. Unsupervised publication intentionally
fails before checkout or manifest writes. External schedulers and operator
runbooks must be inventoried before deploying this revision. Ansible CI
executes only the read-only owner verification task with a disposable HOME
and checks rejection of standalone, wrong-revision and wrong-phase calls.

### Owner observation under the publication lock

The source-only `release_observation.observe` context wraps `inventory`
once. The owner supervisor must authenticate the imported code, service UID,
HOME, per-boot lock device and inode, active revision, exact manifest and
runner digests and the mapping of all retained revisions to reviewed launcher
digests independently. Never derive those approvals by reading the tree
during the check. Use a fresh 64-character lowercase hexadecimal challenge
for each read. The monotonic deadline is at most 30 seconds. Enforce an
independent process timeout. Reject the entire series on any exception,
including exit. Do not acquire this same lock through a second adapter.

The observer checks the existing owner lock, kernel holder, pending intent,
staging, protected manifest and the current publication layout. A mismatched
runner pin, legacy layout, missing or additional release requires review.
It never runs the launcher, reads credentials, writes a marker or invokes
recovery. No broker entrypoint imports it.

The launcher is only one file. Full package integrity, retained rollback
intent, direct Git workspace writers, uncoordinated Ansible, registry
publication, process supervision and detached effects remain independent
requirements. The observation is local to the holding process. It is not
an authenticated cross-process receipt or permission for a backup.

## Provider registration migration (#1403 in GWay Remote)

GWay Repo's current publication transaction and GitHub credential boundaries
remain unchanged. The Ansibler migration is tracked in the shared migration
inventory; the product-owned provider registration is a separate qualified
step of that same installation lifecycle.

The exact tool descriptor is available offline from the source tree:

```sh
PYTHONPATH=src python3 -B -m gway_repo.provider_descriptor
```

It is derived from the same catalog as the current MCP provider, including
read/execute classifications and argument schema constraints. The output is
not a complete Rust manifest or a live registration. In particular, numeric
bounds, defaults and unique array constraints must be preserved; do not
discard unsupported keywords to make a narrower validator accept the
descriptor. Integrate the existing product-owned
`gway.remote.provider_register` module only after the local registration
contract and stable artifact custody are independently verified. Until then,
the descriptor never changes the registry, credential scope, runner or
publication path.
