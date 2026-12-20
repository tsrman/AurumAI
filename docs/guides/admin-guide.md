# Administrator guide

This guide is for people who run an AurumAI organization day to day: who may do what,
which models and agents people get, and how to watch usage. Installing the platform
is covered in [Installation and deployment](deployment.md); running it in production
in [Operations](operations.md).

## The Admin app

Open the admin address (`http://localhost:3100` locally) and sign in with an account
that has the `org_admin` role in Keycloak. People without it cannot enter. The sidebar
has three groups:

- **People**: Users, Groups, Shared conversations, Team spaces
- **Workspace**: Agents, Skills and tools, Workflows, Knowledge bases, Models
- **Monitoring**: Analytics

![The Users page](../assets/screenshots/admin-users.png)

Roles and accounts live in **Keycloak** (`http://localhost:8080` locally). The Admin
app shows them after a person signs in but does not edit them. Group membership has
two sources: the `groups` claim, applied on every sign-in (change it in Keycloak),
and people you add to a group by hand (see [Groups](#groups-and-default-permissions)).

## How access works

Access is **default-deny** and has two layers.

1. **Capabilities** say what a person may do:

   | Capability | Allows |
   |---|---|
   | `chat.send` | Start and continue conversations (default for a new organization) |
   | `workspace.agents.create` | Create agents |
   | `workspace.knowledge.create` | Create knowledge bases and upload documents |
   | `workspace.skills.create` | Add skills |
   | `sharing.manage` | Grant others access to resources (also needs the administrator role) |
   | `conversations.share` | Let other users and groups read one's own conversations (given to new organizations; grant it to existing ones) |
   | `spaces.create` | Create [team spaces](#team-spaces) (given to new organizations; grant it to existing ones, or run `provision_org --apply`) |
   | `web.access` | Use web search and read |
   | `images.generate` | Create and edit images |
   | `agents.hermes` | Use Hermes Agent |
   | `hermes.sandbox.standard` | Use the standard Hermes sandbox (Python, Node.js, a browser). It matters only where the operator also offers the minimal sandbox: people without it get the minimal one. Given on upgrade to everyone who holds `agents.hermes` |
   | `admin.users.read`, `admin.users.write` | View and manage users |

2. **Resource grants** say which models, skills, knowledge bases, agents and workflows
   a person or group may use. Without a grant the resource is invisible to them.

Both layers are evaluated live: a change applies to the next request, including
turns already running.

### Groups and default permissions

![Groups and the default permissions entry](../assets/screenshots/admin-groups.png)

**Users → Groups** lists groups synchronised from Keycloak. Open **Default
permissions** to set capabilities every member has, whatever their groups. Open a
group to give its members more on top of those defaults. Turn a capability on only
when you want everyone it covers to be able to add something other members then
see (an agent, a skill, a knowledge base).

The **Members** tab of a group shows who is in it and where each membership comes
from. People from Keycloak are marked *Keycloak* and are managed there. Choose **Add
people** to search the organization and add anyone by hand; these people are marked
*Added here*, keep their place when they sign in again, and can be removed with
**Remove**. A person Keycloak also puts in the group keeps the manual membership.
Access changes at once.

Before you save a change, the preview shows the effective result for a user or group.

### Resource access

Each agent, skill, workflow, knowledge base and model has an **Access** action. Grant
it to users or groups there. Granting a model or skill to a group is how you decide
what a team can use; the person still needs the capability for the action itself.

New organizations are provisioned on the first login with the default capability and
grants for the global skills and models. For existing organizations preview and apply
provisioning from the backend container:

```bash
docker compose exec backend python -m src.cli.provision_org --all           # preview
docker compose exec backend python -m src.cli.provision_org --all --apply
```

## Shared conversations

**People → Shared conversations** lists who lets whom read or take part in a conversation:
owner, recipient, role (viewer or participant), date and the start of the conversation's
identifier. Titles and content are not
shown, and revoking is not a way to read. **Revoke** ends that access on the next request;
copies the recipient has made are theirs and stay. Deleted conversations are not
listed: nobody can read them.

While a conversation is shared, its turns use only the agents, skills, knowledge bases and
workflows that the owner and every recipient, participants and viewers alike, have access
to; grant the resource to all of them, or to their group, to use it there. A participant's
messages are answered with their own permissions and quota: they need **Send chat
messages**, and the model of the conversation must be one they may use, otherwise their
message is refused. Removing a user who only wrote in other people's conversations keeps
those messages without their author.

Sharing is limited to people and groups of one organization. Taking the **Share
conversations** permission away stops new sharing but leaves existing shares: revoke them
here. A recipient also needs **Send chat messages**.

## Team spaces

![The Team spaces page](../assets/screenshots/admin-spaces.png)

**People → Team spaces** lists every space of the organization: its name, who created it,
the number of members and of conversations, and the date. Titles and content of
conversations are never shown, and the administrator role is not a way to read them.

- **Members** shows the people and groups of a space. **Remove** takes one out; the last
  manager cannot be removed. **Make manager** names a person as manager, adding them if
  they are not a member: use it when a space has lost its manager (the person who ran it
  left, or was removed). A space without a manager is marked.
- **Delete** removes the space and its member list. Its conversations stay with their
  owners, who simply stop sharing them through it.
- Every change is audited as `space.members` or `space.delete`, with the space's id and the
  members' ids but no conversation data.
- Anyone who may use the chat can be a member; creating a space needs **Create team spaces**
  (`spaces.create`), which new organizations receive, existing ones do not until you grant it.
  Taking the permission away stops new spaces, not existing ones.
- Members read every conversation put in the space, and a turn there uses only what the
  owner **and every member** may use, groups taken as they are at that request. Adding a
  member to a space can therefore make an agent unusable there until the resource is granted
  to them too. An administrator passes for resources of the organization.
- A space's membership comes from people and groups of the organization; removing a user
  or deleting a group removes them from its spaces.

## Models

![Models page: providers and defaults](../assets/screenshots/admin-models.png)

**Models** lists the models of the gateway of this installation (when the operator set
one) and of the providers you added. The status bar says whether the gateway is
reachable. When a provider adds, renames or removes a model, follow
[changing models and providers](../operations/model-changes.md).

- **Providers.** Add any OpenAI-compatible API (OpenAI, OpenRouter, vLLM, Ollama,
  LiteLLM): a name, a prefix, the base URL and an API key. The key is stored encrypted
  and is never shown again; leave it empty for a provider without one. **Check** asks the
  provider for its model list. A provider's models are named `prefix/model-id` and are
  granted like any other; switching a provider off or removing it takes its models out
  of the pickers, and its grants and conversations keep their ids, so adding it again
  restores them. Without a gateway in the installation's settings, providers are the only
  source of models. An address in a private network (a vLLM on your LAN) is refused until
  the operator lists its host, see [configuration](../CONFIGURATION.md#gateway-and-evaluation).
- **A model's settings.** *Settings* on a catalog row sets a display name (shown to
  people instead of the id; access and agents keep the id), default parameters
  (temperature, top P, max tokens, reasoning effort) and a system prompt added before the
  conversation. A parameter applies when the request does not set it; a temperature set by a
  conversation, an agent or the organization default is used instead.
  ![The settings of a model: display name, parameters and system prompt](../assets/screenshots/admin-model-settings.png)
- **Hide.** The *Shown* switch removes a model of any provider, including the
  gateway's, from every picker and refuses new requests to it. Grants and stored ids stay,
  so showing it again restores it.

- **Defaults.** The default model offered to users who have not chosen one, and the
  default temperature for agents that inherit the organization's value (unset means
  the system default, 0.7).
- **Access.** Who may use each model, set in the catalog (see
  [Resource access](#resource-access)). The defaults above do not change permissions.
- **Images.** The image generation and image editing models (separate settings; either
  may be off), and which chat models accept pictures ("Models that accept images").
  People also need `images.generate`, and the operator must have set
  `IMAGES_ENABLED`; the page warns when the switch is off.
- **Hermes Agent.** The model Hermes runs on and its internet access mode. See
  [Hermes Agent: administration](hermes-agent.md#administration).

## Agents

**Agents** are assistants with a model, instructions, allowed skills and knowledge
bases, offered to users in chat. Create, edit and delete them here; people with
`workspace.agents.create` can create their own. An agent works only with the skills
and knowledge bases it has been granted, and a person using it must be granted the
agent itself.

### Creating and configuring an agent

**New agent** opens a step-by-step wizard (editing an agent uses the same steps and can be
saved from any of them):

1. **Type.** An ordinary **Agent**, or a **Hermes Agent** (a workflow node that runs in a
   workspace of its own). The type is fixed once the agent exists.
2. **Basics.** Name, description and the model (a Hermes Agent runs on the organization's
   Hermes model unless you give it a model of its own).
3. **Instructions.** The system prompt and the temperature (or inherit the organization's).
4. **Tools and knowledge.** The skills and knowledge bases the agent may use, and nothing
   else. A Hermes Agent chooses between all the skills the person may run and only the
   selected ones.
5. **Capabilities.** Three built-in capabilities, each on its own switch: **web search and
   reading pages**, **image generation and editing** and **questions to the user**. All are on
   for a new agent. A Hermes Agent also sets the internet access of its workspace here, which
   can only lower the organization's mode, and, where the operator offers two sandboxes, its
   sandbox, which can only lower the organization's choice too.
6. **Review** and create.

The capability switches only narrow what a chat turn on the agent may use. The platform's
own switches (web, images, user questions) and the person's rights (`web.access`,
`images.generate`) still apply, so an agent never gets more than the person may do. They
apply to chat turns on the agent; a workflow's tools are set on the workflow run.

### Archiving and deleting

An agent that nothing ever used can be **deleted**. An agent a workflow or a run has ever
referred to cannot: its history stays intact, so you **archive** it instead. An archived
agent disappears from chat, lists and pickers (turn on **Show archived** to see it), nothing
new can run it or add it to a workflow, and past runs keep their history. **Restore** brings
it back. Its name stays taken while it is archived.

When an action is refused, the message says why and names the workflows involved:

- *Used by active workflows*: remove the agent from them, or archive those workflows, first.
  Archiving a workflow keeps its nodes, so a workflow that is only archived still holds its
  agents for history: archive them instead of deleting.
- *Appears in history*: the agent took part in a past run or an archived workflow; archive it.
- *In a running workflow*: wait for the run to finish or cancel it.

A **Hermes Agent** can be chosen in chat too: its instructions become its role in its
sandbox (the platform's own rules about where files come in and go out always come first),
and it runs on the organization's Hermes model unless it has one of its own. Give it to people with **Access**; they
also need the `agents.hermes` capability. See [Hermes Agent](hermes-agent.md#administration).

Agent kinds include ordinary agents and, when Hermes Agent is on, an agent that runs on
Hermes (usable as a workflow node, marked with a **Hermes Agent** badge).

## Skills and tools

**Skills and tools** are what agents and chat can call:

- **MCP** servers: tools over an SSE endpoint (use *discover tools* when adding one).
  Tenant MCP uses SSE only.
- **Code** skills: an uploaded bundle that runs in an isolated sandbox over several
  rounds. They need the `skills-exec` profile on the deployment.
- **Tool** and **Agent** entries.

Use **Access** to grant each to people or groups. The page also lists skills Hermes
Agent wrote (see [Reviewing skills Hermes wrote](hermes-agent.md#reviewing-skills-hermes-wrote)).

`./install-platform.sh --apply` installs four starter tools; see
[starter tools](../STARTER_TOOLS.md).

## Workflows

**Workflows** describe multi-step processes: agents on connected nodes, with branches,
parallel steps, human approval and bounded loops. An editor guides you through five
steps, with runnable **Examples**, **Saved templates** and **Run diagnostics** tabs.
The full walkthrough, with three complete examples, is in the
[workflow guide](../WORKFLOWS.md). Workflows are versioned; a running turn keeps the
version it started with. People run workflows from the workflow picker in chat, so
grant them access to each one.

## Knowledge bases

Documents are uploaded and managed in the chat app (users with
`workspace.knowledge.create`). The Admin app's **Knowledge bases** page decides **who
can use** each one.

![Knowledge bases in the Admin app](../assets/screenshots/admin-knowledge.png)

## Usage and quotas

![Usage analytics](../assets/screenshots/admin-analytics.png)

**Analytics** shows requests, tokens and images for a date range (UTC), filtered by user
or model, with a daily trend. The cards show the organization's monthly request and
token limits, how much is used in the current month and what remains. Defaults are
10 000 requests and 1 000 000 000 tokens per UTC calendar month. When either runs out,
new requests are refused until the month changes. Requests whose provider reported no
token data are counted separately and flagged on the page.

Per user, **Users → Usage** opens the same report for one person. Image calls count
against the quota too. In addition each user is rate-limited
(`APP_RATE_LIMIT_PER_MINUTE`, 300; `APP_RATE_LIMIT_PER_MINUTE_STREAM`, 30).

## A first-day checklist

1. Sign in to the Admin app. Check **Models** shows *Models available*.
2. Choose a default model and decide which groups may use which models.
3. In **Groups → Default permissions** keep `chat.send` and add only what everyone
   should have.
4. Create the first agents; grant them to the people who should see them.
5. Add skills or knowledge bases as needed and grant access.
6. Turn on optional features in the deployment and grant their capabilities to the
   right groups: web, images, [Hermes Agent](hermes-agent.md).
7. Watch **Analytics** during the first week.
