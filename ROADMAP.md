# AurumAI roadmap

This public roadmap describes implementation and remaining work, not a guarantee
of production readiness or a claim that every runtime combination has been tested.
Detailed fresh verification belongs in the release report and CI.

## Implemented

- Keycloak identity, separate chat/admin API audiences, capabilities/resource
  grants, live revocation and PostgreSQL FORCE RLS.
- Streaming conversations with isolated Docker/Kubernetes runners and complete
  paginated persistent history.
- Personal conversation folders, and sharing a conversation with users and groups for
  reading, for writing in together as participants whose turns run with their own access,
  or for continuing in a private copy; team spaces, where people and groups with a role
  each (manager, participant, viewer) read and write the conversations put there.
- MCP skills, uploaded multi-round code skills and sandbox isolation.
- Knowledge bases, attachments, document parsing/indexing and hybrid retrieval.
- Durable multi-agent DAG workflows, versioned templates, routing, conditional
  branching, human approval and bounded loop-back edges.
- Previous-iteration context: every loop-body node in pass N+1 receives all terminal
  results from pass N only, with bounded outputs and permitted source identities.
- Durable model questions and bounded web search/read with citations, rollout
  switches, deadlines and exact-owned recovery.
- Optional background identity synchronization, monthly payload partitions and
  verified operator-only Parquet archive/export/restore.
- Admin UI in the chat app's shell: users and groups (default and per-group
  permissions, Keycloak membership plus people added by hand), agents (a creation wizard, per-agent capability switches, archive and restore; chosen in chat),
  skills, workflows, knowledge bases, models and usage analytics, with access
  configured from each resource.
- Image generation and editing in chat through an OpenAI-compatible Images API,
  with separate organization models and an `images.generate` capability, and
  image attachments for chat models the organization marks as vision models;
  image calls count against the monthly quota and appear in usage analytics, and
  conversations with images are archived and restored with their bytes; workflow
  node agents create and edit images and receive attachments.
- Guided workflow authoring with runnable examples, and starter tools
  (`install-platform.sh`, CSV statistics and JSON formatting code skills).
- Hermes Agent as an opt-in system agent (Docker Compose and Helm): an isolated
  long-lived sandbox per conversation, organization-chosen network mode, platform
  tools over an MCP bridge, per-user memory, reviewed skills, files in both
  directions, vision, workflow nodes and previews of the apps it runs
  ([guide](docs/guides/hermes-agent.md), [design](docs/HERMES_AGENT.md)).
- Service lint/types/tests, frontend tests/builds, migration checks, image builds
  and offline acceptance-harness contracts.

## Public release

- AurumAI branding, AGPL-3.0-only licensing and third-party attribution.
- English public documentation, comments, docstrings and source strings; Russian
  text lives only in the UI locale catalogs.
- Portable examples/bootstrap with persistent secrets and explicit provider models.
- Manifest-selected export without private history, runtime data or credentials,
  with redacted independent secret scanning of the exported candidate.
- Public repository at github.com/tsrman/AurumAI with CI on every change, tagged
  releases starting at `v0.0.1`, and service images published to
  `ghcr.io/tsrman/aurum-ai-*` by the `publish images` workflow.
- Grouped Dependabot updates for Python, npm, Docker and GitHub Actions.

Provider/Kubernetes/long-deadline gates below remain separate from the release.

## Remaining product and verification work

- Hermes Agent on Kubernetes is deployed by the chart (the boundary, the sandbox runtime
  and the preview service) and accepted on k3d by `smoke-test-hermes-k8s.sh`, against a
  stand-in backend, and its egress modes by `smoke-test-hermes-k8s-egress.sh` with real
  internet traffic (registries by TLS, refusals by host, port, SNI, address and mode, real
  pip and npm, the re-check of open tunnels) and its behaviour on three nodes by
  `smoke-test-hermes-k8s-nodes.sh` (a cold pull, capacity and workspace eviction, a PID
  limit, a lost node), and Hermes turns on the whole platform by `smoke-test-k8s.sh` with
  `K8S_TEST_ACCEPTANCE=hermes`. Still to verify:
  - Other policy controllers (Cilium, cloud CNIs and the like): that a sandbox Pod reaches
    only the guard through its Service address and nothing else, that no DNS escapes, and
    that the guard's address exclusions hold. k3s's built-in controller and Calico were
    checked (`HERMES_K8S_CNI=calico`, boundary, runtime and egress modes, 0 failures).
  - More of Hermes on the whole platform on Kubernetes: pictures (vision), workflow nodes
    run by Hermes, usage and quota accounting of its turns, and a long dialogue on a real
    model. Uploaded files, one real-model turn, the MCP bridge, memory across
    conversations, skill drafts, an idle snapshot with its restore and previews through
    the Ingress over TLS were accepted (`K8S_TEST_ACCEPTANCE=hermes ./smoke-test-k8s.sh`).
  - Previews in real browsers: the acceptance's client is curl and a raw socket, over a
    self-signed certificate on a name it was told to resolve. A certificate from a real
    CA, a real wildcard DNS record, and Chromium, Firefox and Safari accepting the
    `__Host-` cookie and the WebSocket remain to be seen.
  - Failures and runtimes beyond k3d: a node lost to a real failure (the acceptance stops a
    k3d node), a RuntimeClass whose handler is a sandboxing runtime (gVisor, Kata) rather
    than a PID limit on `runc`, and the node-side limits the chart cannot set.
  - A Helm upgrade or a skill-executor restart with many live sandboxes: adoption, the
    `du` cost of the disk check, and snapshots of large workspaces from a running Pod.
- Loop wall-clock budgets; nested/overlapping loop bodies and confirmation nodes
  inside a loop remain outside the current graph contract.
- Broader runtime/provider/load coverage, with fresh Kubernetes CNI/SSRF acceptance
  distinct from unit/Helm checks.
- Stable external public-search acceptance and a mixed long real-provider dialogue
  with MCP, questions, web, complete REST history and reload.
- Operator rollout hardening: the runbooks for credentials, model changes, network
  enforcement and backup/recovery are written ([operations](docs/guides/operations.md));
  a restore on your own hosts and versions, and deployment-specific accounts, certificates
  and credentials, remain the operator's to rehearse and supply.
- Removal of remaining upstream development-tool advisories when patches are available.
  The major dependency upgrades are done (Node 24, vitest 5, redis 8, mypy 2, mermaid 12
  and others) except two: pymilvus 3, which needs the Milvus mutation transport
  re-audited against the new SDK (it is pinned to 2.6.17 on purpose), and the move from
  Node 24 to the Node 26 LTS.

Default-off features stay gated until their prerequisites and enforcement checks
are satisfied. A historical acceptance pass does not automatically close a fresh
release gate. See [testing](docs/TESTING.md) and [interactive coverage](docs/testing/interactive-web-coverage.md).

Authorization UI acceptance: `./smoke-test-authorization-ui.sh` verifies both Keycloak audiences and live resource grants. Run it exclusively with trace capture disabled; keep the private journal if exact-owned recovery fails. See the testing guide for prerequisites.
