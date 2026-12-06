# Collaboration, stage 2: shared live conversation — implementation plan

Design: [collaboration design](../specs/2026-12-05-collaboration-design.md). Status: tasks 1–5
are merged; tasks 6–8 (interface and documentation) are written in PR 4. What remains is the
verification below: the upgrade check and the browser scenario with two users, whose
participant part is in `business-ui/e2e/sharing.spec.ts` and has not been run yet.

**Goal:** an owner lets people and groups take part in a conversation. Each turn runs as its
sender, is billed to its sender, and may use only resources every member can read (decided
on 2026-12-06).

## Constraints found in the code

| Fact | Consequence for the plan |
|---|---|
| A runner session token carries one `sub`, a `conversation_id` and a `generation`; `conversation_access.may_view` never follows a share for it | A participant's runner needs a narrow allowance: a session token acts in a conversation that is not its user's only if that user takes part in it **and** holds its active turn. Nothing else follows from a share |
| `session_manager` reuses a ready runner without comparing the user; the token is re-issued only after `RUNNER_TOKEN_REFRESH_AFTER_SECONDS` | The runner record gains the user; a different actor deletes the runner and starts a new one |
| `interaction_maintenance` refreshes waiting runners for the turn's `owner_id`; `execution_closure` starts only idle runners, for the conversation owner | Maintenance must use the actor |
| `interaction_turns` references `(org_id, conversation_id, owner_id)`, and `begin_turn`, `_turn`, `_context` and cancel filter on `owner_id = caller` | `owner_id` stays the conversation owner; a new `actor_id` (NULL: the owner) says who sent the turn. Write paths filter on the actor, reads on the owner |
| `interaction_turns` is archived; the current format is 4, and columns added later are restored from `OMITTED_DEFAULTS`, typed `int \| str` | Archive format 5; the omitted default must allow NULL |
| Resource checks go through `AuthorizationService` (`can_access`, `accessible_resource_ids`, `accessible_resource_predicate`); organization administrators bypass grants | The rule is applied there, once: the subject carries the other members, and a resource needs all of them. An administrator sending a turn is limited like anyone else |
| Session routes load the user in `load_session_identity`; workflow steps are authorized later from the stored run | The members are attached when the subject is built, in both places, and computed at each request |
| The skill list for a runner includes the conversation's hidden attachment search skill, granted (like its knowledge base) to the owner only | Participants and the check over members get it derived from their role, with no grant rows |
| `POST .../messages`, score and executions require `conversations.user_id = token user` | They accept the actor of the active turn |
| Skills have no read-only or write marker; there is `type` (`mcp` or not) and `network_policy` | A rule for tools that write outside can only be built on those two |
| The runner loads the history when its workflow starts and keeps it; no context compaction was found in the runner or the backend; user settings hold no custom instructions; Hermes memory applies to Hermes only, which refuses participants | No other per-user input to an ordinary turn was found. To confirm while building task 3: nothing else survives a change of actor in the workflow |
| `messages.user_id` is `SET NULL`, but the update it makes is stopped by the archive fence (`permission denied for table conversation_identities`, even for a superuser) when the removed user wrote in another person's conversation | Nothing is lost, but such a user cannot be deleted. Only participants write in others' conversations, so task 5 must fix this before the first of them can |
| `llm_usage_events.user_id` is `RESTRICT`, as for any user with usage | Unchanged |
| `ResourceType` includes models, and model access goes through the same service | The members' rule must leave models out |
| Quota is reserved for the user of the request (`llm_proxy` takes it from the session token) | Billing follows the actor without a change; a test must prove it |

## Rules decided by the product owner (2026-12-06)

| # | Question | Decision |
|---|---|---|
| 1 | Who are the "members" whose access limits a turn | The owner and every recipient, viewers included, groups expanded at each request. Viewers read the output, so leaving them out reopens the leak. The limit then also binds the owner: once a conversation is shared, an agent using the owner's personal knowledge base or skill is refused there |
| 2 | What the limit covers | What carries data or acts: agents, skills and MCP tools, knowledge bases, workflows. The model and the capabilities (web, images) are the sender's alone |
| 3 | Tools that write to outside systems | No extra rule. Consequence: text planted by one member can make another member's turn call an outward-writing tool that everyone can read, and the action is recorded under the sender. Each member could already call it themselves, with the same stored credential. The alternative the code can enforce is to refuse MCP skills and code skills with network access in shared conversations |

An agent whose skills or knowledge bases some member cannot read refuses the turn, as an
agent with an inaccessible dependency does today.

## Pull requests

No participant can be created until PR 3, so PR 1 and PR 2 widen nothing for users.

1. **Actor:** tasks 1–2.
2. **Rule and runner:** tasks 3–4.
3. **Participants:** tasks 5–6.
4. **Interfaces and documentation:** tasks 7–8.

Each task is test-first.

## Task 1: actor of a turn

* Migration: `interaction_turns.actor_id UUID NULL`, foreign key `(org_id, actor_id)` to
  `users` with `ON DELETE SET NULL (actor_id)` (needs PostgreSQL 15; the platform requires 16); `conversation_shares` role CHECK widened to `viewer` or `participant`.
