# Conversation folders

Status: scope approved and implemented 2026-12-05. Target: the release after v0.0.11.

## Goal

A user puts their own conversations into folders to keep the list in order. A folder carries no
instructions, model, files, knowledge or sharing: agents and knowledge bases already cover those.

Open WebUI 0.13.5 was studied as a behaviour reference only. No code, strings or icons are taken.

## Behaviour

| Subject | Rule |
|---|---|
| Ownership | Folders are personal. Nobody else sees or changes them, administrators included. |
| Depth | Two levels: a folder and its subfolders. |
| Names | 1-100 characters after trimming; unique among siblings, ignoring case. |
| Limit | 200 folders per user. |
| Membership | A conversation is in at most one folder. |
| Recent list | A conversation in a folder leaves the sidebar's recent list. History shows all. |
| Delete | Removes the folder and its subfolders. Their conversations are kept and return to the recent list. There is no "delete with conversations". |
| Access | No new capability: whoever has conversations can file them. |

## Data model

Two new tables. `conversations` is not changed:

- any new column there needs a new archive format version (`services/archive/catalogue.py`);
- `conversations.extra` is replaced wholesale by `PATCH /v1/conversations/{id}`;
- `conversation_identities` belongs to the lifecycle role, the application role may only read it.

`conversation_folders`: `id`, `org_id`, `user_id`, `parent_id` (null at the top), `name`,
`created_at`, `updated_at`.

- unique `(org_id, id, user_id)`;
- `(org_id, user_id)` references `users`, cascade;
- `(org_id, parent_id, user_id)` references the table itself, cascade;
- unique index on `(org_id, user_id, parent_id, lower(name))`, `NULLS NOT DISTINCT`;
- check `parent_id <> id`.

`conversation_folder_items`: `org_id`, `conversation_id`, `user_id`, `folder_id`, `created_at`.

- primary key `(org_id, conversation_id)`: one folder per conversation;
- `(org_id, conversation_id, user_id)` references `conversation_identities`, cascade;
- `(org_id, folder_id, user_id)` references `conversation_folders`, cascade;
- index `(org_id, user_id, folder_id)`: the list filters and counts are per user.

The composite keys carry the owner, so the database refuses a conversation or a parent folder of
another user even if a service check is wrong. Both tables force row-level security with an
organization policy; ownership inside an organization is checked by the service and the keys.

### Depth and concurrency

The two-level rule and the absence of cycles are checked by the service. Writes to one user's
folders take a transaction advisory lock on that user, so two concurrent moves cannot each pass the
check and together build a third level or a cycle.

### Archive

Purging an archived conversation keeps its identity row (marked `archived`), so the membership
survives and a restored conversation is back in its folder. The archive format does not change.
Membership is organization of the sidebar, not history, and is not written into archives. Lists and
counts include only conversations whose identity is active and which are not deleted.

## API

All routes act on the caller's own data. Someone else's folder answers 404; someone else's
conversation answers 403, as on the other conversation routes.

| Route | Meaning |
|---|---|
| `GET /v1/conversation-folders` | All folders of the caller with `conversationCount`. |
| `POST /v1/conversation-folders` | `{name, parentId?}`. 409 duplicate name or limit, 422 too deep, 400 bad name. |
| `PATCH /v1/conversation-folders/{id}` | `{name?, parentId?}`; `parentId: null` moves to the top. |
| `DELETE /v1/conversation-folders/{id}` | 204. |
| `PUT /v1/conversations/{id}/folder` | `{folderId}`; null takes the conversation out. |
| `GET /v1/conversations?folder=none` or `?folder={id}` | Only unfiled conversations, or those of one folder, with the usual cursor. |

Without `folder` the conversation list is unchanged, so existing clients see everything. Each
conversation in a response gains `folderId`. Moving a conversation does not change its activity time
or order. Errors carry a stable `error.code` for the UI catalogs.

## Business UI

- Sidebar: a Folders section above the recent list. Folders expand to their subfolders and
  conversations; the open state is kept in the browser. Create, rename, move and delete are in a
  folder menu.
- A conversation moves through "Move to folder" in its menu, or by drag and drop onto a folder or
  back onto the recent list. The menu is the keyboard and touch path.
- Deleting asks for confirmation and says that the conversations are kept.
- History: shows the folder of each conversation and filters by folder.
- All strings in `messages/en.json` and `messages/ru.json`.

## Not in this release

Folder instructions, model, files or knowledge; sharing; icons and colours; manual ordering;
starting a conversation inside a folder; bulk move.

## Sidebar height

The agent list is as tall as its entries, at most 35% of the navigation, and folders with the
recent list scroll in the remaining height. On a short window (about 720 px) open folders can
still push the recent list below the fold; "Move to folder" does not depend on seeing it.

## Delivery

1. Migration, models, service and API, with tests: ownership, row-level security, depth, concurrent
   moves, deletion, archive round trip.
2. Business UI with component tests.
3. Browser scenario against the real stack, user documentation and changelog.
