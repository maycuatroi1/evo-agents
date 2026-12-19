# Evo Agents project graph

Before changing a function, ask Claude Code which callers, tests and requirements depend on it.
The `evo-kg` plugin looks up those links in your team's project graph. It can follow a call into another
repository when the graph covers both sources and the language supports that link.

## Connect to an existing project

You need Python 3.11 or later, uv, Claude Code and access to a project with a graph on an Evo Agents Hub.
The plugin runs the `evo-agents` executable on your PATH. It does not start a Hub or build a local graph.

If you do not already have the CLI, install it with `uv tool install evo-ak`. Replace the example Hub URL
with your own, then run:

```sh
evo-agents hub login --url https://hub.example.org
claude plugin marketplace add https://github.com/maycuatroi1/evo-agents
claude plugin install evo-kg@evo-agents
```

Start a new Claude Code session in your project directory. Ask:

> Use kg_status to check the project, snapshot age and coverage. Find the function that calculates
> shipping fees with kg_search. Use kg_impact on its ID and show which tests cover the change.
> Separate links you found in the graph from anything you still need to check in the source.

If the session picks the wrong project, exit it. In your checkout, point the CLI at the directory
containing the project's `harness.yaml`. Replace the path below with the actual path on your machine:

```sh
evo-agents kg bind --project /path/to/your/harness .
evo-agents kg bind --list
```

A binding selects the project for this directory and its subdirectories. It does not grant access.
Start a new session and check `kg_status` again. To undo the binding, run `evo-agents kg bind --remove .`
from the same checkout.

## Read the result

Check the source revision before relying on a link. An empty result can mean the graph is stale,
your session cannot read the source, or the graph does not cover that kind of dependency.
Use `kg_node` to inspect the evidence and check the current source before editing.

The plugin adds a project status note at session start, records the session label locally after graph
queries and can add graph hints to search results. For setup and data handling, see
[Build a project knowledge base](https://github.com/maycuatroi1/evo-agents/blob/main/docs/getting-started.md#build-a-project-knowledge-base)
and [Graph tools and hooks](https://github.com/maycuatroi1/evo-agents/blob/main/docs/agents.md#knowledge-graph-tools-and-hooks).
