# Collaboration, stage 3: team spaces — implementation plan

Design: [collaboration design](../specs/2026-12-05-collaboration-design.md). Status: implemented in four pull requests; released after the browser verification below.

**Goal:** a team keeps its conversations in a shared space. People and groups are members of a
space with a role; every conversation the owner puts there is read, and written in, by the
members as if the owner had shared it with each of them. Stages 1 and 2 already do the
reading, the writing and the permission rule; a space only adds one more way to be named.

Decided on 2026-12-08, on the recommendations of the product owner's question list:

| # | Question | Decision |
|---|---|---|
| 1 | Who creates spaces | A new capability `spaces.create`, granted by an administrator. Like `conversations.share` it reaches new organizations only; existing ones get nothing from the migration |
| 2 | The permission rule in a space | The stage 2 rule unchanged: a turn may use only what the owner and every reader can read, and the readers include every member of the space, groups taken as they are at that request |
| 3 | What a new member sees | The whole history of every conversation in the space, as a recipient of a share does; adding a conversation to a space tells its owner that it discloses it to every member |
| 4 | A conversation that is also shared | The roles add up; the strongest one wins, computed on each request |

## Constraints found in the code

| Fact | Consequence for the plan |
|---|---|
| Who may do what in a conversation is answered in `ConversationAccessService` (`_share_role`, `roles_of`, `share_role`) and the predicate `shared_with`; the other places that name shares are `ConversationRepository.list_shared`, `AccessGrantRepository._is_member` (the stage 2 rule), `ConversationShareService.shared_among` (the owner's `shared` flag) and the administrators' list | Space membership is added at these few places, so that every route keeps one resolver and no route learns about spaces |
| Shares and folder items are keyed to `conversation_identities`, which survive an archive purge, so they "apply again after a restore" | A conversation's space membership gets the same key and the same behaviour; it needs no archive format change |
| `conversation_shares` has forced RLS, composite foreign keys to users, groups and identities, and audit through `record_change` with `resource_type='conversation'` | A space gets the same: forced RLS, composite keys and `resource_type='space'`; `authorization_audit_events` has no CHECK on the type |
| A capability needs the enum, the catalog entry, `CAPABILITY_VALUES_SQL` and the CHECKs on `organization_capabilities` and `group_capabilities` | One migration in the pattern of `2026_12_06_conversation_shares.py`; the admin UI catalog gets the label |
| A shared conversation refuses participants where it is a Hermes conversation (`_require_participant_turn`) | A space's participants of a Hermes conversation are refused by the same check; nothing new, but the interface must show such a conversation as read-only |
| Removing a user cascades their shares; a user's own conversations stay | Space members cascade the same way. A space left without a user as manager is the administrators' to repair, so the Admin app can name a manager |
| One role per person or group in a conversation (`share_role_conflict`) | The same holds in a space; across a share and a space the roles add up instead of conflicting |
| Folders are personal and a shared conversation cannot be filed (stage 1) | A conversation in a space is shown with its space, not in anybody's folders |

## Model

```text
spaces(id, org_id, name, created_by (plain column), created_at)
space_members(id, org_id, space_id -> spaces CASCADE,
              user_id -> users CASCADE | group_id -> groups CASCADE,
              role 'manager' | 'participant' | 'viewer', created_by, created_at)
  CHECK exactly one of user_id, group_id; CHECK a group is not a manager;
  unique per space and person, and per space and group
space_conversations(org_id, conversation_id -> conversation_identities CASCADE,
                    space_id -> spaces CASCADE, added_by, added_at)
  primary key (org_id, conversation_id): a conversation is in at most one space
```

A manager is always a person, so that a space always has someone answerable; at least one
manager must remain among the members.

Effective role in a conversation: the strongest of the owner, the shares and the spaces. A
manager or participant of the space is a participant of its conversations, a viewer a viewer.
A manager's own powers are over the space only: members, and taking a conversation out.
They are not the owner's, so a manager cannot delete, rename or reconfigure a conversation.

## Pull requests

No conversation can be put into a space until PR 2, so PR 1 widens nothing for users.

1. **Spaces and members:** tasks 1–3.
2. **Conversations in spaces and the resolver:** tasks 4–6.
3. **Interfaces:** tasks 7–8.
4. **Administrators, documentation and verification:** tasks 9–10.

Each task is test-first. Release after the fourth.

## Task 1: schema and capability

* Migration after `20261209_removed_author`: the three tables, forced RLS, composite foreign
  keys, the CHECKs above, indexes on members by user and by group; the capability
  `spaces.create` in the enum, the catalog, `CAPABILITY_VALUES_SQL` and both CHECKs.
* Tests: the constraints (one recipient, no group manager, one space per conversation), the
  tenant isolation of the three tables in `test_rls.py`, removal of a user and of a group,
  downgrade.

## Task 2: spaces

* `POST /v1/spaces` (`spaces.create`; the creator becomes manager), `GET /v1/spaces` (the
  spaces the caller is a member of, directly or through a group, with their role),
  `GET /v1/spaces/{id}`, `PATCH` (rename; manager), `DELETE` (manager; the conversations
  stay, with their owners).
* Names of 1–100 characters, not unique; a space is invisible to people who are not members.
* Audit events for creation, rename and deletion; the audit never carries a conversation's
  title or content.
* Tests: capability, visibility, a deleted space leaves its conversations intact.

## Task 3: members

* `GET/PUT /v1/spaces/{id}/members` in the manner of the shares: the whole set is replaced
  (at most 200 people and groups), each with a role, recipients must belong to the same
  organization, `PUT` needs a manager. A group is never a manager and the last manager cannot
  be removed or lowered (`space_last_manager`).
* `DELETE .../members/{id}`; a member may remove themselves unless they are the last manager.
* A member needs only `chat.send` to read, as with shares. Members are found with the
  recipient search of the shares, which then needs `conversations.share` or `spaces.create`.
* Tests: the whole-set replacement, a group member added and removed between requests,
  the last-manager rule, audit.

## Task 4: conversations in a space

* `PUT /v1/conversations/{id}/space` with `{spaceId}` and `DELETE` (owner; the owner must be
  a person who is a manager or participant of the space, and needs `conversations.share`
  because the conversation is disclosed to every member). A manager may take any
  conversation out of their space.
* Refusals carry codes: `space_not_member`, `conversation_in_space`, `space_not_found`.
* `GET /v1/spaces/{id}/conversations` for members: the conversations of the space by latest
  activity, with `owner`, `access` and `shared`, as `GET /v1/shared-conversations` does.
* Audit: `space.add` and `space.remove` on the conversation. A deleted conversation keeps its row,
  as its shares do, and is neither read through the space nor counted in it.
* Tests: owner only, manager removal, a conversation in one space only, the archive purge and
  restore leave the membership.

## Task 5: the resolver

* `_share_role`, `roles_of`, `shared_with` and `share_role` take the space into account: a
  person is named by a space of the conversation directly or through a group. The strongest
  role wins; the session-token rule is unchanged (a runner token follows no space either).
* `list_shared` also lists conversations that reach the person only through a space, and
  `shared_among` is true for the owner's conversation in a space that has other members.
* Tests: a table over owner, direct share, group share, space member, space group, a viewer
  who is also a participant by a space, a member who leaves a group between two requests, a
  conversation taken out of its space, and a revoked capability.

## Task 6: the permission rule

* `AccessGrantRepository._is_member` adds the members of the conversation's space, people
  and groups, as of this request.
* Adding a person to a space changes what the turns of every conversation in it may use,
  from that request on. The interface says so before saving, from the space's
  `conversationCount`; the member update's response is unchanged.
* Tests: a member without access to an agent's knowledge base makes the agent refuse in the
  space's conversation, an administrator among the members restricts nothing, a member
  removed lifts the limit, and a participant's turn in a space runs as the sender.

## Task 7: interfaces

* Sidebar section **Spaces** with the user's spaces; a space page with its conversations,
  members and a role per member in the manner of the **Share** dialog; the number of
  conversations an added member changes is said before it is saved.
* **Add to space** in a conversation's menu, with a warning that every member reads it and
  what it changes; a conversation in a space is marked, and its space is shown in its header.
* A conversation of a space that is the member's own opens in the chat, another's in the
  shared view (`access` already says viewer or participant); a Hermes conversation shows as
  read-only.
* Live updates need nothing new: the shared view and the owner's chat follow a conversation
  that is shared; the owner's `shared` flag now covers spaces.
* UI tests and the Russian catalog; types for `space` and the roles.

## Task 8: access and capability in the interface

* The **Spaces** section and **New space** appear with `spaces.create`; membership in a
  space needs none. A person who may not create sees the spaces they are in and a short
  explanation instead of the button.

## Task 9: administrators

* **People → Spaces** in the Admin app: spaces with creator, member and conversation counts
  and no titles or content; add a manager, remove a member and delete a space. Audited.
* The capability `spaces.create` in the capability pages, in `provision_org` and in the
  organization defaults for new organizations.

## Task 10: documentation and release notes

User and admin guides, API reference, security reference (a space as another way of being
named in a conversation, and the rule's members), the design's stage 3 section, changelog and
roadmap.

## Verification before release

Backend suite, harness, UI tests, an upgrade from v0.0.14 with a conversation that is shared
and then put into a space, and a browser scenario with three people of the development realm
(`user`, `user2`, `admin`): create a space, add members with each role, put a conversation in
it, a participant writes, a viewer cannot, a member leaves a group, a conversation is taken
out, a rule refusal for an agent one member may not use, and an administrator who repairs a
space left without a manager.
