# Tool call details: expandable cards — implementation plan

Status: implemented in three pull requests (#316, #317, and the one that adds web, image and code-skill output).

**Goal:** a tool or skill card in the chat can be opened to show what happened in it: what was
asked of the tool and what came back, with its status and duration. Today a card shows only
the kind of tool ("Running commands", "Using a skill"); a person who wants to know *which*
command ran, or why a skill failed, has nothing to look at.

Decided on 2026-12-09 by the product owner, on the recommendations:

| # | Question | Decision |
|---|---|---|
| 1 | What a card shows when opened | A bounded, redacted view: the command, path, URL or query; status and time; the start of the output (a few kilobytes, cut where it is long). Tokens, keys and the values of secret variables are removed from the text. Reasoning and memory of Hermes Agent stay hidden |
| 2 | Who sees the details | Only the sender of the turn. Everyone else who reads the conversation (shares, spaces, administrators) sees the card as today |
| 3 | Which calls | Hermes Agent, ordinary tools (MCP, web, images) and skills, one card and one component |

## What the code does now

| Fact | Consequence |
|---|---|
| Every runtime publishes a *safe call* on the conversation's event channel: `call_id`, `tool`, `label` (and a *safe result*: a status). `docs/HERMES_AGENT.md` records this as the privacy of public events, and the tests assert that an argument never reaches the channel | The channel stays as it is. A detail travels by another way, so that no reader of the channel, and no stored event, ever holds it |
| The answer persists with its cards (`tool_calls`, `tool_results_by_call`); a reload shows what the live stream showed | A reload must show whether details exist for a card, without holding them in the message |
| Ordinary tools run in the runner's activities (`execute_web_tool`, `execute_image_tool`, the MCP and skill activities), which have the arguments and the result | The detail is written where the result is known |
| Hermes: `tool-worker/src/hermes_progress.py` receives Hermes's `tool.started` (tool, `tool_call_id`, a short `preview` of the arguments) and `tool.completed` (tool, duration, error flag and a redacted `preview` of the output) and drops all but the kind | All of it is available; the output is the preview Hermes keeps (500 characters), not the whole output |
| A shared conversation is read by viewers, participants and space members, and a tool's output can hold what the owner's permissions fetched | The reason for decision 2: details are the sender's, as the turn's own `author` is |

## Revision of 2026-12-09: what is actually withheld

The request and the result of a skill (an MCP tool is a skill) already travel on the public
event channel and persist with the message, so every reader of a shared conversation can
already see them. Pull request 1 opens those cards from the data already present and
nothing new reaches the browser. Taking skill arguments and results off the public channel
is a separate step: it would change the event format and the saved messages.

What is withheld today, and so needs the sender-only store, is:

* Hermes calls: the preview of the arguments (`tool.started`; a short summary, not redacted by
  Hermes) and the error flag. Hermes Agent 0.22.5, the pinned version, passes no output and no
  duration on the API run path the platform uses (found by a run against the real sandbox; the
  output preview in `api_server_runs.py` belongs to the other path), so a Hermes card shows the
  command summary and whether it succeeded, and says that the output was not reported;
* the query or URL of a web call and the prompt of an image call (never the fetched content,
  which has its own retention);
* the output of the commands of a code skill (the events carry the command and its exit code).

Revision of 2026-12-09, after reading the code for pull request 3: the `run-result` event of a code
skill already carries the whole `stdout` and `stderr` of a command on the public channel (the card
showed only the exit code), so by the rule above that output is not withheld and needs no store.
Pull request 3 shows the start of it in the live card; it is not persisted, so after a reload the
commands remain without their output. Web and image calls run in the backend's internal routes, so
those write their rows there (query, address or prompt, status and duration), not through a worker.

Pull request 2 builds the store, the redaction, the routes and the interface, and fills it from
Hermes. Pull request 3 fills it from web, image and code-skill calls and finishes the
documentation.

Writing and reading, as decided:

* The worker that holds the data writes it over HTTP to an internal route, bound like the other
  runner routes to the session token's conversation and user (the body names neither), after
  redacting and bounding it. Details never pass through an activity result, so Temporal's history
  does not become another store of them. A write is an upsert on the turn and the call, so a retry is
  safe, and the turn's rows are cleared when a later attempt starts.
* A row belongs to a turn (`interaction_turns`, cascade), like a Hermes preview. A purge of a
  conversation removes its turns and so its details; they are not part of the archive format and are
  not restored.
* A read needs read access to the conversation and then that the caller is the turn's recorded
  sender (`actor_id`); a turn without one has no readable details.

## Model

```text
turn_tool_details(org_id, turn_id -> interaction_turns CASCADE, call_id, conversation_id,
                  user_id (the sender), tool, status, duration_ms,
                  arguments_text, output_text, arguments_truncated, output_truncated, created_at)
  primary key (org_id, turn_id, call_id); forced RLS; composite organization keys;
  (org_id, user_id) -> users CASCADE
```

* Text is bounded on write (2 KB for the arguments, 4 KB for the output) and redacted on
  write, so what is stored is already what may be shown. A turn keeps at most 50 cards, as the
  public stream does.
* Removing a conversation or a turn removes its details; so does removing the sender.

## API

* `GET /v1/conversations/{id}/turns/{turn}/tool-calls` — the call ids that have details,
  for the sender of the turn only; anyone else gets an empty list.
* `GET /v1/conversations/{id}/turns/{turn}/tool-calls/{callId}` — the detail; 404 for anyone but
  the sender. A new conversation route is owner-only until the classification test says
  otherwise, so both are classified there as the sender's.

## Pull requests

1. **Expandable cards from the data already present:** the card component, the history and
   live stream keeping the request and the result apart, the catalogs, the guide.
2. **Sender-only store, and Hermes:** the table, the redaction function and its test corpus, the
   write path of the runner for MCP tools and code skills, the two routes; the tool-worker writes the preview, the status and the duration (and the output,
   if the run shows it is obtainable); the sandbox's own secrets join the redaction.
3. **Interface, documentation and verification:** the expandable card, the lists and the
   states (loading, not available, cut), the Russian catalog, the user and security
   references, the browser scenario, release notes.

Each task is test-first. The redaction function is reviewed on its own: it is what stands
between a secret in a terminal and a person's screen.

## Task 1: the redaction

* One function, `redact(text, secrets)`, in the backend and a copy the tool-worker and the
  runner share through the contracts directory. It removes `Authorization` headers and bearer
  tokens, the common key and token shapes, URLs with credentials, private-key blocks and the
  values of the platform's own secret variables (the process's configured secrets and, for
  Hermes, the sandbox's environment), then cuts to the bound and says that it did.
* Tests: a corpus of secrets in commands, headers, JSON, environment dumps and error text; a
  secret split by the bound is not left half-visible.

## Task 2: storage and the ordinary tools

* The migration, the model and the forced-RLS test in the pattern of `test_space_isolation.py`.
* The runner writes a row for each call of an ordinary tool and each skill, through an
  activity that uses the service session; a failed call is stored with its error text.
* Tests: a stored detail holds no secret; a replayed activity writes one row; a call over the
  bound is cut.

## Task 3: the routes

* The two routes above and their classification in the route test.
* Tests: the sender reads; the owner of a conversation does not read a participant's turn;
  a viewer, a space member and an administrator do not; another organization's call is 404.

## Task 4: Hermes

* `TurnProgress` hands the preview, status, duration and output preview to the writer.
* Tests: the public event is unchanged byte for byte; a preview with a secret is redacted.

## Task 5: interface

* The card gets a chevron and `aria-expanded`; opening it loads the detail once and shows the
  arguments and the output in monospaced blocks, with copy, the status, the duration and a note
  where either was cut. Cards without details, and everyone else's cards, look as they do now.
* The shared view and the space's conversations never offer it.
* Tests: the component in each state; the English and Russian catalogs.

## Task 6: documentation and release notes

User guide (what a card shows and to whom), security reference (a third place where a tool's
data lives, who may read it and what is removed), API reference, `docs/HERMES_AGENT.md`
(the public-event privacy is unchanged; the sender's detail is separate), changelog.

## Verification before release

Backend and runner suites, tool-worker tests, UI tests, a real Hermes run that shows a command
and its status, an ordinary MCP tool and a code skill, a shared conversation in which the
participant's card is opened by the participant and refused to the owner, and a secret planted
in a command that does not appear on the screen or in the stored row.
