# Ansibler controller integration

The exact source revision is recorded in `bootstrap/ANSIBLER.REVISION`.
CI verifies the shared controller files against that revision and checks the
committed playbooks using Ansibler in an isolated development environment.
The supported Raspberry Pi controller is installed-native core 2.14.18 on
Python 3.11; the development linter remains on its independently pinned
Python/core environment. Native reuse does not require the Ansibler package
on the appliance or new system packages. No offline product bundle is claimed
by this change. No automatic deployment is added.

The owner-side publication supervisor selects the shared controller via its exact checkout, under the existing enclosing writer lock. The immutable zipapp build, explicit publication boundary, checkout and manifest checks remain unchanged. No GitHub or MCP operation is added.