* `actor_id` is written on every new turn, the owner's included, so NULL never means "the
  owner": nobody can act in an active turn without an actor. An insert trigger gives the
  owner to a running turn written without one, as replicas of the previous release do during
  a rolling upgrade.
* Removing a sender keeps their turns. Test it.
* Archive format 5; archives of 1–4 restore with no actor (their turns have ended). Tests: round trip with an actor,
  restore of a version 4 archive, collision checks.

## Task 2: write paths follow the actor

* `begin_turn` accepts the owner or a participant, stores the owner in `owner_id` and the
  sender in `actor_id`; still one active turn per conversation.
* Cancel, questions and confirmations: the actor. The owner may also cancel any turn of
  their conversation.
* Tests: owner unchanged; another participant cannot answer or cancel.

## Task 3: the rule

* `AuthorizationSubject` gains the other members. `can_access`, `accessible_resource_ids`
  and the SQL predicate require every one of them; administrators among them restrict
  nothing. Models are left out: they follow the sender alone.
* The members are checked in one set-based query, not one lookup each: a group share can
  expand to hundreds of people.
* One function builds the members of a conversation; it is applied in browser turn
  creation, in session-token requests and in workflow step authorization.
* The attachment knowledge base and its skill are readable by role.
* Tests: table over skills, knowledge bases, agents and workflows; an administrator as
  sender; a group member added or removed between two requests; a conversation without
  shares behaves as before; the owner's own turn after sharing; a model the sender may use
  and another member may not.

## Task 4: runner and session token

* The runner record stores the user; another actor means a new runner.
* The waiting-runner maintenance follows the actor: `protected_interaction_waits` returns
  `owner_id`, so the function is dropped and created again with its grants. (The idle start
  in `execution_closure` has no turn and stays the owner's.)
* The session-token allowance described above. It is checked once, when a session identity
  is admitted: a token acts in another person's conversation only while its user has a
  participant share and the capability, and the newest turn is theirs. The newest rather
  than the running one, because the evaluation of an answer (model call, execution record,
  score) follows the end of its turn. The next sender's turn ends it.
* Only the sender stores a turn's messages and score; the check comes before the write.
* A queued judge call can reach the runner that replaced its own: it names the sender and
  refuses to run on another user's runner, so nobody is billed for judging another's turn.
  That turn then stays without a score.
* The rule of task 3 reaches Hermes sandbox tokens too, which share the session admission.
* Tests: a token of a participant without the active turn, of a viewer, and of a
  participant removed during the turn are refused.

## Task 5: participants may write

* The share API accepts the role; creating or raising it requires `conversations.share`.
* `chat/stream`, cancel, uploads of images, files and attachments accept a participant.
  Rename, delete, model, temperature, agent and folder stay the owner's. A Hermes
  conversation refuses participants.
* The route table test of stage 1 covers the participant, so a new route is closed to them
  until listed.
* A participant's request changes no setting: the conversation's stored model and agent are
  used, a request naming others is refused, and no Hermes agent is ever bound. Today
  `chat/stream` takes them from the request and writes them to the conversation.
* A participant's turn is never auto-routed into a workflow and cannot name one; workflows
  in shared conversations stay the owner's in this stage.
* Removing a user who wrote in someone else's conversation works and keeps their messages
  without an author; see the constraint above. Test it before opening the role. An archive
  naming a sender or author who has since been removed refuses to restore
  (`restore_dependency_missing`), as it does for any missing reference: decide whether that
  stays.
* Quota, usage and audit are recorded for the sender.
* **Prerequisite, done:** the runner stamps every activity and child workflow of a turn with
  the turn's sender (a worker interceptor with a header), and refuses a stamped activity on a
  runner working for someone else, without retry; work without a stamp is not checked, for
  signals of older releases. Tests: a turn of another sender is refused whole and the next
  turn still runs; the judge is refused too; replay of recorded histories passes.
* **Left out of this PR, by decision:** uploads (images, files, attachments) stay the owner's,
  because uploads record no uploader, so a participant's unsent upload could be claimed by
  the owner or by another participant. A participant's turn with images or files is refused.
* **Decided (2026-12-06):** an archive naming a sender or author who has since been removed
  restores with that person blanked, as removing them does to live rows; the inventory check
  puts the blanked people back for its digest only, so the rest is still verified.

## Task 6: live updates

Verified: the interface already polls a small head request every five seconds for viewers
and loads the messages again on change; the turn, active-turn and event routes serve every
reader, including the owner watching a participant's turn, and end when access ends (tested
for participants). No backend work remains; the interface for owners and participants moves
to task 7.

## Task 7: interfaces

* Share dialog: role per recipient. A participant gets the composer, sees who is being
  answered and why a turn is refused. Questions are read-only for others. Authors shown.
* Admin list of shares shows the role.
* Written as: the turn snapshot names its sender (`actor`); the owner's chat polls a shared
  conversation's active turn every five seconds, shows whose message is answered and lets
  the owner stop it; a participant's page has a composer that sends with the conversation's
  own model and agent and explains a 409 (busy) or 403 (refused).

## Task 8: documentation and release notes

User and admin guides, security reference (the rule and the session-token allowance),
changelog, roadmap.

## Verification before release

Backend suite, harness, UI tests, upgrade from the previous release with an archive made by
it, and a browser scenario with two users: turn, refusal while busy, rule refusal,
revocation during a turn.
