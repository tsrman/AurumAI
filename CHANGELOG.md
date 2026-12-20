# Changelog

## v0.4.0 (2026-12-20)

LLM providers are now added in the Admin GUI, and the gateway in `.env` is optional. Upgrading
changes nothing for an installation with a gateway: its models keep their ids, and migration
`20261220_llm_providers` only adds two tables.

### Added

- **LLM providers and model settings in the Admin GUI.** Administrators add OpenAI-compatible
  providers (base URL and API key) under Models → Providers, as in Open WebUI's Connections.
  The gateway from `.env` stays as the default provider and is now optional: without
  `GATEWAY_API_KEY` the platform starts and works with the providers added in the GUI. A
  provider's models are named `prefix/model-id` and are granted like any other. Per model,
  an administrator sets a display name, default parameters and a system prompt, and can hide
  a model of any provider, the gateway's included. Keys are stored encrypted and never
  returned; addresses are checked at every use (public addresses only, `https`), with
  `APP_LLM_PROVIDER_ALLOWED_HOSTS` and `APP_LLM_PROVIDER_ALLOW_HTTP` for private networks.
  Migration `20261220_llm_providers` adds the tables.

## v0.3.0 (2026-12-19)

Who gets which Hermes sandbox is now decided per organization, agent and user: where the operator
offers both the standard and the minimal sandbox, the new `hermes.sandbox.standard` capability gates
the standard one. Upgrading gives the capability to everyone who holds `agents.hermes`, so nothing
changes until an administrator withdraws it.

### Added

- **Which Hermes sandbox people get.** Where the operator offers both the standard sandbox and the
  minimal one (`HERMES_SANDBOX_MINIMAL_IMAGE`, or `hermes.sandbox.minimalImage` in the chart), an
  organization chooses between "standard where the user may have it" and "minimal for everyone"
  (Models → Hermes Agent → Sandbox), a Hermes agent may lower that to the minimal one, and the new
  `hermes.sandbox.standard` capability gates the standard sandbox: people without it get the minimal
  one. The choice is read at every turn: a withdrawn capability retires the running sandbox with a
  snapshot and the next turn starts the other variant from it. The capability is given to everyone
  who holds `agents.hermes` when you upgrade (migration `20261219_sandbox_variant`), and with one
  sandbox on offer, as before, nothing changes. A variant that is not offered is refused, never widened.
  Not verified: a real model or Kubernetes with both images.

## v0.2.0 (2026-12-19)

The Hermes sandbox runs `hsr`, the Rust rewrite of Hermes Agent, by default and in the published image,
and a second image runs it with no Python, Node.js or browser.

### Changed

- **The Hermes sandbox runs `hsr` by default.** The `hermes-sandbox` image, including the published one, is built around [hsr](https://github.com/tsrman/hermes-rs) 0.7.46, the Rust rewrite of Hermes Agent, instead of Hermes Agent 0.22.5 (`HERMES_RUNTIME=hsr` in the `Dockerfile`, `HERMES_SANDBOX_RUNTIME=hsr` in the compose file and `.env.example`). The platform, the relay and the cards are the same. To upgrade:
  - A `.env` copied from an earlier `.env.example` has `HERMES_SANDBOX_RUNTIME=hermes` and keeps building Hermes Agent until you change or remove that line. Hermes Agent is no longer published: build it with `HERMES_SANDBOX_RUNTIME=hermes` (see `hermes-sandbox/README.md`).
  - The first start of an existing workspace migrates its session database (`state.db`, schema 32) with `hsr sessions migrate`; the original stays as `state.db.v32` and counts toward the workspace size. Hermes Agent 0.22.5 read a migrated database in a test of switching back, not on long-lived workspaces.
  - Not verified with `hsr`: `arm64`, long conversations through the UI, other models, `npm` through the egress proxy and Kubernetes (see the sandbox README). The chat card of a command shows its result summary and time with `hsr`; with Hermes Agent it says the result was not reported.
- The `hsr` sandbox image pins `hsr` 0.7.46 (was 0.7.36): upstream v1.0 security and gateway changes, a guard against merging, releasing or pushing to `main` from unattended turns, OCR helpers in `execute_code`, and a refusal of `pip install` inside `execute_code`'s embedded Python (the agent's terminal is not affected). The sandbox acceptance passes with it; the chat card check of 0.7.36 and the real-model checks of 0.7.31 were not repeated.

### Added

- A Rust twin of the sandbox relay (`hermes-sandbox/relay`, `hermes-relay`), a static binary that does what `hermes_relay.py` does without an interpreter. The relay's tests now run against both implementations.
- **A Hermes sandbox with no Python, Node.js or browser.** `hermes-sandbox/Dockerfile.minimal` builds `aurum-ai-hermes-sandbox-minimal` (also published): `hsr` compiled with its embedded RustPython and the Rust relay on a Debian base that holds only a shell, `curl` and `git`. Choose it with `HERMES_SANDBOX_IMAGE=aurum-ai-hermes-sandbox-minimal:latest` and `HERMES_SANDBOX_PROFILE=minimal` (Helm: `hermes.sandbox.image.repository` and `hermes.sandbox.profile`), which also tells Hermes what the image holds. The agent keeps spreadsheets, documents, PDFs and OCR through `execute_code`'s embedded interpreter and the `hermes_tools` helpers, and loses pandas, matplotlib, `pip`, `npm`, Chromium and web app previews; many of Hermes's bundled skills need them. It is a smaller image, not an OS-level guarantee: the agent keeps a shell and `curl`. Building it needs a Rust toolchain image and crates.io (see `docs/AIR_GAPPED.md`).
- The session database migration of `start.sh` moved into the relay (`hermes-relay migrate-state`); behavior is unchanged.

