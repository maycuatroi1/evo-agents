# The shared MCP server

Every Claude Code session starts the plugins' MCP servers, `evo-agents kg serve` (evo-kg) and `evo-agents hub mcp`
(evo-hub). Each used to be a Python process of its own holding about 65 MB, so a machine with a dozen sessions spent
well over a gigabyte on them. Now one process per user and version of evo-agents serves them all.

## How a session reaches it

`evo-agents kg serve ...` and `evo-agents hub mcp ...` start a shim before the CLI loads (`evo_agents/launch.py`,
`evo_agents/shared_mcp/shim.py`, standard library only, about 9 MB). The shim connects to the unix socket
`~/.evo/mcp/<version>.sock`, sends one hello line with the command's arguments, its working directory and its whole
environment, waits for the server's acknowledgement, and then carries the session's stdio over the socket byte for
byte. Lines the server writes for the session's stderr come back as `{"evo-shared-mcp/stderr": ...}` and the shim
writes them to its own stderr.

The server (`evo_agents/shared_mcp/server.py`) serves each connection in a thread of its own with the same code as
before: `kg serve` opens its session with `open_session` and runs `serve_stdio`, `hub mcp` runs `proxy.serve`. While
a connection is served, `os.environ` and `os.getcwd` answer with the environment and the directory its shim sent
(`evo_agents/shared_mcp/context.py`), so what depended on them still does, per session: the project of the
directory (`CLAUDE_PROJECT_DIR`, `EVO_KG_PROJECT`, `harness.yaml`), the hub and login (`EVO_HUB_HOME`, `EVO_HUB_TOKEN`,
the harness's `hub.url`), the session's label (`CLAUDE_CODE_SESSION_ID`), and whether evo-kg is on
(`CLAUDE_PLUGIN_ROOT`, `CLAUDE_CONFIG_DIR`). The sink is the command's `--sink`, as before. A subprocess the server
starts without an `env` gets the server's own environment, not the session's.

## Starting, stopping, failing

- The first shim that finds no server starts one (`python -m evo_agents mcp serve`, detached, its output in
  `~/.evo/mcp/server.log`) and waits up to 20 seconds for it. A lock file keeps a second one from binding.
- The server stops after 10 minutes with no session (`evo-agents mcp serve --idle SECONDS`).
- If the server goes away while a session is open, the shim answers each request it had in flight with an error
  ("call again"), connects to a new server (starting one if needed), and sends the session's `initialize` and
  `notifications/initialized` again, swallowing their answers; with no server to reach, it starts `kg serve` or
  `hub mcp` in a process of its own and replays the same. A `kg_more` handle from before is lost.
- If no server answers when the session starts, the command runs in the shim's process, as it always did.
- The socket's name carries the version, so after an upgrade new sessions start a new server and the old one stops
  once its sessions end.

`evo-agents mcp status` lists the sessions the server holds; `evo-agents mcp stop` stops it, and its sessions start a
new one on their next message.

## What stays a process of its own

- The agent of a run (`EVO_RUN_ID` set): the worker gives each run its own process, credentials and limits.
- A command with `-h` or `--help`, or with `EVO_MCP_SHARED=0` in its environment.
- A machine without unix sockets or `fcntl` (Windows).

## Why not the hub's `/mcp` directly

Claude Code could reach the hub's `/mcp` over HTTP with no local process at all, but `evo-agents hub mcp` does work
on this machine that a plain HTTP server entry cannot: it records the label of each `kg_*` and chat result in the
session's file (`~/.evo/kg/sessions`) and joins that label into `memory_write`; it names the local session's run for
`plan_step` and `ask_member`; it picks the hub and login of the harness the session is in; it drops the `kg_*` tools
when evo-kg is on; and it answers `initialize` and `tools/list` itself while the hub cannot be reached, so the session
still starts. That `tools/list` is a stand-in list, the built-in tools whatever the hub would have offered, and the
client keeps it until it asks again: stderr says so once, and once more when the hub answers again and the client has
not fetched a fresh list since, so refresh the tool list (reload or reconnect the MCP server). The JSON-RPC replies do
not change. A `headersHelper` could send the token and the project, not the labels of what the session read.
