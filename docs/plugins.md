# Plugins: the plugin/1 protocol and the plugin host

This is the reference for what a plugin's code does on a hub: the extension points it contributes to, the backend of
an isolated plugin, the protocol that backend speaks, where it runs, the permissions a plugin asks for, and how its
author checks and signs it. The store, the manifest, signatures, enabling in a project and config are in
`docs/hub.md`, section Plugins; a hub for a client, with its own publishers and plugins, in `docs/hub-deployment.md`.

A plugin is core or isolated (`tier` in the manifest). A **core** plugin is a Python package in the hub's image; its
contributions run in the api and the worker processes. An **isolated** plugin, the default, carries a **backend**: a
program the hub runs outside its own processes, in a plugin host, and reaches over the `plugin/1` protocol. An isolated
plugin never runs Python in the hub; it serves its routes, MCP tools, jobs, events and channels from its backend, and
its pages run in a sandboxed iframe that reaches the hub only through the bridge `evo-plugin/1` (section Pages).

## The backend and its manifest

An isolated plugin that serves any extension point declares a `backend` in `evo-plugin.json`:

```json
{
  "id": "sandbox",
  "version": "1.2.0",
  "tier": "isolated",
  "backend": { "runtime": "python", "entry": "backend/main.py", "requirements": "backend/requirements.txt" }
}
```

- `runtime` is `python`, the only runtime of plugin API 1; the host runs the entry with a Python of its own release.
- `entry` is the program inside the bundle, run as `__main__`.
- `requirements` is an optional requirements file inside the bundle, and the wheels it names sit in a `wheels/`
  directory next to it. The host installs them into the plugin's own virtual environment from those wheels and from
  nothing else (no index, no URL, no directory, no source distribution), so installing runs none of the plugin's
  code.

The paths stay inside the bundle. A core plugin has no backend; an isolated plugin that only contributes pages and
config may omit it.

The host reads the requirements file before pip does and refuses it at the first line that is not one requirement of
this form: `name==version` followed by at least one `--hash=sha256:<64 hex>`. A backslash at the end of a line
continues it and `#` starts a comment, so the output of `uv pip compile --generate-hashes` or `pip-compile
--generate-hashes` passes as it is. Options (`-r`, `-c`, `-e`, `--index-url`, `--find-links`), paths, URLs, extras and
markers are refused, since each of them makes pip read another file, reach the network or run a build backend. The
version is a PEP 440 version in its normalized form (`1.2.3`, `1.0rc1`, `2.0.post1`, `2.1.0+cpu`), and never one that
ends like an archive (`.tar.gz`, `.zip`, `.whl` and the others pip knows): pip reads `foo==1.tar.gz` or `foo==1+x.zip`
as a file of its current directory and builds it. pip then reads a copy the host wrote, with `--no-index --find-links
<wheels> --only-binary=:all: --require-hashes`, under the backend's own user, in an empty directory of root's:

```text
backend/requirements.txt    httpx==0.28.1 --hash=sha256:...   (and every dependency, pinned and hashed)
backend/wheels/             httpx-0.28.1-py3-none-any.whl, ...
```

`pip download --only-binary=:all: -d backend/wheels -r backend/requirements.txt`, run for the platform of the hub's
image (Linux, the image's Python), fills the directory.

## The plugin/1 protocol

The host starts the backend and speaks JSON-RPC 2.0 to it, one JSON object per line in UTF-8: the host's requests on
the backend's stdin, the backend's responses on its stdout. **stderr is for logs only**; anything else on stdout
breaks the protocol. Every request has an id and gets one response with that id; the backend may answer in any order.
plugin/1 has no request from the backend to the host: a backend that needs the hub calls the hub's HTTP API with the
token `initialize` gave it. The definitions are in `evo_agents.plugins.protocol` (`PARAMS`, `RESULTS`).

Methods:

- **`initialize`** (first, once): the protocol, the plugin's id and version, the hub's URL and the plugin's token, the
  effective config of the hub's own layer (`instance`) and of each project that enabled it (`projects`) with the
  secret fields decrypted, and what each project granted (`grants`). The result names the protocol and the plugin
  back, and lists the MCP tools the backend serves, each with an input schema.
- **`ping`**: an empty object, while the backend serves.
- **`route`**, **`tool`**, **`job`**, **`event`**, **`channel`**: one call to a contribution to that extension point,
  naming the contribution and the project (section Extension points says when the hub makes each). Their params are
  open objects, so a later minor version of plugin/1 adds keys without a new major: a `job` names the projects that
  enable the plugin (`projects`), an `event` its kind (`kind`), and an `event` or a `channel` the hub's id of the
  delivery (`delivery`), the same on every try.
- **`shutdown`**: an empty object, then the backend exits; the host kills it if it does not.

Errors are JSON-RPC's: `-32700` for a line that is not JSON, `-32600` for a message that is not a request, `-32601`
for an unknown method, `-32602` for bad params, `-32603` for the backend's own failure; `-32000` to `-32099` are the
backend's to define.

A minimal backend, standard library only, is `tests/fixtures/plugins/sample/backend/main.py`.

## Where a backend runs, and the secret boundary

The backends run in the **plugin host**, `evo-agents hub plugin-host`, a service apart from the api and the worker
that holds **none** of the hub's variables: not `EVO_HUB_DSN`, not `EVO_HUB_SECRETS_KEY`, not the blob store keys. It
is given the hub's URL, the shared secret `EVO_HUB_PLUGIN_HOST_TOKEN` and a data directory, and nothing else. In the
compose file it is the `plugins` service, built from the same image, running as root with only the capabilities
SETUID, SETGID, CHOWN and KILL, `no-new-privileges`, an init as pid 1, its own volume at `/plugins`, and limits on its
CPUs, memory and processes (`EVO_HUB_PLUGINS_CPUS`, `EVO_HUB_PLUGINS_MEMORY`, `EVO_HUB_PLUGINS_PIDS`). The default
of 2048 processes lets fifteen backends sit at their own limit of 128 and still leaves 128 to the host, whose kill of
a plugin's processes starts no process at all.

**Each backend runs under a user of its own**, `UID_BASE` (200000) plus the plugin's id on the hub, with a group of
the same number and no other group. The host gives one only as root, and a host that is not root **refuses to start
a backend** (its state says why), unless it is started with `--allow-shared-user` on a developer's machine. The users
below 200000, from 100000 on, are the killers' (below), so a plugin whose id is 100000 or more gets none: the hub
refuses to install its backend and the host starts none. Under a
shared user the backends' environments and arguments stay apart, but their files, the host's `/proc` (its environment
holds the shared secret) and each other's `/proc` in the moment after exec do not; `evo-agents plugin test` runs the
author's own plugin that way. `evo_agents.plugins.environment.isolation` says which mode is in force (`uid` or
`process`), and so does each backend's state.

For each plugin at a version, under the host's data directory:

- `code/<name>/<version>/` holds the bundle's files, written by the host, read-only; the directory is root's with the
  plugin's group, mode 0750, so another backend cannot even list it;
- `envs/<name>/<version>/` is its own virtual environment, built with `python -m venv --without-pip`, then filled by
  pip running under the backend's user from the bundle's wheels; afterwards the host makes root own every file pip
  wrote (following no link), removes every link and set-id file of that user, which pip never writes, resets the
  modes (0755 for a directory, no write but root's for a file), and the directory is root's with the plugin's group,
  mode 0750. The marker of a directory written whole (`.evo-ready`) is created, never opened through a link;
- `data/<name>/` is the one directory the backend writes, its `HOME` and, under `tmp`, its `TMPDIR`, owned by its user
  with mode 0700. The host has neither CAP_FOWNER nor CAP_DAC_OVERRIDE, so at each start it takes the directory back
  (chown to root), sets the modes as owner, replaces a `tmp` that is not a directory, and hands both back.

The host builds each backend's environment **from nothing** (`evo_agents.plugins.environment.backend_env`): `PATH`,
`HOME`, `TMPDIR`, `LANG`, `VIRTUAL_ENV` and the plugin's name, version and protocol, and no more. Nothing of the
host's environment reaches a backend, so even a host started by mistake with a hub variable does not pass it on. A
backend's secrets arrive only in `initialize`, on its stdin, and are its own plugin's: the hub decrypts the secret
config fields where the key is and never puts another plugin's secret in a backend's payload.

A backend starts through a **trampoline**, the host's own Python run isolated (`-I -S`, so no `.pth` file and nothing
of the current directory runs). Still as root, it first closes every file descriptor but 0, 1 and 2: uvloop (the loop
uvicorn picks when uvicorn[standard] is installed) ignores `close_fds`, so a descriptor the host holds, or a copy of
the backend's own pipes, would otherwise reach the plugin. Then it takes the backend's user and group itself, with no
other group, and exits 71 unless it holds exactly them as its real, effective and saved IDs with no capability left;
the host passes no user to the event loop's `subprocess_exec`, which uvloop would refuse. A backend that keeps the
host's user (isolation `process`) never runs with root as its real, effective or saved user, nor with a capability:
the trampoline refuses, except for `evo-agents plugin test`, which runs the author's own plugin and says so. Then it changes into the data directory and sets the resource limits
before any code of the plugin runs, and execs the environment's Python (`-I`). The limits are no core file, 1024 open
files, 4 GiB of address space per process and 128 processes and threads for the plugin's user. Then a **launcher**
marks the backend **not dumpable** (`prctl(PR_SET_DUMPABLE, 0)`) and runs the entry; the host marks itself the same
way at start.

Stopping a backend kills its process group and then every process of its user, again until `/proc` shows none, so a
child that left the group with `setsid()` goes too. The host does it **itself, as root** (CAP_KILL): pass after pass
over `/proc`, it sends SIGSTOP to every process whose real or saved user is the plugin's, until a pass finds none of
them running, then SIGKILL to each. It signals each process through a descriptor of its `/proc` directory, taken
before it reads the status there (a pidfd for `pidfd_send_signal`), so a pid freed and taken again never gets the
signal. A stopped process forks nothing and signals nothing, and no process of the plugin may signal, renice, move to
another CPU or trace the host, whose user is root; SIGSTOP and SIGKILL can be neither caught nor blocked. So neither
signals nor tricks with scheduling delay the kill, and it needs no new process, so it works with the service at its
pids limit. What a pass cannot catch is a chain of processes each forking the next and exiting at once; for that a
**killer** then calls `kill(-1)`, which reaches every process its user may signal at once (a fork under way fails
rather than leave a child). The killer's effective user is the plugin's, so it may signal every process of the plugin,
but its real and saved user is one of its own (100000 plus the plugin's id), so no process of the plugin may signal
it; whatever it meets, it is killed after 10 seconds and its round fails. One kill gives up after 30 seconds in all,
however many processes escape its rounds, and the caller tries again on its own schedule. A child a backend makes
with `clone(CLONE_PARENT)` is the host's child, which nothing else waits for: once it has ended, the host reaps it
when it stops the backend and before the next start, so it holds no pid, nor one of the processes the user's limit
allows. Placing runs in a thread that cancelling a start does not end, so stopping also kills pip and waits for that
thread, and the backend that replaces one, under the same user, starts only then. A plugin no longer installed is
stopped in the background, so its stop holds neither the loop that keeps the other plugins running nor any of them;
while processes of its user outlive that stop, or the stop fails with an error, the host kills them again with a
backoff until `/proc` shows none, and its state in the host's status, which reaches `GET /v1/plugins/{name}/backend`,
says so. A start that cannot kill every process of the plugin's user places nothing and starts nothing: it backs
off. Why a backend is down, a failed start's text included, is for a hub admin, in the
backend's status; a project member calling the plugin reads only that its backend is not running now.

The doors a secret could leave by, and what shuts each:

| Door | Shut by |
| --- | --- |
| the backend's environment and arguments | built from nothing; secrets only on stdin |
| a file descriptor of the host's | the trampoline closes all but 0, 1 and 2, as root, before the plugin's code runs |
| `/proc` of the host, docker-init, the api or another backend | another user's process (and not dumpable); the api and worker are other containers |
| another plugin's code, environment or data | root's files of mode 0750 with that plugin's group; data 0700 of another user |
| a requirements line that runs code or reads a file | only `name==version --hash=...` lines, a copy the host writes, pip under the backend's user |
| the host's HTTP port, which backends share a network with | the shared secret; the api may call only `ping` and the points' methods, never `initialize` or `shutdown` |
| the api's routes for the host | outside `/v1` (`/internal/plugin-host/`), which the reverse proxy does not forward, and the shared secret |

A hostile plugin that tries every door and reports what it reads, writes and may signal is
`tests/fixtures/plugins/hostile`. `tests/plugins/test_plugin_isolation.py` proves it reads nothing, and
`tests/plugins/test_plugin_isolation_root.py`, which CI's `plugin-host-root` job runs as root in the hub's image with
the service's capabilities and a fresh volume at `/plugins`, proves it also writes into no other plugin's directories
and signals no process of another user, that pip runs under the backend's user, and that stopping a backend leaves no
process of its user behind, even with a process of that user stopping every other one, or a hundred spinning on
one CPU while others demote whatever kills them.

### The hub token of a backend

The hub mints a backend's token when the host is about to start it, and only then: the host pulls the plugins and
their payloads from `GET /internal/plugin-host/plugins`, which mints nothing, and asks
`POST /internal/plugin-host/plugins/{name}/token` just before each start, which revokes the plugin's older tokens.
A pull that finds nothing changed restarts nothing. Removing a plugin, or the hub turning it off, revokes its tokens at
once, and the host stops its backend at its next pull (every 60 seconds). Minting locks the plugin's row as both of
those do, so neither can slip between minting's read and its insert, and a token opens nothing once its plugin is not
installed or is turned off, whatever its own row says. A plugin's token is not a user token and never signs in: only the
plugin API under `/v1/plugin-api/` takes it (a backend hands tasks to its agent types there, section Agent types), and
each request may do only what the plugin's installed version asks for and the project granted. When the hub calls a
plugin, the extension points check on that call that the plugin is installed, turned on, enabled by the project and
granted what the call needs (section Extension points).

## Crashes, hangs and restarts

The api calls the host with a timeout of its own, so a backend that hangs never holds an api request open past it: the
host (`evo_agents.plugins.host`) fails the call with `BackendUnavailable` and the api answers a 503. A backend starts
in a task of its own as soon as the host places it, so placing a bundle and installing its wheels never holds a call
either: a call waits for a start at most its own timeout. A backend that crashes or hangs is stopped and started
again after a backoff (1 s, 2 s, 5 s, 15 s, 30 s, then 60 s), every process of its user killed so nothing it spawned
lingers; the host checks every 5 seconds for a backend whose backoff has passed. The host reports each backend's state to the hub, which a hub admin reads:

```sh
curl -H "authorization: bearer $TOKEN" https://hub.example.org/v1/plugins/sandbox/backend
# {"plugin": "sandbox", "state": "running" | "starting" | "placing" | "backoff", "isolation": "uid",
#  "pid": 1234, "restarts": 0, "error": null, "started_at": "...", "retry_at": null, "reported_at": "..."}
```

## Permissions

A manifest lists the permissions the plugin asks for (`permissions`), from a fixed set
(`evo_agents.plugins.manifest.PERMISSIONS`). An admin of a project reads each one in words before enabling the
plugin, and enabling grants exactly that list (`docs/hub.md`, section Plugins in a project). What a plugin may do in a
project is what the project granted that its installed version still asks for, checked on every call:

| Permission | The admin reads | Opens in this release |
| --- | --- | --- |
| `runs:read` | read the project's runs, their events and their outcomes | the `run.state` events; the bridge's `runs.list` and `runs.get` |
| `plans:read` | read the project's plans | the `plan.step` events; the bridge's `plans.list` and `plans.get` |
| `chats:read` | read the project's group chats | the `chat.message` events; a core plugin's `read_message` and `chat_history_items` (section The core plugin API); `GET /v1/plugin-api/projects/{project}/chats/{chat}/messages?thread=`, the messages of a thread (section Messages of a plugin) |
| `memories:read` | read the project's memories | the bridge's `memories.list` |
| `notifications:send` | send notifications to the project's members | an isolated plugin's channel, which gets the project's notifications; `POST /v1/plugin-api/projects/{project}/notifications`, which sends a notice to members (section Notifications from a plugin) |
| `runs:dispatch` | dispatch runs in the project | handing tasks to the plugin's own agent types the project enabled, through the hub's API for plugins, the `task.result` events, and the summary and outputs of those task runs (section Agent types) |
| `chats:write` | post messages in the project's group chats | a core plugin's `open_direct_chat` and `send_message`, as a member whose channel it is (section The core plugin API); `POST /v1/plugin-api/projects/{project}/chats/{chat}/messages`, an isolated plugin's message in the name of the admin who granted it its permissions (section Messages of a plugin) |
| `canvas:read` | read the project's Lean Canvases: each claim's revs and each approved baseline | the `canvas.claim` and `canvas.baseline` events |
| `signals:read` | read the project's signals: each batch the hub takes | the `signal.posted` events |
| `srs:read` | read the project's SRS documents: each version approved, with the codes of the items it changed, and each use case approved | the `srs.version.approved` and `srs.use_case.approved` events; `GET /v1/plugin-api/projects/{project}/srs/{slug}/use-cases` (section Tasks and documents of a plugin) |
| `tasks:read` | read the project's tasks: each status a task takes, with what the task links to | the `tasks.status` events |
| `records:use` | keep records of its own in the project, for the people it serves | the plugin's records (section Records): `/v1/plugin-api/projects/{project}/records/...` for its backend, the bridge's `records.*` for its pages |
| `tasks:write` | create tasks in the project, each under a key of its own, and change and comment on the tasks it created, in the name of the admin who granted it its permissions | `/v1/plugin-api/projects/{project}/board/tasks/...` (section Tasks and documents of a plugin) |
| `docs:write` | save documents of the project whose slug starts with its id, with their images, in the name of the admin who granted it its permissions | `/v1/plugin-api/projects/{project}/docs/...` (section Tasks and documents of a plugin) |

A plugin's routes, MCP tools, jobs and pages need no permission: they work in every project that enabled the plugin,
for the callers the hub lets through (sections Extension points and Pages).

## Extension points

A plugin contributes to the hub's extension points in its manifest (`contributes`). A **core** plugin names the Python
of each contribution (`python`, `module:attribute`), which runs in the api or the job worker; an **isolated** plugin's
contribution runs in its backend, which the hub calls through the plugin host with the matching plugin/1 method. Both
tiers take the same params and give the same results: the hub calls a core plugin's function as `handler(params,
context)` with plugin/1's params and a `CoreContext` (the plugin, the hub's engine for its own tables, the config, the
project), and checks every result against `plugin/1`'s `RESULTS` whichever tier answered, so a result the hub cannot
use reaches no caller (`evo_agents.hub.plugin.calls`).

**Every extension point has a version of its own** (`evo_agents.plugins.compat.POINT_VERSIONS`), the keys a
contribution takes and the calls the hub makes for it. A contribution names the version it is written against with
`api` (1 when it names none); a release that does not serve it refuses the plugin at publishing and installing as
incompatible, and turns it off if a hub upgrade drops it. This release serves version 1 of every point:

| Point | Keys of version 1 | Core | Isolated |
| --- | --- | --- | --- |
| `channels` | `name`, `title`, `icon` (a data URI of an SVG or PNG image in base64, at most 32 KiB) | a `notifications.Channel` class for the members' channels of kind `name`; members' notification settings show `title` and `icon` for the kind | every notification of a project that enabled it and granted `notifications:send` |
| `routes` | `name`, `methods` (isolated), `prefix` (core) | a FastAPI `APIRouter`, included under `/v1/x/<id>` | `/v1/x/<id>/<project>/<name>` and the paths below it |
| `mcp_tools` | `name`, `description`, `input_schema` | an async function of the `tool` params | method `tool` |
| `jobs` | `name`, `cron` | an async function of the `job` params | method `job` |
| `events` | `name`, `on` | an async function of the `event` params | method `event` |
| `tables` | `name` | a table of the hub's schema the plugin owns | (core only) |
| `loop_rules` | `name`, `python`, `on`, `emits`, `schedule`, `kinds` (each `kind`, `run` `task` or `job`, `agent_type` for a task) | an async function of `{project, project_id, rule, event, now, items, goals}` that answers the work items and moves a rule of the Loop makes (section Loop rules) | (core only) |
| `kg_sources` | `name` (at most one) | an async function of `{source, project}` that answers the kg/1 items and code patterns of the source `plugin.<id>` of each build of the project's knowledge graph, and optionally its cursor and `problems`, at most 50 lines of what it left out of the graph and how to fix it, which the build keeps in `kg_builds.coverage.problems` (`evo_agents.hub.kg.sources.plugins`). An item's label is its row's, as the hub stores labels: one naming another project in `projects` leaves the item out, and its `audience` is kept, so only a reader who is every principal of it sees the item | (core only) |
| `pages` | `name`, `title`, `icon`, `menu`, `area`, `entry` | a native page of the hub's web, at `/p/<project>/x/<id>/<name>`; with `ui` in the manifest and an `entry`, an HTML file of the plugin's package, framed in the sandbox as an isolated plugin's (section Pages) | an HTML file of the bundle under `pages/`, framed in a sandbox (section Pages) |
| `runtimes` | `name`, `title`, `acp`, `models`, `secrets`, or `python` (core) | an ACP agent (`acp`), or an adapter class of a runtime of the core, which replaces its built-in adapter on the worker (`python`) | an ACP agent (section Runtimes) |
| `environments` | `name`, `title`, `image`, `network`, `mounts` | a container image a run's agent runs in, chosen by the environment axis of its agent profile | the same (section Environments) |
| `agent_packs` | `name`, `title`, `description` | a directory `packs/<name>/` of the bundle laid out as a Claude Code plugin, which an agent profile attaches at a version of the plugin; a plugin of the hub's image has no bundle to build it from | the same (section Agent packs) |
| `agent_types` | `name`, `title`, `description`, `profile`, `packs`, `environment`, `jobs`, `events`, `pages` | a template of an agent profile with the plugin's own packs, environment, jobs, events and pages it uses, which a project enables and the plugin hands tasks to | the same (section Agent types) |
| `cli` | `name`, `help`, `http` (`method`, `path`), `project`, `args` (each `name`, `type`, `in`, `flag`, `positional`, `choices`, `required`, `repeatable`, `help`, `default`, `metavar`, `values`, `group`), `when` (each `arg`, `http`), `confirm` (`flag`, `text`), `client`, `output` (`json`, `table`, `text`, `render`, `keys`, `schema`) | a command `evo-agents hub <id> <name>`, which the CLI reads from the hub and runs as a call of the plugin's route (section Commands of the CLI) | the same |
| `notice_kinds` | `name` (the plugin's table prefix, then a word), `title`, `description`, `default_tier` (`now`, `digest` or `off`; API 1.10) | a kind of notice the plugin sends with `core_plugin_api.notify`, which members' notification settings list; `default_tier` is the tier members' chat channels give it until the member or the project's admins choose one, `digest` when left out (`docs/notifications.md`, Channel tiers; how a plugin uses it: `docs/plugin-notices.md`) | (core only) |
| `rankers` | `name`, `python` (`module:function`), `sink`, `title`, `description` | a function that puts the hits of `history_search` and `kg_search` in a new order (core plugins only, version 1; section Rankers); the plugin declares `egress`, and `sink` names one of its sinks, left out when it has one |

**Commands of the CLI** (`cli`, version 1). A plugin adds commands to `evo-agents hub <id> <command>` without a
release of the CLI. `GET /v1/cli/plugins` answers any member signed in with `{"version": 1, "plugins": [{"id",
"version", "commands"}]}`, the commands of each plugin installed and turned on, as their manifests declare them, with
an `ETag` (the SHA-256 of the answer) and 304 for a matching `If-None-Match`. The CLI keeps the answer in
`cli-plugins.json` of its login directory (`~/.evo/hub`, `EVO_HUB_HOME`) and builds a parser for each plugin from it;
a `hub` command it has no parser for (a plugin, or a command of a plugin it knows, added since) makes it ask the hub
again before it parses, and a hub it cannot ask leaves the list it kept (`evo_agents.hub.cli.extensions`). A
plugin whose id is a command of the CLI's own is left out. A command is a call of one route of the plugin with the
member's own token: `http.path` below `/v1/x/<id>/`, or below `/v1/x/<id>/<project>/` with `project` true, which adds
`--project`; each argument goes in the path (`{name}`), the query or the JSON body as `in` says, a `file` argument as
the file's text. The answer prints as JSON with `--json`, else as the table of `output.table` (the keys of the objects
of an array answer, or of the array in an object answer with `output.json` `array`), else as the key `output.text` of
an object answer, else as JSON. The list grants nothing: the route checks the caller as any other call. The sample
northwind-ledger has `list`, `add` and `remind`:

```json
{"name": "add", "help": "add an entry to a project's ledger", "http": {"method": "POST", "path": "entries"},
 "project": true, "output": {"text": "id"},
 "args": [{"name": "memo", "type": "string", "in": "body", "positional": true, "required": true},
          {"name": "amount_cents", "type": "integer", "in": "body", "required": true}]}