## v0.1.1 (2026-12-09)

Expandable tool and skill cards: a card of a skill, a tool, a web or image call or a Hermes Agent
call opens to show what was asked and what happened, for the person who sent the turn.

### Added

- **Open a tool or skill card to see what happened in it.** The card of a skill or tool opens
  to show its request, the commands of a code skill and its result. A Hermes Agent card
  opens, for the person who sent the turn only, to show the command or request as Hermes
  summarises it and whether it succeeded (Hermes 0.22.5 reports no output or duration), and so
  do the cards of a web search, a page read and an image generation or edit, which show the
  query, the address or the prompt (never the page or the picture). While an answer is written,
  a code skill's card also shows the start of what each command printed;
  credentials are removed and long text is cut, and
  nobody else who reads the conversation (viewers, participants, space members, administrators)
  sees more than the kind of tool. The details are kept apart from the public event channel and
  the saved message, removed with the turn and not archived. API:
  `GET /v1/conversations/{id}/turns/{turn}/tool-details[/{call}]`.

### Changed

- The experimental `hsr` sandbox image pins `hsr` 0.7.36 (was 0.7.35): its run events carry a preview of each call, its duration and its error flag, so the card of a call opens with its command and time. The sandbox acceptance passes with it.

### Fixed

- The details of the calls of a long Hermes Agent run are kept for the whole run: the token that
  writes them is replaced every 15 minutes (it expired after 30, so the cards of a run longer than
  that did not open).
- A secret in a variable whose name ends in `KEY`, `TOKEN` or the like (`OPENAI_API_KEY=sk-...`) is masked once in the details of a call; the mask no longer keeps a stray `]`.

## v0.1.0 (2026-12-09)

Team spaces: people and groups keep conversations together, each with a role, and
administrators look after the spaces without reading them. This completes the collaboration
work of v0.0.13 and v0.0.14.

### Added

- **Team spaces.** A space holds conversations that its members, people and groups with a
  role each (manager, participant, viewer), read and write as if the owner had shared them
  with each. A conversation is put into a space with **Add to space** in its menu, which
  warns that every member reads the whole history, and taken out again by its owner or a
  manager. A space manager manages members only and is not the owner of the conversations.
  The permission rule of shared conversations holds for a space's members too, and roles from
  shares and spaces add up (the strongest wins). The new section **Spaces** of the chat app
  lists them with their conversations and members; the conversation header shows its space.
  Creating a space needs the new capability `spaces.create`, which new organizations and
  `provision_org --apply` grant and existing ones do not otherwise get. In the Admin app,
  **People → Team spaces** lists spaces with creator and sizes (never titles or content),
  removes members, names a manager for a space that has none and deletes a space. API:
  `/v1/spaces...`, `PUT/DELETE /v1/conversations/{id}/space`, `/v1/admin/spaces...`;
  conversations carry `space`.

### Changed

- The experimental `hsr` sandbox image pins `hsr` 0.7.35 (was 0.7.31): a per-read HTTP timeout with a configurable `model.timeout`, and live tool-call progress while streaming. The sandbox acceptance passes with it; the real-model checks of 0.7.31 were not repeated.

### Documentation

- The user and admin guides, the API and security references, the architecture notes and the
  design describe team spaces. The screenshots of the chat, Users, Groups and Knowledge bases
  pages show the new **Spaces** and **Team spaces** entries, and the guides gain screenshots of
  the Spaces page, a space, **Add to space** and the Admin app's Team spaces. The analytics
  and Models screenshots, and the ones taken with Hermes Agent and real answers, are unchanged
  and do not show the new entries.

### Fixed

- The PostgreSQL image and CI's database service use `pgvector/pgvector:pg16-bookworm`. The floating `pg16` tag moved to Debian 13, where the pinned `pg_partman` build does not exist, so the image no longer built; staying on Debian 12 also keeps the collation of existing data volumes.

## v0.0.14 (2026-12-06)

Participants: people and groups can write in a shared conversation, each message answered
with its sender's own access.

### Added

- **Participants in shared conversations.** A conversation can be shared with the role
  `participant` (`participantUserIds` and `participantGroupIds` of the shares request, and a
  role beside each recipient in the **Share** dialog). Participants write in it: each message
  runs as its sender, on the model and agent the owner chose, with the sender's own access and
  quota, and is billed to them. They answer the questions of and stop their own messages;
  the owner may stop any. The conversation's settings, uploads, workflows, sharing and
  Hermes Agent stay the owner's. Everyone who has the conversation open sees whose message
  is being answered and follows it live (the owner's chat checks a shared conversation for
  new turns every five seconds); a message sent while another is being answered, or one the
  conversation cannot answer, is refused with the reason. A turn whose participant has lost
  access cannot store its answer, so the next message closes it. The turn snapshot gains
  `actor`, and the administrators' list of shared conversations a role column.

### Changed

- **A shared conversation uses only what all its readers can read.** While anyone else can
  read a conversation, a turn in it, the owner's own included, may use an agent, skill or
  MCP tool, knowledge base or workflow only if the owner and every recipient have access to
  it. An agent that needs more is refused there; this affects conversations already shared
  in v0.0.13. Files attached to the conversation, the model, and web and image permissions
  are not affected. Administrators among the readers restrict nothing of their organization.
- Removing a user who only wrote messages in someone else's conversation no longer fails: the
  messages stay, without their author. A user with recorded model usage still cannot be
  removed. A migration adjusts two guards of the messages table. Restoring an archive whose
  sender or author has been removed since blanks that person, as removing them does, instead
  of refusing; the rest of the archive is still checked.

### Removed

