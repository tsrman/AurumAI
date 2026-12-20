# User guide

This guide is for people who use AurumAI in the chat app: asking questions,
working with documents, and handing tasks to agents. Administrators who set the
platform up should read the [administrator guide](admin-guide.md).

What you can do depends on what your administrator turned on. If a picker, a
button or a page described here is missing, your organization has not enabled it or
you have not been given access (see [Access](#what-you-can-see)).

## Sign in

Open the chat address your administrator gave you (`http://localhost:3000` on a
local installation) and choose **Sign in with Keycloak**. Accounts, passwords and
group membership are managed by your administrator in Keycloak; the platform does
not store passwords.

![The sign-in page](../assets/screenshots/login.png)

A local development installation ships with `user` / `user` and `admin` / `admin`
accounts. They are for evaluation only.

The language of the interface follows your browser (English or Russian). The
language switcher at the bottom of the sidebar remembers your choice. The
assistant's own answers are not translated: they follow the language you write in.

## The chat window

![An empty chat with the agent list, folders and recent conversations, the composer and the pickers](../assets/screenshots/chat-empty.png)

- **Sidebar.** **New chat** starts a conversation. **Agents** lists the ordinary chat and
  the agents your administrator created and granted to you, each with its own model,
  instructions, tools and knowledge.
  **Folders** holds your [folders](#folders), and **History** below it lists your recent
  conversations that are not in a folder. The **Knowledge bases** and **History** links
  open the pages of the same name. At the bottom are the sidebar toggle, the theme
  switch, the language switcher and sign-out.
- **Composer.** Type a message and press Enter to send it (Shift+Enter adds a line;
  you can turn Enter-to-send off in [Settings](#settings)). The placeholder says
  you can type `/` for commands.
- **Pickers under the text box.** From left to right: the **agent**, **model
  settings** (temperature for this conversation), the **workflow or Hermes Agent**
  picker, and the **model**.

The assistant streams its answer. While it works you may see a thinking box, tool
rows (what it is calling) and, with web search on, source citations. A row of a skill or
tool that has a request or a result can be opened to show them, and the commands of a code
skill; the commands of a code skill show the start of what each printed while the answer is
written (after a reload only the commands remain). A Hermes Agent row, and a web search, page
read or image row, opens for the person who sent the turn, and only for them, to show what was
asked (the command or request as Hermes summarises it, the query, the address or the prompt) and
whether it succeeded, with credentials removed and long text cut; what a page or image returned
is never kept. Everyone else who reads the conversation sees only the kind of tool. **Stop**
cancels the answer in progress. If the page is reloaded or the connection drops, the
conversation catches up from the server.

If a turn fails, the reason stays in the history, set apart from answers, with a way
to try again.

### Choosing a model

The model picker lists the models your administrator has made available to you.
Your choice applies to the conversation. Without a choice, your default from
[Settings](#settings) is used, then the organization's default. A model may carry a name
your administrator gave it instead of its id.

![The model picker](../assets/screenshots/chat-model-picker.png)

**Model settings** (the sliders button) sets the temperature for this conversation
only. By default the agent's or organization's value is used.

### Agents

An agent is a model with instructions, allowed tools and knowledge bases, created by an
administrator (see the [administrator guide](admin-guide.md#agents)). Pick one in the
sidebar or the agent picker, then write as usual:

- The turn runs on the agent's model and instructions, and the agent has only the skills
  and knowledge bases it was given. Web search, image tools and questions to you are
  available if the administrator switched them on for the agent and you may use them. The
  model picker shows the agent's model and cannot change it.
- The agent stays chosen for the conversation, also after a reload. Choosing a workflow or
  Hermes Agent for a turn replaces the agent for that turn.
- You see only agents granted to you. An agent that was archived or whose access was
  withdrawn disappears from the list, and an open conversation goes back to the ordinary chat.
- The temperature you set for the conversation wins over the agent's own value, which wins
  over the organization's.

### Workflows

A workflow is a repeatable multi-step process several agents carry out: a supervisor
prepares tasks, agents work on connected steps, and the supervisor combines their
results into one reply. Choose one in the workflow picker (default **Plain chat**,
where a single assistant answers). While it runs you see a progress card; some
workflows pause and ask you to **approve** a step, and you can cancel a run.

Your organization may also let the platform choose a workflow for you when you
send an ordinary message; that choice is opt-in, and picking **Plain chat** explicitly
is never overridden.

### Questions from the assistant

When the organization has durable questions enabled, the assistant can ask you
something it needs to continue. The question appears as a card in the conversation
with options or free text. Answer it to continue; the composer asks you to answer
the question above first. A question times out after an hour by default, and one
turn can ask at most ten questions with four open at a time.

### Web search

When web access is on and you have the capability, the assistant can search the
web and read pages. Answers cite their sources; open the source list to see them.
Per turn, at most 10 searches and 20 page reads are allowed by default.

### Images

With image tools on and the capability granted, ask the assistant to create or
change a picture in plain words. Pictures appear under the answer and can be
downloaded. Up to four images are created per turn, and a later message can edit
an earlier picture.

You can attach pictures to a message (PNG, JPEG or WebP, up to 10 MB each and four
per message) when the model you picked takes images. If it does not, the composer
tells you to pick a vision model or remove the pictures.

### Attaching documents

Use the **+** button, or drag files onto the composer, to attach PDF, DOCX, PPTX,
HTML, Markdown or text files (up to 25 MB each). The attachment shows
*processing*, then *ready* once it has been parsed and indexed, and the assistant
can use it in that conversation. An attachment marked *error* could not be processed.

## Knowledge bases

Knowledge bases are collections of documents that agents search for answers (rules,
procedures, documentation). Open **Knowledge bases** in the sidebar.

- **Create knowledge base** (needs the *create knowledge bases* capability), then drag
  files in or choose them. Accepted: PDF, DOCX, PPTX, HTML, MD and TXT, up to 25 MB.
- Each document shows its type, size, chunk count and status: *Indexing…*,
  *Indexed* or *Error*. A document is searchable once it is indexed.
- **Search the knowledge base** tests what an agent would find, with a relevance
  score for each result.
- Who may use a knowledge base is set by an administrator (see
  [administrator guide](admin-guide.md#knowledge-bases)). Agents can search only the
  knowledge they are granted.

## Hermes Agent

If your organization has enabled it, **Hermes Agent** appears in the workflow
picker ("An agent with its own workspace that runs commands and code"). It can
work on files you give it, produce spreadsheets, documents, presentations and
charts, and build web app prototypes you can open. Read the
[Hermes Agent guide](hermes-agent.md).

## Examples

These are real runs on a development installation with a hosted model
(`deepseek-flash-1017` for ordinary chat, `deepseek-v4-flash` for Hermes Agent). Your
answers will differ in wording, and what you can do depends on the model and on what your
administrator has turned on.

### Compare options and get a recommendation

Ask for a structure, not an essay:

> Compare PostgreSQL, MySQL and SQLite for a small team's internal tool. Give a short
> table (criteria: setup effort, concurrency, backups, best for) and a one-line recommendation.

![A comparison table and a one-line recommendation](../assets/screenshots/example-compare.png)

Tables, code and lists are rendered in the answer, and **Copy** puts the Markdown on your
clipboard. Follow up in the same conversation ("Make it for a team of 50", "Add cost") and the
assistant keeps the context.

### Turn rough notes into action items

Paste unstructured text and say what shape you want back:

> Turn these rough meeting notes into action items with an owner and a due date each, as a
> table: 'Anna to check the vendor contract before Friday. Ravi will draft the launch email,
> needs legal review first, aim for next Tuesday. Someone should book the demo room for the
> 14th. Dana owns the pricing page update, two weeks.'

![Meeting notes turned into an action-item table, with the gaps called out](../assets/screenshots/example-actions.png)

Note what the assistant did beyond formatting: it marked the item nobody owns as
*Unassigned*, pointed out that the legal review has no owner or date, and kept dates relative
because the notes carry no meeting date. Check such answers against your source.

### Draw a diagram

Diagrams written in Mermaid are drawn in the answer:

> Draw a mermaid flowchart of how a support ticket moves from creation to resolution, including
> escalation to a second line. Use only simple node labels without parentheses. Output only the
> diagram in a mermaid code block.

![A support-ticket flowchart drawn from the assistant's Mermaid code](../assets/screenshots/example-diagram.png)

Models sometimes write Mermaid that does not parse, and then the answer shows the code and the
error instead of a picture. Asking for simple labels, or pressing the retry button, usually fixes it.

### Chart and data file with Hermes Agent

With [Hermes Agent](hermes-agent.md) chosen, ask for a calculation and a picture:

> Use your terminal and Python's matplotlib to draw a bar chart of these monthly sales: Jan 10,
> Feb 12, Mar 7. Save it as /workspace/sales.png and the data as /workspace/sales.csv, then give
> me both files with your attach_file tool.

![A bar chart and its CSV file attached to the answer](../assets/screenshots/hermes-chart.png)

### Pivot table and a presentation from your workbooks

Attach two or more spreadsheets to a Hermes message and ask for a combined result:

> Using pandas in your terminal, build a pivot table of sales by region and month from the two
> workbooks I attached, save it as /workspace/pivot.xlsx, and make a PowerPoint deck
> /workspace/sales.pptx with a bar chart of it. Give me both files with your attach_file tool,
> then reply with only the total sales of the North region as a number.

![Hermes's answer: the number, the pivot workbook and the deck](../assets/screenshots/hermes-pivot.png)

The answer is the requested number, with `pivot.xlsx` and `sales.pptx` ready to download.

### A web app prototype you can open

> Build a small Flask web app with one page that shows a list of three tasks and a form to add
> one. Test it with pytest, then start it and check the page in headless Chromium with
> Playwright, adding a task. Attach a screenshot of the page with the added task and the project
> as one ZIP with a README.md on how to run it.

![The prototype's screenshot and the project ZIP](../assets/screenshots/hermes-prototype.png)

Hermes wrote the code and its tests, ran them, looked at the page in a headless browser and
handed back the project. A follow-up asks it to keep the app running and share it, and an
**Open prototype** card appears:

![The Open prototype card](../assets/screenshots/hermes-preview-card.png)

![The running prototype in its own tab](../assets/screenshots/hermes-prototype-open.png)

### Tips for good results

- Say the shape of the answer you want (a table, three bullets, a ZIP) and the audience.
- Put the material in the message or attach it, rather than assuming the assistant knows it.
- Ask for the check as well as the work ("test it", "name any gaps").
- Start a new chat for an unrelated task; a long conversation carries everything before it.
- Treat answers as drafts. The assistant can be wrong, and agents act with the access you have.

## Folders

Folders keep your conversations in order. They are yours alone: nobody else sees them,
and a folder changes nothing about how its conversations answer.

- **Create** a folder with the button next to **Folders** in the sidebar. A folder's menu
  adds a subfolder; folders nest one level deep. Names are up to 100 characters and
  unique among neighbouring folders, ignoring case. You can have up to 200 folders.
- **File a conversation** by dragging it onto a folder, or with **Move to folder** in its
  menu, which also works with a keyboard or on a touch screen. A conversation is in one
  folder at a time, and it leaves the sidebar's recent list while it is there.
- **Take it out** by dragging it back onto the recent list, or choose **No folder** in
  **Move to folder**.
- A folder's menu also renames and moves it. **Delete folder** removes the folder and its
  subfolders; their conversations are kept and return to the recent list.

The folders you leave open stay open in the same browser.

## History

The **History** page has two tabs. **My conversations** lists yours, newest first; open one
to continue it.
A conversation in a folder shows the folder, and once you have folders, **Show** narrows
the list to one folder or to the conversations outside folders. A folder's filter shows
that folder only, not its subfolders.
Conversations are private to you unless you [share](#sharing-a-conversation) one or put it
in a [team space](#team-spaces). Your
administrator may archive old conversations under the organization's
retention policy.

## Sharing a conversation

You can let colleagues read a conversation, or take part in it. This needs the **Share
conversations** permission; ask your administrator if you do not see **Share**.

- Choose **Share** in the conversation's menu and find people or groups of your
  organization by name or e-mail. A conversation can be shared with up to 50 of them.
- They see **everything in the conversation**: later messages too, and what was obtained
  with your permissions before you shared it, such as answers drawn from a knowledge base
  they cannot open. Sharing gives them no access to that knowledge base, your skills or
  your models.
- While a conversation is shared, new turns in it use only the agents, skills, knowledge
  bases and workflows that **everyone who can read it** can use too, you included. An agent
  that relies on something a reader cannot open is refused: ask your administrator to grant
  it, or stop sharing, or continue in a conversation of your own. Files attached to the
  conversation and your choice of model are not affected.
- Each person or group is a **viewer** or a **participant**, which you set beside their
  name. A viewer can read and copy, not write, answer questions or open an app preview. A
  **participant** can also send messages: each is answered on the model and agent you chose
  for the conversation, using the participant's own access, and counts against their quota.
  They answer the questions of their own messages only, and can stop their own answer; you
  can stop any. They cannot change the conversation's settings, attach files, run workflows
  or rename and delete it, and a Hermes Agent conversation can be shared for reading only.
  One answer is written at a time; a message sent meanwhile is refused until it ends. Your
  system prompt, token counts, costs and folders are not shown to anyone.
- A shared conversation is marked in your lists. To end access, open **Share** again and
  remove the person or group. Copies they have already made stay theirs.
- Your administrator can see who you share with and end it, without seeing the title or
  the content.

## Team spaces

A space is a place where a team keeps conversations together. People and groups are its
**members**, each with a role, and every conversation put into the space is read, and
written in, by them as if its owner had shared it with each of them.

![The Spaces page with two spaces and the role in each](../assets/screenshots/spaces-list.png)

- **Spaces** in the sidebar lists the spaces you are in, directly or through a group, with
  your role. **New space** appears only if your administrator gave you the **Create team
  spaces** permission; being a member needs none, only the right to send chat messages.
- Roles: a **manager** looks after the space (members, taking conversations out, renaming,
  deleting it); a **participant** reads and writes; a **viewer** only reads. A group is never
  a manager, a space keeps at least one manager, and it has at most 200 members. If you are
  in a space through a group and also named yourself, the stronger role counts. A manager is
  not the owner of the others' conversations: they cannot rename, delete or change them.
- Put your own conversation in a space with **Add to space** in its menu (this needs the
  **Share conversations** permission, and you must be a manager or participant of the space).
  A conversation is in at most one space, and its space is shown in the chat header.

  ![The dialog of Add to space, with what the members will read](../assets/screenshots/add-to-space.png)

  ![A conversation in a space, with the space in its header](../assets/screenshots/space-chat.png)
 Every
  member reads **the whole history**, including what happened before they joined, and it is
  not hidden from a person who joins later. Take it out with the same menu or from the
  space's page; the owner or a manager can do it.
- A conversation of yours in a space still shows as shared in your lists. Members open it in
  the shared view, with the same rules as for a [shared conversation](#conversations-shared-with-you):
  a participant writes, a viewer reads, a Hermes Agent conversation is read-only.
- The rule for what a turn may use is unchanged: only agents, skills, knowledge bases and
  workflows that you **and every member of the space** can use. Adding a person to a space
  therefore changes what the space's conversations may use, from the next message on; the
  space's page tells you how many conversations an added member affects before you save.
  If a conversation also has its own shares, the strongest role of each person counts.
- A space's page shows its conversations and its members, each with a role, and, for a
  manager, the buttons to rename or delete it and to take a conversation out.

  ![A space's page: its conversation and its members with their roles](../assets/screenshots/space-view.png)

- Deleting a space does not delete its conversations; they stay with their owners.
- Your administrator can see the spaces, their sizes and members, and delete a space or name
  a manager when it has none, without seeing any title or content.

### Conversations shared with you

**History → Shared with me** lists them. Opening one shows it with the name of its owner and
of whoever wrote each message. New messages appear within a few seconds while the page is
open, and while an answer is being written you see whose message it is.

As a viewer the conversation is read-only. As a participant you also get a box to write in
below it. If it cannot answer you, you are told why: another message is being answered, or
the conversation uses a model, agent or skill that you or another reader may not use, or your
access has ended. The owner sees the same, and a message you send appears in their chat.

**Continue in my copy** makes a conversation of your own with the same messages, images
and files, which you continue under your own permissions and quota. Nothing you do there
reaches the original. A copy does not take over the system prompt, agent, knowledge
bases, skills or Hermes Agent workspace; if you may not use the model, your
organization's default is used and you are told. The files count as your uploads, so a
conversation with more than 20 of them, over 200 MB of files or over 2,000 messages
cannot be copied.

## Settings

![Settings, with the Hermes Agent sections](../assets/screenshots/settings-hermes.png)

| Setting | Effect |
|---|---|
| Default model | The model for new conversations when you pick none; "Organization default" follows your administrator's choice |
| Send messages with Enter | Off means Enter adds a line |
| Show message times | Timestamps next to messages |
| Collapse the sidebar | Start with the sidebar collapsed |
| Hermes Agent memory | What Hermes keeps about you across conversations; **Clear memory** erases it |
| Hermes Agent skills | Skills Hermes wrote for itself in your conversations, with their review status; you can withdraw one |

The last two sections appear only when Hermes Agent is available to you.

## What you can see

Access is default-deny. Your organization gives you **capabilities** (what you may
do: send chat messages, create agents, knowledge bases or skills, use the web,
generate images, use Hermes Agent, share conversations) and **resource grants** (which models, skills,
knowledge bases, agents and workflows you may use). Out of the box a member can send
chat messages and use what has been granted to them. If something you need is missing,
ask your administrator.

## Usage limits

Your organization has a monthly allowance of requests and tokens, counted per calendar
month in UTC. When it is used up, new requests are refused until the month changes
or an administrator raises it. Ordinary requests are also rate-limited per user (300
per minute by default, 30 per minute for chat streams); if you hit that, wait a moment.

## Privacy

Prompts, attached documents and files can be stored with your conversation and may be
visible to platform operators and, where observability capture is on, in their
monitoring tools. Do not share secrets or personal data you would not give your
administrator.