```

`evo-agents hub northwind-ledger add --project acme rent --amount-cents 1500` then posts `{"memo": "rent",
"amount_cents": 1500}` to `/v1/x/northwind-ledger/acme/entries`.

A command can say more without a release of the CLI either. An argument's `default` is sent when it is left out,
`metavar` is the word of the help, `values` makes a flag take one value per name (`--add KIND VALUE` sends `kind` and
`value`), and flags of the same `group` exclude each other. `when` lists other routes: the first entry whose argument
`arg` is given calls its `http` instead (`resume` with a channel id resumes that channel, without one the whole
project). `confirm` makes the command call nothing unless its switch `flag` is given: the CLI prints `text` on stderr,
`{name}` an argument's value and `{project}` the project, and exits with status 2. With `output.render` `text` the CLI
asks the route for its own words, the query `render=text`, unless `--json` is given, and prints the answer's `text` as it
is (nothing when it is empty), so a plugin words its tables and sentences itself. `output.keys` and `output.schema` name
what `--json` prints and the OpenAPI component of the answer, for the CLI's contract (`evo-agents hub contract print`).
`client` names a client of the CLI's own that runs the command instead of one call: `browser_post` claims the oldest
post queued for a browser, posts it with the CLI's deterministic browser script (`evo_agents/hub/browser/post/core.py`) and
reports it; `browser_login` opens a visible browser on a channel's login page and seals the session the member makes
(section Browser adapter of `docs/marketing-plugin.md` of evo-agents-core-plugins). Both need Playwright with Chromium where the CLI runs.

The core plugins installed with the CLI (entry point group `evo_agents.plugins`) ship their commands in `cli.json`
beside their package's `__init__`, which their manifest's `contributes.cli` also reads. The CLI reads the file without
importing the plugin and needs no hub to list them; over the list it kept they win, so `evo-agents hub crm|pm|marketing`
is the same on every machine and in the CLI's contract.

**Loop rules** (`loop_rules`, version 1; core plugins only). A core plugin adds rules to the Loop beside the core table
of `docs/loop.md`, never in its place. A rule names its handler (`python`), the events it reads (`on`: events of the hub,
or `plugin.<id, - made _>.<name>` of its own, which the plugin records with `hub_events.own_kind` and `hub_events.record`
and lists in `emits`), whether it also reads the clock (`schedule`), and the `kinds` of work items it makes (the growth
kinds `growth_idea`, `growth_draft`, `growth_publish`, `growth_invite`, `growth_review`), each with `run`: `task` (a task
run of the plugin's own agent type `agent_type`) or `job` (the plugin's own code does the work: the work item runs with
no run of the hub, and the plugin moves it). The hub calls `handler(params, context)` for each event a project's Loop
reads and on each tick, in a project that enabled the plugin, and takes `{"effects": [...]}` back: `work` (kind, key,
detail, and the ancestors `goal_id`, `claim_id`, `parent_id`, `use_case`, `task_id`), `move` (one of the plugin's own work
items to `queued`, `watching`, `waiting_human`, `done` or `cancelled`, with a reason of that state, or `failed` to count
a failure) and `note`. Nothing else: the handler writes no row, and an effect that names a kind the rule did not declare,
a work item of another plugin or an ancestor the project lacks is left out and logged. A plugin that makes signals
writes them through the ingest key it holds, as any plugin does; the Loop's `via` values do not change. The manifest of
a plugin without the point is read as before: the point is additive to seam plugin-v1.

What a project does not enable is not there: every route, tool, job, event and channel of a plugin works in a project
that enabled the plugin while the plugin is installed and turned on, and the hub checks it on each call, not once.

- **Routes.** Every path under `/v1/x/<id>/` starts with a project, `/v1/x/<id>/<project>/...`, and answers a member
  who holds a grant there, or 404, as for a project the caller cannot see. The hub authenticates the caller first, as
  for any path under `/v1`. A core plugin's router is included at `/v1/x/<id>` with that check as a dependency of each
  route; its handlers use the hub's own dependencies for the caller. An isolated plugin's route takes the methods it
  declares (`GET` when it declares none, else 405), and the hub hands its backend the method, the path below the
  route, the query, the body in base64 (1 MiB at most), the request headers `accept`, `accept-language`,
  `content-type`, `if-modified-since`, `if-none-match` and `user-agent` (never the caller's credential or cookies), and
  the caller: its login, the project and its role there. The answer is served from the hub's origin with only its
  status, its body and the headers `cache-control`, `content-language`, `etag` and `last-modified`: a content type
  other than JSON, plain text, CSV, a raster image or bytes becomes `application/octet-stream` with
  `content-disposition: attachment`, and every answer carries `x-content-type-options: nosniff` and
  `content-security-policy: default-src 'none'; frame-ancestors 'none'; sandbox`, so a backend sets no cookie and runs
  no script on the hub's origin. A backend that is down or past 30 seconds answers 503, its error or a result plugin/1
  does not allow 502. The proxy is not in the OpenAPI document: what a plugin's route takes is its own.
- **MCP tools.** A plugin's tool is `<id>__<name>` on the hub's `/mcp`, after the hub's own 23. It is listed, and
  answers, in a session whose project enabled the plugin, for a caller who holds a grant there. For the agent of a run,
  the run's agent profile decides too: a tool axis of mode `all` lets plugins' tools through, an allowlist only those
  of the plugins it names as `mcp:<id>`, and a judge run's agent gets none. The description and the input schema are
  the installed version's manifest's, which its publisher signed: a backend cannot change what an agent reads about a
  tool, only a new version that a hub admin upgrades to can. Arguments are checked against the schema before the
  plugin sees them. A refusal reads `bad arguments for <tool>: <problems>`, then `accepted keys:` and
  `required keys:` of the schema (each at most 20, when the schema names any), the same as for the hub's own tools.
- **Jobs.** A job runs when its `cron` (five fields, UTC; `0 * * * *` when it names none) takes the minute, while a
  project enables its plugin, through the hub's job queue: `hub.plugin_jobs` queues one `hub.plugin_job` for it, with
  the queueing lock `plugin-job:<id>:<name>`, so a job still waiting is not queued twice. A pass that runs late, or the
  first after the worker was down, catches up the minutes it missed in the last hour, each minute once. The call names the projects
  that enable the plugin and may take 120 seconds. A job named `value_check` (the core plugin canvas's) also runs at
  once for one project when a batch of the project's signals comes: `hub.value_check` calls it with that project alone
  (`docs/signals.md`, Value check).
- **Events.** A plugin enabled in a project takes the events its `on` names there (every kind when it names none) that
  its grant lets it read: `run.state` with `runs:read` (a run moved: its id, kind, states, actor, plan and step),
  `chat.message` with `chats:read` (a message in a chat with an agent of the project: its ids and who wrote it),
  `plan.step` with `plans:read` (a step's status set or changed, by whatever wrote the plan: the plan, the step, the
  statuses and the revision; `evo_agents.hub.server.plans.service.step_status`),
  `task.result` with `runs:dispatch` (a core plugin needs no grant for it), only to the plugin whose agent type ran the
  task (section Agent types), `agent.answer` (a question run ended: the question, its state, the answer and its
  label), which only a core plugin asks for and takes, without a grant, only for its own agent type's question
  (section Agent types, Questions of a core plugin), `chat.bridge` with `chats:read` (what a group chat's bridge
  carries out to its group: a message, a run's progress or a reaction), only to the core plugin of that bridge
  (`docs/chat-bridges.md`), `canvas.claim` with `canvas:read` (a rev of a claim of a Lean Canvas: the canvas, the
  claim's id and code, the rev, its cell, the kind of change, the status before and after, who wrote it and the run),
  `canvas.baseline` with `canvas:read` (a baseline of a canvas approved: its number and kind, who decided, and each
  change of status that took effect with its evidence), `signal.posted` with `signals:read` (a batch of signals:
  its id, each key with how many and when the first and last were measured, the ingest key or the member that sent
  it), `srs.version.approved` with `srs:read` (a version of an SRS document approved: the document's slug and id, the
  version's number and id, the version approved before it, the approver's login and id, and the codes of the items it
  added, changed and dropped since that one, by kind), and `tasks.status` with `tasks:read` (a task's status set or
  changed: the task's id, number and ref, the status and its group before (none for a new task) and after, a member or
  the hub with the member's login, the cause (`create`, `edit`, `import`, `srs_approval`, `steps_done`) with the ids
  of what made it, the parent, and the SRS items and plan steps it links), `srs.use_case.approved` with `srs:read` (one
  use case approved into the document's approved baseline, by a review of it or of its version: the document's slug and
  id, the version's number and id, the use case's code and key, its revision (`rev`) and the one released before it
  (`previous_rev`, with `previous_version`), what the release did (`release`: added, changed, removed), the releases of
  the same review (`batch`), the code or title of its parent item, its `claim` field and the approver's login; emitted
  once for a revision of a use case). The core plugin srs takes
  `srs.version.approved` and `srs.use_case.approved`, and tasks takes `tasks.status`, with no grant: each kind is its own. A payload carries ids
  and states, never a text the project's labels may keep from the plugin; the plugin asks the hub for more. The last
  five and `plan.step` carry `v`, the version of their shape, and the hub also writes each into its own table
  `hub_events`, in the same transaction, which the Loop reads by cursor and the wait of a plan run wakes on
  (`evo_agents.hub.hub_events`, `docs/notifications.md`, A wait).
  The hub writes one delivery per plugin in the transaction that made the event (table `plugin_deliveries`), and the
  job `hub.deliver_plugin_events` hands each to its plugin, **at least once**: every minute, as soon as the transaction
  that stored what a bridge carries or a notification commits, and when the soonest delivery left pending is due (the
  job runs on a queue and a worker of its own, `deliveries`, never behind the long jobs of `default`). With the event
  bus on (`EVO_HUB_BROKER_URL`, `docs/hub.md`, Event bus), `evo-agents hub deliver` hands them over instead, within
  seconds, one consumer per plugin at a time and in order, and the job is the fallback. A delivery counts
  only once the plugin answered, a failed try is tried again after 1, 2, 4 minutes and so on up to an hour, and the
  eighth fails it. A core plugin that is not ready yet, such as telegram when a group is at its pace or Telegram
  answered 429, raises an exception of its own class with a number attribute `retry_after` (seconds): the delivery is
  tried again that long after, at least 1 second and at most an hour, and the hub logs it without a traceback. Such a
  try counts in the delivery's attempts but not among the eight failed ones; the 240th fails it. The API of core
  plugins exports no class for it: the hub reads the attribute. Before each try the hub checks again that the project
  enables the plugin and grants the kind. The `delivery` id
  stays the same on every try, so a plugin that must act once keeps the ids it has seen. Deliveries that ended are kept
  14 days.
- **Channels.** A core plugin's channel is a kind of members' channel, sent with the notifications' own outbox and
  rules (`docs/notifications.md`), as Telegram's is. An isolated plugin's channel gets each notification of a project
  that enabled it and granted `notifications:send`, through the same outbox as events, with the member, the kind, the
  link and the words a restricted project's Telegram message carries (`Run failed`), never the title or the body; it
  answers `delivered: false` to refuse one, which fails that delivery at once.

### Core plugins

A core plugin is a Python package installed beside evo-agents that names its manifest in the entry point group
`evo_agents.plugins`. Installing it is what trusts it, and its code runs in the hub's processes. The hub reads the
group once per process; the routers are included when the app is made. Each core plugin of the image is recorded in
the hub's store as the api starts, as a version of signature kind `image`, published and installed by nobody, which the
store neither installs, upgrades nor removes (409): the image does. One that projects enable (it asks for a permission,
takes a config, or contributes an MCP tool, a job, an event, a page or a route under `/v1/x/<id>`) they then enable,
grant what it asks for and configure like any other, and its install is audited. One that does none of that runs
hub-wide: the store lists it, installed, with no audit row (it ran before the store listed it), and no project's list
does; reading, enabling or configuring it in a project is a 404.

**A core plugin owns tables through the hub's migrations.** It lists them under `tables`, each named with its prefix:
its id with `_` for `-`, then `_` (`builder_proposals` for builder, `srs_docs_items` for srs-docs). Their revisions are
in the hub's one chain of migrations, applied under the hub's lock with the rest; the plugin never creates a table at
run time. The hub records a core plugin only when its schema has every table the plugin owns. Turning the plugin off,
for a project or for the hub, deletes nothing: its tables and rows stay for when it is on again.

**A core plugin from outside evo-agents carries its own tables** (`schema`, API 1.3), with no revision in the hub's
chain. Its manifest names a `sqlalchemy.MetaData` of its tables (`schema.metadata`, `module:attribute`, made with
`core_plugin_api.plugin_metadata()`, which holds the hub's keys `HUB_KEYS` as stub tables so its foreign keys resolve:
`projects.id`, `users.id`, `canvas_claims.id` and `runs.id`), the package of its Alembic revisions (`schema.migrations`,
files `NNNN_<name>.py` in one straight chain, each revision id starting with the table prefix, such as
`northwind_ledger_0001`), and the tables it may find made already (`schema.adopts`). Every table starts with the
prefix and points its keys at its own tables or the hub's keys alone. `evo-agents hub migrate` runs the hub's chain,
then each installed plugin's in a transaction of its own under the same lock, recorded in `alembic_version_<prefix>`
(`alembic_version_northwind_ledger`), the env `evo_agents/hub/plugin_migrations` comparing the plugin's own tables
only. A chain that does not read or whose revision fails is logged and left as it was, nothing of it committed, and
the hub and the other plugins' chains still run; `--plugin <id>` runs that one chain alone and fails on its error,
`--status` prints where each chain stands (`docs/hub-deployment.md`).

A plugin's first revision adopts a table that an older chain of the hub made, when the plugin moved out of
evo-agents, with `core_plugin_api.adopt_tables(op.get_bind(), metadata, names)`: it creates each table missing, and
compares those that exist with the metadata (Alembic's comparison, types and server defaults included), raising
`PluginSchemaError` with each difference. It writes, changes or deletes no row. The plugin reads and writes its own
tables with SQLAlchemy Core (`insert`, `select`, `update` of its `Table`s on the connection of `hub.begin` or
`hub.transaction`) and reaches the hub's tables only through the API: `tests/plugins/test_core_plugin_imports.py`
lets it import `sqlalchemy` but refuses `text`, `TextClause` and `exec_driver_sql`. The hub's metadata no longer has
to hold a plugin's tables: the hub's chain compares none of the tables core plugins own
(`evo_agents/hub/migrations/owned.py`, and those of the installed plugins' metadata), and
`tests/hub/test_schema_metadata.py` requires none of them.

evo-ak ships its core plugins builder, guard, pm, crm, marketing and browser in `evo_agents.core_plugins`, declared in its own
entry points, so every install has them, the hub's image among them. No package of evo_agents imports them
(import-linter contract core-plugins-by-entry-point): the hub reaches them through their manifests.

canvas, srs and tasks are features of the hub, not plugins (plan plugin-market, migration 0147), and so is docs, the
documents of a project (`docs/hub.md`, Docs; migration 0163). Their code lives in the hub
(`evo_agents/hub/server/{canvas,srs,tasks,docs}`) and keeps its manifest, which the hub registers itself
(`evo_agents.hub.plugin.calls.BUILTIN`), with no entry point in the group `evo_agents.plugins`. They run on the same
extension points as before: the same routes under `/v1/x/<name>/`, MCP tools, jobs, events, notices, sources of the
knowledge graph, agent types and packs, and the same layers of config (`plugin_configs`, `hub plugin config`). The
store marks them `plugins.builtin`: `hub plugin list`, GET /v1/plugins and /admin/plugins leave them out, and the
store installs, upgrades and removes none of them. A project has one on through its features (`docs/hub.md`,
Features): off by default, on for each project that enabled canvas, srs or tasks before 0147, and turned on or off by
a hub admin in Features or by an admin of the project on its Plugins page, where each is listed with `builtin` true. While
on, it may do what its manifest asks for, with no grant of its own to keep. Going back below 0147 puts back the rows of
`project_plugins` that 0147 kept in `retired_project_plugins`.

evo-ak also ships **guard**, which keeps the private names of the hub's projects out of the repos they publish: its
lists, its policy and the guards of workers, members and the hub are in `docs/guard.md`.

telegram, chats, crm, pm, marketing, editorial and okr are core plugins of another repository,
[maycuatroi1/evo-agents-core-plugins](https://github.com/maycuatroi1/evo-agents-core-plugins), published on PyPI as
the distribution `evo-agents-core-plugins` (package `evo_core_plugins`). `deploy/hub/core-plugins.txt` pins the release
of it that matches the API of each commit of evo-agents, by version and wheel hash, and the hub's image installs it
(`docs/hub-deployment.md`, section Core plugins in the image). They import nothing of evo_agents but the core plugin
API (below); that repository checks it with a copy of `tests/plugins/test_core_plugin_imports.py`, and runs their tests
against the commit of evo-agents its `evo-agents.lock` names and, every night, against main. The tests of evo-agents
run with the pinned file installed after evo-ak (`uv pip install --no-deps --require-hashes -r
deploy/hub/core-plugins.txt`), as CI's jobs test, web-check and web-e2e install it: the OpenAPI document, the golden
copy of the CLI contract, `web/src/lib/api/schema.d.ts` and `web/e2e/telegram.spec.ts` keep Telegram's routes. CI's job
core-plugins-suite checks that repository out at the tag the pinned line names and runs its tests against the checkout
of evo-agents CI runs on, so a change of the hub that breaks them without changing the API's version shows in
evo-agents' own CI, not only in that repository's nightly run.

The first is **telegram**, the hub's Telegram channel (`docs/notifications.md`), which left the core as it was: its
channel of kind `telegram`, its routes at the paths they had (the empty `prefix`: its routers carry their own under
`/v1`), its link codes the rows of kind `telegram` of the hub's `channel_link_codes` (migrations 0015 and 0063). Nothing
of it is per project, so it runs hub-wide: `evo-agents hub plugin list` and Administration, Plugins show it as a core
plugin installed with the image, and no project enables it. The Inbox's Telegram dialog, `hub admin telegram`, the
variables `EVO_HUB_TELEGRAM_*`, `telegram_missing` of `/v1/health` and the part of `evo_agents/hub/telegram.py` the hub
uses stay in evo-agents.

### Builder

The second core plugin is **builder** (`evo_agents/core_plugins/builder`), which projects enable. It contributes the
agent type `builder`, whose profile is @builder, and the pack `builder/builder`. The pack holds the agent's
instructions and two skills. `plugin-authoring` covers the manifest, plugin/1, the iframe bridge of a page, signing,
and a CI template, `ci.yml`. `hub-settings` covers the proposals below. The type declares `mentioned_by: admin`, so
@builder takes work from the project's admins alone. A writer who mentions it gets the hub's refusal in the thread,
and no run starts. The pack's files come from the package: the hub packs them at claim time as the plugin's image
bundle and hands the worker that bundle, as it hands any pack.

**A change of a setting is a proposal.** The agent of a @builder chat run calls the MCP tool `builder__propose` of the
hub's /mcp with a kind, a target, the fields it sets and those it unsets, and a summary:

| kind | target | applies as | decided by |
| --- | --- | --- | --- |
| `branding` | the hub | the next version of the hub's branding | a hub admin |
| `features` | `{"layer": "hub"}` or `{"layer": "project"}` | the next version of that layer of features | a hub admin |
| `plugin_config` | `{"plugin": ...}`, with `"agent"` for an agent's layer | the next version of that layer of the plugin's config | an admin of the project |
| `agent` | `{"agent": handle}` | the next version of the profile (name, description, instructions, packs) | an admin of the project |
| `policy` | none | the next revision of the project's autonomy policy, each key by its dotted path (`repos.<repo>.mode`) | an admin of the project |
| `problem` | `{"problem": "P-<number>"}`, none for a new problem (the hub picks its code) | the next revision of the problem (statement, who, when, workaround, metric, rank, owner, status, close_reason; `docs/problems.md`); rolled back, a new problem is dropped | a writer of the project |
| `opportunity` | `{"opportunity": "O-<number>"}`, none for a new opportunity (the hub picks its code) | the next revision of the opportunity (statement, beneficiary, leverage, window_until, window_note, answers, metric, rank, owner, status, close_reason) and the lines of `evidence` it carries; rolled back, a new opportunity is dropped; `docs/opportunities.md` | a writer of the project |
| `goal` | `{"goal": "G-<number>"}`, none for a new goal (the hub picks its code) | the next revision of the goal (statement, metric, deadline, canvas, problem, rank, owner, status); rolled back, a new goal is closed | an admin of the project |
| `system` | `{"system": slug}`, new or one that exists | the agent profiles and named graphs it needs that the project lacks, made, then the next revision of the agent system (`spec`, whole; `docs/hub.md`, Designing a system with @builder); rolled back, the revision before is written again, or a new system is deleted | an admin of the project |

Three more kinds are actions, not settings: their target is empty, approving one does it once (applied version 1)
and it never rolls back.

- `plugin` (an admin of the project decides it): `name` (the plugin's id), `industry`, `need`, `owner` of the GitHub
  repo, `visibility` and `price` (`free`, or USD per hub per month), with `repo` and `categories` optional. Approving
  hands @builder the task in the thread, for the member who approved it: create the repo from the template
  `maycuatroi1/evo-plugin-template`, write the plugin, pass `evo-agents plugin test`, push and tag it so its CI signs
  and releases it, add the repo to the project, then propose its install and its listing.
- `plugin_install` (a hub admin decides it): `repo` (OWNER/REPO), with `tag` and `signer` optional. Approving downloads
  the release, trusts its signer for its publisher when the hub does not yet, and installs it as
  `evo-agents hub plugin install --github` does.
- `plugin_listing` (an admin of the project decides it): `repo`, `tag`, `price`, `industries`, with `categories`,
  `seller` (paid) and `index` (the market's OWNER/REPO, the default one when left out) optional. Approving hands @builder
  the task: for a free plugin, a pull request that adds its entry to the index; for a paid one, the listing and the
  bundle on the seller's hub with the member's account.

@builder itself never publishes, installs or sets a secret: the repo's CI publishes, the hub installs once a hub admin
approves, and the member sets the secrets of the CI.

The hub answers the tool only for the agent of a @builder chat run that an admin of the project dispatched, and for
the agent of the Curator's review run on a night of the lens `product` (`docs/curator.md`, The lens product), which
proposes a change of kind `policy` alone, for the night shift's owner while that member holds the writer role. Such a
proposal has no thread: its notice links to the run, and an admin decides it from the Inbox or the routes below.
It then checks the change as the route that writes the setting would. @builder never sets a secret of a plugin's
config, never sets a branding image (it may unset one), and never changes the project's default agent. A change that
passes is kept pending in `builder_proposals` (migration 0043) at the setting's version. The hub shows it in the
thread, and each member who may decide it gets an Inbox notice of kind `builder_proposal` that links to that
message. Nothing changes until a member who may decide it (the table's last column) approves it:

- in the thread, with `approve 12`, `reject 12` or `roll back 12`, which the hub reads through the event `chat.message`
  (a delivery made again does nothing new);
- with `GET /v1/x/builder/{project}/proposals[/{id}]`, `POST .../{id}/answer` `{"answer": "approve" | "reject"}`
  and `POST .../{id}/rollback`. These refuse a token scoped to a run. `GET .../proposals/waiting` (`?kind=`) lists the
  pending ones the caller may decide, none for a reader; the Problems and Opportunities pages and `evo-agents hub
  intake proposal` read it for the proposals an intake makes, which have no thread (`docs/intake.md`).

An approved proposal is applied only while the setting is still at the version it was proposed at. Otherwise it
fails with the reason, and the agent proposes the change again. Applied, the setting has a new version, and a rollback
writes the next one as a copy of the version before it, while the setting is still at the version the proposal made.
The audit log keeps `builder.propose` and `builder.decide`.

**A change of code is the chat run itself.** The agent edits the client's plugin repo that the run checks out and
pushes its branch, and the hub opens the draft pull request (`docs/workers.md`). Nothing in it reaches the hub until
the repo's CI publishes a version. `ci.yml` extends the workflow of Signing in CI below with a third job, `publish`,
which runs after `sign` in the GitHub Environment `evo-hub`, whose required reviewers and secrets gate it. It writes a
hub admin's machine token from that environment's secrets, runs
`evo-agents hub plugin publish <bundle> --signature <bundle>.sigstore.json`, and deletes the token at the end. The
version waits in the store as available. A hub admin upgrades to it with the store's existing routes, and only then
does the hub install it.

The routes refuse a token scoped to a run, but they take an admin's own machine token like any other caller's. An
agent that can read such a token on its worker could approve its own proposal. Run @builder on workers where no
admin's machine token is readable by the agent.

### SRS and tasks

Two features of the hub keep a project's requirements and work in the hub's database, and projects turn them on (the
project's features, or its Plugins page):

- **srs** (`evo_agents/hub/server/srs`, `docs/srs-plugin.md`): BA documents to a template, with versions members
  approve and a code on each use case, business rule, screen and requirement. It contributes routes under
  `/v1/x/srs/`, nine tables `srs_*` (migration 0046), native pages, the MCP tools `srs__read`, `srs__search`,
  `srs__diff`, `srs__propose` and `srs__comment`, a source of the knowledge graph (`kg_sources`, the approved versions),
  and the agent type `ba` with the pack `srs/ba`: @ba drafts and reviews documents for the project's writers. The type
  declares `chat_runs: run_as` (section Agent types), and the plugin hands @ba the review of each version that enters
  review as a task run of its own, with no `runs:dispatch` grant. It asks for no permission. An approved version emits
  `srs.version.approved`, which the plugin takes itself through its events contribution `approvals`: in a project that
  enables tasks, that handler makes the version's frame tasks, comments and cancellations and hands @ba the split run.
- **tasks** (`evo_agents/hub/server/tasks`, `docs/tasks-plugin.md`): a backlog with sprints, people and links to
  coded items of srs, plan steps, runs and pull requests. It contributes routes under `/v1/x/tasks/`, six tables
  `tasks_*` (migration 0047), native pages, the MCP tool `tasks__create`, the event `plan.step` (it asks for
  `plans:read`) and a source of the knowledge graph (Ticket nodes). Every status a task takes, from tasks or from srs,
  emits `tasks.status` (`evo_agents.hub.tasks.status`).

Import-linter keeps each in its own package (contracts srs-plugin-own-package and tasks-plugin-own-package): neither
imports the other, nor canvas,, and tasks reads the items of srs through the hub's tables (`evo_agents.hub.tables.areas.srs`).

### crm, pm and marketing

**pm** (the daily report of a project's delivery), **crm** (the people who found the project themselves, with a stage
pushed to Signal as `crm.*`) and **marketing** (the posts of a project's channels behind a gate, a breaker per channel
and a kill switch, with counts pushed as `marketing.*`) are core plugins of the distribution evo-agents-core-plugins
(repository maycuatroi1/evo-agents-core-plugins, `evo_core_plugins.pm|crm|marketing`), as telegram and chats are. They
use the core plugin API alone (section The core plugin API): their own tables and Alembic chains (version tables
`alembic_version_pm`, `alembic_version_crm` and `alembic_version_marketing`), whose first revision adopts the tables
the hub's migrations 0086 and 0124 to 0129 made (`evo_agents.hub.migrations.owned`), their framed pages, the commands
of `evo-agents hub pm|crm|marketing` (a `cli.json` each), their MCP tools, jobs, Loop rules and signals. The hub's image
installs them from `deploy/hub/core-plugins.txt`. Their docs are `docs/pm-plugin.md`, `docs/crm-plugin.md` and
`docs/marketing-plugin.md` of that repository.

### editorial

**editorial** (the posts of a blog from topic to publish: each post's stage, the gates a person keeps, the review rounds
an agent type scores, and the feedback entries that turn a person's criticism into rules and probes) is a core plugin of
the same distribution (`evo_core_plugins.editorial`). It uses the core plugin API alone, from 1.4: its own tables and
Alembic chain, its framed page of posts, the commands of `evo-agents hub editorial`, two agent types (writer, a task on
the post's branch `post/<slug>`; editor-judge, a question run that scores a draft), a notice kind for a gate that opens,
a knowledge graph source and plugin probes. An answer to a gate given through the hub hands the writer a task; one
given in a session on a machine hands none. The hub's image installs it from `deploy/hub/core-plugins.txt`. Its doc is
`docs/editorial-plugin.md` of that repository.

### Notifications from a plugin

A backend granted `notifications:send` sends a notice to members of the project through the hub's API for plugins, with
the token of its backend (`Authorization: Bearer evp_...`) and no other credential:

```http
POST /v1/plugin-api/projects/evo-agents/notifications
Authorization: Bearer evp_...
Content-Type: application/json

