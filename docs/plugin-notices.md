# Notices of a plugin

A plugin that needs a person to know something sends a notice. The hub stores it as a notification of that member,
which shows in their Inbox and the bell, and hands it to each channel the member turned on: Telegram, a chat bridge of
a core plugin, push to their devices. The plugin says who should know; the member's settings decide where the notice
goes (`docs/notifications.md`).

The hub feature tasks follows every step below: the notice `tasks_assigned` tells a member someone put them in a slot
of a task (`evo_agents/hub/server/tasks/service/notices.py`, tested in
`tests/hub/test_tasks_notices.py`). The fixture `tests/fixtures/core_plugins/northwind_ledger` is the smallest core
plugin that sends one.

## Which way a plugin sends

| Plugin | Sends with | Kind of the notice |
| --- | --- | --- |
| core plugin: a feature of the hub, or a package the hub's image installs | `core_plugin_api.notify` in its own transaction | its own kinds, declared in its manifest (`notice_kinds`) |
| isolated plugin: a backend the plugin host runs | `POST /v1/plugin-api/projects/{project}/notifications`, granted `notifications:send` (`docs/plugins.md`, Notifications from a plugin) | `plugin_notice`, shared by every isolated plugin and told apart by `topic` |
| the hub's own code, not a plugin | `NOTIFIER.notify` | a kind of `runs.NOTICE_KINDS` |

A member's settings work per kind. Every isolated plugin shares `plugin_notice`, so a member who wants one plugin's
notices and not another's cannot tell them apart. When members will want to choose for each event of a plugin, the
plugin is a core plugin and declares a kind for each event.

## A core plugin, step by step

### 1. Declare the kind

```python
NOTICE_KINDS = (
    {
        "name": "tasks_assigned",
        "title": "A task was assigned to you",
        "description": "Someone put you in a slot of a task (assignee, BA, QA or Dev), or an import named you in tasks.",
        "default_tier": "now",
    },
)

MANIFEST = {
    ...,
    "contributes": {..., "notice_kinds": [dict(kind) for kind in NOTICE_KINDS]},
}
```

- `name` starts with the plugin's table prefix: its id with `_` for `-`, then `_` (`tasks_`, `northwind_ledger_`).
  The manifest is refused otherwise (`evo_agents.plugins.manifest`, `PrefixedValidator`).
- One kind for each event a member may want to turn off on its own. A kind that covers "everything this plugin does"
  leaves members nothing to choose.
- `title` names the event as the member sees it ("A task was assigned to you"); `description` says when the plugin
  sends it.
- The web names a kind on the Notifications page and in the Inbox with its own words (`inbox.noticeKind` of
  `web/messages/en.json` and `vi.json`), and shows a kind it has no words for by its name, `deliverables_run_done`
  say. A feature of the hub adds its kinds there in the same change, with an icon in `NOTICE_LOOK` of
  `web/src/components/inbox/badges.tsx`: that map must hold every kind the messages name, or the web's build fails. A
  core plugin of another package cannot add words yet.
- `default_tier` is how members' chat channels treat the kind until someone chooses (core plugin API 1.10): `now` for
  an event that asks the member to act (a task to do, a question to answer), `digest` for progress they only follow,
  `off` for what belongs in the Inbox alone. Left out, it is `digest`.
- No migration: `notifications.notice_kind` takes any name of that shape (schema 0153). The hub records the manifest
  of every core plugin of its image as it starts, so a kind added in a release is live once that release is deployed.
- `core_plugin_api.notify` refuses a kind the installed manifest does not declare.

### 2. Decide who is told

- The members the event is about: the person given the work, asked the question, waiting on the result. A project's
  admins or a whole role only when the event is theirs to act on.
- Never the member who caused the event. Someone who assigns a task to themselves does not need to be told.
- At most 500 members a call. The hub leaves out a member without a grant on the project, so a plugin need not check
  grants itself.

### 3. Send it in the transaction that makes the change

```python
import evo_agents.hub.server.core_plugin_api as hub

sent = await hub.notify(
    conn,                      # the transaction that wrote the change
    hub.plugin(__name__),      # the plugin's handle
    project,                   # the project's name
    "tasks_assigned",          # a kind the manifest declares
    users=[user_id, ...],
    title="T-42 assigned to you",
    body="alice assigned you T-42: Pay by card",
    link="/p/shop/x/tasks/board/T-42",
    details={"task": "T-42", "slots": ["assignee"], "by": "alice"},
)
```

