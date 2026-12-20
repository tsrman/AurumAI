# API reference

AurumAI has two HTTP planes served by the same backend code with different audiences:

| Plane | Port | Audience | Used by |
|---|---|---|---|
| **Business API** | 8000 | Chat app users | `business-ui`, runners, workers |
| **Admin API** | 8001 | Administrators | `admin-ui` |

Both authenticate with Keycloak access tokens (`Authorization: Bearer ...`). Each plane
accepts only its own audience, so a chat token does not open the Admin API. Responses
are mostly wrapped as `{"data": ..., "meta": ...}` (lists add `pagination`), and errors
carry a bounded `code`.

Request and response schemas are not repeated here. With `APP_DEBUG=true` each plane
serves interactive OpenAPI documentation at `/docs` and `/redoc`; it is disabled otherwise,
so for a production deployment read the routers in
`business-backend/src/routers/` or run a development instance.

Paths below are relative to the plane's host. The business routes are mounted under
`/v1`.

## Conventions

- **Rate limits:** per user, 300 ordinary requests and 30 chat streams per minute by
  default; over the limit the API answers 429.
- **Quota:** model calls count against the organization's monthly request and token
  limits; when spent they are refused.
- **Capabilities** gate actions; **grants** gate resources. A missing capability answers
  403; a resource you cannot see answers 404.
- **Service-only** routes (everything under `/v1/internal/*` and
  `/v1/hermes/chat/completions`, the Hermes MCP bridge and the preview checks) are for
  the platform's own services. They accept service credentials or session tokens, not
  browser tokens, and are not a client API.
- Health: `GET /health` (liveness), `GET /ready` (dependencies), `GET /metrics`.

## Business API (port 8000)

### Conversations and chat