{"to": ["alice", "writers"], "title": "Tomorrow's report is due", "body": "Two tasks are still open.",
 "topic": "reminder", "key": "reminder-2026-10-23"}
```

- **Body.** `to` holds logins and/or the roles `admins`, `writers` (writers and admins) and `members` (everyone with a
  grant), at least one. `title` is one line of at most 200 characters. `body` is optional, at most 16 KiB. `link` is
  optional, a path under `/p/{project}/x/{plugin}/` or `/p/{project}`; left out, it is the plugin's page, else the
  project's. `topic` is a short slug the plugin chooses. `key` is optional.
- **Who gets it.** Each member of `to` with a grant on the project gets one notification of kind `notice`, notice kind
  `plugin_notice`, whose details name the plugin, its version, the topic and the key. It goes to the outbox in the
  transaction of the call, so the Inbox and the member's channels get it as any notice. A login with no grant gets
  nothing and is named in `skipped` of the answer, next to `sent` (the number of recipients) and `recipients`.
- **A notice that asks.** With `"ask": true` (and a `key`, else 422) each recipient's notice is an open item of the
  Inbox's needs-decision group and counts in their `needs_you` until the plugin settles it with
  `POST /v1/plugin-api/projects/{project}/notifications/settle` and `{"key": "..."}`, which answers `settled`, the
  open items it closed (0 when none was).
- **Codes.** 401: no live token, or the plugin was removed or turned off. 403: the project did not enable the plugin or
  grant `notifications:send` (checked at each call, against what the installed version still asks for). 422: a wrong
  body, or a `link` outside the plugin's pages and the project.
- **Once per key.** The same `key` of the same plugin in the same project, sent again, creates nothing and answers the
  first call's result with `duplicate: true`. Without a `key` every call sends. There is no rate limit.
- **Audit and Telegram.** The audit row `plugin.notify` names the plugin, the project and the number of recipients,
  never the title or body. A Telegram chat of a restricted project gets only the project's name and a link, as for any
  notice (`docs/notifications.md`).

Core plugins do not use this route: each sends kinds of its own, which its manifest declares, with
`core_plugin_api.notify`, so a member can tell one event from another. `docs/plugin-notices.md` is the pattern every
plugin follows (who is told, once, in which transaction, what a notice may hold), with the hub feature tasks as its
example. A job that reminds
the evening before is a plugin job with cron `0 13 * * *` (20:00 in Vietnam, UTC+7) that sends tomorrow's tasks with a
key per day, so that a retry or a second run of the job notifies once:

```json
{"jobs": [{"name": "remind", "cron": "0 13 * * *"}], "permissions": ["notifications:send"]}
```

The `remind` job computes tomorrow's date, `2026-10-23` for a run on the 22nd, and posts the body
`{"to": ["members"], "title": "Tomorrow, 2026-10-23", "topic": "reminder", "key": "reminder-2026-10-23"}` to the route.

### Tasks and documents of a plugin

A backend granted `tasks:write`, `docs:write` or `srs:read` writes tasks, saves documents and lists use cases through
the hub's API for plugins, with the token of its backend and no other credential, in a project that has the feature it
writes on (404 otherwise: tasks, docs, srs). Each call runs the code a member's request runs, in the name of the admin
of the project who granted the plugin its permissions last: their grant as it is now, read through the project's hub
sink. That admin is the author of each task, change, comment and version the plugin writes. Once they hold less than
writer on the project (reader, for the use cases), every call is a 403 until an admin enables the plugin again, which
grants it in that admin's name (`evo_agents/hub/server/plugin_api/service/access.py`).

**Tasks** (`tasks:write`, `evo_agents/hub/server/plugin_api/routes/tasks.py`). The routes sit under `board/` so they stay
apart from `GET .../tasks/{task_id}`, which reads a task the plugin handed an agent type (section Agent types):

```http
POST /v1/plugin-api/projects/northwind/board/tasks
Authorization: Bearer evp_...
Content-Type: application/json

{"key": "login-safari", "type": "bug", "title": "[qa:login-safari] Login fails on Safari",
 "description_md": "## Steps\n\n1. Open the login page", "status": "todo",
 "links": {"use_cases": ["UC LOGIN-1"], "runs": [4812]}}
```

- `POST .../board/tasks` creates a task under `key`, the plugin's own key of it, at most 200 characters. The body takes
  `type`, `title`, `description_md` (Markdown), `status`, `priority`, `assignees`, `roles` and `links` (SRS items by
  code, runs, plan steps as `plan#step`, pull requests), as a member's `POST /v1/x/tasks/{project}/tasks` does; `type`
  and `status` default to the config's first. A task of the project under that key already is a 409 that names it. The
  task carries the project's label, and the hub keeps `<plugin>:<key>` as its external key (unique in the project) and
  `{"plugin": ..., "key": ...}` as its `external_ref`.
- `GET .../board/tasks?key=K` answers the task the plugin made under key K, a list of one, or an empty list.
- `PATCH .../board/tasks/{ref}` changes a task the plugin made, as a member's PATCH does: its status, fields, people
  and links. `POST .../board/tasks/{ref}/comments` comments on it. A task the plugin did not make is a 404 for both, so
  a plugin never changes a task a member, an import or another plugin keeps.

Each answer is the task whole, as `GET /v1/x/tasks/{project}/tasks/{ref}` shows it to a member, with `key`. Creating or
changing a task queues a build of the project's knowledge graph, as a member's request does.

