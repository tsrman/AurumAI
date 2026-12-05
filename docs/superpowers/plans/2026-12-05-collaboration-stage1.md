# Collaboration, stage 1: view and copy — implementation plan

Design: [collaboration design](../specs/2026-12-05-collaboration-design.md). Status: tasks 1–5
implemented; tasks 6–8 are written.

**Goal:** an owner shares a conversation with users and groups of the organization; they read
it live and may continue in a private copy. Only the owner writes.

## Constraints found in the code

| Fact | Consequence for the plan |
|---|---|
| `groups` has no `UNIQUE (org_id, id)` | The migration adds it, so a group share cannot cross organizations |
| `authorization_audit_events` has no CHECK on `resource_type` | Reused with `resource_type='conversation'` |
| A capability needs the enum, catalog entry, `CAPABILITY_VALUES_SQL` and the CHECKs on `organization_capabilities` and `group_capabilities` | One migration in the pattern of `2026_10_25_hermes_capability.py` |
| `DEFAULT_ORGANIZATION_CAPABILITIES` is only `chat.send` | Adding `conversations.share` reaches new organizations; existing ones get nothing from the migration |
| Owner filters sit in `_get_owned_conversation`, `conversation_files.py`, `conversation_images.py`, `InteractionService._turn_snapshot` and `list_questions`, `web_tools_service.list_sources` | Each read path must go through one resolver; write paths are not touched |
| `GET /v1/conversations/{id}` also accepts runner session tokens | A session token never resolves through a share |
| The turn event stream reloads its snapshot with the caller on hints and on a periodic reconcile | A revoked viewer's stream ends on the next reload; needs a test, no new mechanism |
| Messages are ordered by each turn's earliest `created_at`, then by turn id | A copy needs its own strictly increasing timestamps per turn |
| Image and file rows have unique storage keys; generated rows reference tool operations; the archive accepts fixed key shapes | A copy duplicates the bytes under new `uploads/` keys and inserts `origin='uploaded'` rows |
| The folder membership key carries the owner | A viewer cannot file a shared conversation; needs only a test |
| The development realm has `admin`, `user`, `admin2`, `user2` in one organization | Browser tests need no new fixture users |

## Pull requests

1. **Backend sharing and reading:** tasks 1–4.
2. **Backend copy:** task 5.
3. **Interfaces and documentation:** tasks 6–8.

Release after the third. Each task is test-first; router tests install
`setup_exception_handlers`, so the asserted status and error body are the real ones.

## Task 1: schema and capability

* Migration after `20261205_conversation_folders`:
  * `groups`: add `UNIQUE (org_id, id)`.
  * `conversation_shares(id, org_id, conversation_id, user_id NULL, group_id NULL, role,
    created_by, created_at)`; composite foreign keys to `conversation_identities(org_id, id)`,
    `users(org_id, id)` and `groups(org_id, id)`, all `ON DELETE CASCADE`; CHECK exactly one
    recipient; CHECK `role = 'viewer'` (stage 2 widens it); one row per conversation and
    recipient; indexes for lookup by user, by group and by conversation.
  * Forced RLS, organization policy, grants to `aurum_ai_app`, as for folders.
  * `conversations.share` in both capability CHECKs. No rows inserted.
* Model, capability enum and catalog entry, default capability for new organizations.
* Tests: migration upgrade and downgrade; RLS hides another organization's rows; a share
  naming another organization's user or group is refused by the database; deleting a user or
  group removes its shares; provisioning plan lists the capability.
* Verify first: how archive collision checks and the purge treat a new table referencing
  `conversation_identities`. Test: archive, restore, shares apply again.

## Task 2: access resolver and share API

* `services/conversation_access.py`: `resolve(session, user, conversation_id)` returns
  `owner`, `viewer` or nothing. Direct and group shares; group membership as in
  `capability_repository`. Computed per request. Browser tokens only for shares; the
  conversation must be `active` and not deleted for a viewer; the viewer needs `chat.send`.
* `GET /v1/conversations/{id}/shares`, `PUT` (replaces the set), `DELETE
  .../shares/{shareId}`; owner only. `PUT` requires `conversations.share` when it adds a
  recipient; removing never requires it. At most 50 recipients per conversation. Sharing
  with oneself is refused.
* Audit events `share.create`, `share.revoke` with actor, conversation and recipient.
* Tests: owner, direct viewer, group viewer, stranger, other organization, session token,
  missing capability, deleted and archiving conversation, limit, audit rows.

## Task 3: read paths for viewers

| Route | Change |
|---|---|
| `GET /v1/conversations/{id}` (with messages) | Viewer allowed; adds `access`, owner's name, per user message the author; `folderId` is null |
| `GET .../images/{imageId}/content` | Viewer allowed |
| `GET .../files/{fileId}/content` | Viewer allowed; stays a download |
| `GET .../turns/active`, `.../turns/{turnId}`, `.../turns/{turnId}/events` | Viewer allowed |
| `GET .../turns/{turnId}/sources` | Viewer allowed |
| `GET .../questions` | Viewer allowed, read-only |
| `POST .../previews/{previewId}/ticket` | Unchanged: owner only |
| Every other conversation route | Unchanged: owner only |

* `GET /v1/shared-conversations`: paginated, newest activity first, same `active` and
  not-deleted filter as the owner's list, with the owner's name.
