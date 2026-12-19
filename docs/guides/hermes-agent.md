# Hermes Agent guide

Hermes Agent is an opt-in system agent. Instead of a single answer from a model, it
gets a workspace of its own, a long-lived sandbox where it runs commands and code,
keeps files between turns and reports back. Use it for tasks that need work, not just
text: analysing spreadsheets, producing documents and charts, building and testing a
small web app.

This guide covers how to set it up, how people use it and how administrators manage
it. The settings reference is in [configuration](../CONFIGURATION.md#hermes-agent); the
design and its reasoning in the [design document](../HERMES_AGENT.md).

## What it can do

- **Run commands and code** in its own sandbox. The image has Python (pandas,
  matplotlib, openpyxl, python-pptx, python-docx, pypdf), Node.js 24 with npm, a
  headless Chromium and Playwright.
- **Work on your files.** Files you attach appear in `/workspace/inputs/` in its
  sandbox, with stable numbered names. The platform tells Hermes this on every turn,
  together with the list of the files that came with the message.
- **Hand files back.** Hermes saves what it makes for you in `/workspace/outputs/` and
  attaches it; charts, spreadsheets, documents, presentations and archives appear in the
  answer as downloads, pictures show under the answer.
- **Use platform tools** through a bridge: knowledge search, web search and read,
  image generation and editing, skills it is granted, and questions to you.
- **Look at pictures** when the organization marks its model as taking images.
- **Remember** notes about you across conversations, which you can clear.
- **Write skills** for itself that an administrator reviews before anyone else can use them.
- **Show you what it builds.** It starts an app in the background and shares it; an
  **Open prototype** card appears in the answer.
- **Be a workflow node**, running inside a larger workflow.

## Set it up

On Docker you need version 28 or newer on the host: every sandbox gets its own internal
network. On Kubernetes see [Hermes on Kubernetes](deployment.md#hermes-agent-on-kubernetes)
instead of steps 1 and 2 below; steps 3 and 4 are the same.

1. Create the secrets. In `.env`:

   ```dotenv
   HERMES_ENABLED=true
   HERMES_EGRESS_SERVICE_SECRET=<a long random value>
   HERMES_EGRESS_MAX_MODE=packages        # none | packages | public
   ```

   `HERMES_EGRESS_MAX_MODE` is the most internet any organization can give its
   sandboxes. `packages` allows only package registries (`HERMES_EGRESS_PACKAGE_HOSTS`:
   PyPI and npm by default).

2. Build the sandbox image (about 2.4 GB) and the runner, then start the stack with the
   overlay and profiles:

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.hermes.yml --profile build build hermes-sandbox runner
   docker compose -f docker-compose.yml -f docker-compose.hermes.yml \
     --profile hermes --profile skills-exec up -d --build
   ```

   For a sandbox with no Python, Node.js or browser, build `hermes-sandbox-minimal` instead and
   set `HERMES_SANDBOX_IMAGE` and `HERMES_SANDBOX_PROFILE=minimal` (see the
   [sandbox README](../../hermes-sandbox/README.md#the-minimal-variant-no-python-nodejs-or-browser)).
   To offer both and let administrators decide who gets which, build both and name the minimal
   image in `HERMES_SANDBOX_MINIMAL_IMAGE` (see [Which sandbox people get](#which-sandbox-people-get)).

3. The model gateway must forward **native tool calls**, and the model you give Hermes
   needs tool calling.

4. In the Admin app (see [Administration](#administration)), choose Hermes's model and
   grant the `agents.hermes` capability to the right group.

Hermes needs `tool-worker` and `skill-executor` running (`skill-executor` is in the
`skills-exec` profile on Compose, and part of the chart on Kubernetes).

### Previews of running apps (optional)

Previews let a person open an app Hermes is running. They are off until you give them
their own origin:

```dotenv
HERMES_PREVIEW_ENABLED=true
HERMES_PREVIEW_ORIGIN=https://{preview}.preview.example.org
HERMES_PREVIEW_SERVICE_SECRET=<random>
HERMES_PREVIEW_EXECUTOR_SECRET=<random>
```

Start the `hermes-preview` profile as well. The service listens on
`HERMES_PREVIEW_PORT` (8095) and must be reachable at the origin template, so it needs a
**wildcard DNS record and a wildcard TLS certificate** for it, terminated in front of
the service. Use a domain that is **not** the platform's own and not a subdomain of it:
a preview runs agent-written code in the viewer's browser, and a page on a shared
parent domain can set cookies for that parent. See the
[security model](../reference/security.md#previews).

On Kubernetes the chart's `hermes.preview` block does the same and adds a wildcard
Ingress rule. For local trials with Compose set the origin to
`http://{preview}.preview.localhost:8095`, which browsers resolve to the machine itself. Connection limits and timeouts are in the
[configuration reference](../CONFIGURATION.md#hermes-agent).

## Administration

Everything is in the Admin app.

![Models → Hermes Agent: the model and the internet access mode](../assets/screenshots/admin-models-hermes.png)

- **Models → Hermes Agent.**
  - *Model*: what Hermes runs on. Without one, Hermes is not offered in chat. The model
    must be one the organization may use.
  - *Internet access*: **None**, **Package registries only** or **Public internet**,
    within the deployment's maximum; a mode above the maximum is shown as such and refused.
  - *Sandbox* (only where the operator offers both, see below): the standard sandbox where the
    user may have it, or the minimal one for everyone.
- **Users → Groups.** Grant `agents.hermes` to the people who should have it. Nobody
  has it by default.
- **Workflows and Agents.** An administrator can create **Hermes Agents** of their own
  (the "Hermes Agent" type in the agent wizard): the instructions you write become the
  agent's role, and the platform adds its own rules about the sandbox before them. A Hermes
  Agent runs on the organization's Hermes model, is chosen in chat like any other agent
  (given to people through its **Access** action, and only to those who also have
  `agents.hermes`) and can be a workflow node.
  - A conversation's workspace belongs to the first Hermes Agent that ran in it; choosing
    another Hermes Agent in the same conversation is refused, start a new conversation.
  - It follows the organization's sandbox unless the wizard picks the minimal one (never the
    standard one when the organization's is minimal), where two are offered.
  - It follows the organization's internet mode unless the wizard lowers it (**None**,
    **Package registries only**); an agent can never raise it above the organization's mode or
    the operator's maximum. **Public internet** still needs the person's web access right.
  - By default it runs on the organization's Hermes model. Turn that off to give it a model of
    its own, which must support native tool calling; the sandbox cannot pick another model.
    People who may not use that model cannot choose the agent.
  - **Skills:** every platform skill the person may run (default), or only those you select.
  - **Knowledge bases:** the ones you select, restricted to what the person may read. They are
    named in the agent's instructions and searched with `knowledge_search`; without a base id
    the search covers the files attached to the conversation.
  - The web, image and question switches work as for an ordinary agent: a switched-off tool is
    neither offered nor accepted by the platform. They apply in workflows too: a node's tools,
    internet mode, own model and question switch come from its agent (a question it may not ask
    is answered "skip" so the run goes on).
  - **Check tool calling** in the wizard sends one tiny request to the chosen model and tells
    you whether it answers with native tool calls. A model that does not cannot use Hermes's
    tools. The check is a diagnostic for administrators and is not billed to a conversation.

If the page says Hermes is switched off on this deployment, `HERMES_ENABLED` is not set.

### Reviewing skills Hermes wrote

Hermes can write skills for itself while it works. Each lands in **Skills and tools →
Skills Hermes Agent wrote** as a draft for the person it was written for. **Review**
shows every file as written. **Nothing in it runs until you approve it.** Approving
makes it a code skill of the organization that its author can use; you grant it to
others as for any skill. **Decline** rejects it. Read every file: it is code.

### Limits

| Limit | Default |
|---|---|
| Sandboxes running at once | 16 in total, 4 per organization |
| Sandbox resources | 2 CPUs, 2 GiB memory, 512 processes, 1 GiB workspace |
| Idle sandbox | Stopped after 30 minutes; the workspace is snapshotted |
| Session lifetime | 24 hours |
| Skill run | 240 seconds per call |
| Files handed back | 10 per turn, 20 MiB each |

Limits are settings of the deployment; the names are in the
[configuration reference](../CONFIGURATION.md#hermes-sandboxes).

### Which sandbox people get

Where the operator offers both sandboxes (`HERMES_SANDBOX_MINIMAL_IMAGE` is set, or on Kubernetes
`hermes.sandbox.minimalImage`), a session runs in the **standard** sandbox (Python with its data
libraries, Node.js, a browser) or the **minimal** one (no Python, Node.js or browser; see the
[sandbox README](../../hermes-sandbox/README.md#the-minimal-variant-no-python-nodejs-or-browser)):

- The organization chooses in **Models → Hermes Agent → Sandbox**: the standard sandbox where the
  user may have it (the default), or the minimal one for everyone.
- A Hermes Agent may lower that to the minimal one; it can never raise it.
- The standard sandbox also needs the person's `hermes.sandbox.standard` capability, given on
  upgrade to everyone who holds `agents.hermes`. People without it get the minimal sandbox.
- It is read live: a withdrawn capability, or a changed choice, takes effect at the person's
  next message. The running sandbox is stopped with a snapshot of its workspace and the next turn
  starts the other variant from it, so files stay (what the standard sandbox installed, such as
  Python packages, is there but unusable in the minimal one). Without workspace snapshots
  (`HERMES_SNAPSHOT_ENABLED=false`) the old workspace is not kept.
- A variant the operator does not offer is refused, never widened: if the organization chose the
  minimal sandbox and the operator removes that image, Hermes stops for the organization until the
  choice is changed. With one sandbox offered there is nothing to choose and the capability changes
  nothing.

## Using it

1. In the chat, open the workflow picker and choose **Hermes Agent**.

   ![The workflow picker with Hermes Agent](../assets/screenshots/hermes-picker.png)

2. Describe the task. Attach files with **+** or by dragging them in (up to 10 per
   message, 20 MiB each; spreadsheets, documents, code, text, ZIP and PNG, JPEG or WebP
   pictures; at most 20 uploads and 200 MiB per conversation).
3. Watch the tool rows: commands it runs appear by kind. Once the answer is done, open a
   row to see the command or request as Hermes summarises it and whether it succeeded (this
   version of Hermes does not report what the call returned), with credentials removed and
   long text cut. Only you, who sent the turn, can open it; people you share the
   conversation with see the kind only. A row whose details could not be kept does not open.
4. When it asks you something, a question card appears; answer to continue.
5. Download what it produced from the answer. Pictures show under it.

   ![A chart and its data, made and attached by Hermes](../assets/screenshots/hermes-chart.png)

A conversation with Hermes keeps its workspace between messages, so follow-ups can
build on earlier files.

### Example: pivot table and a presentation

Attach several `.xlsx` files and ask: *"Combine these workbooks into one pivot table
by region and month in a new workbook, and make a short presentation with charts."*
Hermes reads the files from its inputs folder, builds the workbook with `openpyxl` or
pandas, draws charts with matplotlib, writes a `.pptx` with `python-pptx` and attaches
both.

![Two workbooks attached to the message, before sending](../assets/screenshots/hermes-attach.png)

![The answer: the requested number, the pivot workbook and the deck](../assets/screenshots/hermes-pivot.png)

### Example: a web app prototype

Ask: *"Build a prototype of a task tracker web app, check that it works, and give me the
code with instructions to run it."* Hermes scaffolds the app with Node.js, runs it,
checks it in a headless browser, and returns a ZIP with the code, a README and
screenshots. With previews enabled it also shares the running app: an **Open prototype**
card opens it in a new tab at an origin of its own.

![The prototype's screenshot and the project ZIP](../assets/screenshots/hermes-prototype.png)

![The Open prototype card under the answer](../assets/screenshots/hermes-preview-card.png)

![The running app in its own tab](../assets/screenshots/hermes-prototype-open.png)

### Memory and your skills

**Settings → Hermes Agent memory** shows what Hermes keeps about you; **Clear
memory** erases it. **Settings → Hermes Agent skills** shows the skills it wrote for
you and their review status, and lets you withdraw one (see the
[settings screenshot](user-guide.md#settings)).

## Network and safety in short

- The sandbox has **no route** to your network or the internet except through the
  platform's egress guard, which allows the platform itself and, up to the mode the
  organization chose, the registries or the internet.
- Its credentials are a short-lived token that names a person only; no model-provider
  key is in the sandbox.
- A preview needs a ticket that opens once and a cookie that is valid for one preview,
  and the service re-checks it continuously; ending the session cuts it.

Details: [security model](../reference/security.md#hermes-agent).

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| Hermes Agent is not in the picker | `HERMES_ENABLED` is off, no model chosen under Models → Hermes Agent, or the user lacks `agents.hermes` |
| It cannot install packages | Mode is **None**, or the registry is not in `HERMES_EGRESS_PACKAGE_HOSTS` |
| The turn fails at the start | The sandbox image is not built, `skill-executor` is not running, or the 16/4 concurrent limit is reached |
| It cannot reach a website | Mode is not **Public internet** |
| Pictures are ignored | The model is not marked as accepting images (Models → Images) |
| *Open prototype* does nothing | Previews are off, the wildcard DNS or TLS is wrong, or the service secrets differ |
| Every turn fails with `hermes_run_failed` after the backend was recreated | The egress guard resolves the backend's address once, when it starts; restart `hermes-egress-guard` and `hermes-egress` after recreating the backend |