**Documents** (`docs:write`, `evo_agents/hub/server/plugin_api/routes/docs.py`). `POST .../docs/images` uploads one image, its
bytes as the body (PNG, JPEG, WebP or GIF, at most 10 MiB), kept once by its SHA-256, and answers the `sha256`. `PUT
.../docs/documents/{slug}` saves the next version of a document, or creates it at version 1: `title`, the Markdown
`body`, `summary`, and `images`, each `{name, sha256}` with the name the Markdown gives it (`![Login](shots/login.png)`),
uploaded before. Its `slug` starts with the plugin's id and `-` (`lumen-qa-round-12` for plugin `lumen-qa`), else 422,
so a plugin never writes a document a member or another plugin keeps; a `label` is a 422 too. A save that changes
nothing writes nothing, and `base_version` refuses a save over a version the plugin did not read (409), as for a member
(`docs/hub.md`, section Docs). A version shows at most 100 images.

**Use cases** (`srs:read`, `evo_agents/hub/server/plugin_api/routes/srs.py`). `GET .../srs/{slug}/use-cases` answers the use
cases of the version of document `slug` approved last, identifiers only: `{"document", "version", "use_cases": [{"code",
"key"}]}` in the document's order. `key` is the hub's key of the item, the same in every version while its code may
change. No text of the document leaves this way; an agent the plugin hands a task reads the text through its own run. A
document with no approved version, or whose label is above what the granting admin reads through the hub sink, is a
404.

### Messages of a plugin

A backend granted `chats:write` posts a message to a group chat through the hub's API for plugins, with the token of
its backend and no other credential, in the name of the admin of the project who granted the plugin its permissions
last, as tasks and documents are (section Tasks and documents of a plugin, `evo_agents/hub/server/plugin_api/routes/chats.py`):

```http
POST /v1/plugin-api/projects/northwind/chats/42/messages
Authorization: Bearer evp_...
Content-Type: application/json

{"body": "@triage-lead Login fails on Safari since round 12: task T-31, evidence in run 4812."}
```

- **Body.** `body` is some text, at most 16 KiB of UTF-8. `reply_to`, a message of the chat, puts it in that message's
  thread, a reply's included. A thread has one level, as for a member (`docs/hub.md`, section Group chats).
- **The same path as a member's message.** The message goes through the code of `POST /v1/chats/{id}/messages`: its
  mentions resolve among the chat's members, a person mentioned gets the notice `chat_mention`, an agent mentioned gets
  a chat run dispatched by the admin, on a worker of theirs or one shared with them, and a message that wakes the entry
  agent of an agent system opens a trace of that system (`docs/hub.md`, section Traces). What a mention refuses, the hub
  answers in the thread.
- **It says it came from a plugin.** The message's author is the admin, and its `via` is `plugin`, which every reader
  of the chat and every bridge gets with it; no channel of a core plugin may be of kind `plugin`. The audit row
  `chat.message` names the admin, and its target ends with the plugin's id: `chat:42 message:1207 plugin:lumen-qa`
  for plugin `lumen-qa`.
- **The answer** (201) is the message as the admin reads it on the hub, the shape of a member's `POST`, with
  `thread`, the first message of its thread (its own id when it starts one): the `reply_to` of a later reply in that
  thread, and the `thread` of a read.
- **Refusals.** 401: no live token, or the plugin was removed or turned off. 403: the project did not enable the
  plugin or grant `chats:write`; the admin holds less than writer on the project; the chat holds no agent of the
  project, or holds an agent of another project that does not grant the plugin `chats:write`; the admin no longer
  clears the chat's label. 404: the hub has the feature chats off; the admin is not in the chat; `reply_to` is no
  message of the chat they can read. 422: a wrong body. Nothing is written.

A backend granted `chats:read` reads one thread of such a chat: `GET .../chats/{chat}/messages?thread=M` answers
`{"chat_id", "thread", "messages", "more"}`, the messages of the thread message M is in, oldest first, each as `GET
/v1/chats/{id}/messages` shows it to the admin, the latest `limit` (50, at most 200) before `before` (a seq); `more`
says older ones are left. It needs the admin to hold reader on the project, and the chat's every project of an agent
to grant `chats:read`; M not in the chat, or a label the admin does not clear, is a 404.

### Lean Canvas

**canvas** (`evo_agents/hub/server/canvas`, `docs/canvas-plugin.md`) keeps a living Lean Canvas for each product of
a project, a feature of the hub that projects turn on. Each of the nine cells holds claims with a status, a test card, evidence and every
rev; an edit names the rev it read and applies at once, an undo is a new rev, and a claim goes to `validated` only with
real evidence. It contributes routes under `/v1/x/canvas/`, eight tables `canvas_*` (migrations 0073 and 0075 to 0078),
the native page Lean Canvas, the MCP tools `canvas__read`, `canvas__signals`, `canvas__edit`, `canvas__undo`,
`canvas__propose`, `canvas__evidence` and `canvas__judge`, a source of the knowledge graph (`kg_sources`, Claim and
SignalKey nodes), the jobs `value_check` (hourly, and at once on a batch of the project's signals: `docs/signals.md`,
Value check) and `baseline` (every 15 minutes, a weekly baseline per canvas at the time of its config), and the agent
type `strategist` with the pack `canvas/strategist`: @strategist edits claims as a writer asks in chat, brainstorms
proposals in a task run, and judges feedback in a judging run. The type declares `chat_runs: run_as`, and the plugin
hands @strategist its brainstorms and judging runs as task runs of its own, with no `runs:dispatch` grant. It asks for
no permission.

It emits `canvas.claim` on every rev of a claim and `canvas.baseline` when a baseline is approved, for plugins the
project granted `canvas:read`, and the hub emits `signal.posted` on each batch of signals for those granted
`signals:read` (section Extension points); the hub also writes all three into `hub_events`, which the Loop reads by
cursor. A weekly baseline that waits for review sends the notice `canvas_baseline`. Import-linter keeps it in its own
package (contract canvas-plugin-own-package): it imports neither srs, tasks nor a core plugin, and reads the items of srs through the
hub's tables, as tasks does.

### Chat history

