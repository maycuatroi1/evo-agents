# Getting started

Choose a starting point:

- [Try the example without a hub](#try-the-example-without-a-hub): a simulated walkthrough on the web, or a manifest check on your machine.
- [Build a project knowledge base](#build-a-project-knowledge-base) from uploaded archives or Git repositories on a hub.
- [Run your first plan](#run-your-first-plan) with a team hub and a worker.

## Try the example without a hub

Two options need no hub account, no key and no model:

- **Simulated walkthrough on the web.** The [try-out on hub.evoagent.dev](https://hub.evoagent.dev/about#product-try)
  shows an example project. It is simulated and does not connect to your repos.
- **Check the manifests on your machine.** The script below uses Git, [uv](https://docs.astral.sh/uv/) and Python 3.11+.
  It creates two throwaway Git repos in a new temporary directory, writes `harness.yaml` and `knowledge.yaml` there,
  and validates them. It does not register a project, send data or write into your repos. Validation checks only the
  two manifests; it does not build the graph or run a plan.

```sh
(
  set -eu
  work=$(mktemp -d)
  shop="$work/shop"
  mkdir "$shop" "$shop/api" "$shop/web"
  git -C "$shop/api" init -q -b main
  git -C "$shop/web" init -q -b main
  cd "$shop"
  uv tool run --from evo-ak evo-agents harness init --project shop
  uv tool run --from evo-ak evo-agents harness validate
  echo "sample directory: $shop"
)
```

The script runs in a subshell that stops at the first failed command, so a failed `mktemp` or `cd` never reaches
`harness init`, and your shell's options and directory stay as they were. The first run downloads the package.
`harness init` reports the two files it wrote; a passing check then prints one line per file, and the script ends
with the sample directory:

```text
OK   harness   .../shop/harness.yaml  (0 error(s), 0 warning(s))
OK   knowledge .../shop/knowledge.yaml  (0 error(s), 0 warning(s))
2 file(s), 0 with errors
sample directory: /tmp/tmp.XXXXXXXXXX/shop
```

Run the next commands in the sample directory the script printed. To see the error for a mismatch, change the
`project:` line in `knowledge.yaml` there to another name, for example `project: shop-old`, and validate again:

```sh
cd /path/printed/above && uv tool run --from evo-ak evo-agents harness validate; echo "exit $?"
```

The check exits 1:

```text
FAIL knowledge .../shop/knowledge.yaml  (1 error(s), 0 warning(s))
       error: project: harness.yaml says hub.project 'shop', but this file names 'shop-old'
```

Set `project:` back to the value of `hub.project` in `harness.yaml` (here `shop`), run the same command, and the
check exits 0 again. The project name must match in both files. Run the commands in your own project only after you
have read this, and use `harness init` there, not the example directory.

After this check, [Run your first plan](#run-your-first-plan) needs a hub, which the steps below set up.

## Find your way on the web

The sidebar holds Home and Inbox, then the project's Overview, Goals, Work, Delivery, Knowledge, Agents and Apps; a
project admin also sees Project settings. Everything that waits on you, decisions, credential requests and items to
decide, is in the Inbox. Workers and Credentials are in the avatar menu, and Administration shows for hub admins. A page
like Merge queue or Releases appears once the project sets it up.

## Run your first plan

You'll need:

- Access to a hub, through your team or an [invite request](https://github.com/maycuatroi1/evo-agents/issues/new?template=invite.yml).
  Invite requests are public GitHub issues. Leave out private project details and credentials.
  To run your own hub, follow the [deployment guide](hub-deployment.md).
- Python 3.11+, [uv](https://docs.astral.sh/uv/), Git and tmux on the worker machine.
- Claude Code, Codex CLI or opencode installed and authenticated, and Git access to the project's repos.
- macOS or Linux for the worker daemon; use WSL on Windows. The CLI also runs on Windows directly.

The worker runs code with the access of its operating-system account. On a shared machine, use the
[credential setup for workers](workers.md#a-machine-others-administer) before dispatching work.

### Install and sign in

Accept your hub invitation in the browser, then run:

```sh
uv tool install 'evo-ak[graphify,worker]'
evo-agents hub login --url https://hub.example.org
```

Replace `https://hub.example.org` with your hub's URL. The login command starts GitHub device sign-in;
complete it in the browser. `evo-ak` is the package name, while `evo-agents` is the command.

### Connect a project

If you joined an existing project, skip to [Connect a worker](#connect-a-worker).

To register your own project, you need a register invitation or hub-admin access. In the repo you want to work on,
or a folder whose direct subdirectories are Git repos, run:

```sh
cd ~/code/acme-tools
evo-agents harness init --project acme
evo-agents harness validate
evo-agents hub project register
```

The harness groups the repos into a project. `harness init` writes `harness.yaml` and `knowledge.yaml` without
overwriting existing files. Review the repo paths and remotes, then commit those files in your project.
For custom sources and labels, see [Graph setup](kg-setup.md).

To see what a project has set up, and to pick up where you left off, run:

```sh
evo-agents hub project setup --project acme
```

It lists each feature as ready, not set up, or off by the hub, then the command to run or the web page to open for
each feature that is not set up. `--json` prints the hub's answer as it is.

### Connect a worker

On the hub's **Workers** page, create a pairing code and use the join command it shows:

```sh
evo-agents worker join --url https://hub.example.org --code XXXX-XXXX
evo-agents worker service install
evo-agents worker status
```

Use your hub URL and the actual pairing code. The service runs in the background. Check that the worker appears
online in the hub and that `worker status` lists your coding-agent runtime.

Run `evo-agents worker doctor` to review the machine's credential and access findings. Fix findings before sharing
it with others. A service installed through `uv tool install` can update itself to nightly builds when idle; use the
worker's version lock if you need it to stay on one release ([worker updates](workers.md#updating-itself-to-nightly)).

### Create and run a plan

Open the project's **Plans** page and choose **New plan**. Describe a small change and how you want it checked.
An agent on your worker writes the plan. Read it, adjust the scope if needed, then choose **Run plan**.

Open the run to see its steps, log and verification results. **Today** and the project's **Runs** page follow active
runs across your projects. Decisions that require your answer appear in **Inbox**, according to your
[autonomy settings](autonomy.md).

For dispatch commands, logs, stopping a run and credential setup, see [Operations](operations.md).

## Connect your coding agent

For interactive sessions in your own terminal, plugins give the agent access to project plans, memories and the
graph. You do not need to install these in your terminal to dispatch work from the hub's web interface.

### Claude Code

```sh
claude plugin marketplace add https://github.com/maycuatroi1/evo-agents
claude plugin install evo-hub@evo-agents
claude plugin install evo-kg@evo-agents
```

The plugins run the `evo-agents` CLI installed above from the `PATH`; they pin no release of their own.

### Codex

```sh
codex plugin marketplace add https://github.com/maycuatroi1/evo-agents
codex plugin add evo-hub@evo-agents
```

After signing in with `evo-agents hub login`, start a session in your project's directory. The plugins bind to that
project. Review the hook trust prompt when your agent first loads them. The [agent guide](agents.md) describes the
MCP tools, hooks and data they send to the hub.

### Check the first read

Seeing the tools in the client does not prove the connection works. Without a login, or while the hub does not
answer, `evo-agents hub mcp` still starts and lists a built-in stand-in set of tools (the reason is in
[the shared MCP server](shared-mcp.md#why-not-the-hubs-mcp-directly)), and the process exits 0. Confirm the
connection once, inside the client session you just started:

1. Ask the agent to call `plan_list` for a project you can read, for example "call plan_list for project demo, and
   tell me only whether it succeeded". An empty answer ("project demo has no plan you can see on the hub") is a
   success; you do not need to read the plans.
2. If it succeeded, the hub answered and your login can read that project. Nothing else is needed.

If it did not succeed, read the failure:

| What you see | Meaning and next step |
| --- | --- |
| No `plan_list` among the tools | The client did not load the server: check the plugin install above and the client's MCP or plugin list. |
| `error: not signed in to a hub: run evo-agents hub login --url URL` | The `evo-agents` on this machine has no login. In a terminal, run `evo-agents hub whoami`: it exits 1 with the same message when signed out. Run `evo-agents hub login --url https://hub.example.org` ([Install and sign in](#install-and-sign-in)), then reload or reconnect the MCP server in the client, which refreshes the stand-in tool list, and read again. |
| `error: the hub at URL ...` (a connection or HTTP error) | The hub did not answer. Check your network and the hub's URL, and try again later. When the hub answers again, reload the MCP server so the client drops the stand-in list. |
| `reading project NAME needs a grant on it` | You are signed in, but the project name is wrong or your login has no grant on it. Check the name, or ask a hub admin for a grant. |
| `this session has no project` | Start the session in a directory that belongs to a project, or name the project in your request. |

The same read from a terminal, without the agent: `evo-agents hub plan list --project demo`. Signed out, it prints
its error on stderr, nothing on stdout, and exits 1.

## Build a project knowledge base

Every project's knowledge graph builds and runs on the hub. You can populate it from documents in the browser or from
Git repositories on your machine:

1. **From documents or spreadsheets (browser only).** Sign in to the hub, open **New project from data**
   (`/projects/new`) or a project's **Knowledge graph -> Upload data** tab, and drop a `.zip` or `.tar.gz` archive.
   The hub extracts documents, spreadsheets and text into the graph so you can explore entities and ask questions in
   **Home** chat right away.
2. **From Git repositories (CLI).** With Python 3.11+, uv, Git and `evo-agents hub login` completed, run inside a
   Git repository (or a folder of repositories):

```sh
uv tool install 'evo-ak[graphify]'
cd /path/to/your-repo
evo-agents harness init
evo-agents harness validate
evo-agents hub project register
evo-agents kg sync --build
evo-agents kg status
evo-agents kg query kg_search "README"
```

Replace the path and search text with your repo and a file or symbol it contains. `kg sync --build` runs the
configured connectors, pushes their runs to the hub and builds the graph there; `kg status` reports source coverage
and freshness, and `kg query` searches the hub's snapshot. `harness init` writes configuration into the directory and
leaves existing configuration untouched.

Git sources index committed code. With an origin remote, the generated configuration reads the remote default
branch; review `knowledge.yaml` if you want to index another branch. A folder of Git repos works too: each repo
gets a source in the same graph. [Graph setup](kg-setup.md) covers source selection and an example of tracing a
schema dependency across repos.

## Other installation options

Use pip instead of uv:

```sh
pip install 'evo-ak[graphify,worker]'
```

Omit `worker` for graph-only use. Without `graphify`, code-symbol extraction covers Python only; the extra adds
parsers for other languages. A source that requires the graphify backend fails to build if the extra is missing.

For unreleased builds:

```sh
uv tool install 'evo-ak[graphify,worker] @ git+https://github.com/maycuatroi1/evo-agents@main'
uv tool install 'evo-ak[graphify,worker] @ git+https://github.com/maycuatroi1/evo-agents@nightly'
```

Choose one: `main` follows the current source, and `nightly` follows the nightly tag. For an editable checkout and
local tests, see [Contributing](../CONTRIBUTING.md).