The notice is a row of the outbox written in the caller's transaction: it goes out once that transaction commits, and
a change the hub refuses or rolls back tells nobody. Send from the code that makes the change, not from a job that
looks for changes later.

### 4. Send it once

A delivery of an event, a retried job or a second click must not tell the member twice. Either:

- Tie the notice to a write that happens once. tasks tells a member when the row that puts them in a slot is written,
  and only when they did not hold that slot before, so editing a task again tells nobody.
- Keep a row per notice sent, unique on what the notice is about, written in the same transaction. A plugin that
  reacts to the hub's events, which arrive at least once, does this: the plugin deliverables keeps
  `(project, run, kind, ref)` and sends nothing when it finds the row.

### 5. Gather a bulk change

An action that touches many items tells each member once. An import of 200 tasks sends one notice to each person it
names ("12 tasks assigned to you"), listing the first refs and linking to a page that lists them all. tasks gathers
them in a `Batch` while the import writes and sends at the end, in the same transaction.

### 6. Write for the member

- `title`: one line of at most 200 characters, from the member's side ("T-42 assigned to you", not "Task updated").
  A chat channel shows it as the message's first line.
- `body`: who did what, and the one fact the member needs to decide whether to open it.
- `link`: a path of the hub's web, `/p/<project>/x/<plugin>/...` or `/p/<project>`. It opens the item itself, not the
  plugin's front page.
- `details`: the facts as JSON (ids, refs, logins, counts), which the Inbox keeps with the notice and tests read. No
  secret, no text the member's grant does not reach. Two keys change routing (API 1.10):
  - `details[hub.NOTICE_GROUP]`: the item the notice belongs to (a task's ref, a deliverable's code). Notices of one
    group to one member within 10 minutes reach a chat channel as one message.
  - `details[hub.NOTICE_AUDIENCE] = hub.WATCHER`: the member gets it only because they watch the work, not because it
    is theirs. It then reaches their chat channels and devices only when they chose to watch all.
- Labels: an item can carry a label above some members' grants. Leave its title and text out of the notice for those
  members and send the ref alone; tasks checks each recipient's grant against the task's label through the project's
  hub sink. Chat channels withhold the content of a notice of a restricted project on their own
  (`docs/notifications.md`).

### 7. Never let a notice undo the work

`notify` raises `Refused` when the project no longer enables the plugin, and `ValueError` for a kind or a link it
does not take. A refusal is logged and the change goes on: a missed notice must not lose a task, a question or an
answer. A `ValueError` is a bug of the plugin and should fail its tests.

### 8. Test it

Read the recipient's Inbox through the API, as `tests/hub/test_tasks_notices.py` does:

```python
answer = client.get("/v1/me/notifications", params={"kind": "notice"}, headers=headers)
found = [n for n in answer.json()["notifications"] if n["notice_kind"] == "tasks_assigned"]
```

Cover at least: the member the event is about gets one notice with its title, body, link and details; the member who
caused it gets none; doing it again sends nothing; a member whose grant does not reach the item gets no title; a bulk
change sends one notice a member.

## What members choose

Every notification reaches the Inbox. On each chat channel a member linked, each kind is `now`, `digest` or `off`, and
the first that holds wins: the member's own choice on the Notifications page, then the default the project's admins set
for the project, then the plugin's `default_tier`. Digests go out at the member's digest times (08:30, 12:00 and 17:30
by default), and quiet hours hold per channel. Push to devices keeps its own tiers. The rules are in
`docs/notifications.md`, Channel tiers.

A plugin never works around these choices: it does not send to Telegram or another channel itself to reach someone who
turned a kind off.

## Checklist

- The kind is in the manifest's `notice_kinds`, with the table prefix, a title, a description and a `default_tier`.
- The recipients are the members the event is about, never its actor.
- `notify` runs in the transaction of the change.
- A retry, a second event or an edit that changes nothing sends no second notice.
- A bulk action sends one notice a member.
- The link opens the item; the details hold no secret; a member who may not read the item gets no title.
- A `Refused` is logged, not raised to the member.
- A test reads the Inbox of the recipient and of the actor.
