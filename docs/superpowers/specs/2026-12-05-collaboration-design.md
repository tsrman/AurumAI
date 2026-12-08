# Collaboration between users — design

Status: stages 1 and 2 were released in v0.0.13 and v0.0.14; stage 3 is
[implemented](../plans/2026-12-08-collaboration-stage3.md) for the next release.

## Scope

Chosen by the product owner on 2026-12-05:

| Question | Decision |
|---|---|
| What is collaboration | Viewing another user's conversation, continuing it in a private copy, a shared live conversation, team spaces |
| Recipients | Users and groups of the same organization. No organization-wide switch, no public or cross-organization links |
| What a recipient sees | Everything in the conversation, including output produced with the owner's permissions before it was shared. No access to the underlying knowledge base, skill or model. Since v0.0.14, turns made while it is shared use only what every reader can read |
| Snapshot or live | Live: later messages are visible too |
| Whose permissions and quota run a turn in a shared conversation | The sender's |
| Hermes Agent conversations | View (and copy) only; writing stays with the owner |
| Team space, first version | A shared folder with members and roles. No own instructions, model, files or knowledge |
| Delivery | Three releases: view and copy; shared live conversation; spaces |
| Hermes previews and files for non-owners | No preview access; files are download-only |
| Who gets `conversations.share` | New organizations by default; existing ones through a deliberate grant or provisioning apply |
| Recipient search | Any member of the organization (name and e-mail) and its groups |
| Administrators | List and revoke other people's shares, without reading content |

## Where ownership is fixed today

* `conversation_identities` has one `user_id`; `UNIQUE (org_id, id, user_id)`.
* `interaction_turns (org_id, conversation_id, owner_id)`, `hermes_sessions` and
  `conversation_folder_items` reference that triple, so the database refuses a turn, a
  Hermes session or a folder entry for anyone but the owner.
* `routers/chat.py::_get_owned_conversation` is the gate for conversation routes;
  `conversation_files.py`, `conversation_images.py`, `services/interaction.py`,
  `services/web_tools.py` and the repository filter on the owner themselves.
* A runner is recorded per conversation; its token's subject is a user. Reusing a ready
  runner re-issues the token only when it is older than
  `RUNNER_TOKEN_REFRESH_AFTER_SECONDS`.
* The hidden knowledge base of conversation attachments, and its search skill, are
  granted to the conversation's owner only.
* Row-level security isolates organizations, not users. Per-user access is enforced by
  the services.
* Both paths that store a user's message in a chat turn set `messages.user_id`; the
  message API does not return it.
* `interaction_turns` is part of the archive format.

## Access model (designed once, delivered in stages)

A conversation keeps exactly one owner. Others get a role on it.

| Role | Read | Copy | Send turns | Manage sharing, rename, delete, change model or agent |
|---|---|---|---|---|
| Viewer | yes | yes | no | no |
| Participant (stage 2) | yes | yes | yes | no |
| Owner | yes | yes | yes | yes |

New table, so that `conversations` and the archive format stay unchanged:

```text
conversation_shares(
  org_id, conversation_id  -> conversation_identities(org_id, id) ON DELETE CASCADE,
  user_id                  -> users(org_id, id) ON DELETE CASCADE,
  group_id                 -> groups ON DELETE CASCADE,
  role                     'viewer' | 'participant',
  created_by, created_at)
CHECK exactly one of user_id, group_id; unique per conversation and recipient
```

* Forced RLS, like every tenant table.
* `access_grants` is not reused: its resource list is closed, and its provenance rules
  describe grants made by administrators.
* Effective role = the strongest of the owner, direct shares, group shares and (stage 3)
  space membership. It is computed on each request, never copied into tokens or
  workflow history, so removal from a group or a revoked share takes effect at once.
* One resolver replaces the owner check on read routes. Every route not listed as shared
  stays owner-only; the default is deny.
* Shared reads accept browser tokens only. The conversation read route also accepts runner
  session tokens, which carry a user identity; if shares were resolved by user id there,
  every runner acting for a user could read all that is shared with them. A session token
  never resolves through a share.
* New capability `conversations.share`, required to create or widen a share. Reading a
  conversation shared with you needs only `chat.send`. `sharing.manage` stays what it is
  (administrators managing resource grants).
* Creating, changing and revoking a share writes an audit event.

## Stage 1: view and copy

API:

* `GET/PUT/DELETE /v1/conversations/{id}/shares` (owner).
* `GET /v1/shared-conversations` (shared with the caller), paginated; a separate prefix
  avoids a clash with `/v1/conversations/{conversation_id}`.
* Read routes accept a viewer: the conversation, its messages, images and files.
  Responses gain the caller's `access` role and, per user message, the author.
* `POST /v1/conversations/{id}/copy`: a new conversation owned by the caller.
* A recipient picker: search users and groups of the organization, returning only id,
  display name and e-mail, to holders of `conversations.share`.

The viewer's read path must not widen anything else: images and files are served only
when they belong to the shared conversation; citations show what the message already
contains and do not fetch the source with the viewer's or the owner's grants.

A Hermes preview is a running application in the owner's sandbox, not stored content.
Others see that a preview existed but cannot open it (no preview ticket is
issued to them), and files Hermes produced are download-only.

Copy:

* Copies message text and the images and files shown in the messages.
* Does not copy the attachment knowledge base, its skill or grants, tool operations,
  questions, workflow runs or Hermes state.
