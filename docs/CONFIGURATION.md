# Configuration

Start with tracked `.env.example` and persistent `scripts/bootstrap-dev-env.sh`.
Actual `.env` files, credentials and generated provider configuration are ignored
and excluded from public exports. The root env serves Compose; each Python service
uses its own settings prefix. Do not copy every root variable into a service dotenv.

## API and identity

| Setting | Meaning |
|---|---|
| `APP_SECRET_KEY` | Session signing secret; generate a strong persistent value |
| `APP_DEBUG` | Development/mock/docs behavior; false for configured production |
| `APP_DATABASE_URL` | Scoped runtime database connection |
| `APP_DB_POOL_SIZE`, `APP_DB_MAX_OVERFLOW`, `APP_DB_POOL_TIMEOUT` | Connections one API process keeps (20), may add under load (40), and how many seconds a request waits for one (30). Compose passes root `.env` overrides to both APIs; Helm uses `backend.databasePool` and `backendAdmin.databasePool`. See [database connections](guides/operations.md#database-connections) |
| `POSTGRES_MAX_CONNECTIONS`, `POSTGRES_SHARED_BUFFERS`, `POSTGRES_EFFECTIVE_CACHE_SIZE` | Compose only: PostgreSQL server settings (200, 256MB, 1GB by default); the budget is in [database connections](guides/operations.md#database-connections) |
| `APP_MIGRATION_DATABASE_URL` | Separate privileged migration connection |
| `APP_DATABASE_ROLE_PASSWORD` | Runtime role creation/configuration password |
| `APP_REDIS_URL` | Redis connection, including configured auth |
| `APP_KEYCLOAK_URL`, realm/client/issuer settings | Validated identity origin/audience |
| `APP_JWT_CLOCK_SKEW_SECONDS` | Tolerated Keycloak/API clock difference for token `iat`/`nbf` (default 30); expiry stays exact |
| `PUBLIC_HOST` | Compose browser-visible API/Keycloak/UI host |
| `PUBLIC_BIND_ADDRESS` | Host interface for browser-facing Compose ports; `127.0.0.1` by default |
| `KEYCLOAK_ADMIN_PASSWORD` | Generated `master` realm administrator password, applied on first Keycloak start |
| `PUBLIC_DOMAIN`, `ACME_EMAIL` | Base domain and Let's Encrypt contact for `docker-compose.proxy.yml` |
| `TEMPORAL_UI_BASIC_AUTH_USER`, `TEMPORAL_UI_BASIC_AUTH_PASSWORD` | Proxy basic-auth credentials for Temporal UI |
| `ACME_CA_SERVER` | Optional ACME directory, for example the Let's Encrypt staging endpoint |

The business/admin planes have different Keycloak client audiences. Changing URLs
requires compatible realm redirect origins and CORS, not disabling signature,
issuer/audience or date validation. The proxy overlay sets a fixed Keycloak hostname
(`https://auth.<PUBLIC_DOMAIN>`) and the matching backend issuer; the realm import
reads `AURUMAI_CHAT_ORIGIN`/`AURUMAI_ADMIN_ORIGIN` for the extra client origins. Replace documented development users for
production. The database is `aurum_ai` with `aurum_ai_*` roles; the realm is `aurum-ai`.

Bootstrap-generated passwords are URL-safe. When supplying custom database values,
use valid connection-URI encoding or an explicit connection URL. Persistent storage
credentials must remain consistent with the initialized service; recreating an env
file does not rotate an existing database/MinIO account automatically.

## Gateway and evaluation

`LLM_GATEWAY_URL`/`APP_LLM_GATEWAY_URL` identify the external gateway base without a
final `/v1`. `GATEWAY_API_KEY` is supplied by the operator. TLS verification is on;
corporate CA configuration uses the existing gateway CA/verification settings.
The runner uses the API proxy, not direct provider credentials.

The gateway is optional: without `GATEWAY_API_KEY` the platform starts and works, the
gateway lists no models, and organization administrators add providers in Admin → Models
(any OpenAI-compatible API; keys are stored encrypted with `APP_SECRET_KEY`, so rotating
that secret makes stored provider keys unreadable until they are entered again). A
gateway that needs no key still needs any non-empty `GATEWAY_API_KEY`.

Addresses typed into the GUI are called from the backend, so they are checked at every
use: `https` only, no credentials in the URL, every address the host resolves to must be
public, and redirects are not followed. For a provider on a private network set
`APP_LLM_PROVIDER_ALLOWED_HOSTS` to its comma-separated host names (only listed hosts may
resolve to private addresses); `APP_LLM_PROVIDER_ALLOW_HTTP=true` also permits plain `http`.
A resolver that answers with special-use addresses for public names (a proxy's fake-IP DNS mode answers
from `198.18.0.0/15`) is refused the same way; list the provider's host to use it.

In Admin UI, select a default model under Models. A model marked as requiring
organization access can be selected for configuration; use the grant editor below
to give the organization read access, apply the grants, then save the default.
Selecting a default never grants permission by itself.

The Bifrost wrapper preserves persistent app secrets. OpenRouter requires
`OPENROUTER_API_KEY`; the shipped Bifrost configuration contains only an
environment reference to that key.

`EVALUATOR_ENABLED=true` additionally needs an explicit `EVALUATOR_MODEL`. New
workflows skip evaluator creation when its model is empty. Its replay marker is
permanent; do not remove old workflow markers during a branding/configuration edit.
Real-provider E2E requires `E2E_USE_REAL_LLM=true` and `E2E_LLM_MODEL` explicitly.

`INFINITY_MODEL_WARMUP` (default `false`) controls the timing benchmark the embedding and reranker
services run before they accept requests. On a CPU it took about eleven minutes at every start;
turn it on only to read the throughput figures it logs.

`RAG_API_SEARCH_EMBEDDING_TIMEOUT_SECONDS` (default 10) bounds how long knowledge
search waits for the query embedding. A CPU-only embedding model under memory
pressure can exceed it on the first query after idling, which surfaces as a failed
search; raise it on such hosts.

`RAG_API_REINDEX_DATABASE_URL` is read only by the operator tool `python -m src.reindex` (see the
[RAG architecture](RAG_ARCHITECTURE.md#113-changing-the-embedding-model-or-dimension)): the
connection URL of a `rag_lifecycle` login role. Do not set it on the running `rag-api`.

Cross-encoder reranking of knowledge search is off until `RAG_API_RERANK_URL` is set (for the
Compose service: start the `rerank` profile and use `http://rag-rerank:7997`). `RAG_RERANK_MODEL`
(default `BAAI/bge-reranker-v2-m3`) picks the model for both the service and rag-api;
`RAG_API_RERANK_CANDIDATES` (30, at most the search limit of 50) is how many hits are scored and
`RAG_API_RERANK_TIMEOUT_SECONDS` (10) bounds the request. A reranker that is down or slow never
fails a search: results fall back to the fusion order. See the
[RAG architecture](RAG_ARCHITECTURE.md#81-cross-encoder-reranking).

## Frontend runtime values

Both UIs read `RUNTIME_*` on the server for each request:

- `RUNTIME_API_URL`, including the application `/v1` path.
- `RUNTIME_KEYCLOAK_URL`, `RUNTIME_KEYCLOAK_REALM`, `RUNTIME_KEYCLOAK_CLIENT_ID`.
- `RUNTIME_ADMIN_URL` for chat UI; `RUNTIME_APP_URL` for admin UI.
- `RUNTIME_SOURCE_CODE_URL`, pointing to the actual source of this deployment.

The interface language is chosen per request: an explicit `NEXT_LOCALE` cookie
(`en` or `ru`, set by the language switcher) wins, otherwise the first supported
`Accept-Language` entry, otherwise English. URLs carry no locale prefix.

These are not `NEXT_PUBLIC_*` build inputs. The same image can be deployed behind
other browser-visible hosts with runtime settings. Source URLs are HTTP(S) without
embedded URL credentials; empty/invalid source configuration does not invent a
repository. Both applications ship a local copy of the project LICENSE.

## Runner and workflows

`APP_RUNNER_RUNTIME=docker|kubernetes` and `SKILL_EXECUTOR_RUNTIME` select runtime
at startup. Compose can use a warm pool; Kubernetes uses cold runners and pool size
zero. Docker network/image settings must match the selected deployment. Kubernetes
runner and sandbox namespaces are distinct and require appropriate RBAC, network
policy and RuntimeClass/node PID enforcement.

Workflow ceilings are `APP_WORKFLOW_MAX_NODES=20` and
`APP_WORKFLOW_MAX_PARALLELISM=4`. Diagnostic retention defaults to 30 days and is
independent of data archiving. Conversation/organization/agent temperatures are
nullable overrides resolved server-side; a missing override inherits its configured
parent/default, not a hardcoded model-specific value.

## Questions and web

`USER_QUESTIONS_ENABLED` in Compose supplies server-owned
`APP_USER_QUESTIONS_ENABLED`; the Helm equivalent is `backend.userQuestionsEnabled`.
It is default-off. Disabling new reservations leaves existing question lifecycle
operations available. Backend, runner and UI must be compatible before enabling.

Web additionally needs the overlay/profile, `WEB_TOOLS_SERVICE_SECRET`,
`SEARXNG_SECRET`, `web.access` grants and enforcement acceptance. The backend switch
is separate from deploying the web boundary. `WEB_EGRESS_FORBIDDEN_CIDRS` adds
operator deny ranges to application, guard and Helm policies. Do not weaken the
required ranges or treat an unavailable positive control as a passed deny test.

## Images

`IMAGES_ENABLED=false` (`APP_IMAGES_ENABLED`) is the operator switch for the
`generate_image` and `edit_image` chat tools. A turn offers them only when the
switch is on, the user has the `images.generate` capability (Admin UI → Groups)
and the organization has chosen a model in Admin UI → Models → Images. The
generation and editing models are separate settings; either can stay off.

The backend calls an OpenAI-compatible Images API (`/v1/images/generations` and
`/v1/images/edits`). `IMAGES_API_URL` and `IMAGES_API_KEY` default to the chat
gateway and its key; `IMAGES_TIMEOUT_SECONDS` bounds one provider call. Only inline
`b64_json` results are accepted, never provider URLs, and the bytes must be PNG,
JPEG or WebP. Images are stored in the platform bucket under
`conversation-images/<org>/<conversation>/` and served only to the conversation
owner. Each turn may create at most four images; image-enabled turns list the
conversation's eight newest images to the model so a later turn can edit them.
Conversations with images and files are archived with their bytes (see
[the archive guide](operations/data-archive.md#archive-format-versions)).

Files attached to an answer (CSV, plain text, Markdown, JSON, PDF, XLSX, DOCX, PPTX
and ZIP, at most 20 MiB each) are stored next to the images, under `conversation-images/<org>/<conversation>/files/`. Their type is
recognised from the bytes, never from the name the agent chose; plain text keeps a
code extension such as `.py` or `.html` in its name but stays `text/plain`. They are
served only to the conversation owner and always as a download. In a Hermes conversation
the user can upload such files, and PNG, JPEG or WebP pictures, for Hermes's workspace (`POST
/v1/conversations/<id>/files`, with Hermes enabled and both Hermes capabilities): up
to ten per message, twenty and 200 MiB per conversation, under
`conversation-images/<org>/<conversation>/files/uploads/`; one not yet sent can be
removed. Before each turn tool-worker puts the conversation's sent uploads into the
sandbox's `/workspace/inputs/`, and the turn's text names their paths. Hermes's model
sees a picture through its `vision_analyze` tool only when it is marked as taking
images in Admin UI → Models → Images.

Previews of apps Hermes runs (docs/HERMES_AGENT.md) are off by default:
`APP_HERMES_PREVIEW_ENABLED`, `APP_HERMES_PREVIEW_ORIGIN` (an origin template with
`{preview}`, on a wildcard domain with TLS in production) and
`APP_HERMES_PREVIEW_SERVICE_SECRET` (shared with the preview service) turn them on.
In Compose, set `HERMES_PREVIEW_ENABLED=true`, `HERMES_PREVIEW_ORIGIN` (for example
`http://{preview}.preview.localhost:8095` in development, which browsers resolve to
the machine itself), `HERMES_PREVIEW_SERVICE_SECRET` and
`HERMES_PREVIEW_EXECUTOR_SECRET` (shared by the preview service and
skill-executor's preview stream), and start the `hermes-preview` profile; it listens
on `HERMES_PREVIEW_PORT` (8095). Limits: `HERMES_PREVIEW_MAX_CONNECTIONS` (32 per
preview), `HERMES_PREVIEW_IDLE_SECONDS` (300), `HERMES_PREVIEW_RECHECK_SECONDS` (30)
for open WebSocket connections.

The same switch also enables image attachments. In Admin UI → Models → Images an
administrator marks the chat models that accept image input; the chat composer
offers PNG, JPEG and WebP attachments only while such a model is selected, and the
backend rejects images sent to any other model. A message carries at most four
images of at most `IMAGES_UPLOAD_MAX_BYTES` (10 MB) each; uploads need only
`chat.send`. The runner forwards image ids, never bytes: the chat completions proxy
inlines the four newest images of the request as base64 `image_url` parts, and
replaces older images, or all of them when the selected model is not marked, with a
short text note. Attached images also appear in the image list a later turn can edit. Removing an
attachment before sending deletes it; an upload left unsent (for example when the tab
closes) stays with the conversation, unused. Its bytes are included when the
conversation is archived. Conversations with images remain live if the data worker
lacks the separate platform-bucket credentials described under
[Identity and data lifecycle](#identity-and-data-lifecycle).
Workflows use images too. Their node agents get `generate_image` and `edit_image`
under the same switch, capability and organization models (supervisors never do);
a node can edit an image an earlier node created, and the images of the nodes the
final answer is built from are shown under it. Image calls of a workflow are
billed to its run, phase and node, and the per-turn limit of four images is shared
by all of its nodes. Attached images go to the supervisor and to every node; a
workflow accepts them whatever the composer model is, and each agent receives them
only if its own model is marked as accepting images. Because every agent call sends
them again, attachments cost more in a workflow than in a chat turn.

Image tools share the organization's monthly quota with chat. Each Images API attempt
reserves one request before the call (an exhausted quota fails the tool with
`image_quota_exceeded`, which the model is told about), is counted once the provider
answers, and adds the tokens the provider reports in its `usage` block to the token
quota; an attempt the provider never answered (a timeout, a refusal, an outage) gives
its reservation back. A provider that reports no usage leaves the call counted as a
request without token data. Usage events record the call as `image_generate` or
`image_edit`, and Admin UI → Analytics shows the number of images per model and per
user next to requests and tokens. Image tokens of attachments sent to vision models are
part of the chat completion's own prompt tokens.

## Hermes Agent

This section is the reference for Hermes Agent's settings. For setup and daily use
see [the Hermes guide](guides/hermes-agent.md); for the reasoning, see
[the design](HERMES_AGENT.md).

`APP_HERMES_ENABLED=false` is the operator switch; while it is off, the Hermes routes
answer 404. Users also need the `agents.hermes` capability (Admin UI → Groups), which
provisioning never grants. Compose passes the switch only with the
`docker-compose.hermes.yml` overlay, from `HERMES_ENABLED` in `.env`; the Helm chart
passes it with `hermes.enabled`.

- `POST /v1/hermes/chat/completions` is an OpenAI-compatible completion route with
  native tools: `tools`, `tool_choice`, assistant `tool_calls`, `tool` messages and
  inline `data:image/png|jpeg|webp;base64` images (never remote image URLs). The
  gateway's chunks, tool call deltas included, are streamed unchanged. The
  configured `LLM_GATEWAY_URL` must therefore forward native tools; the runner's own
  route does not need that. Model grants, the vision model list and the monthly quota
  apply as on the runner route, and requests count against the user's ordinary rate
  limit. `APP_HERMES_MAX_TOOLS` (128) and `APP_HERMES_MAX_MESSAGES` (1000) bound one
  request.
- The route accepts only a Hermes session token, and only while its session is open,
  unexpired and bound to an active turn. A runner manages the session of its own
  conversation through internal routes: `POST /v1/internal/hermes/sessions` opens it
  (or rotates the token of the open one, so earlier tokens stop working) and returns
  a token; `PUT .../sessions/{id}/turn` binds it to the conversation's active turn
  and to the registered execution acting in it (`executionId`, whose phase and node
  must match), with the turn's workflow run, phase and node when the turn runs a
  workflow;
  `DELETE .../sessions/{id}/turn` unbinds it and `POST .../sessions/{id}/close` closes
  it. Opening and binding need the Hermes capabilities, unbinding and closing never
  do. Completions are billed to the bound turn's workflow correlation, never to
  anything in the request. A token holds identity only and has its own audience that
  no other route accepts; a session and its tokens end after
  `APP_HERMES_SESSION_MAX_LIFETIME_SECONDS` (86400) even if nothing closes them. A
  session left open without a turn for `APP_HERMES_SESSION_IDLE_CLOSE_SECONDS` (2700,
  at least 900) is closed by the backend, which revokes its tokens.
- **Chat.** `POST /v1/chat/stream` with `"agent": "hermes"` (instead of a workflow)
  runs the turn on Hermes Agent, on the organization's Hermes model: an organization
  administrator sets it with `PUT /v1/admin/settings/hermes` (`{"model": ...}`, a
  model the organization grants; `null` turns Hermes off for it). The request needs
  `APP_HERMES_ENABLED` (404 otherwise), both Hermes capabilities (403) and the model
  (409); `imageIds` are refused with 422, because pictures reach Hermes as uploaded
  files (see [Images](#images)). The runner hands the turn to the conversation's
  `HermesSessionWorkflow` on tool-worker's queue (runner settings `HERMES_TASK_QUEUE`,
  `HERMES_TURN_DEADLINE_SECONDS` 7200 and `HERMES_IDLE_SECONDS` 1800), so tool-worker
  needs `TOOL_WORKER_SKILL_EXECUTOR_URL`. `GET /v1/internal/hermes/sessions/current`
  returns the conversation's open session without rotating its token.
  `GET /v1/chat/agents` lists Hermes only when such a turn would be accepted (the
  switch, both capabilities, and a model the user may use); the composer offers it from
  there, and the Models page of the Admin UI sets the model and the egress mode.
  tool-worker publishes the turn's progress to the conversation's event channel
  through `TOOL_WORKER_REDIS_URL`: tool cards by tool kind only, and a keepalive every
  `TOOL_WORKER_HERMES_KEEPALIVE_SECONDS` (30, below `APP_EVENT_SUBSCRIBE_TIMEOUT`)
  that the chat stream drops. With `APP_USER_QUESTIONS_ENABLED`, Hermes's questions
  (its `clarify` tool) become the turn's question cards under the same limits;
  without it they are answered `skip`. Hermes's memory is kept per user in the
  platform (`hermes_memories`), written into the sandbox before each turn and read
  back after it; users see and clear it in their settings. Skills Hermes writes
  beyond its bundled ones are read after each turn as drafts per user
  (`hermes_skill_drafts`, bundles in the `S3_BUCKET` under `skills/{org}/`);
  organization administrators review every file on the Skills page of the Admin
  UI, and an approved draft becomes an ordinary code skill. The code skills a user
  may read are hydrated into the sandbox before each turn, read-only, from the
  bundles skill-executor fetches with its `S3_*` credentials (read access to
  `skills/`).
- `POST /v1/hermes/mcp` is the platform tools' MCP endpoint (Streamable HTTP without
  a session: one JSON answer per POST, no server stream). It offers
  `knowledge_search` (only the files attached to the conversation), `web_search` and
  `web_read` while `APP_WEB_ENABLED` is on, and `generate_image` and `edit_image`
  while `APP_IMAGES_ENABLED` is on, and `list_skills` and `run_skill` for the MCP and
  tool skills granted to the user (code skills are not offered). Hermes lists them
  once when its sandbox starts,
  so the listing needs only an open session on the token's version, also between
  turns; a call needs the bound turn too, and the live capabilities, grants, per-turn
  budgets and quota of the ordinary web and image tools. A call is an operation of
  the bound execution, so a repeated request returns the stored result. A call the
  bridge denies or cannot complete is a tool error with a bounded code
  (`hermes_turn_inactive`, `web_limit`, `image_quota_exceeded`, ...), not an HTTP
  error, which Hermes counts towards pausing the server. Requests count against the
  user's ordinary rate limit (`APP_RATE_LIMIT_PER_MINUTE`, shared with the UI and the
  completions); over it they get HTTP 429, and after three failed calls in a row
  Hermes pauses the bridge's tools for 60 s. Requests are journaled like others.
- A skill run is a `HermesSkillCallWorkflow` on tool-worker's queue
  (`APP_HERMES_SKILL_TASK_QUEUE`, `tools`), which runs `execute_skill` as the runner's
  skill calls do, so tool-worker must be running. The bridge waits
  `APP_HERMES_SKILL_TIMEOUT_SECONDS` (240) for it; a repeated request attaches to the
  same run. Skill runs have no per-turn budget beyond the rate limit.
- `attach_file` gives the user a file Hermes made in its workspace. The bridge
  reserves a `file_attach` operation (at most ten per turn) and starts a
  `HermesFileAttachWorkflow` on the same queue: tool-worker reads the file through
  skill-executor and posts the bytes to the backend, which recognises them and stores
  a picture as a conversation image and anything else as a conversation file. The
  bridge waits `APP_HERMES_FILE_TIMEOUT_SECONDS` (120); a call that gives up fails its
  operation, so a late upload is refused.

### Hermes sandbox egress

`docker-compose.hermes.yml` (profile `hermes`) adds `hermes-egress`, the only way
out of a Hermes sandbox. Each sandbox runs on a network of its own, a `/28` carved from
`HERMES_SANDBOX_POOL` (default `172.31.0.0/16`): an internal network without NAT or
external DNS where the egress guard is the only platform member, so sandboxes cannot
reach one another. The backend never joins it.

- **Platform path.** `hermes-egress:8080` forwards exactly
  `POST /v1/hermes/chat/completions` and `POST /v1/hermes/mcp`, one request per
  connection with a `Content-Length` body.
- **Internet.** `hermes-egress:3128` is a `CONNECT`-only proxy. A sandbox sets
  `HTTPS_PROXY=http://hermes:<session token>@hermes-egress:3128`. For each tunnel
  the proxy asks the backend (`POST /v1/internal/hermes/egress/authorize`,
  authenticated with `HERMES_EGRESS_SERVICE_SECRET`) whether the session is open and
  bound to an active turn, and which mode applies. It re-checks open tunnels every
  `HERMES_EGRESS_RECHECK_SECONDS` (30) and closes those no longer allowed, and also
  those it could not re-check three times in a row (backend unavailable).

  | Mode | Reachable |
  |---|---|
  | `none` | nothing |
  | `packages` | `HERMES_EGRESS_PACKAGE_HOSTS` on 443, and the TLS server name must match |
  | `public` | any public host on 80 or 443; needs the user's `web.access` |

  `HERMES_EGRESS_MAX_MODE` (default `packages`) caps the backend, the proxy and the
  guard's public ports at once. Organizations choose within it through
  `GET`/`PUT /v1/admin/settings/hermes` (`egressMode`, default `packages`); the
  Admin UI control comes with the Hermes chat agent.
- **What stays closed.** Private, loopback, link-local and platform ranges and
  `WEB_EGRESS_FORBIDDEN_CIDRS` are refused after resolution, and the tunnel connects
  to the checked address. An exact `host:port` in
  `HERMES_EGRESS_INTERNAL_PACKAGE_HOSTS` is the only private exception, meant for an
  internal package mirror.
- **Limits.** `HERMES_EGRESS_MAX_CONNECTIONS` (16 per session),
  `HERMES_EGRESS_MAX_BYTES_PER_TURN` (2 GiB) and `HERMES_EGRESS_IDLE_TIMEOUT_SECONDS`
  (300). Counters are kept in memory by each hermes-egress replica and reset when
  it restarts.
- **Journal.** Every decision and closed tunnel is a JSON line in the hermes-egress
  log: session, turn, host, port, mode, outcome and bytes, never credentials or
  traffic. The backend's rate limit and audit journal skip the per-connection check.

On Kubernetes the chart deploys hermes-egress as a Deployment and Service in its own
namespace and runs the proxy without nftables: NetworkPolicies are the packet filter
(see [Hermes on Kubernetes](#hermes-on-kubernetes)).

### Hermes sandboxes

With the overlay, skill-executor runs Hermes sandboxes on the Docker runtime (Docker 28
or newer, for isolated-gateway internal networks; the Kubernetes runtime is described
below). Each sandbox gets its
own `/28` network from `HERMES_SANDBOX_POOL` (default `172.31.0.0/16`, the guard's
sandbox CIDR), a workspace volume and the `aurum-ai-hermes-sandbox` image, built
with `docker compose -f docker-compose.yml -f docker-compose.hermes.yml --profile
build build hermes-sandbox`. skill-executor settings (`SKILL_EXECUTOR_` prefix):

| Setting | Default |
|---|---|
| `HERMES_ENABLED` | `false` (the overlay passes `HERMES_ENABLED`) |
| `HERMES_CPUS`, `HERMES_MEMORY_BYTES`, `HERMES_PIDS_LIMIT`, `HERMES_TMP_MB` | 2, 2 GiB, 512, 256 |
| `HERMES_IDLE_TTL_SECONDS`, `HERMES_MAX_LIFETIME_SECONDS` | 1800, 86400 |
| `HERMES_START_TIMEOUT_SECONDS` | 60 |
| `HERMES_SANDBOX_MINIMAL_IMAGE` | empty; names the minimal sandbox image beside the standard one, so administrators can choose per organization, agent and user (backend: `APP_HERMES_SANDBOX_VARIANTS`, set by the overlay and the chart from this and the profile) |
| `HERMES_SANDBOX_IMAGE`, `HERMES_SANDBOX_PROFILE` | `aurum-ai-hermes-sandbox:latest`, `standard`; `aurum-ai-hermes-sandbox-minimal:latest` with `minimal` runs the image without Python, Node.js or a browser (`hermes-sandbox/README.md`; the profile is what Hermes is told it holds) |
| `HERMES_SNAPSHOT_ENABLED` | `true` (needs `S3_ENDPOINT`) |
| `HERMES_SNAPSHOT_MAX_BYTES`, `HERMES_SNAPSHOT_MAX_ENTRIES` | 1 GiB, 200000 |
| `HERMES_SNAPSHOT_RETENTION_SECONDS`, `HERMES_SNAPSHOT_KEEP` | 604800 (7 days), 2 |
| `HERMES_SNAPSHOT_RETRY_SECONDS`, `HERMES_SNAPSHOT_TIMEOUT_SECONDS` | 300, 900 |
| `HERMES_SNAPSHOT_DIR` | the system temporary directory (needs twice the snapshot bound) |
| `HERMES_MAX_RUNNING`, `HERMES_MAX_RUNNING_PER_ORG` | 16, 4 |
| `HERMES_WORKSPACE_MODE` | `volume` (or `tmpfs`) |
| `HERMES_WORKSPACE_MAX_BYTES`, `HERMES_DISK_CHECK_INTERVAL_SECONDS` | 1 GiB, 60 |

### Hermes on Kubernetes

With `SKILL_EXECUTOR_RUNTIME=kubernetes` and `hermes.enabled=true` in the Helm values,
a sandbox is one Pod in the Hermes namespace instead of a container, a network and a
volume. The chart sets these skill-executor settings from `hermes.sandbox.*`; the
Docker-only ones (`HERMES_SUBNET_POOL`, `HERMES_PIDS_LIMIT`, `HERMES_GUARD_CONTAINER`)
do not apply.

| Setting (`SKILL_EXECUTOR_` prefix) | Default |
|---|---|
| `HERMES_NAMESPACE`, `HERMES_GUARD_SERVICE` | `aurum-ai-hermes`, `hermes-egress` |
| `HERMES_CPU_REQUEST`, `HERMES_MEMORY_REQUEST` | `250m`, `512Mi` (limits are `HERMES_CPUS` and `HERMES_MEMORY_BYTES`) |
| `HERMES_RUNTIME_CLASS` | empty (a RuntimeClass whose nodes set a PID limit) |
| `HERMES_POD_START_TIMEOUT_SECONDS` | 300 (scheduling and the image pull) |
| `HERMES_EXEC_TIMEOUT_SECONDS` | 60 (a command run in a Pod) |
| `HERMES_WORKSPACE_BACKSTOP_FACTOR` | 1.5 (the volume's hard limit, as a multiple of the soft one) |

Differences from Docker: a Pod cannot be stopped and kept, so an idle sandbox is
snapshotted from its running Pod and the Pod deleted; a sandbox whose snapshot fails
stays running but takes no work until the snapshot is retried, and is never resumed
with its old token. The workspace is an `emptyDir` (memory-backed with
`HERMES_WORKSPACE_MODE=tmpfs`); its soft limit is measured with `du` in each Pod and
the kubelet evicts a Pod that reaches the hard backstop. Run one skill-executor replica:
it tracks sandboxes in memory and re-adopts live Pods from their labels after a restart.
The Role the chart grants covers Pods, `pods/exec` and the guard Service in the Hermes
namespace only.

If a node is lost, the node controller marks its Pods not Ready (about a minute) and the
next `create` for such a session starts it anew on a live node from its last snapshot;
work since that snapshot is lost. A cold pull of the sandbox image took under a minute
from a local registry; with a slower registry raise `HERMES_POD_START_TIMEOUT_SECONDS`.

A restarted skill-executor re-adopts live and stopped sandboxes from their Docker
labels and reconnects a recreated guard. A sandbox past its idle or absolute
lifetime is stopped, its workspace is snapshotted, and then it is removed; the
session's next create restores the latest snapshot (or `snapshot_sha256`) into a
new sandbox. Snapshots go to the `S3_BUCKET` under
`hermes-sessions/{org}/{conversation}/{sha256}.tar` with a `latest.json` pointer,
and leave out the generated config, the proxy URL, relay state, logs, memory and
skills. If a snapshot cannot be stored, the sandbox stays stopped with its volume,
is retried every `HERMES_SNAPSHOT_RETRY_SECONDS`, can be resumed by the next create,
and is removed only after the retention. Objects older than the retention are
deleted hourly. skill-executor needs Get, Put, Delete and List on `hermes-sessions/*`
besides reading skill bundles; Compose still gives it the MinIO root account, so
scoping is the operator's. While snapshots are on, creating a new sandbox needs the
store: if `latest.json` cannot be read, creation fails with
`hermes_snapshot_store_failed` (503) instead of starting without the snapshot.

Capacity: running sandboxes are capped operator-wide and per organization; stopped
ones do not count. When a create (or a resume) reaches a cap, the least recently
used idle sandbox is retired as at its idle TTL; idle means no open stream from
skill-executor and no run its relay reports as queued or running. With none
idle, creation fails with `hermes_capacity_exhausted` (503).

Workspace size, by `HERMES_WORKSPACE_MODE`:

- `volume` (default): a Docker volume with a soft limit. Every
  `HERMES_DISK_CHECK_INTERVAL_SECONDS` skill-executor reads Docker's volume usage;
  a sandbox over `HERMES_WORKSPACE_MAX_BYTES` has its active runs stopped and gets
  no new ones (`hermes_workspace_full`, 507) until it is back under. Between
  checks the host disk is not protected. Docker computes that usage by walking
  every local volume on the daemon, not only Hermes ones (about 0.9 s for 89
  volumes on a development host), so keep the interval well above that.
- `tmpfs`: a tmpfs volume of that size, enforced by the kernel. It is charged to
  the container's memory, so the memory limit is raised by the same amount, and
  it is lost when the container stops: a sandbox whose snapshot fails is paused
  instead (still holding its memory), cannot be resumed, and its next create
  replaces it from a snapshot once one is stored. Any restart of the container
  (Hermes exiting, Docker or the host restarting) loses a tmpfs workspace; such a
  workspace is removed without a snapshot, and the session continues from its
  latest one.

Keep `HERMES_WORKSPACE_MAX_BYTES` at or below `HERMES_SNAPSHOT_MAX_BYTES`. The
soft limit can still be overshot between checks: a workspace over the snapshot
bound when its sandbox is retired is removed without a snapshot, and the next
create restores the last snapshot that fit.

## Identity and data lifecycle

Groups synchronized from Keycloak are managed in Keycloak. Admin UI disables local
deletion for these groups, and the API rejects it: deleting only the local copy
would allow synchronization to recreate it with a new identity. Groups created
locally and not yet synchronized can still be deleted in Admin UI.
Group membership has two sources. The Keycloak `groups` claim is applied at every
sign-in: a group created locally with the same name as a Keycloak group picks up its
members, and these memberships are read-only in Admin UI. Administrators can also
add people to any group by hand (Members tab, **Add people**); those memberships
stay until removed there and sign-in never adds or removes them. A person named by
the claim and also added by hand keeps the manual membership.

`APP_IDENTITY_SYNC_ENABLED=false` is the default. Install/verify the signed complete-
groups mapper on both clients, apply migrations and start the maintenance worker/
egress guard before enabling. `APP_IDENTITY_SYNC_WAIT_SECONDS` defaults to 10;
changed identity admission is bounded during worker outages.

New archive jobs are default-off. `APP_ARCHIVE_RETENTION_DAYS=180` and
`APP_ARCHIVE_SWEEP_INTERVAL_SECONDS=86400` control eligibility and sweep timing;
`APP_ARCHIVE_BATCH_SIZE` bounds a batch. Use separate lifecycle database accounts,
archive S3 credentials and private RAG service secret/endpoint. Normal API/RAG
accounts must not receive lifecycle/schema-owner rights or archive bucket access.

Conversations with images or agent files are archived only when the data worker has
`APP_ARCHIVE_IMAGES_S3_ENDPOINT`, `APP_ARCHIVE_IMAGES_S3_ACCESS_KEY` and
`APP_ARCHIVE_IMAGES_S3_SECRET_KEY` (bucket `APP_ARCHIVE_IMAGES_S3_BUCKET`, default
`aurum-ai-business`): separate credentials for the platform bucket, scoped to the
`conversation-images/*` prefix with Get, Put and Delete. Without them such
conversations stay live with the blocked reason `image_archive_not_configured`.

Observer terminal receipts and partition maintenance continue independently of
new-archive enablement. See [the archive runbook](operations/data-archive.md) for
roles, bounds, dry-run/apply, export and exact recovery.

## Observability and secrets

Langfuse is operator-configured. Capture of full prompts/documents is a deliberate
privacy decision; disabling telemetry is separate from full-content capture.
Generate root/auth/encryption secrets for the local services and restrict their
ports. Never publish a complete env dump or browser trace containing tokens.

Helm secret ownership/CIDRs and all deployment-specific prerequisites are described
in [the chart guide](../charts/aurum-ai/README.md). No source release can supply
an operator's real cloud accounts, private certificates or production credentials.

Backend automatically reads only `business-backend/.env`, relative to the service source. A root `.env` belongs to Docker Compose and is not implicitly loaded by API imports or harness commands. An explicit `Settings(_env_file=...)` still validates unknown settings strictly.

Bootstrap accepts single-line dotenv assignments, including whitespace, optional `export`, quoted keys/values and inline comments. It preserves configured values byte-for-byte, detects duplicate required keys after normalization, and fills quoted empty values. Unsupported or multiline quoted syntax fails before replacing the file; review those configurations manually. The parser uses the existing Bash/OpenSSL/awk prerequisites and never executes env content.
