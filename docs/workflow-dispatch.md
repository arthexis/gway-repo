# Noninteractive GitHub workflow requests through Remote

Remote checks gway:execute for the write tool repo__github_workflow_dispatch.
The node selects the registered Repo provider (gway-001 for the coordinator
installation). It is not a runner selector and does not become an input.
The provider API accepts one exact allowlisted owner/repository, a positive
numeric workflow ID, ref main and at most ten named string inputs of up to
200 characters each. This is repository-level policy, not a per-workflow
grant. Verify the active workflow ID and path in that repository, its
reviewed main revision, input schema and actor conditions before requesting.
The workflow owns target admission, any revision pins and environment gates.
Do not bypass a required approval.

For example 450675363 belongs to arthexis/gway-remote, path
.github/workflows/arthexis-abb-auto.yml. The hosted admission requires
the arthexis actor and passing revision checks. Only its deploy job targets
ocpp-abb-1. Omitting preview_only can request an actual deployment.
Do not test permissions with a deployment workflow.

## Operator configuration

The provider uses GH_TOKEN, then GITHUB_TOKEN, then the existing installing
user's gh login. Verify which source is active by presence only. Never print
a token, forward it as an MCP input or copy credentials between machines.
Use an approved fine-grained user credential for the intended actor, restricted
to the selected workflow repository, with Actions: write (includes read)
and automatic Metadata: read. No extra Contents write, administration,
workflow editing, node permissions or broad repository grant is needed.
GitHub Actions write also covers other Actions operations in that repo.
Do not widen the shared read identity without reviewing this exposure.
The workflow's own GITHUB_TOKEN permissions apply after dispatch.
Check repository access, expiry, organization approval, Actions policy,
SSO and rate limits in the authorized console. A 403 alone does not
identify which check failed. Any configuration change is an independent
operator action. Validate with a separately approved harmless hosted job.

## Reconciliation

A 204 response confirms submission only. Match workflow runs by repository,
workflow ID, workflow_dispatch event, main, head SHA and submission window.
Verify actor and any application receipt independently. Do not assume the
latest run is yours. On multiple candidates or an unknown outcome stop
and reconcile. Never retry a POST automatically. GitHub offers no general
idempotency key here. Separate caller submissions can create duplicate runs.
The provider returns a tool error for not_submitted, rejected or unknown
with accepted false, false or null respectively. No input, token, server
body or headers are reflected.

[GitHub API permissions](https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event)