**chats** (`evo_core_plugins/chats` of evo-agents-core-plugins, section Core plugins) puts the history of the hub's
group chats into the knowledge graph of each project that enables it, granting what it asks for, `chats:read`. Its
only contribution is a source of the graph
(`kg_sources`). Each build of the project's graph on the hub holds every message whose label has a part of the
project: the item `plugin.chats:message:<id>` (a `ChatMessage` node named by the hub, `#<id> <login or @handle> <UTC
time>`, by the id `chat_message` and `chat show` call it by, with the chat, the thread, the author, the time and, for
an agent's message, its run), in its thread `plugin.chats:thread:<chat>/<root>` (`ChatThread`), in its chat
`plugin.chats:chat:<id>` (`Chat`). Search indexes a message's text and the link stage reads what it mentions; no tool
returns the text. The item carries the project's
part of the message's label and the audience `chat:<id>` plus `grant:<project>:<level>` for the part of each other
project, so a member sees it only while they are in the chat and could read the message there
(`evo_agents/schema/policy.py`, the audience of a label). A thread and a chat carry the join of their messages' labels; a
message sent while its chat had no agent is in no graph. A new message queues a build of each project its label names
whose graph holds its chats, which joins one that waits; a build of such a project shows no totals in `GET
/v1/kg/{project}/builds`, since they count messages most members may not read, and kg_status names the newest message
the build read. The ids `plugin.chats:...` are the hub's to know: `chat_message`, `chat_thread`, `chat show` and the
weights of search read them.

## The core plugin API

A core plugin from outside evo-agents reaches the hub through one module, `evo_agents.hub.server.core_plugin_api`,
version 1.15, and imports nothing else of `evo_agents`: `from evo_agents.hub.server import core_plugin_api as hub`. Its
`__all__` is the whole API, and `tests/plugins/golden/core-plugin-api.json` holds its surface. The sample plugin
`tests/fixtures/core_plugins/northwind_chat` is a two-way channel built on it alone, which
`tests/plugins/test_core_plugin_api.py` drives through a fake chat service; `tests/fixtures/core_plugins/northwind_ledger`
is a plugin of the market built on 1.9 alone, with its tables and chain, a framed page that shows and uploads images
of receipts kept as its files, CLI commands and a notice kind, which `tests/plugins/test_core_plugin_ledger.py` and `tests/hub/test_plugin_migrations.py` drive on a live hub.

The API is no sandbox. A core plugin runs in the api and the job worker, holds the hub's connection and reads every
variable of their environment: installing one is trusting it (`docs/hub-deployment.md`). The API makes the right code
easy to write and keeps it working from one release to the next.

**Versions.** `API_VERSION` is `(major, minor)`. A plugin calls `hub.require(major, minor)` in the function its entry
point names, before it returns its manifest; on a hub that serves another major, or the same major at a minor below the one asked, it raises `UnsupportedApi`
("northwind_chat needs core plugin API 1.8; this hub serves 1.7"), and `core_plugins()` leaves the plugin out with that
reason, as for a manifest that does not load: no route, channel, job, event or tool of it, and the deliveries waiting
for its kind of channel fail with the reason. Its data stays. A hub passes a plugin written for an older minor of the major it serves: adding to the surface is a
new minor, and the plugin keeps running. A newer minor than the hub serves, and any other major, do not pass.

- A change that only adds to the surface (a name, a keyword with a default, a field with a default, an error, a value
  of a `Literal`) takes the next minor version; one that removes or changes anything (a name, a signature, a type, a
  check written here that now refuses what it took) takes the next major version, minor 0. A fix inside that keeps
  the surface and the checks written here changes no number, and needs no new release of any plugin.
- `tests/plugins/test_core_plugin_api_surface.py` fails while the surface differs from the golden copy, naming what
  changed and the version `API_VERSION` must take; once it does, `python -m evo_agents.hub.server.core_plugin_api
  surface > tests/plugins/golden/core-plugin-api.json` writes the copy again, in the same pull request, which carries
  the label `core-plugin-api`. The test cannot see a check that changes under the same signature: the review can.
- `python -m evo_agents.hub.server.core_plugin_api version` prints the version of a checkout.
- `engines` stays a lower bound only: the version of evo-ak that brought the API is `>=0.23.1`, since main carries the
  number of the release before it until the next one. It says nothing of the API's version, which two commits of main
  with one number may differ in. A plugin sets no upper bound.

| API | Brought by | First evo-ak with it | evo-agents-core-plugins |
| --- | --- | --- | --- |
| 1.0 | the pull request of branch `feat/core-plugin-api`, after 0.23.1 | the release after 0.23.1 | none: telegram and chats moved to 1.1 first |
| 1.1 | the pull request of branch `feat/core-plugins-on-api`: `Caller`, `linked_channel`, `unlink_by_login`, `audit`, `Clearance.below`, `NOT_YOURS`, `RESTRICTED_ANSWER` | the release after 0.23.1 | 1.0.0 |
| 1.2 | the pull request of branch `feat/core-plugin-agent-questions`: `ask_agent_type`, `read_agent_answer`, `AgentQuestion`, `AgentAnswer`, `ANSWER_EVENT`, `MAX_QUESTION_BYTES`, `MAX_ASKER_CHARS`, `MAX_REF_CHARS`, `MAX_ANSWER_CHARS` | the release after 0.35.1 | 1.2.0 |
| 1.3 | the pull request of branch `feat/lean-core-features` (plan plugin-market): a plugin's own tables (`plugin_metadata`, `adopt_tables`, `own_tables`, `HUB_KEYS`, `PluginSchemaError`), a caller's access (`project_access`, `has_role`, `ROLES`, `ProjectRef`), the hub's reads (`read_*`, `step_key` and their refs), writes (`emit_event`, `push_signal`, `create_invite`, `queue_kg_build`, `notify`), agents and chat runs (`enabled_agent_type`, `hand_task`, `chat_run_of`, `run_session`, `reply_in_chat`), `project_configs`, `Session.machine` | the release after 0.44.2 | none yet: 1.2.0 does not load on 1.3 |
| 1.4 | the pull request of branch `feat/editorial-api` (plan editorial-on-hub): a task's branch and agent time (`hand_task(repo=, branch=, minutes=)`, `MAX_TASK_MINUTES`), the probes of a plugin's own rules (`add_probe`, `remove_probe`, `MAX_PROBE_REF_CHARS`) | the release after the one that carries 1.3 | none yet: a plugin of 1.3 does not load on 1.4 |
| 1.5 | the pull request of branch `feat/chat-bridges` (plan chat-bridges): a group chat's bridges to a group of a plugin's channel (`bridge_code`, `bridge_link`, `bridge_find`, `bridge_read`, `bridge_unlink`, `bridge_move`, `bridge_set_state`, `bridge_message`, `bridge_file`, `bridge_sent`, `bridge_send`, `bridge_attach`, `Bridge`, `BridgeMessage`, `BridgeFile`, `BRIDGE_EVENT`) | the release after the one that carries 1.4 | none yet: a plugin of 1.4 does not load on 1.5 |
| 1.6 | the pull request of branch `feat/decision-plugin-api` (plan jev-decisions): the manifest key `egress`, label-gated reads of a project's text (`read_run_failure`, `read_review_queue`, `read_corrections`, `read_accepted_rules`), writes as the plugin (`classify_run_failure`, `decide_graph`, `dismiss_review_item`), `EgressSink`, `Cleared` and the result types | the release after the one that carries 1.5 | none yet: a plugin of 1.5 does not load on 1.6 |
| 1.7 | the pull request of branch `feat/review-queue-rules`: `read_review_queue(..., rules=)` keeps only the items of the review rules named (`evo_agents.kg.review.RULES`, at least one, else ValueError) and `limit` counts after that filter | the release after the one that carries 1.6 | none yet: a plugin of 1.6 does not load on 1.7 |
| 1.8 | the pull request of branch `feat/bridge-guest-senders`: `bridge_guest` brings a bridged group's message from a sender who linked no account into the chat as a guest, and `author_kind` of `ChatMessage` and `BridgeMessage` may be `guest` | the release after the one that carries 1.7 | none yet: a plugin of 1.7 does not load on 1.8 |
| 1.9 | the pull request of branch `feat/plugin-file-storage`: a plugin's files in its own folder of the hub's blob store (`put_file`, `list_files`, `read_file`, `delete_file`, `StoredFile`, `FileContent`, `MAX_FILE_BYTES`, `FILE_TYPES`), and the bridge's `route` carries a file both ways; `require` passes a plugin of an older minor of the major | the release after the one that carries 1.8 | none yet: a plugin of 1.0 to 1.8 loads on 1.9 |
| 1.10 | the pull request of branch `feat/channel-notification-routing`: the tiers of chat channels, a notice kind's `default_tier` in the manifest (`NOTICE_TIERS`), and the keys of a notice's details the hub routes by (`NOTICE_AUDIENCE`, `WATCHER`, `NOTICE_GROUP`) | the release after the one that carries 1.9 | none yet: a plugin of 1.0 to 1.9 loads on 1.10 |
| 1.11 | the pull request of branch `feat/plugin-ops-events`: `report_stuck` writes the operations event `work.stuck`, which the ops queue of a project's default system takes | the release after the one that carries 1.10 | none yet: a plugin of 1.0 to 1.10 loads on 1.11 |
| 1.12 | the pull request of branch `feat/evo-pet-direct-bridge`: `bridge_code` and `bridge_link` take a direct chat when its own person makes the code, and `BRIDGE_CHAT_KINDS` names the kinds of chat a bridge takes | the release after the one that carries 1.11 | none yet: a plugin of 1.0 to 1.11 loads on 1.12 |
| 1.13 | the pull request of branch `feat/task-worker-labels`: `hand_task(worker_labels=)` asks for nodes of the agent type's pool that carry those worker labels | the release after the one that carries 1.12 | none yet: a plugin of 1.0 to 1.12 loads on 1.13 |
| 1.14 | the pull request "Core plugin API 1.14: a bridged message says whom it names": `BridgeMessage.mentions` (`BridgeMention(name, kind, handed)`) names the people and agents a bridged message mentions, and marks the message by which an agent hands another agent work | the release after the one that carries 1.13 | none yet: a plugin of 1.0 to 1.13 loads on 1.14 |
| 1.15 | the pull request "Core plugin API 1.15: a linked member of a bridged group joins its chat": `bridge_join(conn, member, bridge_id)` adds the linked member who writes in a bridged group to its group chat, with no grant and no share of its label | the release after the one that carries 1.14 | none yet: a plugin of 1.0 to 1.14 loads on 1.15 |

**A plugin of the market (1.3).** Each function takes the connection of the caller's transaction and the plugin's
handle (`plugin(__name__)`), and works only in a project that enables the plugin: another project, or one that does not
exist, is `Refused` 404, as the plugin's routes are. A read answers frozen refs, at most 5000 rows (`limit` lower),
newest first where they have a time; the plugin decides what of them its caller may see (`project_access` gives the
caller's role and highest level).

| Name | What it does |
| --- | --- |
| `project_access(conn, caller, project, role=)` | the caller's (`Session`) access to the project as the hub's routes check it: 404 without a grant (a hub admin passes as admin), 403 below `role` (`reader`, `writer`, `admin`); a `ProjectRef` (id, name, role, max_level). `has_role(held, needed)` compares two roles |
| `read_users`, `read_grants`, `read_runs`, `read_plans`, `read_plan_steps`, `read_decisions`, `read_signals`, `read_goals`, `read_claims`, `read_tasks`, `read_sprints`, `read_task_links`, `read_srs_items`, `read_srs_versions` | the hub's members, a project's grants, runs, plans and their steps (`step_key(step, index)` their key), decisions, values of a signal, goals at their current revision, claims of the canvas, tasks, sprints and their links, the items and versions of an SRS document |
| `emit_event(conn, plugin, project, name, payload)` | the event `plugin.<id, - as _>.<name>` on the project's stream, which loop rules read; its id |
| `report_stuck(conn, plugin, project, ref=, state=, since=, link=)` (1.11) | the operations event `work.stuck`: work the plugin keeps, named `ref` (its ids: letters, digits and `_.:/#-`, at most 200), has been in `state` (a code: lowercase letters, digits and `_`) since `since` (a datetime with a timezone), with no run failed and no decision open, so nothing else of the hub tells of it; `link` a path of the hub's web where it shows. With ops on in the project's default system it becomes an item of the batch of the plugin and `state`, which the Orchestrator reads in an ops thread (`docs/hub.md`, Agent systems); with ops off nothing reads it. Never a text: the words stay with the plugin. The hub folds nothing, so report each state once. ValueError for a ref, state, time or link out of these bounds. Its id |
| `push_signal(conn, plugin, project, key, value, text=, measured_at=, tenant=, external_id=)` | a value of a signal an admin declared, pushed as the project's ingest key named after the plugin, made on first use and owned by the project's first admin (409 without an admin, or when an admin revoked it); stored once per `external_id`. A `SignalPushed` (stored, duplicate, refused) |
| `create_invite(conn, plugin, config, project, created_by=, for_login=, role=, days=)` | a join link of the project at the lowest level of its ladder, valid 1 to 30 days, audited as `invite.create` of member `created_by`, whom the plugin checked may (an admin of the project). An `Invite` whose token is shown once |
| `queue_kg_build(conn, plugin, project)` | a build of the project's knowledge graph, in the caller's transaction, when the project has a knowledge config |
| `notify(conn, plugin, project, notice_kind, users=, title=, body=, link=, details=)` | a notice of a kind the manifest contributes (`notice_kinds`) to each of `users` (500 at most) who holds a grant on the project, on each chat channel of theirs that is on and whose tier for the kind is not `off`; `link` a path of the hub's web. (1.10) `details[NOTICE_AUDIENCE]` set to `WATCHER` (`"audience": "watcher"`) says the member gets it only because they watch the work, so it reaches their chat channels and devices only when they watch all; `details[NOTICE_GROUP]` (`"group"`) names the work it belongs to, such as the code of a deliverable, by which the hub gathers notices sent close together. `NOTICE_TIERS` are the values of `default_tier`. The ids of the notices. How to use it: `docs/plugin-notices.md` |
| `enabled_agent_type(conn, plugin, project, name)`, `hand_task(conn, plugin, project, agent_type, task, title=, for_user=, repo=, branch=, minutes=, worker_labels=)` | the plugin's agent type as the project enabled it (`AgentTypeRef`), or None; a task run of it queued in the caller's transaction, for a member when given, or why none was (`TaskHanded`). (1.4) `repo` and `branch` together name a branch of one repo that is no default branch (`post/<slug>`), which the run checks out and pushes back to, never forced; `minutes`, its time cap of agent time, 1 to `MAX_TASK_MINUTES` (120; none: no time cap), within the type's `daily_usd` (section Agent types); (1.13) `worker_labels`, at most 16 labels a worker carries (`--label` of `evo-agents worker register`), which the run's selector adds to the pool of the type's profile, as a plan's `worker_labels` does: the run waits until a ready node of that pool carries all of them. ValueError for a label a worker cannot carry |
| `add_probe(conn, plugin, project, ref, repo=, task=, verify=, on=, off=, commit=)`, `remove_probe(conn, plugin, project, ref, note=)` | (1.4) the probe of a rule the plugin renders into a repo's harness files, keyed by `ref`, in place of the active one of the same `ref`: its id; `on` and `off` map a path to the text each arm places, with and without the rule. Retiring it: False when there is none. Source `plugin`, no proposal or change (`docs/curator.md`, Probes) |
| `chat_run_of(conn, plugin, run_id)`, `run_session(conn, plugin, run_id)`, `reply_in_chat(conn, plugin, run, text)` | the chat run a tool of the plugin was called in (`Context.run_id`); the member it acts for as a `Session` (`machine`, no token) that `project_access` checks; a message of the hub in the thread it answers in |
| `project_configs(conn, plugin, config)` | the plugin's effective config in each project that enables it (`ProjectConfig`: project, values with secrets unsealed, version of the project's layer) |
| `plugin_metadata()`, `adopt_tables(connection, metadata, names)`, `own_tables(plugin)`, `HUB_KEYS`, `PluginSchemaError` | the plugin's own tables (section Core plugins) |

**The ground.**

| Name | What it is |
| --- | --- |
| `plugin(__name__)` | the plugin's handle (`Plugin`: its id and the kinds of channel it contributes), for the module asking: the package of the module its entry point names, or one below it; `NotACorePlugin` otherwise. A plugin calls it where it runs, never while its manifest loads |
| `WebSession` | a dependency of a route: the caller's web session (`Session`); 403 for a machine token, and for a write (POST, PUT, PATCH, DELETE) of the session cookie whose `Origin` is not the origin of `EVO_HUB_PUBLIC_URL`, beside the hub's own `X-Evo-CSRF`; an app session (`Authorization: Bearer`, `docs/hub.md`) writes without that Origin |
| `Caller` | a dependency of a route: the caller, a member with any credential the hub's own routes take (`Session.web` says whether it is a web session), as `GET /v1/me/telegram` takes it; a web session's write carries the hub's `X-Evo-CSRF` (1.1) |
| `HubAdmin` | a dependency of a route: the caller, a hub admin (403 otherwise, as the hub's admin routes answer), with a web session or a machine token as those routes take, a web session's write with the hub's `Origin` |
| `begin(request)`, `hub_config(request)`, `web_url(config, link)` | a transaction on the hub's engine; the hub's config, which a plugin hands the API and never reads; the absolute URL of a page a notification links to |
| `Context`, `transaction(context)` | what the hub passes a job, an event, a tool or a source of the graph, read only, and a transaction on its engine. The hub passes a `CoreContext`, a subclass whose `graph_refs` only the core plugins of this repository read: it is no part of the API |
| `plugin_environment(plugin)` | the variables `EVO_HUB_<ID>_*` of the process (the id in upper case, `-` as `_`) |
| `Channel`, `Outgoing`, `RetryAfter`, `Undeliverable`, `ChannelGone`, `SESSION_ENDED` | the class and the errors of the extension point `channels`, version 1 |
| `ErrorBody`, `Login` | types for a route that keeps the hub's OpenAPI components |
| `Refused` | what the hub refuses, a FastAPI `HTTPException` with the status and the words of the web route that does the same: in a route of the plugin it is that response, elsewhere the plugin tells its user `detail`. A mistake of the plugin's (a kind it does not contribute, a config too large, a handle it made itself) is a `ValueError` |

**Webhooks.** A service outside the hub calls a core plugin's webhook without a credential of the hub, under the public
prefix `/v1/hooks/<its id>/`, and the route checks the service's secret itself, compared in constant time, before it
reads the body (404 otherwise). The hub mounts a router of a core plugin only when every path it has under
`/v1/hooks/` is under its own plugin's id; another router is left out and logged. The id `cron` is the hub's own
(`/v1/hooks/cron/`, the inbound webhooks of cron jobs), so a plugin of that id mounts no webhook. Telegram's `/v1/telegram/webhook` is
the one named exception. A route there has no caller: one that asks for `WebSession` gets 401. A plugin a hub installs
for itself sets `include_in_schema=False` on its routers, so the hub's OpenAPI document, and the web's types made from
it, stay the same with it or without it.

**A member's channel.** A channel is one member's of one kind, with the config the plugin stores, bound to the web
session that linked it, and it speaks for its member only while that session lives. A `Member` comes from these
functions alone: no token, the channel's kind, never a hub admin, whoever the member is.

| Function | What it does and refuses |
| --- | --- |
| `find_member(conn, plugin, kind, match, *, live=True)` | the member whose channel of `kind` holds the 1 to 8 keys and values of `match` (strings or integers) in its config, while its session lives or when a hub admin linked it (below); `live=False` finds it to unlink alone |
| `link_channel(conn, plugin, session, kind, config, *, unique_on=())` | links the session's member's channel with `config` (a JSON object of 16 KiB at most, without `disabled_reason`, `disabled_at` or `state`), in place of theirs; another member's channel with the same values at `unique_on` goes. 403 for a credential that is not a web session or a session that ended (`SESSION_ENDED`). Audited `<kind>.link` |
| `unlink_channel(conn, plugin, kind, user_id, *, by, actor=None)` | deletes the channel and its waiting deliveries, `by` the member (`web`, `bot`) or a hub admin (`admin`, with `actor` from `HubAdmin`). Audited `<kind>.unlink` |
| `unlink_by_login(conn, plugin, kind, login, *, actor)` | a hub admin (`actor` from `HubAdmin`) unlinks the channel of the member named `login`, in any case, as `unlink_channel` by `admin`; 404 when the hub has no such user. `Unlinked` says the login as the hub keeps it and whether a channel went (1.1) |
| `linked_channel(conn, plugin, session, kind)` | where the session's member's channel stands, for any credential of theirs: `LinkedChannel` with its config, when it was linked, `enabled` (on, and its web session lives or a hub admin linked it) and `disabled_reason` (what turned it off, or `SESSION_ENDED`); None when unlinked (1.1) |
| `link_code`, `redeem_link_code` | a one-time code of 32 characters that lives 10 minutes, made from a live web session (the hub keeps its SHA-256 in `channel_link_codes`), and the session back when the plugin redeems it before then, while that session lives; used once |
| `direct_chat_member(conn, plugin, kind, chat_id)` | the member of a direct chat whose channel of `kind` is linked and live; None otherwise |
| `set_channel_state(conn, member, state)` | keeps a JSON object of 16 KiB at most as the channel's `state`, such as the ids it sent; 404 once unlinked |
| `delivered_notification(conn, member, external_id)` | the member's own notification their channel delivered as `external_id` |
| `prepare(conn, notification, cleared)`, `restricted(conn, project, cleared)` | what a channel cleared for a `Clearance` may send: `extra` is `{"restricted": true}` alone for a project kept from it (or a decision or proposal of no project), else the decision (`question`, `category`, `plan_id`, `step_key`, `options`, `state`, `run_kind`, `run_title`, and `recommended_reason`, `reversible`, `undo` and `evidence`: why the agent recommends its option, whether the act can be undone and how, each None when the agent left it out, and the refs the question rests on, a list of strings, `[]` for none; `docs/notifications.md`, Why the agent recommends) and the proposal (`title`, `tier`, `kind`, `lens`, `evidence_count`, `state`), and for a decision or a notice `run_outputs` that carries files a channel may send, those files: `outputs`, at most 10 oldest first, none of source `tool`, each `{id, name, media_type, viewer, size, caption, url}` with `url` a presigned GET of its bytes for 5 minutes (None outside the job's pass), and `outputs_count`, how many there are (`docs/notifications.md`, The files of a run). These keys, the decision's four (plan hub-mobile-phase-0) among them, came after 1.1 without a new version: they only add to an open object, and a plugin reads them with `.get`. Telegram, as evo-agents-core-plugins pins it in `deploy/hub/core-plugins.txt`, reads none of the decision's four yet. A project is kept from it with no hub sink, a level or location (the sink's or the clearance's) its ladder lacks, or a hub sink above the clearance in level or location; a location of None sits at the top, as `evo_agents.schema.policy` reads one. `Clearance(level, location, below=True)` (1.1) takes what sits under its level and location instead, not at them, and on a ladder without the rung only the lowest one: Telegram's is `Clearance("customer", "domestic-only", below=True)` A decision is judged by its label from schema 0265 (`docs/notifications.md`, Decisions on channels): with a label, against the project's sink of kind `channel` named as the channel being delivered to and the clearance, level alone, kept off without such a sink; without one, by the hub sink as above. These keys came after 1.7 without a new version, in the open `extra`: `restricted_by` beside a true `restricted` (`label`, `default_label` or `project`); for a decision `label` (its effective label) and `label_given`, restricted or not; in the decision `context`, `answer_option`, `answer_label`, `answered_by`, `answered_via`, `label` and `label_given`, every text of it redacted; and `edit` (`delivery_id`, `external_id`, `state`) on the delivery that edits the message of an earlier one once the decision closed, which a channel edits in place of sending a new message. A button or a reply to a decision whose label keeps it off the channel is refused, 403, by `answer_decision` |

**A channel a hub admin links.** For a member who does not reach the hub's web, a hub admin links their channel of a
kind a core plugin serves: `PUT /v1/admin/users/{login}/channels/{kind}` with `{"config": {...}, "unique_on": [...]}`
(`evo-agents hub admin channel-link LOGIN KIND KEY=VALUE... [--unique-on KEY]`), the config the plugin's own link
would store, under the rules of `link_channel` (16 KiB at most, no key the hub writes, `unique_on` among its keys).
The row keeps no session and names the admin (`notification_channels.linked_by`, schema 0268): `find_member`,
`direct_chat_member` and `linked_channel` take it as live, and the job delivers to it whatever the class's
`needs_session`, until it is unlinked or linked again, the member's own link from the web among them, which binds it
to their session as before. `DELETE` on the same path (`channel-unlink`) unlinks a member's channel of the kind,
whoever linked it. Both are audited `<kind>.link` and `<kind>.unlink` with `by=admin`, and a run's credential reaches
them under K12. This came after 1.8 without a new version: no function of the API changed, and a channel a plugin
linked before stays bound to its session.

**What a member does from it.** Each goes through the code of the web route that does the same, with its checks.

| Function | Checks, in order |
| --- | --- |
| `answer_decision(conn, member, decision_id, cleared, *, option, text, via)` | 404 without a grant on its project, the same whether it exists or not (`detail` is `NOT_YOURS`); 403 for a project kept from `cleared` (`RESTRICTED_ANSWER`), each a constant of the API a plugin may say in its own words; then the route's: 422 for the body, 403 unless the member dispatched its run, 409 when it is not open, 422 for an option it lacks, 409 for a run that takes no answer, 403 for a worker that takes steering from the web only. `text` that `evo_agents.hub.redact` masks any part of is 422 before anything else, with `detail` exactly "the answer looks like it holds a secret (a token, a key or a password), so the hub kept none of it: answer again without it, and give a credential on the hub" (`_acts.HOLDS_SECRET`; no constant of the API, which stays 1.7), and nothing is kept. Audited `via=<via>`, the channel's kind or another kind of the plugin's, which the decision keeps in `answered_via` |
| `answer_proposal(conn, member, proposal_id, cleared, action, *, defer_days, note, via)` | as above for the grant and `cleared`; 404 while the feature `curator` is off in the project; then the route's 422, 403 without the admin role, 409 for one neither open nor deferred |
| `open_direct_chat(conn, member, handle)` | 404 while the feature `chats` is off; 403 unless the agent's project grants the plugin `chats:write`; then `PUT /v1/chats/direct/{handle}`'s 404, 403 and 409 |
| `send_message(conn, member, chat_id, body, *, reply_to)` | 404 while `chats` is off; 422 for the body; 404 for a chat the member is not in, 403 for one whose label they no longer clear; 403 unless the project of every agent in the chat grants `chats:write` (a chat without agents is no project's, so none does); then `POST /v1/chats/{id}/messages`: mentions, runs, the hub's answers, notices, the audit row |
| `read_message(conn, member, chat_id, message_id, cleared)` | 404 while `chats` is off; the chat's 404 and 403; 403 unless every agent's project grants `chats:read`; 403 when one of them is kept from `cleared` (send a link instead); 404 for a message the member does not clear the label of |
| `agents(conn, member)` | the agents not deleted of the projects where the member holds writer or above; 404 while `chats` is off |

**The plugin's own.** `plugin_config(conn, plugin, config, *, project=None)` is the plugin's effective config and no
other's: the defaults of its schema, the hub's layer, then the project's when given (404 unless the project enables
it, or the plugin is not installed and on), its `x-secret` fields unsealed with the hub's key, those this process
cannot open named in `missing_secrets` and never logged. `granted(conn, plugin, project, permission)` says whether the
project enables the plugin and grants it that, still asked for. `audit(conn, plugin, actor, action, target)` (1.1)
records that `actor`, a `Session` from `WebSession`, `Caller` or `HubAdmin`, did `action` to `target` in the hub's
audit log: the action is `<the plugin's id or one of its kinds>.<word>`, never a family of the hub's own, and the
target one line of at most 1 KiB, which hub admins read, so no secret. `chat_history_items(conn, plugin, project)` answers a
build of the project's graph with the messages of its group chats as the hub labels them (section Chat history), and
nothing while the project does not grant the plugin `chats:read`: the label rule of chats stays in the hub.

| Function | A channel's member, its session live | The project's grant to the plugin |
| --- | --- | --- |
| `answer_decision`, `answer_proposal` | yes | none, as Telegram |
| `open_direct_chat`, `send_message` | yes | `chats:write` of the project of every agent in the chat |
| `read_message` | yes | `chats:read` of the project of every agent in the chat |
| `plugin_config(project=...)` | no | the project enables the plugin |
| `chat_history_items`, `granted` | no | `chats:read` |
| `ask_agent_type`, `read_agent_answer` | no | none: the type is the plugin's own, and the project's admin enabled it |

**Its agent types.** A core plugin asks an agent type it contributes a question for a person outside the hub, such
as a user of the chat service it bridges, and gets the answer back to tell them (section Agent types, Questions of a
core plugin). Both functions run in the plugin's transaction; neither needs a member.

| Name | What it does and refuses |
| --- | --- |
| `ask_agent_type(conn, plugin, project, agent_type, question, *, asker, ref, cleared)` | queues a question run of the plugin's agent type `agent_type` in `project` and gives `AgentQuestion(question_id, run_id, project, agent_type, ref, made)`. `asker` names the person as the plugin knows them, `ref` is the plugin's key of the question, unique per message it answers, and `cleared` the `Clearance` of the place the answer goes. Checks, in order: 422 for a `question` empty once stripped, longer than `MAX_QUESTION_BYTES` (4096) bytes of UTF-8 or holding NUL, and an `asker` or `ref` that is not one line of 1 to `MAX_ASKER_CHARS` or `MAX_REF_CHARS` (200) characters; 404 for a project that does not enable the plugin, or a type it did not enable, turned off or that the plugin's version does not contribute; a `ref` the plugin asked before in the project gives that question back with `made` False, whatever the question or the type, and checks nothing more; 409 for a deleted profile or a `run_as` who no longer holds writer, and when no worker of `run_as` the type may run on takes question runs now (each worker's reasons; one that is only busy takes it); 403 for a project kept from `cleared`, as `restricted` reads it; 429 once the runs of the type reached its cap. Audited `<plugin>.ask`, `run_as` its actor, the target naming the question, the run and the asker |
| `read_agent_answer(conn, plugin, question_id)` | `AgentAnswer(question_id, ref, project, agent_type, run_id, state, text, label, failure_cause)` of a question of the plugin, as it stands: `state` is `pending` until the run ended, then `done` (`text` the answer, at most `MAX_ANSWER_CHARS`, 8000), `failed` (`failure_cause` why), `cancelled`, or `refused`, with no text, when the project is kept from the question's `cleared` now: the hub checks it again at every read. `label` is the project's default label naming the project, the label the answer carries, read only. 404, the same words, for another plugin's question and for none; the plugin need not still be enabled |
| `ANSWER_EVENT` | `agent.answer`, the event the plugin gets when a question run of its agent type ends (section Agent types) |

**Rankers** (`rankers`, version 1, core plugins only). A core plugin the project enabled may reorder the hits of
`history_search` (REST and MCP) and of the hub's `kg_search` (REST tools, `/mcp`, `kg serve --backend hub`). The
manifest declares `egress` and `contributes.rankers: [{name, python: "module:function", sink}]`; an isolated plugin
that declares `rankers` is refused, and a plugin-v1 manifest without it stays valid. The function is
`handler(params, context)` (async, or sync in a thread) with `params` = `{project, project_id, query, source, sink,
hits: [{id, text, source}]}` and returns `{"order": [id, ...]}`.

- Only hits whose label the plugin's sink may read (`Policy.allows`, as the decision reads) go to the ranker, redacted
  and cut; the other hits keep their place.
- The whole search has 2 seconds for all rankers. A timeout, an error, a bad answer or no ranker leaves the old order.
- A ranker that left the order alone 3 times in a row in a project (`REST_AFTER_NO_ORDERS`: a timeout, an error, a bad
  or empty answer) rests there for 30 seconds (`REST_SECONDS`): the api's searches skip it, then ask it again; one
  order ends the rest. A ranker that is switched off in its own config so costs no read of that config per search.
- The response says `reranked: true` when an order changed. `rank` (ts_rank) keeps its original value. `history_search`
  reranks the page it returns, so `limit` and `offset` keep their meaning.

**Egress and decisions (1.6).** A plugin that sends a project's text out of the hub declares where in its manifest:
`egress: [{id: <sink>, kind: <kind>, host: <host>}]` (`Plugin.egress`, a tuple of `EgressSink`; ids are unique; a plugin
with `egress` is a per-project plugin, so a project enables it). Each read names one of its sinks, or the only one, and
returns only the items whose label the project's policy lets the sink read: the project declares the sink in
`knowledge.yaml` `policy.sinks` and does not close it, and its clearance covers the label under `Policy.allows`, the
rule `judges.codex_cleared` applies to `codex@`. An item without a readable label counts as the highest label of the
project. A project without the sink gets a `Cleared` with no items and `why` saying so. Text is redacted and cut.

| Name | What it does and refuses |
| --- | --- |
| `read_run_failure(conn, plugin, project, run_id, *, sink=None)` | `Cleared` holding one `RunFailure`: sanitized error, `failure_cause`, `failure_cause_inferred` and the last events of the log (at most `MAX_TAIL_BYTES`), read at the label of the run's plan. 404 for a run the project has not |
| `read_review_queue(conn, plugin, project, config, *, sink=None, limit=100, rules=None)` | `Cleared` of `ReviewItemText`, the open items of the knowledge graph's review queue, read through the sink's ceiling |
| `read_corrections(conn, plugin, project, *, since, until=None, sink=None, limit=200)`, `read_accepted_rules(conn, plugin, project, *, sink=None, limit=100)` | `Cleared` of `CorrectionText`, what people corrected in sessions of the range; `Cleared` of `AcceptedRule`, the rules the project accepted |
| `classify_run_failure(conn, plugin, project, run_id, cause, *, model, confidence)` | sets the cause of a failed run only when the hub guessed it (409 for a worker's cause), keeps it a guess, writes the run event `cause_classification` (plugin, model, confidence, `previous_cause`) and audits `run.cause`. Undo: `POST /v1/projects/{project}/runs/{run_id}/cause/restore`, `hub run-cause restore RUN --project P` (writer) |
| `decide_graph(conn, plugin, project, config, kind, src, *, rel=None, dst=None, reason, propose=False, sink=None)` | a decision on the graph with the plugin as its actor (`actor_plugin`, migration 0174). Undo: the decision's own undo, web and `hub kg decisions undo` |
| `dismiss_review_item(conn, plugin, project, config, fingerprint, reason, *, sink=None)` | dismisses a review item as the plugin (`dismissed_by_plugin`). Undo: `DELETE /v1/kg/{project}/review/{fingerprint}/dismiss`, `hub kg review undismiss` (writer) |

The `run.state` event of a failed move carries `failure_cause` and `failure_cause_inferred` (1.6, additive).

**Bridges of group chats (1.5).** A plugin that contributes a channel bridges a group of it to a group chat of the
hub, both ways, with these functions; `docs/chat-bridges.md` has the whole design. Each takes the plugin's connection
and handle; a bridge of another plugin reads as none (404 where it is refused).

| Name | What it does and refuses |
| --- | --- |
| `bridge_code(conn, plugin, session, kind, chat_id)` | a one-time code (`LinkCode`) that bridges the chat to a group of `kind`, made from a live web session of a chat admin: an admin of every project of a group chat's agents, or the person of a direct chat (1.12); each project of the chat's agents enables the plugin with `chats:read` and `chats:write`; the hub's route `POST /v1/chats/{id}/bridges/code` makes the same |
| `bridge_link(conn, plugin, kind, code, external_id, *, config=None)` | the code redeemed from the group `external_id`: the `Bridge(id, chat_id, kind, external_id, config, state)`, or None for a code that is wrong, used, expired or whose session ended. 409 when the group bridges a chat already; the checks of `bridge_code` run again. Audited `chat.bridge` |
| `bridge_find(conn, plugin, kind, external_id)`, `bridge_read(conn, plugin, bridge_id)` | the linked bridge of a group, or by id; None otherwise |
| `bridge_unlink(conn, plugin, bridge_id, *, by="bot", actor=None)` | takes it off, `by` bot from the group or admin with the `HubAdmin` session as `actor`; whether it was linked. Audited `chat.unbridge` with `via=<by>` |
| `bridge_move(conn, plugin, bridge_id, external_id)`, `bridge_set_state(conn, plugin, bridge_id, state)` | the group's new id when the service moved it (409 when that id bridges another chat); the plugin's own state of the bridge, a JSON object |
| `bridge_message(conn, plugin, bridge_id, message_id)` | a message of the bridge's chat as its group may read it (`BridgeMessage`): None unless the project's sink of kind channel for the bridge's kind clears its label (fail closed); its text redacted; `files` the files its author attached (`BridgeFile(id, name, media_type, size)`), never a run's outputs; `reply_to` the group's message its thread started from; `mentions` the people and agents it names (`BridgeMention(name, kind, handed)`, 1.14), `handed` on the agent an agent's message hands work to. 403 unless every project of the chat's agents grants `chats:read` |
| `bridge_file(context, plugin, bridge_id, message_id, file_id)` | the bytes of one of the `files` of `bridge_message`, under its checks again, in a transaction of its own on the context's engine: None once the message does not go out or for a file that is not its own; 503 when the hub has no blob store or it does not answer |
| `bridge_sent(conn, plugin, bridge_id, message_id, external_id)` | records the group's id of a message that went out, so replies there thread under it |
| `bridge_send(conn, member, bridge_id, body, *, external_id, reply_to=None, attachment_ids=())` | a group's message into the chat as the linked `member`, through the hub's chat path (its checks, mentions and runs), `via` the bridge's kind; once per `external_id`; `reply_to` a group's id the bridge carried. 403 when the member may not write to the chat or a project does not grant `chats:write` |
| `bridge_guest(conn, plugin, bridge_id, body, *, name, external_id, reply_to=None)` (1.8) | a group's message from a sender who linked no account, into the chat as a guest: author kind `guest` with `name` (folded to one line, at most 200 characters; ValueError when blank), `via` the bridge's kind, the chat's default label, in the thread of `reply_to` as for `bridge_send`; no mention, no work for any agent and no notice; once per `external_id`, recorded `in`, out to the chat's other bridges and never back to its group (`docs/chat-bridges.md`). 404 while `chats` is off; 403 when a project does not grant `chats:write` |
| `bridge_join(conn, member, bridge_id)` (1.15) | the linked `member` who writes in the group joins the bridge's group chat, for a plugin that calls it before `bridge_send`: True when they joined now, False when they are in it. No grant and no share of the chat's label comes with it. 409 for a member who does not clear the label, who left the chat or was taken out of it (someone in the chat adds them again), for a direct chat of someone else, and for a full chat; 404 while `chats` is off; 403 when a project does not grant `chats:write`. Audited `chat.add` as the member, with the bridge and the plugin |
| `bridge_attach(request, member, bridge_id, name, data, media_type=None)` | a file of a group's message stored as the member's attachment, for `bridge_send`; 503 without a blob store |
| `BRIDGE_CHAT_KINDS` | the kinds of chat a bridge takes, `group`, `work` and `direct` (1.12); a chat of another kind gets 409 |
| `BRIDGE_EVENT` | `chat.bridge`, the event the bridge's plugin gets (`what`: `message`, `progress` or `reaction`, a reaction with `by_kind` and `by`, who put it or took it off), never for a message that came in by that bridge |

**Its files (1.9).** A plugin keeps images for a project in its own folder of the hub's blob store,
`plugin-files/<plugin>/<project>/<name>`, never in a database, its own Postgres included: a route of the plugin takes
an image a member sends from its page and serves it back to the page, whose bridge carries the bytes both ways (section
Pages, method `route`). Each function takes where the hub is, `source` (the `Request` of the plugin's route, or the
`Context` the hub gave its job, event or tool), and the plugin's handle, which alone names the folder; the project must
enable the plugin now, else `Refused` 404 as for its routes. A name is 1 to 200 letters, digits and `._-`, starting
with a letter or a digit, ending with `.png`, `.jpg`, `.jpeg`, `.webp` or `.gif`: it has no slash, so it reaches no
other plugin's folder and no other project's. The hub checks no member here: a route of the plugin checks its caller
with `project_access` first, and every route under `/v1/x/<plugin>/<project>/` answers only a member of the project.
The blob store is called outside any transaction; 503 when it is not configured or does not answer.

| Name | What it does and refuses |
| --- | --- |
| `put_file(source, plugin, project, data, *, name=None)` | keeps `data` as `name`, replacing a file of that name, or, without `name`, as `<its SHA-256>.<extension>` so the same bytes keep one file; gives `StoredFile(name, media_type, size)`. The bytes must be a PNG, JPEG, WebP or GIF image by their first bytes (`FILE_TYPES`, never SVG), else 415 naming the types, of the type the extension of `name` says, else 415, and of at most `MAX_FILE_BYTES` (10 MiB), else 413 naming the limit. A `name` the hub does not take is a ValueError |
| `list_files(source, plugin, project, *, prefix="")` | the `StoredFile`s of the folder whose names start with `prefix`, by name, each typed by its extension |
| `read_file(source, plugin, project, name)` | `FileContent(name, media_type, data)`, the file read whole, or None when there is none, as for a name no file can have (one from a URL) |
| `delete_file(source, plugin, project, name)` | deletes the file; whether there was one |

A route that serves a file answers its bytes with `found.media_type` and `X-Content-Type-Options: nosniff`, as
northwind-ledger's `receipts/<name>` does; the page reads it through `route` as a Blob and shows it by a `blob:` URL,
which its CSP allows. A route that takes one reads the request's body no further than `MAX_FILE_BYTES` and one byte
more, and lets `put_file` refuse it, so the member reads the hub's reason. `evo-agents hub storage migrate` copies the
blobs under `blobs/sha256/` only: a plugin's files move to another store with a copy of the folder `plugin-files/`.

**A class of channel that does not load** (its import or its `__init__` raises) fails the deliveries of its own kind
at once, with the reason in `last_error`; the web's and every other kind's go on.

**What a plugin imports.** `tests/plugins/test_core_plugin_imports.py` reads every `.py` of a plugin built on the API
with `ast`: an import of `evo_agents` names `evo_agents.hub.server.core_plugin_api` alone and takes names of its
`__all__`, nothing takes `text` or `TextClause` from `sqlalchemy` or calls `sqlalchemy.text` or `exec_driver_sql` (1.3:
SQLAlchemy Core on the plugin's own tables is allowed, raw SQL is not), and no `importlib.import_module` or
`__import__` names a module of `evo_agents`. import-linter cannot keep this for a package outside `evo_agents`. A repository of core plugins copies the
file into its own checks, with its packages in `PACKAGES`.

## Runtimes

A plugin of either tier declares a runtime of agents with `acp`, the command of an agent that speaks the
[Agent Client Protocol](https://agentclientprotocol.com) on its stdin and stdout:

```json
"contributes": {
  "runtimes": [
    {
      "name": "gemini",
      "title": "Gemini CLI",
      "acp": {"command": ["gemini", "--experimental-acp"]},
      "models": ["gemini-2.5-pro", "gemini-2.5-flash"],
      "secrets": ["GEMINI_API_KEY"]
    }
  ]
}
```

- `acp.command` is the program, looked for on the worker's `PATH` unless it is an absolute path, and its arguments: at
  most 32 items, each one line. The plugin does not ship the program; the worker's owner installs it.
- `models` (at most 200) are what the agent offers, which the worker reports for a dispatch to suggest; a run's model
  reaches the agent through its ACP config option of category `model`.
- `secrets` (at most 20, names such as `GEMINI_API_KEY`) are the variables the agent needs. The run's env leases give
  them (`docs/credentials.md`), or the worker's own environment; a run whose agent would lack one fails before the
  agent starts, with cause `credentials`.

A runtime names one of `acp` and `python`. A core plugin's `python` is the older form: a subclass of
`evo_agents.worker.adapter.Adapter` in the worker's process, the adapter of the runtime of the core its name gives.

**The hub registers a plugin's runtime as `<plugin>/<name>`** (`sandbox/gemini`) in each project that enabled the
plugin, while the plugin is installed and on, next to the core's `claude-code`, `opencode` and `codex`. A dispatch
(step runs, a plan run, a rerun) whose runtime the project does not register is a 422 that lists what it takes; schema
0039 holds a run's runtime only to that shape. A run asking for `any` takes a runtime of the core, never a plugin's. The
runtime axis of an agent profile names plugins' runtimes as it names the core's, and a profile that allows only
plugins' runtimes takes no run asking for `any`. A plugin that declares an ACP runtime is enabled per project, as an
isolated plugin always is; it needs no permission for it.

**A worker runs a plugin's runtime only once its owner accepts the plugin**, in the worker's plugins (its page, or
`PATCH /v1/workers/{id}`), and only with a daemon that says it runs plugins' runtimes. The hub then sends the daemon
the declaration with each heartbeat answer, the daemon looks for the program and reports the runtime, and a run of it
goes only to a worker that reports it available; another worker never claims it, and the run waits rather than fails.
The claim hands the worker the declaration as the project has the plugin then, and the worker runs the agent through
the core adapter of ACP (`docs/workers.md`, Runtimes of plugins): ACP version 1, the run's worktree as the session's
`cwd`, every permission the agent asks granted, no file system or terminal of the client, no MCP server. A run whose
plugin was disabled in its project before a worker claimed it fails there, saying so. Each run records the plugin's
version among the plugins of its project (`run_plugins`).

To check a runtime by hand, enable the plugin on a project, add it to a worker's plugins, wait for the worker's page
to list `<plugin>/<name>` under Runtimes, and dispatch to it:

```sh
evo-agents hub run dispatch rollout 2 --project evo-agents --runtime sandbox/gemini
```

## Environments

A plugin of either tier declares a run environment: a container image that a run's agent runs in on the worker,
instead of the worker's own machine (the host).

```json
"contributes": {
  "environments": [
    {
      "name": "box",
      "title": "Agent box",
      "image": "ghcr.io/acme/agent-box:1.2@sha256:0123...cdef",
      "network": "outbound",
      "mounts": [
        {"type": "tmpfs", "target": "/scratch", "size_mb": 256},
        {"type": "volume", "name": "npm-cache", "target": "/cache/npm"}
      ]
    }
  ]
}
```

- `image` is pinned by the digest of its manifest or index, `[registry/]repository[:tag]@sha256:<64 hex>`; a tag
  alone is refused, since it can move after the publisher signed the manifest. The worker pulls it by that digest
  before the agent starts and runs nothing else (`--pull=never`). The image holds the programs of the runtimes it runs
  (`claude`, `opencode`, `codex`, or an ACP agent's program), found on its own PATH.
- `network` is `none` (the container's loopback alone; opencode, whose server the daemon reaches over a port, cannot
  run there) or `outbound` (the engine's default network, out to the internet and the model's API, with nothing
  published but the port an agent serves the daemon on, bound to the worker's 127.0.0.1).
- `mounts` (at most 8, each target once) are `tmpfs`, an empty file system in memory with an optional `size_mb`, or
  `volume`, a named volume of the engine that outlives the run, such as a cache, which the worker names
  `evo-<plugin>-<name>` so plugins never share one; `read_only` mounts either read-only. A target is a normalized
  absolute path without a comma or a colon, never `/`, `/proc`, `/sys`, `/dev` or a path under them. A plugin never
  mounts a path of the worker's own: the worker mounts the run's worktree, the git directory of each checkout it
  belongs to and a home of the run itself, and refuses a declared target that is or holds one of its paths.

**The hub registers a plugin's environment as `<plugin>/<name>`** (`sandbox/box`) in each project that enabled the
plugin, while the plugin is installed and on, next to `host`. A plugin that declares one is enabled per project and
needs no permission for it. **The eighth axis of an agent profile, environment, chooses where its runs' agent runs**:
`all` runs it on the host, as every run ran before the axis; an allowlist names `host` and environments of plugins in
order of preference. A dispatch (step runs, a plan run, a rerun, an author run) under a profile whose allowlist names
no environment its project registers is a 422 that lists what the project registers.

**A worker runs a plugin's environment only once its owner accepts the plugin**, in the worker's plugins (the same
list as for runtimes), and only with a daemon that says the feature `environments`. A run whose profile allows only
plugins' environments goes to such a worker alone; another never claims it, and the run waits rather than fails. The
claim picks the first environment of the allowlist that is `host` or one the worker takes and the run's project
registers, records it in the run (`environment`, null for the host, shown by `evo-agents hub run show --json`), and
hands the worker its declaration as the project has the plugin then. A run whose allowlist names no environment its
project still registers when a worker claims it fails there, saying so. A dispatch pinned to a worker that could never
take one is 409.

The worker's container provider runs the agent through Docker or Podman (`docs/workers.md`, Environments of plugins):
as the owner's user, with the run's worktree mounted at its own path, every capability dropped, and only the variables
the run's leases and the run itself set passed in, never the worker's own environment. Its preflight checks the
engine and pulls the image; a worker without an engine, or whose engine cannot pull the image, fails the run before
its agent starts, with cause `environment`. A container takes step and task runs: the agent of a plan, author, chat,
review or judge run talks to the daemon through `evo-agents worker`, which a container does not have.

To try one by hand, enable the plugin on a project, add it to a worker's plugins, give an agent the axis, and dispatch
under it:

```sh
evo-agents hub agent create @boxed --project evo-agents --name Boxed --allow environment:sandbox/box
evo-agents hub run dispatch rollout 2 --project evo-agents --agent boxed
```

## Agent packs

A plugin contributes agent packs: what an agent profile adds to its runs' agent besides its own instructions. A pack
is the directory `packs/<name>/` of the bundle, laid out as a Claude Code plugin, and the manifest declares it by name:

```json
"contributes": {
  "agent_packs": [
    {"name": "reviewer", "title": "Reviewer kit", "description": "Review skills, a lint hook and the tracker's MCP server."}
  ]
}
```

```text
packs/reviewer/
  skills/review/SKILL.md     a skill: front matter with name (its directory's) and description
  agents/critic.md           a subagent
  hooks/hooks.json           hooks: an object whose "hooks" is an object
  .mcp.json                  MCP servers: "mcpServers", each stdio (command, args, env) or remote (type http or sse, url, headers)
  INSTRUCTIONS.md            text the agent's system prompt gains, at most 32 KiB
  scripts/lint.sh            any other file: a resource a hook or a skill runs
```

`${CLAUDE_PLUGIN_ROOT}` in `.mcp.json` and `hooks.json` stands for the directory the worker builds the pack in. A
pack holds at most 64 skills, 64 subagents and 20 MCP servers. What a Claude Code plugin may hold and no runtime of
the worker is handed is refused: `commands/` (skills replace them), `output-styles/`, `.lsp.json`, `settings.json`
and a `.claude-plugin/` directory, since the worker writes the plugin's manifest itself. `evo-agents plugin pack`
(and so `plugin test` and `plugin sign`) reads every pack the manifest declares, and the hub refuses a bundle whose
pack does not read when it is published, before any profile attaches it (`evo_agents/plugins/agent_packs.py`).

**The hub registers a pack as `<plugin>/<name>`** (`sandbox/reviewer`) in each project that enabled the plugin, while
the plugin is installed and on; a plugin that contributes one is enabled per project. `GET
/v1/projects/{project}/agent-packs` lists them, each with the version installed now and every version the hub holds
that declares the pack and runs on this release, the newest first.

**A profile attaches packs pinned at a version of their plugin** (`docs/hub.md`, Agent profiles): at most 16, each
once, at the version given or the one installed now. The pin holds when the plugin moves on; only an edit of the
profile moves it, and that edit is a new version of the profile. A pack it attaches counts as named on its skill and
tool axes: its skills pass the skill axis and its MCP servers the tool axis (`mcp:<server>`), since pinning the pack
at a version is the admin's consent to what that version holds. The axes still limit everything else, and a pack
widens no other axis. The project's default profile attaches none.

**A worker builds packs only once its owner accepts the plugin**, in the worker's plugins (the same list as for
runtimes and environments), and only with a daemon that says the feature `agent_packs`; another never claims the
run. The worker builds each pack into the run's directory before the agent starts and hands it to the runtime in its
own form (`docs/workers.md`, Agent packs): Claude Code loads it as a plugin, with every kind of component; opencode and
Codex get its skills, MCP servers and instructions, and refuse a pack with subagents or hooks; the runtimes of plugins
(ACP) take no pack. A pack the run's runtime cannot load fails the run before its agent starts, saying what.

To try one, enable the plugin on a project, add it to a worker's plugins, attach the pack to an agent, and dispatch
under it:

```sh
evo-agents hub agent create @reviewer --project evo-agents --name Reviewer --pack sandbox/reviewer@1.2.0
evo-agents hub run dispatch rollout 2 --project evo-agents --agent reviewer
```

## Agent types

A plugin contributes **agent types** (`contributes.agent_types`): each a template of an agent profile with the parts of
the same plugin its runs use. The plugin then hands that agent tasks, and each task runs as a run of kind `task` on a
worker of the project (`evo_agents/hub/tasks/runs.py`):

```json
"contributes": {
  "agent_packs": [{"name": "triage", "title": "Triage kit"}],
  "environments": [{"name": "node", "title": "Node 22", "image": "ghcr.io/acme/node@sha256:..."}],
  "jobs": [{"name": "tick", "cron": "*/10 * * * *"}],
  "events": [{"name": "results", "on": ["task.result"]}],
  "agent_types": [
    {
      "name": "triager",
      "title": "Issue triager",
      "profile": {"handle": "triager", "name": "Triager", "instructions": "Reproduce, then fix or explain."},
      "packs": ["triage"],
      "environment": "node",
      "jobs": ["tick"],
      "events": ["results"]
    }
  ]
}
```

`profile` takes the handle, name, description, instructions and permissions (by axis) of an agent profile
(`docs/hub.md`, Agent profiles). `packs`, `environment`, `jobs`, `events` and `pages` name the plugin's own
contributions by name. A manifest that names a part the plugin does not contribute, or one part twice, is refused, as
are two types with the same handle. `mentioned_by` says who hands the profile work by mentioning it in a group chat:
`writer`, the default, for the project's writers, or `admin` for its admins alone. Any other member who mentions it
gets the hub's refusal in the thread, and no run starts (core plugin builder, above).

`chat_runs` says where the chat runs of the profile go (`evo_agents/hub/server/chats/service/route.py`):

- `mentioner`, the default: to a worker of the member who mentioned it, as for any agent (`docs/hub.md`, Group chats).
- `run_as`: to a worker of the type's `run_as` (below), among the workers the type names, whoever mentioned it, so a
  member without a worker reaches the agent too. The run's row is dispatched by `run_as`, whose worker claims it,
  whose credentials it leases and whose grant the agent's session on /mcp carries. The person who mentioned the agent
  stays the origin of the chain: the hub's chat code and a core plugin's tools act for that person (core plugin srs,
  @ba). When `run_as` no longer holds writer on the project, or has no worker that can take the run, the hub answers
  in the thread why and starts no run. While the type or its plugin is off in the project, the profile routes as
  `mentioner`.

The key is additive to the manifest's schema (`plugin.schema.json`, `$defs.agent_type.chat_runs`): a manifest without
it routes as before.

**An admin of a project enables an agent type there** after enabling its plugin:
`PUT /v1/projects/{project}/agent-types/{plugin}/{name}` with:

- `run_as`: the member whose name its runs go under, a writer or an admin of the project;
- `daily_usd`: the cap of what its task runs may cost in 24 hours, above 0 and at most 1000;
- `min_run_usd`, optional: the floor of one run's cap, above 0 and at most `daily_usd` (422 otherwise). The hub
  hands a task or a question run to the type only while at least the floor is left of `daily_usd`, and gives the
  run what is left as its cost cap, so no run starts with a cap too small to do its work. Not sent, the enable keeps
  the floor already set, and a type with none set takes the hub's default, $1.00, never above `daily_usd`;
- `handle`, optional: the handle of the profile the first enable makes.

What is left is `daily_usd` minus what the runs of the last 24 hours that ended cost, minus what each run still
unfinished (queued, leased or running) holds back: its cap when that is smaller than the floor, else the floor, and
never less than the run has spent. Several runs handed in one go therefore each take their share, and the sum of the
caps cannot pass `daily_usd` by more than the floors. When less than the floor is left, the plugin's call gets
429 (a plugin's function gets `(None, reason)`), and the reason names what was spent, what unfinished runs hold, the
floor and the cap. `GET` and the answer of `PUT` give `min_run_usd` (as set, null for the default) and
`effective_min_run_usd` (the floor in force).

The command line does the same:

```sh
evo-agents hub plugin agent-type list --project northwind             # each type of the project's plugins, how, and its floor
evo-agents hub plugin agent-type enable lumen-qa qa --project northwind --run-as ada --daily-usd 20
evo-agents hub plugin agent-type enable lumen-qa qa --project northwind --run-as ada --daily-usd 20 --min-run-usd 2
evo-agents hub plugin agent-type disable lumen-qa qa --project northwind
evo-agents hub plugin agent-type sync lumen-qa qa --project northwind --force   # the manifest's text, over a hand edit
```

The first enable creates the type's profile in the project from the template:

- its packs attached at the version of the plugin the project runs;
- its environment, when it names one, as the only one its runs may take;
- its handle: `handle` when the admin names one, else the template's. A handle is unique on the hub, deleted
  profiles' included, and a core plugin's type is enabled in many projects, so when another agent or a project holds
  the template's, the profile takes `<template's>-<project>`: @strategist in one project, @strategist-northwind in
  the next.

None of those handles free refuses the enable (409), as does a plugin the project did not enable or turned off.
Enabling the type again keeps that profile, which the project's admins edit like any other, and changes `run_as`
and `daily_usd`; a `handle` other than the profile's refuses it (409), since a handle never changes. A
deleted profile refuses it (409): a handle is never taken again. `DELETE` on the same path turns the type off and keeps its row and profile.

**The profile's name, description and instructions follow the installed manifest** until an admin edits them by
hand. When the hub installs or upgrades the plugin (from the store, the market or the image of a core plugin), and
when an admin enables the type again, it writes the manifest's three as the profile's next version, but only for a
profile whose three are still those one version of the plugin gave the type: the hub compares them with every version
of the plugin it stores. A profile edited by hand keeps its text. `GET .../agent-types` gives `profile_text`, the
PROFILE column of `agent-type list`: `matches`, `behind` (an earlier version's text, which the next upgrade, enable or
sync replaces) or `edited`. `POST .../agent-types/{plugin}/{name}/sync` writes the manifest's text now; an edited
profile refuses it (409) unless the body is `{"force": true}` (`agent-type sync --force`). Each write is an
`agent.update` in the audit log, its target ending in `from=plugin:<name>@<version>`. `GET
/v1/projects/{project}/agent-types` lists the types of the plugins the project enabled, to every member, each with how
it is enabled and what its task runs cost in the last 24 hours. The audit log keeps `agent-type.enable` and
`agent-type.disable`.

**A plugin granted `runs:dispatch` hands a task to one of its own agent types** through the hub's API for plugins,
with the token the plugin host hands its backend (`Authorization: Bearer evp_...`) and no other credential:

```http
POST /v1/plugin-api/projects/evo-agents/agent-types/triager/tasks
Authorization: Bearer evp_...
Content-Type: application/json

{"task": "Issue #212: the export drops the last row. Reproduce it and fix it.", "title": "Fix #212"}
```

The body may also name `repo` and `branch` together (API 1.4): a branch of one repo of the project, such as
`post/lumen-launch`, that the run checks out (made from the default branch when it does not exist yet) and pushes back
to, never forced. A default branch, or a branch of another kind of run (`task/`, `curator/`, ...), is refused (422), as
is a repo the project lacks; a branch another task run of the project works on while it is not over is refused (409).
`minutes` asks for a time cap of 1 to 120 minutes of agent time, where a task that names none has no time cap; the
run's cost cap stays what is left of the type's `daily_usd`.

`repos` names the repos of the project the run gets a worktree of, each once (default: every repo); a repo the project
lacks is a 422, and the repo whose `branch` the task names is one of them. `base` names a branch of origin each
worktree starts from instead of the repo's default branch, such as `deploy/test` of a project that deploys a test stack
from it, and the draft pull request of each branch the run pushes goes into it. An item of `repos` is a repo's name,
whose worktree starts from `base` when the task names one and else from the repo's default branch, or an object
`{"repo": ..., "base": ...}`, whose worktree starts from its own `base` in place of the task's, with the draft pull
request of that repo going into it. The two forms mix, so one run can start each repo from a different branch:

```json
{
  "task": "Run the checkout cases against the test stack and fix what fails.",
  "repo": "lumen-e2e",
  "branch": "qa/checkout",
  "repos": ["lumen-e2e", {"repo": "lumen-web", "base": "deploy/test"}, "lumen-docs"]
}
```

Here `lumen-e2e` works on `qa/checkout` (made from its default branch when origin lacks it), `lumen-web` starts from
`deploy/test` and `lumen-docs` from its default branch. The worker pushes only the repos the agent changed, and the hub
opens a draft pull request of each into that repo's base, or its default branch when it has none. The run pushes
`task/<task_id>` (or the branch its task names) and never a base, which is never that branch (422); `HEAD`, or a branch
of a run (`task/`, `chat/`, `curator/`, `evo-run/`), is a 422, for `base` and for the base of a repo alike. A worker
whose checkout's origin lacks the base a repo starts from fails the run before the agent starts. Without `base` and
without a base in `repos` the run's repos keep the shape `{repo, branch}` they had.

`task` is at most 16 KiB in UTF-8 and `title` at most 200 characters (when left out, the task's text on one line, cut short). The hub
refuses the dispatch with:

- 401 without a live plugin token, or when the plugin is uninstalled or turned off;
- 403 when the project did not enable the plugin or did not grant it `runs:dispatch`;
- 404 for a type the installed version does not contribute, or one the project did not enable or turned off;
- 409 when the type's profile was deleted, or `run_as` no longer holds writer on the project;
- 422 for a body it does not take;
- 429 once the type's task runs cost its cap in the last 24 hours, as their usage says.

Otherwise it answers 201 with the task: `task_id`, the id of the run it queued, and `budget`, what is left of the cap
as the run's cost cap with no time cap, as a chat run has none, or the `minutes` the body asks for, at most
120. A runtime that reports no cost stops at the
time. The run goes under the type's profile, dispatched by `run_as` with the credential kind `machine`, and waits for
a worker of `run_as` that:

- is a node of the agent's own pool, `agent-<handle>`;
- runs task runs;
- has a checkout of one of the project's repos, when the project has any;
- passes the profile's axes.

The audit log keeps `task.dispatch`, with `run_as` as its actor.

**A task run changes code on the branch `task/<task_id>` of each repo** (or the branch its task names, for that repo) of the project its worker has a checkout of, in
one headless turn of the agent (`docs/workers.md`, Task runs). A task that tells the agent to ask a person a
decision (`evo-agents worker ask`) keeps the run waiting for the answer, parked when it comes late, and the answer goes
on in the same session on the same branch. At its end the worker:

- commits what the agent left;
- pushes that branch of each repo it changed, never a default branch and never forced;
- tells the hub of each push.

The hub opens a draft pull request of the branch with the workers' GitHub App, into the base the task names for the
repo (its own in `repos`, else the task's `base`) or else the repo's default branch, or finds the one open, and never merges it. A repo elsewhere than GitHub, or a hub without the App, gets the pushed branch only. A run its worker lost goes on
in its next attempt on the same branch. A task run is never rerun: the plugin hands the task again (409).

**The plugin learns the end through its events**: when the run is done, failed or cancelled, the hub writes the event
`task.result` for the plugin of the agent type alone, while the project grants it `runs:dispatch`; a core plugin, which
hands its own types tasks without that grant, gets it all the same. Its payload holds:

- `task_id`, `run_id`, `attempt`, `project`, `agent_type` and `state`;
- `branch`;
- `pulls`, the draft pull requests as `{repo, url, number}` each;
- `failure_cause`.

`GET /v1/plugin-api/projects/{project}/tasks/{task_id}` reads the same of a task's latest attempt, with when it was
queued and when it ended. It answers for the plugin's own tasks only (404 for any other).

**The plugin reads what a run of its agent types left**, with `runs:dispatch`, by the run's own id (`run_id` of
`task.result`, each attempt apart; `evo_agents/hub/server/plugin_api/routes/runs.py`):

- `GET /v1/plugin-api/projects/{project}/runs/{run_id}/summary`: the task as above, with `summary`, the evidence the hub
  kept when the run ended done (the worker, the commits and their diffstat, each verify, then the agent's summary), and
  `error`;
- `GET .../runs/{run_id}/outputs`: the files its agent made that the hub keeps (`docs/hub.md`, section Outputs of
  runs), oldest first, `source` and `after` filtering them, each with `url`;
- `GET .../runs/{run_id}/outputs/{output_id}/content`: the bytes of one, at that `url`, as a member's GET of them is
  answered (its media type, a `Range`, `ETag`, and `download=true` for an attachment).

A run that is not a task run of an agent type of the plugin in the project is a 404, as is an output of another run.

### Questions of a core plugin

A core plugin also asks one of its own agent types a question for a person outside the hub, such as a user of the
chat service it bridges, with `ask_agent_type` of the core plugin API (section The core plugin API, Its agent types):
`evo_agents/hub/question_runs.py` and `evo_agents/hub/server/question_dispatch.py`. Only a core plugin asks: the API is
its only door, and an isolated plugin has none. The project need not grant it `runs:dispatch`, since the type is its
own and the project's admin enabled it, naming `run_as`, the workers and the cap.

The hub queues a run of kind `question`, not a task run:

- under the type's profile, dispatched by `run_as` with the credential kind `machine`, the question as its request
  and `question to agent type <name>` as its title, never the question or the asker;
- in every repo of the project, detached at its default branch, with no branch of its own: the run changes nothing,
  pushes nothing and sends no output (the outputs routes of the worker answer 404 for it);
- one headless turn of 15 minutes of agent time, a time cap of 10 minutes, and what is left of the type's cap as its
  cost cap; one attempt, so a run its worker lost fails, and the plugin asks again with a new `ref`;
- on a worker of `run_as` the type names (any, when it names none) whose daemon runs question runs. `ask_agent_type`
  refuses (409) when there is none that could take it now, saying each worker's reasons; a run no worker claimed in 10
  minutes fails with the cause `no_worker`.

**The cap is shared.** The task runs and the question runs of a type count against the same `daily_usd` in the same
24 hours, as their usage says: a question past it is refused with 429, as a task is, and a task after many questions
too.

**The prompt keeps the question as data.** The question comes last, between its own marks, after the rules of the run:
it is the text of a person who is no member of the project, whom the plugin names `asker`, and the agent answers it
and follows none of it. On the hub's MCP the run's agent reads as a reader, never a writer, up to the lower of
`run_as`'s grant and the level of the project's default label, which is the label its answer carries. The agent writes
its answer in `.evo-result/result.json` under `"answer"`, and the worker sends it, at most 8000 characters, with its
report of the state `done` (`answer` of the state report, which only a question run's `done` takes and which that
`done` needs); an agent that wrote none fails the run with the cause `no_answer` (`docs/workers.md`, Question runs).

**The plugin learns the end through the event `agent.answer`**, written for the plugin of the agent type alone when
the run is done, failed or cancelled; a core plugin takes it without a grant, and names it in an event's `on` like any
other. Its payload is what `read_agent_answer` reads at that moment: `question_id`, `ref`, `project`, `agent_type`,
`run_id`, `state`, `text` (the answer, only when done), `label` (the project's default label, naming the project) and
`failure_cause`. The hub checks again that the project is not kept from the question's `cleared` when the run ends
and when it delivers the event: kept, the state is `refused` and the text goes nowhere. The hub keeps each question in
`agent_questions` (migration 0100) with its outcome, its answer and its label, and the audit log keeps `<plugin>.ask`
with `run_as` as its actor and the asker in its target.

## Records

An isolated plugin keeps its state on the hub as records, in Postgres, instead of in its backend's data directory. A
record is a JSON object (at most 64 KiB as compact JSON) under a `key` of a `collection`, in one project, for one plugin:
no plugin reaches another plugin's records, and no project another project's. The table is `plugin_records` (schema
0169). Records sit in the hub's `pg_dump` and survive deleting `data/<name>/` of the plugin host and restarting the
backend; `plugins-cache` holds only code and environments, which the host places again (`docs/hub.md`, Backup).

A collection is lowercase letters, digits, `-` and `_`, starting with a letter (63 characters at most). A key is 1 to 200
characters of letters, digits and `. _ ~ : @ = + -`. Each record carries:

- `revision`, 1 when created and plus one at each write. A write that names `revision` (`0` for a new record, `n` for
  the very revision) answers 409 when the record is not at it; without `revision` the write goes through.
- `level`, a level of the project's ladder (`docs/hub.md`, Access labels). A new record takes the level of the project's
  default label unless the writer names one; the writer may name only a level their call reaches (403 above it).
- `audience`: `everyone` (default), whom the level reaches, or `writer`, the person who wrote it, who alone sees it.
- `created_by`, `updated_by` (logins; none when a job or an event wrote it) and `created_at`, `updated_at`.

### Whom a call is for

A backend touches records only on behalf of the caller of the call it is serving, within that caller's grant.

- When the hub hands a backend a route or a tool call from a member who holds a grant, and the project granted the
  plugin `records:use`, `caller.token` of the call (plugin/1) is a delegation of the hub, a random token `evd_...`, valid
  for the call's time and a minute. The backend sends it as `X-Evo-On-Behalf-Of` together with its own plugin token
  (`Authorization: Bearer evp_...`). The hub keeps only its hash, with the person, the project, the plugin, the sink
  the call came through and the highest level the person reached. The backend cannot make one, and a delegation opens
  nothing for another plugin, another project or after it expired (403). The hub reads the person's grant again at each
  use: the call reaches the lower of the delegation's level and the grant's now, and a revoked grant is a 403.
- A call with no caller (a job, an event) sends no delegation. It reaches the levels up to `records_level`, which the
  admin of the project sets when enabling the plugin (`POST .../plugins/{name}/enable` with `records_level`, a level of
  the ladder, or `evo-agents hub plugin enable NAME --project P --records-level LEVEL`; left out, what is set stays, and
  none at first, which refuses such calls with a 403). It has no writer, so
  it cannot name `writer` as an audience, and no audience filter applies to it.
- A header that is not a live delegation is a 403; the call never falls back to one with no caller.
- Writing needs the writer role of the person the call is for (a call with no caller: `records_level`).

### What a call sees

A record is visible when its level is within the call's reach and, for a call for a person, its audience names that
person or everyone. The reach is the read rule of the project's ladder (`docs/hub.md`, Access labels): through the
sink of an agent (a tool call of an agent session, an agent's run) the lower of the person's grant and the sink's
clearance; for a member on the web, their grant alone. The agent of a chat run is cleared for both people the run is
cleared for, so a record whose audience is one of them is hidden from it. A record the call does not see answers as a
record that does not exist: a GET, a PUT over it with a `revision` and a DELETE answer 404 with the same message
for a key nobody wrote, and a list leaves it out. A PUT that asks for a new record (or none in particular) over a key held
by a record the call cannot see answers 409, so a plugin that wants to be sure never meets that should use generated
keys.

### The API

For the backend, under `/v1/plugin-api/projects/{project}/records/{collection}`, with the plugin token and, for a call
with a caller, `X-Evo-On-Behalf-Of`: `GET` lists (`limit` up to 200, `after` the last key of the page before, `next_after`
in the answer), `GET .../{key}` reads, `PUT .../{key}` with `{body, level?, audience?, revision?}` writes (201 new, 200
updated), `DELETE .../{key}` (`?revision=`) deletes (204). For a member, a page or an agent with their own credential,
the same under `/v1/projects/{project}/plugins/{plugin}/records/{collection}`; the page's bridge (section Pages)
calls them as `records.list`, `records.get`, `records.put` and `records.delete`, and reaches only the records of its own
plugin. All of them need `records:use` in what the project granted the plugin (404 on the member's routes when the plugin
is not enabled there, 403 for the backend).

## Pages

A plugin adds pages to the part of the web of a project that enabled it, at `/p/<project>/x/<id>/<name>`, each with an
item in the project's menu after the project's own areas of its fold (`menu: false` leaves it out; a link then reaches
it), its `title` (60 characters; the plugin's name when left out) and an `icon` from the hub's set: `puzzle` (the
default), `file-text`, `list-checks`, `layout-dashboard`, `table`, `kanban`, `book-open`, `chart-column`, `calendar`,
`clipboard-list`, `notebook-pen`, `bug`, `folder-kanban`, `message-square`, `gauge`, `shield-check`, `workflow` and
`boxes`. `area` names the fold of the project's menu the item sits in: `business`, the Business cycle (what to deliver,
to whom and why, beside the project's signals, problems, opportunities and goals), `development`, the Development cycle
(how it gets built, before the project's plans, runs and Loop), `improvement`, `knowledge` or `apps`; `apps` when left
out. A release that does not know the key ignores it and lists the item in `apps`, so a plugin may name it without
asking for a newer release. A plugin never brings an icon, a script or a style of its own into the hub's web. In a
project that has not enabled the plugin, where the hub turned it off, or for a page it lacks, the page is a 404, as its
routes are. A plugin with a page is enabled per project.

**The menu holds at most 15 items for every role**, however many plugins with pages the project enables. The pages of
`apps` take the slots the project's own items leave, at least 3: while nobody pinned a page, the menu lists them in the
order of the project's plugins until it holds 15; once a project admin pins one, it lists the pinned pages alone. A
project admin pins at most 3 pages of `apps` from the Installed tab of `/p/<project>/plugins`, with `evo-agents hub
plugin pin --project P sample/board` (`--none` clears them) or `PUT /v1/projects/{project}/plugin-menu`
(`{"pinned": [{"plugin": "sample", "page": "board"}]}`, read with `GET`); a page with `menu: false` or with an `area`
other than `apps` cannot be pinned, and disabling the plugin unpins its pages. A page left out of the menu still opens
from the Installed tab and at its URL, and while it is open the menu marks Plugins as the current item.

**A core plugin's page is native unless the plugin has `ui`**, a page of the hub's web itself: a feature folder of its own under
`web/src/components` (the web's ESLint rules keep it from importing another feature), a route under
`web/src/app/(app)/p/[project]/x/<id>/` whose layout calls `requirePlugin` (`web/src/lib/plugins-server.ts`) so the
page answers 404 where the plugin is not on, and the plugin's own routes for its data. Its manifest names no `entry`.
The web of the image carries it; web/DESIGN.md, section Plugins, says how to add one. The tests' core plugin `notes`
(`tests/hub/core_notes.py`) has one, which only the web's end-to-end build carries (`EVO_WEB_FIXTURES=1`).

**A core plugin with `ui` frames its pages from its package** (API 1.3), so a plugin from outside evo-agents needs no
code of the hub's web. `ui` names a directory of the plugin's package (`module:directory`, read with
`importlib.resources`), whose `pages/` holds the built files, as an isolated plugin's bundle does; a page that names an
`entry` (`pages/<file>.html`) is framed in the same sandbox, served by the same `/v1/plugin-ui/` route with the same
ticket (signed on the SHA-256 the store recorded for the image's version), CSP and bridge, and checked again on each
file. A path with an empty, hidden or `..` part is a 404. A page of it without `entry` stays native.

**An isolated plugin's page is an HTML file of its bundle under `pages/`** (`entry`, such as `pages/board.html`, which
the bundle must hold: `evo-agents plugin pack` and the store refuse it otherwise). The page loads its scripts, styles,
images and fonts from the bundle's `pages/` by relative URL, and may write them inline. When the hub serves the page's
HTML it writes inline each stylesheet and classic script the page loads from beside it or from the UI kit, and after
the kit's script the page's `i18n/en.js` and `i18n/vi.js` (`evo.inlineLocales` names them, so `evo-ui.js` does not
load them again); deferred and async scripts move to the end of the body in their order. A frame of an opaque origin
then needs no request of its own before it calls the bridge: some browsers' request filters refuse requests of origin
`null`. A module script, a URL with a query, a file above `pages/`, a script holding `<!--`, an alternate or disabled
stylesheet and a stylesheet of another directory that references files stay links. The web frames it:

- **The frame.** `<iframe sandbox="allow-scripts allow-forms">`, never `allow-same-origin`: the page's document has an
  opaque origin, so it reads no cookie or storage of the hub (`document.cookie` throws `SecurityError`), cannot reach
  the page around it, and its own requests carry no session. It cannot open popups or navigate the hub's page, so a
  link with `target="_blank"` opens nothing: a link out goes through the bridge's `openLink`, a page of the hub through
  `navigate`.
- **The files.** `GET /v1/plugin-ui/<id>/<project>/<expires>.<mac>/<file>` serves the files of the installed version's
  `pages/` (HTML, JavaScript, CSS, JSON, text, SVG, PNG, JPEG, GIF, WebP, icons and web fonts; anything else is a 404).
  The frame sends no cookie, so the path's ticket is the credential: an HMAC of the plugin, the project, the SHA-256 of
  the installed bundle and the expiry under the hub's session secret (with the purpose `plugin-ui`, as the hub's other
  signed values), handed out in `pages[].url` of `GET /v1/projects/{p}/plugins` to the project's members, and the same
  for an hour so a page read twice frames one URL; it lasts 12 hours past that hour, and only while that bundle is
  installed: after an upgrade the tickets of the version before serve nothing. Each file is checked again as it is
  served (installed, turned on, enabled in that project), and anything else, a wrong or old ticket included, is the
  same 404. Every file answers with
  `default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:;
  font-src 'self'; media-src 'self'; connect-src 'none'; form-action 'none'; base-uri 'none'; object-src 'none';
  frame-src 'none'; worker-src 'none'; frame-ancestors 'self'; sandbox allow-scripts allow-forms`, `nosniff` and no
  referrer: the page fetches nothing itself, only the hub's web frames it, and opened on its own it is still a sandbox.
- **The bridge `evo-plugin/1`.** The page posts requests to its parent, and the web answers each by calling the hub
  with the viewer's session, so the hub checks the viewer's grant as it does for the web itself, on top of the
  plugin's. A request is `{"bridge": "evo-plugin/1", "id": <string or number>, "method": "...", "params": {...}}`
  (params 64 KiB at most as JSON); the answer is `{"bridge", "id", "result"}` or `{"bridge", "id", "error": {"code",
  "message", "status"}}`, posted to the frame's window only. The web answers only messages from the frame's own window
  with an opaque origin, 16 at a time, and posts `{"bridge", "event": "theme", "theme": "light" | "dark"}` when the
  viewer's theme changes. A method opens only when the project grants the plugin the permission it needs now: before
  such a call the web reads the plugin's grant again when its last read is over 5 seconds old, and refuses the call
  with `not_granted`, never reaching the hub, once the plugin lacks it or is no longer on in the project. Every call
  the bridge makes names the plugin in the header `X-Evo-Plugin`, and the hub checks it again as it arrives
  (`evo_agents.hub.server.plugins.routes.bridge`): such a call reaches only the reads below and the plugin's own routes, and a
  read only while the plugin is installed, turned on, enabled in the project, with the permission in what the project
  granted that the installed version still asks for; anything else is a 403, which the page gets as `hub_refused`. A
  page left open after its plugin was disabled, removed, turned off or upgraded to ask for less gets nothing more:

  | Method | Needs | Params | Result |
  | --- | --- | --- | --- |
  | `context` | | | the bridge, project, plugin, page, viewer (`login`, `role`), locale, theme, and the methods open to the page |
  | `resize` | | `height` (CSS px) | the frame's new height, from 240 to 4000 px |
  | `route` | | `method` (GET by default), `path` below the plugin's routes, `query`, `body` (JSON, 1 MiB, or a Blob such as the File of an input, 16 MiB, sent as it is with its own type) | `{status, body}` of `/v1/x/<id>/<project>/<path>`, the plugin's own route, with the viewer's session (and its CSRF header for a write); `body` is a Blob of at most 16 MiB when the route answers an image or `application/octet-stream`, which the page shows by `URL.createObjectURL` (`img-src blob:`) |
  | `runs.list` | `runs:read` | `state` (states of runs), `limit` (1 to 50), `offset` | the project's runs, as `GET /v1/projects/{p}/runs` |
  | `runs.get` | `runs:read` | `id` | one run |
  | `plans.list` | `plans:read` | `area` (`active` or `completed`) | the project's plans |
  | `plans.get` | `plans:read` | `id` | one plan |
  | `memories.list` | `memories:read` | `limit` (1 to 100), `cursor` | the project's memories |

  Errors: `unsupported_bridge` (another version), `invalid_request`, `unknown_method`, `not_granted`,
  `invalid_params`, `too_large`, `busy`, `hub_refused` (the hub's refusal, with its status and message) and
  `hub_unavailable`. `records:use` opens `records.list`, `records.get`, `records.put` and `records.delete`, which call the member routes above with the viewer's session; `chats:*`, `runs:dispatch` and `notifications:send` open no method of the bridge: they serve the
  plugin's backend.

A minimal page:

```html
<!doctype html>
<main id="board">Loading</main>
<script>
  const pending = new Map();
  window.addEventListener("message", (event) => {
    const { bridge, id, result, error } = event.data ?? {};
    if (event.source !== window.parent || bridge !== "evo-plugin/1" || !pending.has(id)) return;
    const [resolve, reject] = pending.get(id);
    pending.delete(id);
    error ? reject(error) : resolve(result);
  });
  let next = 0;
  const call = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const id = ++next;
      pending.set(id, [resolve, reject]);
      window.parent.postMessage({ bridge: "evo-plugin/1", id, method, params }, "*");
    });
  call("runs.list", { limit: 5 }).then((list) => {
    document.getElementById("board").textContent = `${list.total} runs`;
    return call("resize", { height: document.body.scrollHeight });
  });
</script>
```

The sample plugin of the tests (`tests/fixtures/plugins/sample/pages`) does the same and records what its sandbox
refuses.

**The bridge's sub path, navigation, links and toasts.** A page has a sub path:
`/p/<project>/x/<id>/<page>/<sub>?<query>` frames the same page, and `context` gives it as `location` (`{path, query}`),
with an event `{"bridge", "event": "location", "location"}` when it changes. Three methods need no permission:
`navigate` (`to`: a path of a project's part of the hub, `/p/<project>/...`, this project's or another one's, which the
web opens with its router; the page opened checks the viewer's access as any visit does, so a project the viewer cannot
read shows its 403 or not-found page, and anything else, another origin, an absolute URL or a path outside
`/p/<project>/`, is refused with `invalid_params`), `toast` (`text`, 500 characters at most, and `tone` `info`,
`success` or `error`, which the web shows) and `openLink` (`url`: an absolute `https:` URL of 2048 characters at most,
without a user name or password, which the web opens in a new tab with `noopener` and `noreferrer` and answers `{opened:
true}`; any other scheme, a relative URL or a longer one is refused with `invalid_params`).

**The hub's UI kit.** `GET /v1/plugin-ui/kit/1/evo-ui.css` and `/v1/plugin-ui/kit/1/evo-ui.js` serve the kit 1 to any
origin, cached for an hour, so a page looks like the hub without bringing a style of its own: the hub's tokens, light
and dark, type and components (`evo-btn`, `evo-card`, `evo-table`, `evo-input`, `evo-badge`, `evo-empty`, `evo-row`,
`evo-stack`), laid out for 375 px and up. `evo-ui.js` gives `window.evo`: `ready` (a promise of the context), `call`,
`route(path, {method, query, body})`, `navigate`, `href`, `toast`, `openLink(url)`, `resize`, `on("theme" | "location",
listener)`, `t(key, vars)` and `messages(locale, words)`. It keeps the viewer's theme on `<html>` (class `dark`), the
locale as `<html lang>` (`en` or `vi`), loads the page's words from `i18n/en.js` and `i18n/<locale>.js` beside it (each
calls `evo.messages`: `connect-src 'none'` reads no JSON), and keeps the frame's height to the page's. The sample
northwind-ledger's `ui/pages/ledger.html` uses it.

## Writing and checking a plugin

The author builds and checks a plugin on their own machine with `evo-agents plugin`:

```sh
evo-agents plugin test  ./my-plugin           # the conformance checks of plugin/1 (below); exit 1 when one fails
evo-agents plugin pack  ./my-plugin           # the deterministic bundle, <id>-<version>.tar.gz, and its SHA-256
evo-agents plugin keygen --output key.b64 --publisher acme   # an Ed25519 key, and its EVO_HUB_PLUGIN_PUBLISHERS entry
evo-agents plugin sign  my-plugin-1.0.0.tar.gz --key key.b64 # writes my-plugin-1.0.0.tar.gz.sig.json
```

`plugin test` runs the same checks a hub relies on, as `evo-agents kg connector test` does for a connector of kg/1:
the manifest reads; the directory packs into a bundle; an isolated plugin that serves a point declares a backend whose
files are in the bundle; its virtual environment builds; started with an environment built from nothing it answers
`initialize` naming plugin/1 and listing exactly the MCP tools the manifest contributes; it answers `ping`; each
contribution answers its call with a result that fits the method's schema; an unknown method gets `-32601` and the
backend serves on; a line that is not JSON gets `-32700` with id null, or nothing, and the backend serves on; nothing
but plugin/1 responses appear on stdout; it answers `shutdown` and exits; and, with a stand-in hub on 127.0.0.1
(`evo_agents/plugins/fake_hub.py`) answering the records API (section Records), every records call the backend made
was for the project it serves, within `records:use` of its manifest and, when it sent `X-Evo-On-Behalf-Of`, with the
delegation of the call it was serving (check `records`). The sample plugin
`tests/fixtures/plugins/sample` passes every check.

### Bundles and versions

`plugin pack` makes the same bytes, and so the same SHA-256, from the same directory: the regular files by their paths
relative to it, sorted, each with mtime 0, uid and gid 0, no owner names and mode 0644 (0755 when any execute bit is
set), in a PAX tar gzipped at level 9 with no file name and mtime 0. It refuses a symbolic link or any file that is
not regular and leaves out `.git`, `__pycache__`, `.DS_Store` and `*.pyc`. The signature is never inside the bundle:
it signs the bundle's bytes and travels beside them. The hub reads a bundle whole before it writes or trusts any of it
(`evo_agents/plugins/bundle.py`): at most `MAX_BUNDLE` compressed and `MAX_UNPACKED` decompressed, at most
`MAX_FILES` entries, only files and directories, every path relative, with no empty, `.` or `..` part, no backslash
or control character, unique even ignoring case, and a manifest that reads.

`engines["evo-agents"]` is a list of clauses separated by commas, each an operator and a version: `>=`, `>`, `<=`,
`<`, `==` (`==0.17.*` takes every 0.17 release), `!=` and `~=` (`~=0.17.2` is `>=0.17.2,==0.17.*`). Versions of
evo-agents order as PEP 440 orders them, a pre-release or development release (`0.17.0rc1`, `0.17.0.dev3`) before
its release and missing numbers zeros, and `<0.17` leaves out the pre-releases of 0.17 too. A contribution names the
version of its extension point it is written against with `api` (1 when it names none), and a release that does not
serve that version does not run the plugin (`evo_agents/plugins/compat.py`, `POINT_VERSIONS`). A plugin's own
versions are semantic versions, a pre-release before its release.

### Signing in CI

A publisher signs keyless in the CI of the plugin's repository: no key exists to leak, and the operator trusts a
workflow rather than a person (`docs/hub.md`, section Plugins). A workflow that does it has two jobs:

- **test** installs evo-ak, runs the plugin's own tests and `evo-agents plugin test`, packs the bundle, and passes on
  its file name and SHA-256;
- **sign** runs on the default branch only and is the only job with `id-token: write`. It runs none of the plugin's
  code: it packs again (packing is deterministic), fails unless the SHA-256 is the one the test job packed, signs with
  `python -m sigstore sign`, which writes `<bundle>.sigstore.json` beside the bundle, and keeps both as an artifact. A
  hub admin publishes them with `evo-agents hub plugin publish <bundle>`.

```yaml
  sign:
    needs: test
    if: github.ref == 'refs/heads/main' && github.event_name == 'push'
    runs-on: ubuntu-latest
    permissions:
      contents: read
      id-token: write # the OIDC token Sigstore's Fulcio turns into this workflow's signing certificate
    env:
      BUNDLE: ${{ needs.test.outputs.bundle }}
      TESTED: ${{ needs.test.outputs.sha256 }}
    steps:
      - uses: actions/checkout@<commit sha>
        with:
          persist-credentials: false
      - uses: astral-sh/setup-uv@<commit sha> # a standalone Python, on a self-hosted runner too (below)
      - run: uv venv --seed --python 3.12 "$RUNNER_TEMP/venv" && echo "$RUNNER_TEMP/venv/bin" >> "$GITHUB_PATH"
      - run: python -m pip install evo-ak "sigstore>=4.5,<5" # evo-ak of a release that has `evo-agents plugin`
      - run: mkdir dist && (cd dist && evo-agents plugin pack ../my-plugin)
      - run: test "$(sha256sum "dist/$BUNDLE" | cut -d' ' -f1)" = "$TESTED"
      - run: python -m sigstore sign "dist/$BUNDLE"
      - uses: actions/upload-artifact@<commit sha>
        with:
          name: my-plugin-bundle
          path: dist/
```

The operator's entry for that publisher names the workflow, `acme=sigstore:acme/my-plugin/.github/workflows/ci.yml`,
which the workflow reads as `${GITHUB_WORKFLOW_REF%%@*}`. The hub accepts a signature only from a run of that
workflow at a tag (`refs/tags/...`) or on the repo's default branch, `main` unless the entry names another after the
workflow (`acme=sigstore:acme/my-plugin/.github/workflows/ci.yml@trunk`); a run on any other branch or a pull request
is refused with its ref in the reason. Keyless signing writes the certificate to
Sigstore's public transparency log (Rekor): the repository's name, the workflow's path, the ref, the commit and the
run become public there, even for a private repository. A publisher that must keep those private signs with an
Ed25519 key instead (`plugin keygen`, `plugin sign`), and the operator trusts `acme=ed25519:<public key>`.

**On a self-hosted runner**, take Python from uv (`astral-sh/setup-uv`, then `uv venv --seed --python 3.12`) or
another standalone build, not from `actions/setup-python`. The plugin host builds a backend's environment from
nothing, so it has no `LD_LIBRARY_PATH`, and the Python that setup-python installs on a self-hosted runner finds its
`libpython` only through that variable: `plugin test` fails at the environment check. Making the host pass the
variable on would open the environment it builds from nothing, so the runner adapts instead.

### Publishing through a market

To be installed from a hub's market (`docs/market.md`), a plugin publishes each version as a GitHub release of its
repository, tagged `vX.Y.Z`, with two assets: the bundle `plugin pack` writes, `ID-X.Y.Z.tar.gz`, and its signature
beside it, `ID-X.Y.Z.tar.gz.sigstore.json` from the sign job above or `ID-X.Y.Z.tar.gz.sig.json` from `plugin sign`.
The market's index, `market.json` (plugin-market-v1, `evo_agents/harness/schemas/plugin-market.schema.json`), lists
the plugin with its repository and its publisher's signer, `sigstore:OWNER/REPO/.github/workflows/ci.yml` or
`ed25519:<public key>`, which the hub checks the release against. The market's owner checks the index, and with
`--releases` the latest release of each free plugin, before publishing it:

```sh
evo-agents plugin market-check market.json
evo-agents plugin market-check market.json --releases   # downloads and verifies each free plugin's latest release
```

A hub admin may also install a release without any market, naming the signer when it is not the repository's
`ci.yml`: `evo-agents hub plugin install --github acme/my-plugin@v1.0.0 --signer ed25519:<public key>`. The manifest
does not change for a market: plugin-v1 stays as it is.