- `tokenCount` and `costUsd` are gone from conversation responses of the API, and `tokensIn`,
  `tokensOut`, `costUsd` and `latencyMs` from their messages: nothing recorded them, so they
  were always zero or empty (#276, #285). Clients that read these fields must stop.

### Fixed

- The chat and settings pages no longer ask for the available agents before sign-in is ready,
  which the backend refused with 401 (#278).

### Upgrade

- Three database migrations run on start, and archives are written in format 5. Archives
  written by earlier releases still restore; earlier releases cannot restore format 5
  archives, so keep this in mind before going back.
- Conversations already shared are limited as described above from the first turn after the
  upgrade.

## v0.0.13 (2026-12-05)

Sharing conversations for reading, and private copies of them.

### Added

- Sharing conversations. An owner can let users and groups of the organization read a
  conversation, including later messages. History has a **Shared with me** tab; a reader sees
  the conversation read-only, kept up to date, and can continue in a private copy with the
  messages, images and files. The Admin app lists shares and revokes them without showing
  titles or content. New capability `conversations.share`; new API routes under
  `/v1/conversations/{id}/shares`, `/v1/conversations/{id}/copy`, `/v1/shared-conversations`,
  `/v1/share-recipients` and `/v1/admin/conversation-shares`. Conversation responses gain
  `shared`, and reading one conversation also returns `access`, `owner` and message authors.

### Changed

- Archiving accepts a copy that nothing has run for yet, which has history without a workflow
  execution; all other such history stays blocked.
- `copied_from` joins the metadata keys only the platform writes.

### Fixed

- Conversation responses report how many messages the conversation holds. History showed zero
  under every conversation (#275).

### Upgrade notes

- The upgrade runs a database migration that adds the `conversation_shares` table.
- New organizations get `conversations.share`. Existing ones do not: grant it in the Admin app,
  or through `provision_org` preview and apply, which also re-applies the other provisioning
  defaults.
- A downgrade of the migration fails while the capability is granted; remove the grants first.

## v0.0.12 (2026-12-05)

Conversation folders, a conversation API that keeps the platform's own fields to the platform,
`./stop.sh`, and `hsr` 0.7.31 in the experimental sandbox image.

### Added

- Conversation folders. A user can group their own conversations into folders, two levels deep, by
  dragging them or with **Move to folder**; History shows each conversation's folder and filters by it.
  Filed conversations leave the sidebar's recent list, and deleting a folder keeps its conversations.
  Folders are private to their owner and need no new capability. New API routes under
  `/v1/conversation-folders`, `PUT /v1/conversations/{id}/folder` and a `folder` list filter;
  conversation responses gain `folderId`, and requests without the new parameters behave as before.
  The upgrade runs a database migration that adds two tables. An archived conversation keeps its
  folder and returns to it when restored, if the folder still exists.
- `./stop.sh` stops a Compose installation together with its conversation runners, which
  `docker compose down` leaves running with their network. It refuses while a question may be
  waiting for a user's answer, or when runners exist and the database cannot tell, unless `--force`
  is given. Hermes sandboxes are not removed, and
  runners still survive an upgrade until they are reaped (refs
  [#269](https://github.com/tsrman/AurumAI/issues/269)).

### Changed

- The experimental `hsr` sandbox image pins `hsr` 0.7.31, which reuses the summary of compacted
  history instead of summarizing it again on every turn
  ([tsrman/hermes-rs#36](https://github.com/tsrman/hermes-rs/issues/36)). The default Hermes Agent
  image is unchanged.

### Fixed

- The conversation API no longer lets an owner change what the platform keeps about a conversation.
  Replacing `metadata` used to drop or rebind the Hermes agent that owns the conversation's workspace,
  moving the workspace off that agent's limits, and `status` accepted any value, including `deleted`
  without cancelling the active turn. `PATCH /v1/conversations/{id}` now refuses `status` and other
  unknown fields, and neither create nor update accepts the platform's metadata keys (400).

## v0.0.11 (2026-12-04)

The embedding services report healthy only when they can serve, an experimental `hsr` Hermes sandbox image, and dependency updates.

### Added

- Experimental: the Hermes sandbox image can be built around [hsr](https://github.com/tsrman/hermes-rs),
  a Rust rewrite of Hermes Agent (`HERMES_SANDBOX_RUNTIME=hsr`). Hermes Agent stays the default and the
  only published image. `hsr` migrates the database of an existing workspace and keeps the original.
  The image pins `hsr` 0.7.30, checked with one real model; long conversations through the UI, proxied
  `npm` and `arm64` are not verified.

### Fixed

- The embedding service (`reranker`, and `rag-rerank`) has a healthcheck: it is healthy only once the
  model answers, so `up --wait` no longer returns while search and indexing cannot work yet.
- Infinity's start-up warm-up is off (`INFINITY_MODEL_WARMUP`): the timing benchmark kept the service
  unavailable for about eleven minutes on every start on a CPU. A restart with a cached model now
  becomes healthy in under a minute.
- The quickstart and deployment guide state the real disk need of knowledge search (about 40 GB more)
  and what happens on its first start.

### Changed

- `gunicorn` 27 in `business-backend` and `rag-api`: among other stricter HTTP parsing, a request whose
  `Transfer-Encoding` does not end with `chunked` is now answered with 400.
- `web-tools` reads PDFs with `pypdf` 7.2.0, which brings upstream security fixes. Its confined parser now
  imports all of `pypdf` before it gives up file access, since the new version loads modules while parsing.
- Other dependency updates: `fastapi`, `redis`, `temporalio`, `httpx` 0.29, `sse-starlette` and
  `pydantic` in the Python services; `docling` 2.154 and `langchain` in the RAG worker; `next` 16.4.6,
  `next-intl` 4.16 and other packages in both UIs; Alpine 3.24.4 in the egress images.

## v0.0.10 (2026-11-29)

A fresh installation works again: object storage moves to the maintained MinIO community fork, because upstream images can no longer be pulled. Plus two fixes and dependency updates.

### Changed

- **Object storage is now the MinIO community fork SILO** (`pgsty/silo` RELEASE.2026-11-12, pinned by
  digest) in the Compose stack and the test fixtures: `minio/minio` images can no longer be pulled, so
  a fresh installation could not start. Same service name, S3 API, `MINIO_*` variables, data volume and
  `mc` client; the server binary is `silo`. Back up the data volume before upgrading an existing
  installation: the upgrade of an old volume has not been tested here (see the
  [operations guide](docs/guides/operations.md#object-storage-the-minio-community-fork)).
- The Hermes skill read-back no longer counts Hermes's own oversized bundled skills as "skipped": nine of the 58 it ships exceed the 96 KiB or 32-file bounds, which made every turn report `skipped: 9`. A bundled skill the agent changed, and any other skill the relay cannot read, are still counted.
- Contextual retrieval is now off in the base Compose stack, which has no gateway the RAG worker can
  call, and on with `docker-compose.llm-gateway.yml` (`RAG_CONTEXTUAL_RETRIEVAL_ENABLED`; choose the
  model with `RAG_CONTEXTUAL_MODEL`). Before, every document in the base stack was reported as
  "indexed without context" although the feature had never been set up; the notice now points at a
  real problem.
- Dependency updates: docling 2.148 and langchain in the RAG worker, pydantic and boto3, react-query,
  Playwright and jsdom 31 in the web apps and tests, and the MCP fetch test image.

## v0.0.9 (2026-11-15)

Knowledge search grows up: optional reranking, visible indexing quality, a rebuild tool for vectors and chunks that inherit their knowledge base's grants; plus Hermes fixes and dependency updates (gunicorn 26, websockets 17, uvicorn 0.54).

### Changed

- Knowledge-search chunks no longer carry a copy of an access list. Access is, and was, decided by
  the live grants of the knowledge base (a revoked grant stops the next search); the stored
  `acl_json` was never read and could only have gone stale, so new chunks store an empty list and
  the unused filter is removed. Existing chunks and archives are unaffected, and no re-indexing is
  needed.

### Added

- **`python -m src.reindex`, an operator tool to rebuild knowledge-base vectors** after changing the
  embedding model, its dimension, the chunking or the parser. It resets each document and starts a
  fresh indexing run through the same fenced, receipted protocol as an upload, reuses the cached
  parse, is safe to repeat with the same `--run-id`, never forces a document that has an open run,
  an unsettled Milvus operation or an archiving knowledge base, and can recreate the collection
  when the dimension changed (`--recreate-collection --yes`). It needs a `rag_lifecycle` login in
  `RAG_API_REINDEX_DATABASE_URL`.
- **Optional cross-encoder reranking for knowledge search.** Set `RAG_API_RERANK_URL` (Compose:
  start the new `rerank` profile, service `rag-rerank`, and use `http://rag-rerank:7997`) and the
  hybrid results are re-ordered by a reranker model (default `BAAI/bge-reranker-v2-m3`) before the
  best ones are returned. Hits that share a parent window are sent once. Off by default; if the
  reranker is down or slow, search falls back to the fusion order. Search now also returns at most
  the requested number of results (it could return up to twice as many).
- A knowledge-base document now records how it differs from the ideal: chunks indexed without their
  contextual-retrieval context (`uncontextualized_chunks`) and chunks dropped at the per-document cap
  (`truncated_chunks`). Both are logged by the worker, returned by the document API and shown on the
  document in the chat app. Migration `0007` of the RAG database adds the columns (instant, with a
  default of zero for existing documents); upgrade `rag-api` and `rag-worker` together.

### Fixed

- The Hermes Agent `knowledge_search` tool now tells the model that it can search the knowledge bases
  named in the agent's instructions by `knowledgeBaseId`, not only the conversation's attachments.
- Hermes agents with selected skills now hydrate only their selected, currently accessible code
  skills. Hydration requires the live bound session and checks the agent's current grant and archive state.
- An agent with its own Hermes model can be selected and run when the organization's default model
  is unset or unavailable to the user; access to the agent's actual model is still required.
- Both API planes receive database pool settings in Compose and Helm, including zero overflow and
  independent Helm overrides for the business and admin APIs.
- Concurrent quota reservations with the same request ID count once; conflicting attribution is
  rejected without leaking another tenant's event or raising a database uniqueness error.

### Reliability

- Usage transactions preserve PostgreSQL's configured commit durability instead of switching
  `synchronous_commit` off. Atomic counter updates and short aggregate lock scopes are retained.
- Mutating HTTP requests wait for their audit write before returning the response. Audit storage
  errors remain logged without changing the outcome of a business mutation that may already have
  committed; detached audit tasks are no longer used.

## v0.0.8 (2026-11-08)

A database pass for many simultaneous users (two migrations, `20261110` and `20261111`) and the keycloak-js, TypeScript and MCP SDK major upgrades.

### Performance

- **Reading a conversation's messages no longer probes every month.** `messages` is partitioned
  by month and a conversation-scoped query carried no hint about which months, so each read touched
  every partition ever created: planning alone took 8 ms at 46 partitions and grows with every month.
  The history read now starts at the conversation's creation (a message is never older than its
  conversation) and joins its rows by the whole primary key: 0.2 ms to plan and 0.07 ms to run in the
  same test.
- **Deleting a conversation no longer scans five tables.** `interaction_turns`,
  `conversation_executions`, `hermes_sessions`, `archive_jobs` and `file_metadata` had no index for
  the lookup the delete makes (migration `20261111_cascade_lookup_indexes`). The same migration drops
  six single-column `org_id` indexes that another index on the table already covered
  (`interaction_turns`, `conversation_executions`, `hermes_sessions`, `tool_operations`,
  `conversations`, `audit_logs`), which lowers the cost of every write to them. Index builds block
  writes to their table; upgrade a large installation in a quiet period.
- **The audit row is written after the response.** A mutating request used to wait for a second pooled
  connection, an `INSERT` and a commit before the client got anything, including before a chat stream
  started. The write now runs in the background, at most 200 at a time (beyond that the request waits
  for its own write; no row is dropped), and is finished at shutdown.
- **The Compose PostgreSQL starts with room for the stack.** `max_connections=200`,
  `shared_buffers=256MB`, `effective_cache_size=1GB` (PostgreSQL's defaults are 100 and 128MB), set with
  `POSTGRES_MAX_CONNECTIONS`, `POSTGRES_SHARED_BUFFERS` and `POSTGRES_EFFECTIVE_CACHE_SIZE`. Recreate the
  `postgres` container to apply them.
- **An organization's requests no longer queue on one row for long.** Every model request of an
  organization updates the same monthly counter row, and the row stayed locked while the transaction
  made several more round trips and then waited for the disk flush. The counter is now touched last,
  by one statement that both checks the limits and counts the request (the limit stays exact), and
  quota transactions do not wait for the flush. Measured on one organization with 24 parallel
  connections: 158 → 685 requests per second, against about 1 000 for 24 separate organizations. The
  one trade-off: if PostgreSQL itself crashes, the usage counts of the last fraction of a second
  (about half a second) can be lost; the data is not corrupted.
- **An open chat no longer holds a database connection.** The turn event stream
  (`GET /v1/conversations/{id}/turns/{id}/events`) kept the request's session, and so a pooled
  connection "idle in transaction", for as long as the stream was open, up to two minutes. One
  stream per active chat exhausted the 60-connection pool of a process. The stream now ends the
  request's transaction before it starts and reads each later snapshot with a short-lived session.
- **The connection pool is configurable.** `APP_DB_POOL_SIZE`, `APP_DB_MAX_OVERFLOW` and
  `APP_DB_POOL_TIMEOUT` (defaults unchanged: 20, 40 and 30 seconds); the operations guide now has the
  connection budget and how to see who holds connections.
- **The conversation list no longer reads every conversation.** The sidebar's query (one person's
  conversations, newest activity first) had no index starting with `(org_id, user_id)`, so it scanned
  every partition: 34 ms with 300 000 conversations and growing with them. The new index
  `ix_conversations_user_activity` (migration `20261110_conversation_list_index`) answers it in
  0.4 ms regardless of the table's size. Creating an index on a partitioned table blocks writes to
  `conversations` while it builds; upgrade a large installation in a quiet period.
- **Signing in is lighter for groups.** Every authenticated request rewrote `groups.last_synced_at` for
  each of the person's groups, so every member of a group queued on the same row. The timestamp is now
  refreshed at most every 15 minutes, and a request that changes nothing no longer commits or re-reads
  the user.

### Changed

- **keycloak-js 26 and TypeScript 6** in the Admin and chat apps (TypeScript 6 also in the repository
  scripts). Sign-in was verified against Keycloak 26.7. ESLint stays on 9 until `eslint-config-next`
  supports 10; Dependabot ignores it.
- **MCP SDK 2** in the backend and the tool worker. Tool discovery reads the SDK's renamed
  `input_schema`, tool-call results keep their `isError` and `structuredContent` keys, and the Hermes
  bridge endpoint now pins the MCP protocol revisions it implements instead of reading them from the SDK.

## v0.0.7 (2026-11-07)

Group membership editing in the Admin UI, operator runbooks, documentation publishing by CI and a pass over the dependencies.

### Added

- **Group membership can be edited in the Admin UI.** The Members tab of a group lists who
  is in it and where each membership comes from, and administrators can add people to any
  group by hand and remove them again. Sign-in synchronization with the Keycloak `groups`
  claim now touches only the memberships it created: people added by hand stay (the new
  `user_groups.source` column, migration `20261109_group_member_source`), and memberships
  from Keycloak remain managed in Keycloak. New endpoints:
  `GET/POST /v1/admin/groups/{id}/members` and `DELETE /v1/admin/groups/{id}/members/{userId}`.

### Changed

- **Dependencies moved to their current majors.** Node 24 LTS in the UI images and CI;
  redis-py 8, mypy 2, uvicorn 0.54, structlog 26, sse-starlette 3, aioboto3 15, pyarrow 26
  and pytest-cov 7 in the Python services; vitest 5, jsdom 30, jest-dom 7, mermaid 12,
  lucide-react 1 and tailwind-merge 3 (the release for Tailwind 4) in the frontends. The
  unused `zod` and `opensearch-py` dependencies are removed. pymilvus stays at 2.6.17: the
  mutation transport is audited against that exact SDK and refuses any other version.
  Dependabot is told to leave pymilvus, `node` and `@types/node` majors to us.

### Documentation

- **Operator runbooks.** Four new pages under `docs/operations/`: secrets and credentials
  (an inventory, which are applied only once, how each is rotated), backup and recovery (a
  dump and restore of all databases and roles, rehearsed on a second server), network
  enforcement (what is enforced where and how to verify it after a change) and changing
  models and providers. `CONFIGURATION.md` no longer names a shared Hermes sandbox network
  that does not exist: each sandbox has a `/28` of its own.
- **The documentation site is published by CI.** `scripts/build-docs-site.py` builds the pages of
  `docs/` (the same template as the published site, the current section marked in the navigation
  bar) and `.github/workflows/publish-docs.yml` publishes them to https://tsrman.github.io/aurumai/
  when a `vX.Y.Z` tag is pushed. It needs the repository secret `DOCS_SITE_TOKEN`; see
  [docs/RELEASE.md](docs/RELEASE.md#documentation-site).

### Upgrade notes

- One database migration since v0.0.6: `20261109_group_member_source` (adds `user_groups.source`, existing
  rows become `identity`). It runs with the backend entrypoint.
- Rebuild the images: the UI images moved to Node 24 and all Python services have new dependencies.
- Publishing the documentation site on a tag needs the repository secret `DOCS_SITE_TOKEN`.

## v0.0.6 (2026-11-07)

A fix for the chat app's sign-in page and a pass over the documentation's screenshots.

### Fixed

- The sign-in page showed the app's sidebar with the built-in demo agents, a dead "New chat" and a
  spinning history to a visitor who had not signed in. The sidebar now appears only for a signed-in
  user. (#180)

### Documentation

- The guides' screenshots are retaken on the current stack: the sign-in page, the comparison example
  (it had been taken while the answer was still streaming, so its table showed as raw text), the
  Hermes preview card and the running prototype. (#179, #180)
- The Hermes Agent guide's troubleshooting table names a cause of failing Hermes turns: the egress
  guard resolves the backend's address once, when it starts, so after the backend is recreated
  `hermes-egress-guard` and `hermes-egress` must be restarted. (#179)

### Upgrade notes

- No database migration since v0.0.5. Only business-ui changed; the other services are unchanged.

## v0.0.5 (2026-11-05)

Agents of the administrator become first-class in chat: chosen in the sidebar, created in a wizard, archived
instead of deleted, with Hermes agents that carry their own model, skills, knowledge bases and internet mode.

### User interface

- **Settings page in the design system.** The member settings page (`/settings`) and its Hermes
  memory and skills sections now use the shared cards, toggles and buttons instead of bare browser
  controls. The guide's screenshots were retaken on the current stack (real agents in the sidebar,
  the redesigned settings page).

### Agents

- **Hermes agents in workflows follow their settings.** A workflow node keeps its agent's own model
  and question switch (a question it may not ask is answered "skip"). The wizard can check that a
  chosen model answers with native tool calls (`POST /v1/admin/settings/hermes/model-check`).
- **Configurable Hermes agents.** A Hermes agent can use a model of its own, lower the internet
  mode of its workspace, take only selected skills, carry knowledge bases (searched by id with
  `knowledge_search`) and switch web search, images and questions off. The MCP bridge, the egress
  guard and the model route resolve the agent of each session live and fail closed when it is
  archived or gone. The wizard in the admin UI sets all of it; workflow templates carry the settings.
- **Archiving agents.** An agent that a workflow or a run ever referred to cannot be deleted, so it
  can now be archived: hidden from lists and pickers, refused for new use (`/execution`, workflows,
  runs), history intact, and restorable. `POST /v1/agent-definitions/{id}/archive` and `/unarchive`;
  `GET /v1/agent-definitions?includeArchived=true`. The admin UI has archive and restore actions and
  a **Show archived** switch.
- **Clear reasons instead of a bare 409.** Deleting or archiving an agent is refused with a coded
  reason (`agent_in_use`, `agent_has_history`, `agent_in_active_run`) naming the workflows involved, and
  the UI says why. A name held by an archived agent is reported as such.
- **Configurable agents and a creation wizard.** Each agent has three switches for its built-in
  capabilities in chat: web search and reading pages, image generation and editing, and questions
  to the user (`webEnabled`, `imagesEnabled`, `askUserEnabled`, all on by default, so existing
  agents keep working). They narrow what the platform's switches and the user's rights already
  allow, never widen it. The admin UI creates and edits agents in a step-by-step wizard (type,
  basics, instructions, tools and knowledge, capabilities, review).
- **Hermes Agents of the administrator in chat.** A Hermes-kind agent is chosen in chat like any
  other: its instructions follow the platform's own rules about the sandbox (files in
  `/workspace/inputs`, results in `/workspace/outputs`, attached with `attach_file`), and it runs on
  the organization's Hermes model. The conversation's workspace belongs to the first Hermes agent that
  ran in it. The platform's sandbox rules now name the outputs folder. Roll out business-backend,
  conversation-runner, tool-worker and skill-executor together; an older skill-executor refuses the
  agent's instructions field.
- **Agents in chat.** The sidebar and the agent picker list the agents an administrator created
  and granted, in place of the built-in demo agents, and a chat turn can run on one:
  `agentDefinitionId` in `POST /v1/chat/stream`, `GET /v1/chat/agent-definitions`. The turn takes
  the agent's model, instructions, skills and knowledge bases (web, image and question tools as the agent allows), the
  agent stays chosen for the conversation, and access, archiving and dependencies are checked on
  every turn. The conversation runner scopes the prompt and tools of an agent turn.

### Fixed

- A streaming answer no longer appears above its prompt when both messages have the same
  millisecond timestamp; the chat timeline preserves their insertion order.
- Deleting an agent that only past runs referred to ended in a 500 from the foreign key; it is now a
  409 that points to archiving.
- A failed Hermes sandbox Pod creation no longer deletes an existing Pod with the same name.
  Kubernetes cleanup checks the release, session, organization and conversation ownership and
  uses UID preconditions for graceful and forced deletion, preserving replacement Pods.

### Upgrade notes

- Three migrations extend `agent_definitions`: `20261106_agent_archive` (`archived_at`, `archived_by`),
  `20261107_agent_capabilities` (`web_enabled`, `images_enabled`, `ask_user_enabled`, default true) and
  `20261108_hermes_agent_settings` (`hermes_egress_mode`, `use_org_hermes_model`, `hermes_skills_scope`;
  it also drops the check that kept Hermes agents free of tools and knowledge bases). Existing agents
  keep working: every new column has a default that preserves today's behaviour.
- Roll out business-backend, conversation-runner, tool-worker and skill-executor together with
  business-ui and admin-ui: an agent turn signals the runner a new `agent` field, a Hermes agent's
  instructions need a skill-executor that accepts them, and the wizard needs the new admin API fields.
  An older runner ignores the agent, and an older skill-executor refuses the instructions field.
- A Hermes agent with its own model is offered only to users who may use that model.

## v0.0.4 (2026-11-01)

### Hermes Agent on Kubernetes

The Helm chart deploys Hermes Agent (`hermes.enabled`, default off); skill-executor runs the
sandboxes as Pods (`KubernetesHermesSandboxes`), sharing the lifecycle with the Docker runtime.

- **Boundary.** A restricted namespace, the `hermes-egress` guard (the proxy, without nftables:
  NetworkPolicy is the packet filter) and default-deny NetworkPolicies in which a sandbox reaches
  only the guard, with no DNS of its own. Egress modes `none`, `packages` and `public` bound by
  `hermes.egress.maxMode`. An internal package mirror is allowed by `cidr` or by namespace and Pod
  labels (`hermes.egress.internalDestinations`), never by a Service address.
- **Runtime.** One Pod per session; files, snapshots and the preview byte pipe go through
  `pods/exec`; an idle sandbox is snapshotted from its running Pod and removed, and a restart of
  skill-executor adopts live Pods by label. Capacity and workspace limits (a soft limit, and the
  kubelet's eviction as a backstop), and a RuntimeClass for a node PID limit.
- **Lost nodes.** The next `create` for a sandbox whose node was lost starts the session anew from
  its last snapshot, a Pod stuck Terminating is deleted by force, and `create` waits for a
  terminating Pod of the same name.
- **Previews.** `hermes.preview` deploys the preview service with a wildcard Ingress rule.
- **Acceptance.** `smoke-test-hermes-k8s.sh` (the boundary and the runtime on k3d, also on Calico with
  `HERMES_K8S_CNI=calico`), `smoke-test-hermes-k8s-egress.sh` (the egress modes against the real
  internet), `smoke-test-hermes-k8s-nodes.sh` (three nodes: a cold pull, eviction, a PID limit, a lost
  node) and `K8S_TEST_ACCEPTANCE=hermes ./smoke-test-k8s.sh` (Hermes on the whole platform over the
  Compose data plane: files in and out, the MCP bridge, memory, skill drafts, snapshot and restore,
  previews over TLS through the Ingress, and one turn on a real model).

### Fixed

- The chart rendered the image upload limit as `1.048576e+07`, which the backend could not parse, so a
  release with the default values did not start on Kubernetes.
- The preview service answered a WebSocket handshake without `Connection: Upgrade`, which browsers
  and proxies refuse, so WebSockets of a previewed app did not open.
- A flaky preview stream test in skill-executor.

### Documentation

The documentation gains an [index by audience](docs/README.md), user, administrator,
Hermes Agent, deployment and operations guides, an API reference and a security
model, and covers Hermes on Kubernetes. Stale Hermes and archive statements in the
existing documents are corrected. It is published at https://tsrman.github.io/aurumai/.

## Initial public source preparation

The first AurumAI source snapshot includes the existing chat/admin platform,
Temporal conversation runners, tools/sandboxes, RAG, durable workflows/questions,
web boundary and optional data lifecycle features.

Public preparation adds AGPL-3.0-only project licensing, attribution, AurumAI
branding, runtime source/license information, persistent development bootstrap,
generic provider configuration, English documentation/comments and source-release
validation. A new public Git history contains the reviewed source snapshot only.

Both user interfaces are localized in English and Russian with next-intl, with
browser-language negotiation and a persistent language switcher.

Rate limiting now counts chat streams and ordinary API requests as separate
per-user budgets, and the default ordinary limit is 300 requests per minute.
Keycloak token validation tolerates a configurable clock skew for issue and
not-before times (`APP_JWT_CLOCK_SKEW_SECONDS`, default 30) while expiry stays exact.
The admin grant editor no longer lets a background refetch discard unsaved edits,
and completed workflow progress cards survive the chat history refresh that
follows a finished turn.

Knowledge search's query-embedding timeout is configurable
(`RAG_API_SEARCH_EMBEDDING_TIMEOUT_SECONDS`, default 10). Workflow cancel/decision
and conversation-start failures that return 503 now log their cause.

The Admin UI is redesigned around the chat app's shell: a collapsible sidebar
with Users (users and groups), Agents, Skills and tools, Workflows, Knowledge
bases, Models and Analytics. Its layout and interactions follow Open WebUI's admin
panel: searchable tables with row actions, a group dialog with General,
Permissions and Members tabs, default permissions as their own entry, and access
configured from each resource's "Access" action instead of a separate page.
Agents can now be listed, edited and deleted, not only created. `/admin/access`
and `/agents/constructor` redirect to their new places. The admin API adds a
`memberCount` to groups and a `groupId` filter to `GET /v1/admin/users`.

Chat can create and edit images through an OpenAI-compatible Images API with the
built-in `generate_image` and `edit_image` tools. Organizations choose separate
generation and editing models in Admin UI (Models → Images); users need the new
`images.generate` capability, and the operator switch `IMAGES_ENABLED` is off by
default. Results are validated PNG/JPEG/WebP bytes stored per conversation and shown
under the answer. Editing works on images created earlier in the same conversation.

People can attach PNG, JPEG and WebP images to a chat message when the selected
model is one the organization marked in Admin UI (Models → Images) as accepting
images. The backend inlines them for the model at request time, keeps them in the
conversation history after a reload, and lists them as sources for `edit_image`.

Image generation and editing now count against the organization's monthly quota:
each Images API call is one request, plus the tokens the provider reports, and an
exhausted quota stops the tool with `image_quota_exceeded`. Usage events record the
kind of call, and Admin UI analytics shows images per model and per user.

Conversations with images can now be archived: the operator-only archive copies
each image's bytes into the archive bucket, verifies them, removes the platform copy
before purging the rows and puts the bytes back on restore. The data worker needs
separate platform-bucket credentials scoped to `conversation-images/*`
(`APP_ARCHIVE_IMAGES_S3_*`); without them such conversations stay live. The archive
format is now versioned (version 2 adds image counts and conversation images), which
also restores verification and restore of archives created before image support:
adding `interaction_turns.image_count` to the version-1 catalogue had made their
parts unreadable.

Workflows now work with images: node agents can create and edit images (a later
node can edit an earlier node's picture), the images appear under the workflow's
final answer, image calls are billed to the run and node, and attached images reach
the supervisor and every node for agents whose model accepts images.

A chat message sent while the conversation was just starting a child workflow (for
example a workflow run's orchestrator) could fail as "runner unavailable": the
execution check saw the child start before Temporal recorded it. The chat stream
now waits briefly for that start to settle and still blocks if it does not.

A workflow agent that called a built-in tool it was not offered, or passed
malformed arguments to one, no longer hangs: the failure used to be retried by
Temporal indefinitely. The agent now receives `unknown_tool` or
`invalid_arguments` as the tool result and can answer without it.

A workflow run cancelled from the chat no longer loses its `user_cancelled`
reason when the orchestrator later confirms the cancellation: repeating a run's
current status without a code keeps the recorded one.

`./smoke-test-archive-images.sh` adds an end-to-end acceptance for archiving
conversation images: on the disposable lifecycle project the real data-worker
archives and restores an old conversation with generated, edited and uploaded
images, with the image account limited by the documented MinIO policy, checked by
new independent `prepare-`/`check-data-lifecycle-images.py` helpers.

The first Hermes Agent phases (docs/HERMES_AGENT.md) add the backend side of a
future Hermes sandbox. `POST /v1/hermes/chat/completions` accepts OpenAI `tools`,
assistant `tool_calls`, `tool` messages and inline images, and streams the gateway's
chunks, tool call deltas included, unchanged, with the same capability, model grant,
vision and quota checks as the runner route. It accepts only a Hermes session token.
Sessions are records (`hermes_sessions`, one open per conversation) that a runner
opens, binds to the active turn with the turn's workflow run, phase and node, unbinds
and closes through `/v1/internal/hermes/sessions`. A token works only while its
session is open, unexpired (`APP_HERMES_SESSION_MAX_LIFETIME_SECONDS`, one day) and
on the same token version, so reopening or closing revokes earlier tokens, and calls
are billed to the bound workflow correlation. An open session keeps its conversation
out of the archive; the purge removes session rows. Opening and binding need the new
`agents.hermes` capability and the default-off `APP_HERMES_ENABLED` switch; nothing
calls these routes yet.

`docker-compose.hermes.yml` adds hermes-egress, the only way out of a future Hermes
sandbox: the completion path and a `CONNECT` proxy with three internet modes
(`none`, `packages` for the listed package indexes, `public` with `web.access`). The
operator caps the mode with `HERMES_EGRESS_MAX_MODE`, organizations choose within it
through `/v1/admin/settings/hermes`, and the proxy checks every tunnel with the
backend and closes open ones once the session, turn or mode no longer allows them.
The web-egress image gains a `hermes` guard mode; its web modes generate the same
rules as before. `./smoke-test-hermes-egress.sh` accepts it at runtime. The
`web.access` capability now also covers Hermes's public internet.

skill-executor can run long-lived Hermes Agent sandboxes on Docker from the new
`hermes-sandbox` image (Hermes 0.19.0 from PyPI, pinned by hash). Each sandbox has
no capabilities, a read-only root filesystem, a workspace volume and its own
internal network in isolated gateway mode, joined only by hermes-egress, so
sandboxes cannot reach each other or the host. The session token stays in the
workspace, never in container metadata; skill-executor talks to Hermes through
`docker exec`, re-adopts sandboxes after a restart and reaps idle or expired ones.
The Hermes completion route now also answers unstreamed requests with one JSON
completion, as Hermes's auxiliary calls need. `./smoke-test-hermes-sandbox.sh`
accepts it end to end.

A `publish images` workflow builds the service images on `v*` tags (or manual
dispatch) and pushes them to GitHub Container Registry under the chart's image
names.

Browser-facing Compose ports now bind to `PUBLIC_BIND_ADDRESS` (loopback by
default), the Keycloak `master` administrator password is generated by the
bootstrap script, and `docker-compose.proxy.yml` publishes the stack through
Traefik with Let's Encrypt TLS. Python dependencies with published advisories were
upgraded (PyJWT, pyarrow, pypdf, docling, urllib3, multidict, accelerate, pytest).

Evaluation now requires an explicit model for new child starts. A permanent
`evaluator-explicit-model-v1` Temporal marker preserves the legacy replay path.
Workflow patch markers, task queues and migration revisions are retained. Technical
identifiers use `aurum-ai`/`aurum_ai` (realm, database and roles, chart, labels,
buckets).

Public-source release/tag dates and verification results are recorded only after
the corresponding artifact has actually been built and approved. The private
repository's development/incident history is not imported into this changelog.