* Runs afterwards under the copier's permissions. A model or agent the copier may not
  use is replaced by the organization default, and the UI says so.
* The server never copies the platform's agent binding from the source; it is set again
  from the copier's access.
* A copy carries no agent binding and no Hermes state. If the copier then chooses a Hermes
  agent, its workspace starts without the source's work, but its `inputs/` folder receives the
  copied files, as it does any upload. Hence a copy holds at most as many files as can be
  uploaded.
* Records where it came from. Revoking the share later does not remove copies; the
  share dialog says this.

Lifecycle:

| Event | Effect on shares |
|---|---|
| Owner revokes | Access ends on the next request; open event streams are closed |
| Conversation deleted | Not visible to anyone but through the owner's existing paths |
| Archived, then restored | The share rows stay with the identity and apply again |
| Group or user removed | Its share rows cascade |
| Owner removed | Conversation and shares cascade, as today |

UI: a **Share** action on a conversation; a **Shared with me** section; a read-only view
with the owner's name and a **Continue in my copy** button; a marker on conversations the
owner has shared. Shared conversations cannot be filed into personal folders.

## Stage 2: shared live conversation

Participants send turns. Each turn is authorized, billed and attributed to its sender.
The conversation's model, agent, system prompt and temperature stay the owner's to
change; a sender who lacks the model or agent is refused.

Required changes:

* **Turn actor.** `interaction_turns.owner_id` is tied to the conversation owner and the
  table is archived. Preferred: keep `owner_id` and record the actor separately; adding a
  column means a new archive format version. Either way the actor must survive an
  archive and restore.
* **Authorization** of tools, web access, images, knowledge search, workflows and quota
  uses the actor. Every owner filter in `services/interaction.py` and
  `services/web_tools.py` has to be reviewed.
* **Runner.** The token must belong to the actor before a turn starts. Replacing the
  runner when the actor changes is preferred to swapping the token, because the process
  may hold the previous actor's state.
* **One turn at a time** already holds (one active turn per conversation). The second
  sender is refused, and the UI shows who is being answered.
* **Questions and confirmations** are answered by the actor; others see them read-only.
* **Attachments.** Participants get search over the conversation's attachment knowledge
  base for the duration of their role, derived at request time.
* **Live updates** to every open viewer, with the stream closed on revocation.
* Authorship in the UI.
* Hermes conversations refuse participants.

### Decided: other people's text drives the sender's permissions

In a shared conversation the history a turn reads was written partly by others. With the
sender's permissions, text planted by one participant (or arriving in a file or web
page) can lead the model to search the sender's knowledge bases or call the sender's
skills, and the result lands in a history everyone reads. "Run under the sender" alone
does not prevent this.

| Option | Consequence |
|---|---|
| **Recommended:** in a shared conversation a turn may use only resources that every current member can read | Nothing new leaks between members; some personal resources are unavailable there |
| Sender's full permissions, with a confirmation before a non-shared resource is used | Flexible; relies on people reading confirmations |
| Sender's full permissions, warning in the UI | Simplest; the leak path stays open |

Chosen on 2026-12-06: the recommended rule. Its details, and the question of tools that write
to outside systems, are in the stage 2 plan.

## Stage 3: team spaces

```text
spaces(org_id, id, name, created_by)
space_members(org_id, id, space_id, user_id | group_id, role: manager|participant|viewer)
space_conversations(org_id, conversation_id -> conversation_identities, space_id)
```

As built: a member is one person or one group per row (a CHECK says exactly one, and a group
is never a manager); a conversation is in a space through its identity, so an archive purge
and restore leave it there.

* A conversation belongs to at most one space and keeps its owner.
* Putting a conversation into a space is the owner's action and discloses it to every
  member; taking it out ends that.
* Managers manage members and may remove conversations from the space, not delete them.
* Who may create a space: a new capability, `spaces.create` (decided on 2026-12-08).
* Spaces are separate from personal folders; a space's own sub-folders are out of scope.
* A member's role on a conversation in a space follows the same resolver, so stages 1 and
  2 need no second permission path. Manager and participant of a space are participants of
  its conversations, a viewer is a viewer; with shares the strongest role wins.
* The stage 2 rule is unchanged: a turn uses only what the owner and every reader may use,
  and the readers include every member of the space, groups as they are at that request. A
  new member reads the whole history.
* Administrators see spaces with sizes and members, can remove a member, name a manager and
  delete a space, never titles or content.

## Smaller decisions

Defaults proposed without a decision: shared conversations cannot be filed into personal
folders; reading needs only `chat.send`; a copy replaces a model the copier may not use;
revoking a share leaves existing copies.

Stage 1 is planned in [the stage 1 plan](../plans/2026-12-05-collaboration-stage1.md),
which records what was checked in the code and the smaller open items.

## Verified before stage 2

Answered in [the stage 2 plan](../plans/2026-12-06-collaboration-stage2.md):

* Per-user inputs to a turn (settings, custom instructions, memory) and whose apply.
* Runner and workflow state carried from one turn to the next.
* Context compaction and summaries: whose model and quota.

## Out of scope

Public links, sharing across organizations, simultaneous typing or co-editing,
comments and mentions, notifications, shared Hermes workspaces, spaces with their own
instructions, model, files or knowledge bases.