* The read methods of the services take the owner the resolver named (`owner_id`, by default
  the caller); methods used by write paths keep their filters.
* A viewer sees only attachments that were sent; unsent uploads stay the owner's. A viewer
  does not see the owner's folder or agent binding.
* Tests: a table-driven test over **all** routes under `/conversations/{id}` and `/chat`
  asserting what a viewer gets, so a new route cannot become readable unnoticed; session
  token refused on a shared conversation; revocation ends an open event stream; a viewer
  cannot answer a question, file the conversation or open a preview; responses to a viewer
  hold no system prompt (open item 1).

## Task 4: recipient picker and administrator control

* Business API `GET /v1/share-recipients?search=`: requires `conversations.share`; at least
  two characters; at most 20 results; active users (id, name, e-mail) and groups (id,
  name); excludes the caller; wildcard characters escaped.
* Admin API (`org_admin`, admin audience): `GET /v1/admin/conversation-shares` (paginated:
  conversation id, owner, recipient, created date; **no title and no content**) and
  `DELETE /v1/admin/conversation-shares/{shareId}` with an audit event.
* Tests: audiences are not interchangeable; the admin listing contains no title or message;
  cross-organization ids answer 404.

## Task 5: copy

`POST /v1/conversations/{id}/copy` — owner or viewer, requires `chat.send`.

* The body may name the copy (`title`); the interface sends a localized one.
* A question still being answered is copied as it stands, without its turn.
* New conversation owned by the caller, created through the ORM so identities and triggers
  apply. Title "<title> (copy)"; model kept if the caller may use it, otherwise the
  organization default, reported in the response. No agent binding
  (`SERVER_EXTRA_KEYS`), no system prompt; the next turn binds an agent from the caller's
  own access.
* Messages: new ids and turn ids; strictly increasing `created_at` per row, starting after
  the new conversation's, in the source's order. `user_id` of user messages keeps the
  original author. Tokens and cost are zero, so usage is not counted twice.
* Images and files referenced by messages: bytes copied to new `uploads/` keys, rows
  `origin='uploaded'`, tied to the new turn; `extra.image_ids` and `extra.files` remapped.
  `extra.previews` and web source ids are dropped.
* Not copied: attachment knowledge base, skills, grants, tool operations, questions,
  workflow runs, Hermes state, shares, folder.
* `extra.copied_from` records the source id (server-owned key).
* Limits: 2 000 messages, 20 files and 200 MB of objects per copy, refused with a clear error.
  The file and byte limits are those of uploads: a copy's files are its owner's uploads, count
  toward them, and are all put into a new Hermes sandbox. Objects are copied inside the store
  and removed if the copy is not written; after an unclear commit they are removed only when
  the copy is surely absent.
* Archiving: a copy with no turn of its own has history but no workflow execution. The
  eligibility check accepts exactly that case: marked as a copy, and no turn, execution,
  workflow run or usage of its own.
* Tests: order of a long multi-turn copy equals the source's; images and files readable by
  the copier after the source share is revoked and after the source is deleted; no preview,
  binding or prompt carried over; limits; failure leaves no rows and no objects; a copy can
  be archived and restored; a stranger cannot copy.

## Task 6: Business UI

* **Share** in the conversation menu: dialog with recipient search, current recipients,
  remove; states that recipients see everything in the conversation, including later
  messages and results obtained with the owner's permissions, and that copies stay.
* **Shared with me** list in History (a tab), not another sidebar section: the sidebar is
  already tight on a 720 px window.
* Read-only conversation view: owner's name, authors, no composer, **Continue in my
  copy**; previews shown as unavailable; questions without answer controls.
* Live view: while open and visible, read the conversation's latest activity time every
  5 seconds (one request) and reload the messages when it has changed; a running turn's
  event stream is followed as in the chat. Asking only for the active turn would miss a
  turn that starts and ends between two requests. About 12 requests per minute against the
  limit of 300; no polling in a hidden tab.
* Marker on shared conversations in the owner's lists.
* All strings in `messages/en.json` and `messages/ru.json`.
* Tests: component tests, then `e2e/sharing.spec.ts` with `user` and `user2`: share, read,
  see a later message, copy, continue, revoke.

## Task 7: Admin UI

A **Shared conversations** page: the listing of task 4 with revoke and confirmation; the
capability appears in organization and group permissions. Component tests and both catalogs.

## Task 8: documentation and release notes

User guide, admin guide, API reference, architecture (authorization section: shares are a
second way to read a conversation, never to write it), changelog. Upgrade note: one
migration; existing organizations do not get `conversations.share` until it is granted —
through the Admin UI or `provision_org` preview and apply, which also re-applies the other
provisioning defaults.

## Verification before release

Backend, UI and harness suites; migration upgrade from the previous release with data;
browser scenario above; the folder and history scenarios; first-chat smoke; language,
Mermaid and export checks; page-load request count compared with v0.0.12.

## Open items (recommended answers; objections welcome)

| # | Question | Recommended |
|---|---|---|
| 1 | Does a viewer see the owner's system prompt; is it copied? | No and no: it is a setting, not conversation content |
| 2 | Does a viewer see per-message token counts and cost? | No |
| 3 | Copy limits of 2 000 messages and 200 MB | As stated |
| 4 | 50 recipients per conversation | As stated |
| 5 | Notify recipients | Not in stage 1 |

Before stage 2 (not part of this plan): which resources a turn may use in a shared
conversation.