| Method and path | Purpose | Needs |
|---|---|---|
| `GET /v1/chat/agent-definitions` | The administrator's agents the user may chat with now: granted, active, on a model the user may use; Hermes-kind agents (`kind: "hermes"`) only where a Hermes turn would be accepted | `chat.send` |
| `GET /v1/chat/agents` | Agents the user may chat with (Hermes only if a Hermes turn would be accepted) | `chat.send` |
| `POST /v1/chat/stream` | Send a message and stream the answer (SSE); a [participant](#sharing) sends with the conversation's own model and agent only, so `workflowId`, `agent`, another `agentDefinitionId`, another model, images and files are 403; `agent: "hermes"` selects Hermes Agent; `agentDefinitionId` runs the turn on an administrator's agent (its model, instructions, skills and knowledge bases; only one of `agent`, `agentDefinitionId` and `workflowId` may be given). A missing, archived or ungranted agent is 404, one whose dependencies the user cannot use is 403. A Hermes-kind agent runs a Hermes turn (files allowed, images refused) on the organization's Hermes model with the agent's instructions; the conversation's workspace belongs to the first Hermes agent that ran in it, another one is 409 | `chat.send` |
| `POST /v1/chat/completions` | Completion route that the conversation runner calls with its session token; also accepts a user token | `chat.send` |
| `POST /v1/chat/{id}/cancel` | Cancel the answer in progress | owner (any turn), [participant](#sharing) (their own) |
| `GET /v1/conversations`, `POST /v1/conversations` | List and create. `?folder=none` lists the conversations outside folders, `?folder={id}` those in one folder (not its subfolders); each conversation carries `folderId` | `chat.send` |
| `PUT /v1/conversations/{id}/folder` | `{folderId}` files the conversation in one of your folders; `null` takes it out. Does not change its activity time | owner |
| `GET /v1/conversation-folders`, `POST` | Your folders with `conversationCount`; create with `{name, parentId?}`. Two levels, 200 folders per user, names of 1-100 characters unique among siblings ignoring case. Refusals carry `error.code`: `folder_name_taken` and `folder_limit` (409), `folder_too_deep` (422), `folder_not_found` (404); a bad name is 400 | signed in; own folders only |
| `PATCH /v1/conversation-folders/{id}`, `DELETE` | Rename or move (`{name?, parentId?}`, `parentId: null` moves to the top); delete with its subfolders, keeping the conversations | owner |
| `GET /v1/conversations/{id}`, `PATCH`, `DELETE` | Read (also a [viewer](#sharing)), rename or update, delete. `PATCH` changes `title`, `system_prompt`, `temperature` and the caller's own `metadata`; other fields (`status` included) and the platform's metadata keys `agent_definition_id`, `hermes_agent_definition_id` and `copied_from` are 400 | owner (read: also viewer) |
| `POST /v1/conversations/{id}/messages` | Append a message | owner |
| `PATCH /v1/conversations/{id}/messages/{turn}/score` | Rate an answer | owner |
| `GET /v1/conversations/{id}/turns/active`, `.../turns/{turn}`, `.../turns/{turn}/events` | Reload and resume a turn; the snapshot names its sender as `actor` (`id`, `name`; the owner for a turn they sent) | anyone who can read the conversation |
| `GET /v1/conversations/{id}/turns/{turn}/sources` | Web sources cited in a turn | anyone who can read the conversation |
| `GET /v1/conversations/{id}/turns/{turn}/tool-details`, `.../tool-details/{call}` | The calls of a turn that have details (Hermes, web and image calls), and one call's request, output start, status and duration (cleaned and cut). Empty and 404 for anyone but the turn's sender | anyone who can read the conversation, answered only for the sender |
| `POST /v1/conversations/{id}/executions` | Run an agent or skill execution | owner |
| `GET /v1/models` | Models the user may use | `chat.send` |

### Sharing

Someone a conversation is shared with, directly or through a group, who has `chat.send`, is
a **viewer** or a **participant**. Both read it with a browser token: a runner or sandbox
session token never reads through a share. They may read the conversation and its messages,
image and file content, turns, sources and questions; they get no system prompt, token
counts, costs, folder or agent binding. A **participant** may also send turns with
`POST /v1/chat/stream`, and cancel and answer the questions of their own turns; the turn
runs as them and is billed to them. Rename, delete, settings, uploads, workflows, previews,
sharing and Hermes Agent conversations stay the owner's. A person or group has one role
in a conversation, and one active turn runs at a time (a second is 409).

| Method and path | Purpose | Needs |
|---|---|---|
| `GET /v1/conversations/{id}/shares`, `PUT`, `DELETE .../shares/{shareId}` | List (each share has `role`); replace the whole set with `{userIds, groupIds}` for viewers and `{participantUserIds, participantGroupIds}` for participants (at most 50 in all); remove one | owner; adding recipients or raising a role needs `conversations.share` |
| `GET /v1/share-recipients?search=` | Up to 20 users and groups of the organization, two characters or more | `conversations.share` |
| `GET /v1/shared-conversations` | Conversations shared with you, by latest activity, with `owner`; `limit`, `cursor` | `chat.send` |
| `POST /v1/conversations/{id}/copy` | Make a private copy, optionally named with `{title}`. Returns the new conversation with `copiedFrom` and, if the source's model is not yours to use, `replacedModel` | owner or viewer, `chat.send` |

`GET /v1/conversations/{id}` adds `access` (`owner`, `viewer` or `participant`), `owner` and, per user
message, `author`; conversation responses carry `shared`, true only for the owner of a
shared conversation. Sharing refusals carry `error.code`: `share_limit`,
`share_with_owner`, `share_role_conflict`, `share_participant_hermes` and `share_search_too_short` (422), `share_not_allowed` (403),
`share_recipient_not_found` and `share_not_found` (404). Copy refusals:
`copy_too_many_messages`, `copy_too_many_files` and `copy_too_large` (422; 2,000
messages, 20 files, 200 MB), `copy_model_unavailable` (409), `copy_source_unavailable`
(404), `copy_storage_failed` (502).

### Team spaces

A space adds one more way to be named in a conversation: a member, directly or through a
group, is a **participant** of the space's conversations if they are a manager or
participant of the space, a **viewer** if they are a viewer; the strongest of the owner, the
shares and the spaces counts. Everyone needs `chat.send` to read. A manager looks after the
space only; they are not the owner of its conversations. A space is invisible to people who
are not in it (404).

| Method and path | Purpose | Needs |
|---|---|---|
| `POST /v1/spaces` | Create `{name}` (1-100 characters); the creator is its manager | `spaces.create` |
| `GET /v1/spaces`, `GET /v1/spaces/{id}` | Your spaces with `role`, `memberCount` and `conversationCount` | `chat.send`, member |
| `PATCH /v1/spaces/{id}`, `DELETE` | Rename; delete (the conversations stay) | manager |
| `GET /v1/spaces/{id}/members` | Members, each person or group with a `role` | member |
| `PUT /v1/spaces/{id}/members` | Replace the whole set with `{managerUserIds, participantUserIds, participantGroupIds, viewerUserIds, viewerGroupIds}` (at most 200) | manager |
| `DELETE /v1/spaces/{id}/members/{memberId}` | Remove one; a member may remove themselves | manager, or the member |
| `GET /v1/spaces/{id}/conversations` | The space's conversations by latest activity, with `owner`, `access`, `shared`; `limit`, `cursor` | member |
| `PUT /v1/conversations/{id}/space` with `{spaceId}`, `DELETE` | Put the conversation in a space, or take it out | owner, who is a manager or participant of the space and has `conversations.share`; taking out: also a manager |

`GET /v1/share-recipients` is open to `conversations.share` or `spaces.create`. Conversation
responses carry `space` (`{id, name}`), shown to the owner and to members of that space only.
Refusals carry `error.code`: `space_not_found` and `space_member_not_found` (404),
`space_manager_only`, `space_not_member` and `space_conversation_not_allowed` (403),
`conversation_in_space` (409), `space_last_manager`, `space_member_limit` and
`space_role_conflict` (422). Changes are audited as `space.create`, `space.rename`,
`space.delete`, `space.members` and, on a conversation, `space.add` and `space.remove`.

### Attachments, images and files

| Method and path | Purpose |
|---|---|
| `POST /v1/conversations/{id}/attachments` | Attach a document for retrieval (202, then indexed) |
| `POST /v1/conversations/{id}/images`, `DELETE .../images/{image}` | Upload and remove a picture for a vision model |
| `GET /v1/conversations/{id}/images/{image}/content` | Download a picture |
| `POST /v1/conversations/{id}/files`, `DELETE .../files/{file}` | Upload and remove a file for Hermes's workspace |
| `GET /v1/conversations/{id}/files/{file}/content` | Download a file Hermes produced or you uploaded (always as an attachment) |

### Knowledge and documents

| Method and path | Purpose | Needs |
|---|---|---|
| `POST /v1/knowledge-bases` | Create | `workspace.knowledge.create` |
| `GET /v1/knowledge-bases`, `GET .../{id}`, `DELETE .../{id}` | List, read, delete | grant / owner |
| `POST /v1/documents`, `POST /v1/documents/upload` | Register or upload a document (202) | `workspace.knowledge.create` |
| `GET /v1/documents`, `GET .../{id}`, `DELETE .../{id}` | List, read, delete | grant |
| `POST /v1/knowledge-bases/{id}/search` | Search a knowledge base | grant |

### Agents, skills and workflows

| Method and path | Purpose | Needs |
|---|---|---|
| `GET /v1/agent-definitions`, `POST /v1/agent-definitions` | List (`includeArchived=true` adds archived agents) and create agents | `workspace.agents.create` to create |
| `GET/PATCH/DELETE /v1/agent-definitions/{id}`, `GET .../{id}/execution` | Read, edit, delete an agent; its execution settings | grant / owner |
| `POST /v1/admin/settings/hermes/model-check` body `{model}` | Whether the model answers with native tool calls (`toolCalls`: true, false, or null when the gateway did not answer); 403 for a model the organization does not grant | organization admin |
| `POST/PATCH /v1/agent-definitions` Hermes-kind fields `hermesEgressMode` (`none`/`packages`/`public`, null follows the organization), `hermesSandboxVariant` (`standard`/`minimal`, null follows the organization; can only lower it), `useOrgHermesModel`, `hermesSkillsScope` (`all`/`selected`); a Hermes agent may also carry `skillIds` and `knowledgeBaseIds` | Lowers, never raises, the organization's internet mode; refused on an ordinary agent (400 on create, 422 on update) | `workspace.agents.create` / write grant |
| `POST/PATCH /v1/agent-definitions` fields `webEnabled`, `imagesEnabled`, `askUserEnabled` | Built-in capabilities of the agent in chat (default true); they narrow, never widen, the platform's switches and the user's rights | `workspace.agents.create` / write grant |
| `POST /v1/agent-definitions/{id}/archive`, `POST .../{id}/unarchive` | Archive or restore an agent (idempotent); an archived agent is hidden from lists, refused for new use and keeps its history | write grant |
| `GET /v1/skills/`, `GET /v1/skills/{id}` | Skills the user may use | grant |
| `GET /v1/workflows`, `GET /v1/workflows/{id}` | Workflows the user may run | grant |
| `GET /v1/workflow-runs/{id}` | A run's state | owner |
| `POST /v1/workflow-runs/{id}/cancel` | Cancel a run (202) | owner |
| `POST /v1/workflow-runs/{id}/nodes/{node}/decision` | Approve or reject a confirmation node | owner |

### Questions

| Method and path | Purpose |
|---|---|
| `GET /v1/conversations/{id}/questions` | Open questions of a conversation |
| `POST /v1/conversations/{id}/questions/{question}/answer` | Answer one |
| `POST /v1/conversations/{id}/turns/{turn}/cancel` | Cancel a turn waiting on a question (the turn's sender, or the owner) |

### User settings and usage

| Method and path | Purpose |
|---|---|
| `GET /v1/settings/me`, `PATCH /v1/settings/me` | Personal settings |
| `GET /v1/usage/me` | Your usage against the organization's limits |
| `GET /v1/hermes/memory`, `DELETE /v1/hermes/memory` | Your Hermes memory |
| `GET /v1/hermes/skill-drafts`, `DELETE /v1/hermes/skill-drafts/{id}` | Skills Hermes wrote for you; withdraw one |
| `POST /v1/conversations/{id}/previews/{preview}/ticket` | Mint the one-time ticket that opens a Hermes preview (needs both Hermes capabilities) |

## Admin API (port 8001)

Every route needs the `org_admin` role unless noted.

| Method and path | Purpose |
|---|---|
| `GET /v1/admin/users` | Users and their roles |
| `GET /v1/admin/groups/`, `POST`, `PATCH /{id}`, `DELETE /{id}` | Groups |
| `GET/POST /v1/admin/groups/{id}/members`, `DELETE .../members/{userId}` | Members of a group; only people added by hand can be removed |
| `GET /v1/admin/authorization/capabilities` and `/subjects` | Capability catalog and subjects |
| `GET/PUT /v1/admin/authorization/capabilities/organization` | Default permissions |
| `GET/PUT /v1/admin/authorization/capabilities/groups/{id}` | A group's capabilities |
| `POST /v1/admin/authorization/preview/users/{id}`, `.../groups/{id}` | Preview effective access |
| `GET/POST /v1/admin/authorization/grants`, `PUT .../grants/reconcile`, `DELETE .../grants/{id}` | Resource grants |
| `GET /v1/admin/analytics/usage` | Usage report |
| `GET /v1/admin/conversation-shares`, `DELETE .../{shareId}` | Who shares with whom, without titles or content; revoke |
| `GET /v1/admin/spaces`, `DELETE .../{id}` | Spaces with creator, member, manager and conversation counts, never titles or content; delete one |
| `GET /v1/admin/spaces/{id}/members`, `DELETE .../members/{memberId}`, `POST .../managers` with `{userId}` | Members; remove one (not the last manager); name a manager, adding the person if needed |
| `GET /v1/admin/models`, `PUT /v1/admin/settings/models` | Model catalog and defaults |
| `GET/POST /v1/admin/llm-providers`, `PATCH/DELETE /v1/admin/llm-providers/{id}`, `POST /v1/admin/llm-providers/{id}/check` | Providers of the organization; the API key is write-only |
| `GET /v1/admin/model-settings`, `PUT /v1/admin/model-settings/{model id}` | A model's display name, parameters, system prompt and hidden flag |
| `GET/PUT /v1/admin/settings/images` | Image models and vision models |
| `GET/PUT /v1/admin/settings/hermes` | Hermes model, egress mode and sandbox variant (`sandboxVariant`: `standard`, `minimal` or null for the default; `sandboxVariants` lists what the operator offers; a variant that is not offered is 422) |
| `GET /v1/admin/hermes/skill-drafts`, `GET .../{id}`, `POST .../{id}/approve`, `POST .../{id}/reject` | Review skills Hermes wrote |
| `GET /v1/skills/`, `POST /v1/skills/`, `PATCH/DELETE /v1/skills/{id}` | Manage skills |
| `POST /v1/skills/discover-mcp-tools`, `POST /v1/skills/code`, `PUT /v1/skills/code/{id}/bundle` | Discover MCP tools; create and replace code skills |
| `POST /v1/admin/workflows/validate`, `GET/POST /v1/admin/workflows`, `GET/PUT/DELETE /v1/admin/workflows/{id}` | Workflow definitions |
| `GET/POST /v1/admin/workflow-templates`, `GET/PUT .../{id}`, `POST .../{id}/instantiate`, `POST .../{id}/archive` | Workflow templates |
| `GET /v1/admin/workflow-runs/{id}` | Run diagnostics |

The Admin API also serves the agent-definition and knowledge-base routes above, so the
admin app can manage them.

## Authentication

Sign in uses OpenID Connect through Keycloak (realm `aurum-ai`). Browser clients are
`business-ui` and `admin-ui`; each issues tokens with its own audience. The runner,
tool workers and Hermes sandboxes use **session tokens** minted by the backend that
carry identity only, have their own audience, and are valid only while their session
or turn is open. Authorization is evaluated live on every request.

For local scripts, a development token can be fetched with the password grant against
the Keycloak token endpoint using the `user` or `admin` fixture accounts. Do not do that
outside development.
