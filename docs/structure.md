# The structure of the code

Two checks keep the structure of `evo_agents`: import-linter checks the boundaries between its packages, and the
tests marked `structure` in `tests/test_structure.py` check size and complexity budgets and the rules counted by site
(section Rules counted by site). basedpyright checks its types against a baseline (section Type check). A plain
`pytest` runs none of them (`addopts` deselects the marker); run them when a change moves code between packages or
grows a large module. A failure says what is over, by how much, and how
to fix it. What broke a rule when the rules came in (2026-10-10) was frozen as an exception, and exceptions only
shrink; since 2026-11-05 the baseline of the budgets holds none.

## In CI

No CI run gates these checks. Since 2026-11-11 the CI of a release tag guards only what PyPI gets (the Python suite
on Python 3.12, an import of every module on Python 3.11); the `lint` job of `.github/workflows/ci.yml` runs them only
in a run started by hand with `extras`, in the environment of a worker's run (the extras of
`[tool.evo-agents.worker]`):

```sh
ruff check .
ruff format --check .
lint-imports
git fetch origin +refs/heads/main:refs/remotes/origin/main
EVO_STRUCTURE_BASE=origin/main python -m pytest -q -m structure tests/test_structure.py
python -m basedpyright
```

The Linux test jobs of a tag set `EVO_HUB_TEST_REQUIRE_DSN=1` next to `EVO_HUB_TEST_DSN`: with it set and the DSN
missing, `tests/hub/pg.py` fails the run instead of skipping every hub test (`tests/hub/test_require_dsn.py`). Run the
commands below when a change moves code between packages or grows a large module.

## Commands

```sh
lint-imports                                  # package boundaries: [tool.importlinter] in pyproject.toml
python -m pytest -q -m structure tests/test_structure.py   # budgets, and the baseline and exceptions against origin/main
python -m tests.structure report              # modules and functions over budget, most over first, then most changed,
                                              # then the sites of each rule counted by site
python -m tests.structure report --json       # the same rows as JSON
python -m tests.structure tighten             # lower the baseline to the code once you have shrunk something
```

The comparison with main reads `origin/main`: run `git fetch origin` first, or it is skipped. With
`EVO_STRUCTURE_BASE=origin/main` set, a missing ref fails instead.

## Package boundaries

| Contract | Rule | Exceptions today |
| --- | --- | --- |
| `worker-not-hub-server` | nothing `evo_agents.worker` imports reaches `evo_agents.hub.server`, directly or through another module | none |
| `kg-not-hub-or-worker` | `evo_agents.kg` imports neither `evo_agents.hub` nor `evo_agents.worker` | its CLI: the modules of `kg.cli` (`kg.cli.**`) |
| `hub-server-from-hub-server` | outside `evo_agents.hub.server`, `evo_agents.hub` does not import it | `hub serve` and `hub openapi` (the app), `hub.kg.build.prune` (audit), `hub.kg.build.build` and `deliverer` (the notices' delivery), the jobs of `evo_agents.hub.worker` (18 modules of the server they run) |
| `plugins-standalone` | `evo_agents.plugins`, the code the hub and the worker share to read, trust and place a plugin, imports neither `cli`, `worker`, `hub`, `kg` nor `harness` | none |
| `infra-standalone` | `evo_agents.infra`, the git, files and retry code every package shares, imports no other module of evo_agents (standard library only) | none |
| `hub-api-standalone` | `evo_agents.hub.api`, the gateway every client of the hub shares, imports neither `evo_agents.hub.server`, `evo_agents.hub.cli`, `evo_agents.cli` nor `evo_agents.worker` | none |
| `core-plugins-by-entry-point` | no package of evo_agents (`cli`, `worker`, `hub`, `kg`, `harness`, `plugins`, `schema`) imports `evo_agents.core_plugins`: the hub reaches a core plugin through its manifest | none |
| `srs-plugin-own-package` | `evo_agents.hub.server.srs` imports none of the features `canvas`, `tasks`, nor `evo_agents.core_plugins.builder`, the worker or the CLI | none |
| `tasks-plugin-own-package` | `evo_agents.hub.server.tasks` imports none of the features `canvas`, `srs`, nor `evo_agents.core_plugins.builder`, the worker or the CLI | none |
| `canvas-plugin-own-package` | `evo_agents.hub.server.canvas` imports none of the features `srs`, `tasks`, nor `evo_agents.core_plugins.builder`, the worker or the CLI | none |
| `docs-feature-own-package` | `evo_agents.hub.server.docs` imports none of the features `canvas`, `srs`, `tasks`, nor `evo_agents.core_plugins.builder`, the worker or the CLI | none |
| `kg-ranking-not-eval` | the ranking and the serving of the graph (the packages `kg.snapshot`, `kg.serve` and `kg.rank`, `kg.search`, `kg.grep`, `kg.tools`, `kg.budget`, `kg.views`, `hub.kg.serve.graph`, `hub.kg.serve.web` and the rest the contract lists) import none of its evaluation (the package `kg.eval`, `kg.bench`, `kg.cli.bench`, `kg.cli.rank`, `hub.kg.eval.health`, `hub.server.kg.routes.eval_sets`) | none |
| `hub-kg-client-standalone` | `evo_agents.hub.kg.client`, `evo_agents.hub.kg.eval` and `evo_agents.hub.kg.protocol`, which member machines and workers run without the `hub-server` extra, import neither `hub.kg.store`, `hub.kg.build`, `hub.kg.serve`, `evo_agents.hub.server` nor `sqlalchemy`, directly or through another module | none |
| `hub-kg-core-layers` | in `evo_agents.hub.kg`, `serve` and `build` (neither importing the other) import `runs` and `sources` (neither importing the other), which import `store`, which imports `protocol`, never the reverse | none |
| `packages-acyclic` | `cli`, `worker`, `hub`, `kg`, `harness`, `plugins` and `schema` import each other without cycles | the kg CLI, the worker home of the MCP proxy and of the Curator's session command (with its agent input), the CLI contract (5) |
| `hub-server-not-cli` | `evo_agents.hub.server` does not import `evo_agents.hub.cli`, directly or through another module: a command imports what it shares with the server from a module outside the CLI | none |
| `hub-runs-layers` | in `evo_agents.hub.server.runs`, `routes` imports `service` and `models`, `service` imports `models`, never the reverse; every module of the package is in one of the three | none |
| `hub-kg-layers` | in `evo_agents.hub.server.kg`, `routes` imports `service`, `service` imports `repository`, which imports `models`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-goals-layers` | in `evo_agents.hub.server.goals`, `routes` imports `service`, `service` imports `repository`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-problems-layers` | in `evo_agents.hub.server.problems`, `routes` imports `service`, `service` imports `repository`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-opportunities-layers` | in `evo_agents.hub.server.opportunities`, `routes` and `mcp` (the MCP tools of opportunities), neither importing the other, import `service`, which with `deadlines` (the job that tells owners as a window closes) imports `repository`, and each imports the layers below it, never the reverse; every module of the package is in one of the six | none |
| `hub-problem-evidence-layers` | in `evo_agents.hub.server.problem_evidence`, `routes` imports `service`, `service` imports `repository`, which imports `models`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-opportunity-evidence-layers` | in `evo_agents.hub.server.opportunity_evidence`, `routes` imports `service`, `service` imports `repository`, which imports `models`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-intake-layers` | in `evo_agents.hub.server.intake`, `routes` imports `service`, `service` imports `opportunity_candidates`, which imports `repository`, and each imports the layers below it, never the reverse; every module of the package is in one of the five | none |
| `hub-signals-layers` | in `evo_agents.hub.server.signals`, `routes` imports `service`, `service` imports `repository`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-history-layers` | in `evo_agents.hub.server.history`, `routes` and `mcp` (neither importing the other) import `service`, `service` imports `repository`, and each imports the layers below it, never the reverse; every module of the package is in one of the five | none |
| `hub-tasks-layers` | in `evo_agents.hub.server.tasks`, `routes`, `agent`, `kg` and `events` (none importing another) import `service`, `service` imports `repository`, and each imports the layers below it, never the reverse; every module of the package is in one of the seven | none |
| `hub-srs-layers` | in `evo_agents.hub.server.srs`, `routes`, `agent`, `kg` and `handlers` (none importing another) import `service`, `service` imports `repository`, and each imports the layers below it, never the reverse; every module of the package is in one of the seven, and its `__init__` keeps the manifest and its constants | none |
| `hub-decisions-layers` | in `evo_agents.hub.server.decisions`, `routes` imports `service`, `service` imports `repository`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-kg-decisions-layers` | in `evo_agents.hub.server.kg_decisions`, `routes` imports `service`, `service` imports `repository`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-memories-layers` | in `evo_agents.hub.server.memories`, `routes` imports `service` (a package: `core`, `agents`, `audience`, `promotion`, `upkeep`, `inputs`), which imports `repository`, which imports `models`, each importing the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-plans-layers` | in `evo_agents.hub.server.plans`, `routes` imports `service`, `service` imports `repository`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-plan-run-choice-layers` | in `evo_agents.hub.server.plan_run_choice`, `routes` imports `service`, `service` imports `repository`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-work-cards-layers` | in `evo_agents.hub.server.work_cards`, `routes` imports `service`, `service` imports `repository`, which imports `models`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-member-tasks-layers` | in `evo_agents.hub.server.member_tasks`, `routes` imports `service`, `service` imports `repository`, which imports `models`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-doc-versions-layers` | in `evo_agents.hub.server.doc_versions`, `routes` imports `service`, `service` imports `repository`, which imports `models`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-plan-systems-layers` | in `evo_agents.hub.server.plan_systems`, `routes` imports `service`, `service` imports `repository`, never the reverse; every module of the package is in one of the three | none |
| `hub-proposal-plans-layers` | in `evo_agents.hub.server.proposal_plans`, `routes` imports `service`, `service` imports `repository`, never the reverse; every module of the package is in one of the three | none |
| `hub-docs-layers` | in `evo_agents.hub.server.docs`, `routes`, `agent` (the tool `docs__read`) and `kg` (the graph's source), none importing another, import `service` and `images`, which import `repository` (its `DocumentStore` a `VersionedStore`), which imports `models` and `page_text`, never the reverse; every module of the package is in one of the four | none |
| `hub-canvas-layers` | in `evo_agents.hub.server.canvas`, `routes`, `agent` (the MCP tools of @strategist), `kg` (the source of the knowledge graph), `value_check` and `schedule` (the jobs), none importing another, import `service`, `service` imports `repository` (`ClaimStore`, a `VersionedStore`), and each imports the layers below it, never the reverse; every module of the package is in one of the four, and the package's `__init__` holds the manifest | none |
| `hub-attachments-layers` | in `evo_agents.hub.server.attachments`, `routes` imports `service` (`uploads`, `content`, `messages`), `service` imports `repository`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-outputs-layers` | in `evo_agents.hub.server.outputs`, `routes` imports `service` (`store`, `views`, `content`, `serving`, `run_outputs`, `notices`), `service` imports `repository`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-work-chats-layers` | in `evo_agents.hub.server.work_chats`, which has no routes, `service` imports `repository`, and each imports the layers below it, never the reverse; every module of the package is in one of the three | none |
| `hub-notifications-layers` | in `evo_agents.hub.server.notifications`, `routes` (the member's list and count, the worker's notices, a hub admin's link of a member's channel) imports `service` (`notifier`, whose `NOTIFIER` every module notifies with; `channels`, the Strategy of `Channel` classes; `deliveries`, the job; `notices`, `run_notices`, `reads`, `member_channels`, `admin_channels`; `channel_tiers`, `channel_digests` and `coalesce`, what reaches a chat channel and when), `service` imports `repository` (`outbox`, `listing`, `channels`, `plans`, `tiers`, `digests`), which imports `models`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-push-layers` | in `evo_agents.hub.server.push`, `routes` imports `service` (`devices`, `tiers`, `senders`, `native`), `service` imports `repository`, `repository` imports `models`, and `models` imports `webpush`, the crypto of Web Push, which imports none of them; never the reverse, and every module of the package is in one of the five | none |
| `hub-webhooks-layers` | in `evo_agents.hub.server.webhooks`, `routes` imports `service` (`hooks`, the admin's CRUD, and `delivery`, the job hub.deliver_webhooks), `service` imports `repository`, which imports `models`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-curator-layers` | in `evo_agents.hub.server.curator`, `routes` (`charter`, the charter, status, nights and pause routes; `threads`, the agent's answer and merge) imports `service` (`charter`, `status`, `shift`, the job hub.fire_schedules, and `threads`), `service` imports `repository`, which imports `models` (`charter`, `settings`, `threads`), and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-playbook-layers` | in `evo_agents.hub.server.playbook`, `routes` imports `service` (the deltas, the views and what the review run's prompt reads), `service` imports `repository`, which imports `models`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-replays-layers` | in `evo_agents.hub.server.replays`, `routes` and `mcp` (the MCP tool curator_replay), which import neither each other, import `service` (the night's replay runs, the claim, the worker's report and the reads), `service` imports `repository`, which imports `models`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-chats-layers` | in `evo_agents.hub.server.chats`, `routes` and `mcp` (the read tool of the hub's /mcp), neither importing the other, import `service`, which checks who may read and write a chat and decides, `service` imports `repository`, which holds every query on the tables (`store` writes a chat's messages, members, reactions and events), and each imports the layers below it down to `models`, never the reverse; every module of the package is in one of the four | none |
| `hub-evolve-layers` | in `evo_agents.hub.server.evolve`, `routes` (the evolve API and the worker's calls) and `mcp` (the tool `curator_evolve`), neither importing the other, import `service`, which checks the charter, the gates and the claimed run and decides (`runs` queues and ends the evolve runs, `report` takes the worker's report), `service` imports `repository`, which holds every query on the evolve tables, and each imports the layers below it down to `models`, never the reverse; every module of the package is in one of the four | none |
| `hub-digests-layers` | in `evo_agents.hub.server.digests`, `routes` imports `service` (`sessions` writes, lists and prunes the session digests, `today` sends the daily summary push of Today), `service` imports `repository`, which holds every query on the digest and push tables, and each imports the layers below it down to `models`, never the reverse; every module of the package is in one of the four | none |
| `hub-probes-layers` | in `evo_agents.hub.server.probes`, `routes` and `mcp` (the curator_probe_report tool of the hub's /mcp), neither importing the other, import `service` (`probes`, the reads and the store other modules call; `writes`, an admin's and a review run's writes; `runs`, the probe runs; `report`, the weekly report and its notice; `fixes`, what the report asks of a review run), `service` imports `repository`, which holds every query on the tables, and each imports the layers below it down to `models`, never the reverse; every module of the package is in one of the four | none |
| `hub-changes-layers` | in `evo_agents.hub.server.changes`, `routes` (a judge run's inputs and verdict, the list, close and drop of a change) imports `service` (`judge`, `manage`, the job curator.changes in `job`, the night shift's side, the tiers, a change in several repos, `moves`, which writes a change's moves to the ledger, and `policy`, what a run of the Curator gets), `service` imports `repository`, which imports no module of the hub that reaches the service, and each imports the layers below it down to `models`, never the reverse; every module of the package is in one of the four | none |
| `hub-proposals-layers` | in `evo_agents.hub.server.proposals`, `routes` imports `service` (`record`, what a review run or a member's session writes, `reads`, the reads and the owner's answer, and `shapes`, the shapes of a proposal that hold a probe or a system change), `service` imports `repository`, which imports `models`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-systems-layers` | in `evo_agents.hub.server.systems`, `routes` (the systems, their ops and their traces, with the stream of a system's traces) imports `service` (`systems`, who reads and writes a system; `ops`, its default system and its ops queue; `views`, the reads of its traces; `traces`, the spans its runs write; `curation`, the Curator's lens agent_system; `seed`, the system the hub gives a project; `direct`, the work a direct chat hands a system), `service` imports `repository`, which holds every query on the tables, and each imports the layers below it down to `models`, never the reverse; every module of the package is in one of the four | none |
| `hub-orchestrator-layers` | in `evo_agents.hub.server.orchestrator`, `routes` (the Orchestrator's actions and an agent's escalation, on the worker protocol) imports `service` (`threads`, the threads the hub opens to an Orchestrator and the escalation; `actions`, answer, reassign and ask the owner), `service` imports `repository`, which holds every query on the tables, and each imports the layers below it down to `models`, never the reverse; every module of the package is in one of the four | none |
| `hub-browser-layers` | in `evo_agents.hub.server.browser`, `routes` imports `service` (`identities`, `logins`, `leases`, `local`, `asks`, `view`, `shapes`, the body that creates an identity, whose worker pattern comes from a module that reaches the service, and `profiles`, `holds` and `install`, which other modules of the hub call), `service` imports `repository`, which holds every query of the identities, their profiles and holds, the workers' Install browser and the live view, and each imports the layers below it down to `models`, never the reverse; every module of the package is in one of the four | none |
| `hub-agent-accounts-layers` | in `evo_agents.hub.server.agent_accounts`, `routes` imports `service` (`accounts` writes an agent's env accounts, `views` lists them with their agent, `provider_accounts` reads and writes its provider accounts, `mask` masks their values in what a run says, and `shapes`, the shapes that hold a worker's name or a provider's figures), `service` imports `repository`, which holds every query on the accounts, their bindings and settings, and each imports the layers below it down to `models`, never the reverse; every module of the package is in one of the four | none |
| `hub-core-plugin-api-layers` | in `evo_agents.hub.server.core_plugin_api`, `routes` (`callers`, the caller, web session and hub admin of a core plugin's route, and its transaction) imports `service` (`reads`, `writes`, `tasks`, `decision`, `loop`, `acts`, `people`, `channels`, `bridges`, `questions`, `probes`, `agents`, `access`, `tables`, `surface`, `ground`, the plugin's install and config, and `handles`, the handles the API issues), `service` imports `repository`, which holds every query the API makes on the hub's tables, and each imports the layers below it down to `models`, never the reverse; every module of the package is in one of the four, `__main__` aside | none |
| `hub-accounts-layers` | in `evo_agents.hub.server.accounts`, `routes` (a member's accounts and policies under /v1/accounts and /v1/account-policies, the accounts a run took, the account pools of a project, a member's provider accounts) imports `service` (`accounts`, `views`, the figures of an account, `choice`, which account a run takes and its failover, `refresh`, the OAuth tokens refreshed before a lease, `budgets`, `pools` and `pool_runs`, `provider_accounts`, `providers`, `probe` and `quota`, and `shapes`, the writes of a provider account, which hold a project's and a worker's name), `service` imports `repository`, which holds every query on the accounts, their policies, cooldowns, pools, OAuth tokens and provider accounts, and each imports the layers below it down to `models`, never the reverse; every module of the package is in one of the four | none |
| `hub-agents-layers` | in `evo_agents.hub.server.agents`, `routes` (the profiles, packs and agent types of a project, and the worker routes of an agent's asks and reads of other projects) imports `service` (`profiles`, `packs`, `agent_types`, `placement`, where an agent's runs go, `tasking`, whether it takes work, `asks`, `reads`, and `shapes`, the request of a read across projects), `service` imports `repository`, which holds every query on the profiles, their versions and types, the pools and the asks, and each imports the layers below it down to `models`, never the reverse; every module of the package is in one of the four | none |
| `hub-ops-layers` | in `evo_agents.hub.server.ops`, `routes` (the Orchestrator's ops actions under /v1/worker) imports `service` (`queue`, the pass of the ops queue; `rules`, tier 0; `threads`, the ops threads with their cap, breaker and digest; `actions`, the Orchestrator's actions), `service` imports `repository`, which holds every query on the ops tables, and each imports the layers below it down to `models`, never the reverse; every module of the package is in one of the four | none |
| `hub-triage-layers` | in `evo_agents.hub.server.triage`, `routes` (the triage routes of the worker protocol under /v1/worker) imports `service` (`threads`, the threads of a failed or stale run; `chats`, the triage chats they open in; `facts`, what a thread tells of its run; `actions`, what the agent of a thread does on its own), `service` imports `repository`, which holds every query on the tables, and each imports the layers below it down to `models`, never the reverse; every module of the package is in one of the four | none |
| `hub-autonomy-layers` | in `evo_agents.hub.server.autonomy`, `routes` (the levels, the policies, the stops, the page and the worker's reports) imports `service` (`levels`, `policies`, `stops` and `hold`, `gates` and `ledger`, `guards`, the autonomy of a run in `runs` and of a lease in `lease`, `page`, `worker`), `service` imports `repository`, which holds every query of the autonomy tables, and each imports the layers below it down to `models`, never the reverse; every module of the package is in one of the four | none |
| `hub-orgs-layers` | in `evo_agents.hub.server.orgs`, `routes` (the org chart under /v1/org) imports `service` (`chart`, each request in one transaction; `writes`, the writes of units, seats and ceilings; `expiry`, the seats that end), `service` imports `repository` (`chart`, the chart as the tables hold it and its lock), and each imports the layers below it down to `models`, never the reverse; every module of the package is in one of the four | none |
| `hub-cron-layers` | in `evo_agents.hub.server.cron`, `routes` imports `service` (`jobs`, the reads and writes of a job, and `fire`, the pass that fires the jobs due), `service` imports `repository`, which holds the queries beyond `evo_agents.hub.server.cron.repository.store`, and each imports the layers below it down to `models`, never the reverse; every module of the package is in one of the four | none |
| `hub-loop-layers` | in `evo_agents.hub.server.loop`, `routes` imports `service`, which opens the transaction of each route and reads or writes through the Loop's other modules; nothing in the package imports `routes`; the other modules are in no layer | none |
| `hub-workers-layers` | in `evo_agents.hub.server.workers`, `routes` (`workers`, `pools`, `join` and `doctor`, the worker protocol's, and `shares`, under /v1/org/workers) imports `service` (`workers`, `pairings`, `join`, `pools`, `pool_tokens`, `projects`, `doctor`, `shares`, `views`, what a Worker shows, `codes`, the HMAC of a code and the refused joins, and `reaper`, the job hub.reap_pool_nodes), `service` imports `repository` (the queries, and `placement`, which every claim reads), which imports `models`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-plugin-api-layers` | in `evo_agents.hub.server.plugin_api`, `routes` (`tasks`, `docs`, `runs`, `srs` and `chats` under /v1/plugin-api/, and `records`, the backend's door and a member's) imports `service` (`access`, who a call acts as: the grant, the feature and the admin who granted the plugin, and one module per route module), `service` imports `repository`, which holds every query of the package, which imports `models`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-market-layers` | in `evo_agents.hub.server.market`, `routes` imports `service` (`market` reads the markets of the hub's sources and adds or removes a source, `install` installs a plugin from a market or a GitHub release and asks the hub admins for one, `licenses` buys a paid plugin and checks, renews and lapses its licences), `service` imports `repository`, which holds every query on the sources, the installed plugins, the install requests and the purchases, and each imports the layers below it down to `models`, never the reverse; every module of the package is in one of the four | none |
| `hub-seller-layers` | in `evo_agents.hub.server.seller`, `routes` (`seller`, the seller's own routes under `/v1/seller`, and `api`, the public seller API for buying hubs under `/v1/seller-api`) imports `service` (`keys`, `listings`, `orders`, `revenue`, `signals`, `api` and `shared`), `service` imports `repository`, which holds every query on the listings, bundles, orders, payouts and the seller's signals, and each imports the layers below it down to `models`, never the reverse; every module of the package is in one of the four | none |
| `hub-gateway-layers` | in `evo_agents.hub.server.gateway`, `routes` (`proxy`, the gateway route of a run's model calls under /v1) imports `service` (`accounts`, which provider accounts a run may use and the check of a dispatch, `leases`, a run's key of the gateway, its record and its sweep, `tokens`, a run's token, `sync`, the reconcile loop and the app's client, `proxy`, the checks of a model call and its relay), `service` imports `repository` (the queries) and `client` (`omniroute`, the HTTP client to the gateway), neither importing the other, and each imports the layers below it down to `models`, never the reverse; every module of the package is in one of the four | none |
| `hub-plugins-layers` | in `evo_agents.hub.server.plugins`, `routes` (`store`, `publishers`, `projects`, `host`, `notify`, `ui`, `commands`, `extension`, the routes of isolated plugins under /v1/x, and `bridge`, the check of a framed page's calls) imports `service` (`store`, `actions`, the install flow, `startup`, the core plugins of the image, `publishers`, `grants`, `configs`, `tokens`, `host`, `notify`, `delegation`, `extension`, `pages`, `projects`, `tools`, the plugins' MCP tools, `ui` and `commands`), `service` imports `repository` (the queries), which imports `models`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-credentials-layers` | in `evo_agents.hub.server.credentials`, `routes` (`leases`, the worker protocol's lease and give-back of a run's credentials, `secrets`, under /v1/secrets, and `shares`, their shares) imports `service` (`leases`, `survey`, what a run may be leased, `secrets`, `shares`, `answers`, the answer to a credential request, and `resolver`, what the hub finds for one), `service` imports `repository`, which holds every query on the leases, secrets, bindings and shares, which imports `models` (the shapes, the refusal texts, and `sealing`, the Sealer, whose sealed format never changes, at the bottom since modules the repository reads use it), and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-forge-layers` | in `evo_agents.hub.server.forge`, `routes` (`protection`, the Curator's ruleset checks under /v1/projects/{p}/curator/protection) imports `service` (`protection`, the checks of rulesets, why a Builder waits for one and the job's own checks, and `secrets`, the forge secrets the hub opens to call GitLab), `service` imports `repository` (the queries of the ruleset checks and the forge secrets) and `client` (`github`, the OAuth App, `github_app`, the GitHub Apps, and `gitlab`, the HTTP clients), neither importing the other, and each imports the layers below it down to `models` (the errors and shapes of GitHub and GitLab, those of the ruleset checks, and `forges`, the Forge interface, GitHub and GitLab as two classes of it), never the reverse; every module of the package is in one of the four | none |
| `hub-releases-layers` | in `evo_agents.hub.server.releases`, `routes` (`releases`, a project's daily release under /v1/projects, and `claims`, the worker protocol's push of a release run's branch) imports `service` (`releases`, what each route of the daily release does, `check`, the daily check, `cycles`, `answer`, `land`, `watch`, `settle`, `github`, `actions`, `claims`, the claim of a release run, and `skill_release`, the release of a global skill), `service` imports `repository`, which holds every query on the schedules, checks, cycles, tags, release runs and skill versions, which imports `models` (the shapes, the job names, the texts and limits more than one layer gives), and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-merge-layers` | in `evo_agents.hub.server.merge`, `routes` (`check`, the worker protocol's merge check of a pull request on github.com, the gate of the agent's merge command and the triage of a held check, `judge`, what a judge run of the queue or of a merge check reads and its verdict, `merged_work`, the ended runs whose work merged, and `view`, the merge queue's routes and their reads under /v1) imports `service` (`gate` and `gate_pass`, the queue's job and its pass over one repo, `turn`, rebase, pipeline and merge, `breaker`, `holds`, `passes`, an admin's pass of a hold, `post_merge`, the checks after a merge, `access`, `view`, `check`, `judge`, `judging`, what both kinds of judge run share, `ancestry`, the merge read after a passed check, `comments`, the hub's comment on a settled check, `merged_work`, `draft_pulls`, the draft pull requests of run branches, `trailers`, a run's trailers, and `pulls`, the hub's own calls to GitHub), `service` imports `repository`, which holds every query of the package (`check`, `judge`, `merged_work`, `draft_pulls`, `trailers`, `gate`, `turn`, `breaker`, `holds`, `passes`, `post_merge`, `view`), which imports `models` (`check`, `judge`, `merged_work`, `pulls`, `draft_pulls`, and of the queue `gate`, `turn`, `breaker`, `holds`, `passes`, `post_merge`, `view`: the shapes, the states and texts, the errors of GitHub's calls, the drafts' dataclasses and limits), and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-identity-layers` | in `evo_agents.hub.server.identity`, `routes` imports `service`, `service` imports `repository`, which imports `models`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-project-registry-layers` | in `evo_agents.hub.server.project_registry`, `routes` imports `service`, `service` imports `repository`, which imports `models`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-hub-admin-layers` | in `evo_agents.hub.server.hub_admin`, `routes` imports `service`, `service` imports `repository`, which imports `models`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-skill-bundles-layers` | in `evo_agents.hub.server.skill_bundles`, `routes` imports `service`, `service` imports `repository`, which imports `models`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |
| `hub-blob-store-layers` | in `evo_agents.hub.server.blob_store`, `routes` imports `service`, `service` imports `repository`, which imports `models`, and each imports the layers below it, never the reverse; every module of the package is in one of the four | none |

Packages import downward: `cli`, then `worker`, `hub`, `kg`, `harness`, `plugins`, `schema`. import-linter reads imports inside
functions too, so a lazy import does not get around a contract. To fix a broken one, move the shared code down into
a package both may import (a type into `evo_agents.kg` or `evo_agents.schema`, the run protocol into
`evo_agents.hub.runs.core`), or have the upper package pass it down as an argument. Each contract prints its own advice.

Code outside the CLI does not import a module of the CLI either: what a command shares with the server, the worker or
a client lives in a module of its own that the command imports, such as `evo_agents.hub.plans.writes` (plan writes and
their retry on a revision conflict), `evo_agents.hub.plugin.commands` (the list of the plugins' commands),
`evo_agents.hub.client.signed_in` and `evo_agents.worker.extra`. The CLI modules import those names back for their
other callers.

Inside `evo_agents.hub.server.runs`, the run API, layers go one way too. A route handler passes the request's parts
to a public function of `service`, which checks, queries and moves runs with SQLAlchemy Core on
`evo_agents.hub.tables.core` and returns the models of `models`. Other modules import `service` and `models`, never
`routes`.

The same holds across the hub's server: a module that makes an `APIRouter` lives in the `routes` of its package, and
only `server/routers.py`, `server/app.py`, its feature package's `__init__` and the modules of the same `routes`
package import it. Anything else imports the name from the service, repository or models the route took it from
(`python -m pytest -m structure tests/test_structure.py -k router`). The few existing callers of another package's
route handlers (the MCP tools, an agent's hub tools and the plugin bridge) are sites of the rule `router_imports`
(section Rules counted by site), which only shrink.

Each contract's `ignore_imports` only shrinks: the test fails a change that adds an entry main does not have. When
you remove the import an entry names, remove the entry too (import-linter fails on an entry that matches nothing).
An entry that names a module git sees renamed from main (`git mv`: a module of main gone and one of nearly the same
content in its place, or a rename a commit of the branch made) counts under the module's new name, so renaming the
module and its entry adds nothing. An entry `P.** -> X` counts as held when main holds `P -> X` for the same
package P, after renaming: it gathers the entries of the modules the package was split into. An entry of main's
into a route module that the branch drops holds one new entry from the same importer: the import moved from the
route module to the module that defines the name.

## Budgets

| Budget | Limit | Measured by | Frozen in `tests/structure_baseline.json`, 2026-10-11 | Today |
| --- | --- | --- | --- | --- |
| module | 1,000 lines | lines of the file | 8 modules | none |
| function | 50 statements, complexity 15 | ruff PLR0915 and C901, `# noqa` ignored | 36 functions | none |
| private names | none imported from another module | `from module import _name` | 74 imports | none |

When the rules came in, the baseline held 10 modules, 40 functions and 101 imports. The plan code-quality-upgrade
(2026-11) split the rest, so the baseline is empty and every module, function and import keeps the budget, the
alembic revisions included. `python -m tests.structure report` prints anything over budget.

Only `evo_agents` is measured, not the tests. A frozen module or function may not grow past its number. Once it
shrinks, the test asks you to lower the number, and once it fits the budget, to drop the entry: `tighten` does both.
Against main, the baseline may add no entry and raise no number. A function moved unchanged to another module is not
an addition; `tighten` moves its entry. Never raise a number to make the test pass: split the code.

## Rules counted by site

Six rules of layout and Object design count sites, each in a section of `tests/structure_baseline.json` that lists, by
module (or by directory, or by importing module), the sites the code had when the rule came in (2026-12-03, after the
plan flat-module-packages). The code adds no site past those the baseline lists; a site gone must leave the baseline
(`tighten` drops it); against main, a section adds none. A failure names where the site is, the count of the rule's
sites against the baseline, and the fix.

| Rule (section) | A site | Its one home | Fix |
| --- | --- | --- | --- |
| Prefix groups (`prefix_groups`) | in a package directory of `evo_agents`, each member of a group of flat modules: two modules or more that share a prefix (`P.py` and `P_*.py`, the prefix being the name up to its first `_`), or a module beside a package of its prefix (`P_x.py` beside `P/`) | none | A new module joins the package of its prefix (`P/x.py`, never `P_x.py`); a group becomes one package with `scripts/move_modules.py` (section Grouping modules into a package). |
| OS checks (`os_checks`) | `sys.platform`, `os.name`, `platform.system` | `evo_agents/worker/platform.py` | A method of `Platform`, `MacOS` and `Linux` (section Object design). |
| git (`git_commands`) | a list of words that starts with `"git"`, or `create_subprocess_exec("git", ...)` | `evo_agents/infra` | `Git` of `infra/git.py` (section Shared infrastructure). |
| `os.replace` (`os_replace`) | `os.replace`, called or passed on | `evo_agents/infra/files.py` | `write_atomic`, `write_private`, `JsonFile` or `replace` of `infra/files.py`. |
| Re-exports (`reexports`) | a top-level `from x import n as n` | none | Import the name from the module that defines it (section Re-exports). |
| Router imports (`router_imports`) | an import of a module that makes an `APIRouter` outside its routes package | `server/routers.py`, `server/app.py`, its routes package and feature package | Import from the service, repository or models (section Package boundaries). |

In the four directories the plan flat-module-packages emptied (`evo_agents/hub`, `evo_agents/hub/server`,
`evo_agents/kg`, `evo_agents/worker`) no prefix group is left, and the baseline lists none there. The baseline still
lists the groups inside feature packages and elsewhere (`runs/service`, `worker/runner`, `kg/pipeline`), to fold
into subpackages one group at a time.

### Re-exports

A module imports a name from the module that defines it, never from one that imported it in turn; `from x import n
as n`, the spelling that marks a re-export, is kept only for a public face on purpose, such as `kg/protocol`, which
names the canonical JSON of `evo_agents.schema.canonical` for the graph's code, or `hub/cli/base.py`, the one place the
commands and their tests take the signed-in client from. A package's `__init__.py` describes the package in its
docstring and re-exports nothing new. When you drop a re-export, point its callers, and the tests that patch the name
through the re-exporting module, at the defining module, then run `tighten`. The baseline held 49 re-exports when the
rule came in (359 on 2026-12-02).

## Type check

basedpyright checks the types of `evo_agents` in standard mode. It is pinned in the `test` extra (a new release finds
new errors), and `[tool.basedpyright]` in `pyproject.toml` holds its settings. What it found when the check came in
(2026-11-05, after the fixes of the 2026-11-04 review: 4,418 errors and 1 warning) is frozen in
`tests/type_baseline.json`, which basedpyright writes and reads itself: an error the baseline holds is not reported,
any other fails the run.

```sh
python -m basedpyright                        # the types of evo_agents, against tests/type_baseline.json
python -m tests.structure tighten-types       # rewrite the baseline once you have fixed errors; never adds one
python -m pytest -q -m structure tests/test_structure.py -k type_baseline   # the baseline against origin/main
```

Run it in the environment of a worker's run (`uv sync --frozen` with the extras of `[tool.evo-agents.worker]`): the
types of a missing optional package are unknown, so another set of packages finds other errors. A run takes about four
minutes.

The baseline only shrinks. Against main, it may hold no more errors of a rule in a module than main's does. A module
main's baseline does not name has no entry at all: a new module, and a module split off another, type-checks clean,
so a split fixes the errors of the code it moves. A module git sees renamed from main (`git diff --find-renames`
against `origin/main`: a module of main gone and one of nearly the same content in its place, as `git mv` leaves it;
or a rename a commit since `origin/main` made, so a module moved in a commit of its own and rewritten after still
counts) is held to the errors main's baseline holds for its old path, rule by rule. A new file counts only once git tracks
it. `tighten-types` runs `basedpyright --writebaseline` and puts the old
file back when the code has an error the old one did not hold; do not run `--writebaseline` by hand to make a new
error pass.

## Splitting a module

Split it one seam at a time. A seam is a group of functions, with the state they share, that call each other far
more than they call the rest of the module. Functions that share a prefix or a piece of state are often one.

1. Pick the module from the report. For each seam, list who imports its names (`kg_impact` of the evo-kg graph, or
   `grep -rn "from evo_agents.<module> import"`) and which tests patch them.
2. Turn the module into a package of the same name and move the seam into a module of it (`x.py` becomes `x/core.py`
   and `x/<seam>.py`), never into a sibling `x_<seam>.py`. Point the callers at the module that now defines each
   name in the same change (`scripts/move_modules.py`, section Grouping modules into a package); a re-export of the
   old names is not left behind.
3. Patch where a name is looked up: once the code that calls `name` lives in the new module, a test patches
   `new_module.name` (unittest.mock, "Where to patch").
4. A private name that the other module now needs gets a public name.
5. Run the tests, `tighten` and `tighten-types`, commit, and go on to the next seam. A re-export an older split left
   behind goes once its callers import the defining module.

## Grouping modules into a package

Sibling modules that share a prefix (`local_sync.py`, `local_store.py`, `local_send.py`) are one package waiting to
be made: `local/sync.py`, `local/store.py`, `local/send.py`, with what the package holds in its `__init__.py`
docstring and no re-exports there. A new module joins the package of its prefix; it does not start a new prefix. The
rule `prefix_groups` (section Rules counted by site) fails a module that starts or grows a prefix group.

`scripts/move_modules.py OLD=NEW ...` moves modules by their dotted names with `git mv` and rewrites every reference
in the tracked files: `from PARENT import LEAF` becomes `from NEW_PARENT import NEW_LEAF as LEAF`, so the code and the
tests that patch the module object keep their name; the dotted name in `mock.patch` targets and docs, and the path in
docs and `tests/type_baseline.json`, follow. Before you run it, point the callers of a re-export at the module that
defines the name, so the move drops the re-export instead of carrying it. Then fix the docstrings that name a module
by its short old name, and run `lint-imports` and the tests of the moved modules.

## Splitting a function

- Extract each stage (read, decide, act, report) into a helper named for what it does, so the function reads as a
  list of calls.
- Turn a long `if`/`elif` over kinds into a dict from kind to handler.
- Return early for the guard cases instead of nesting.
- A parser builder (`register_*`) splits into one function a subcommand.

## Private names

A name that starts with an underscore belongs to its module. When another module needs it, give it a public name in
its module (drop the underscore and update the callers), or move it into a module both import.

## Object design

Since the plan oop-redesign (2026-11), each package of `evo_agents` is built on a few named classes with a known
pattern. A new piece of code takes the base of its package and goes where the table says; the sections below give
each base in detail.

| Package | Patterns | Base classes | Where new code goes |
| --- | --- | --- | --- |
| `evo_agents.clikit` | Command, Template Method, Composite, Strategy, Value Object | `Command`, `ListCommand`, `Group`, `Result` and its `View`s, `Arg` | A command is a class under its package's `cli/` (section Command classes); clikit itself takes only what every package's commands need. |
| `evo_agents.infra` | Template Method, Strategy, Value Object | `Git` (a subclass per package that has its own errors), `JsonFile`, `RetryPolicy` and its `Backoff`s, `FileLock`, `ProcessGroup`; the functions `instant`, `shorten` and `one_line` | git, a file written whole, a retry, a lock on a file, a process group to stop, an ISO time to read and a text to cut, in any package (section Shared infrastructure). |
| `evo_agents.hub.api` | Gateway | `Resource`, `ProjectResource`, `FeatureResource`, `KgResource`, `HubRoutes`, `WorkerRoutes`, `WorkerRun` | The path of a new route of the hub, as a resource or a constant of `paths.py` (section Hub API gateway). Clients call it through `hub.client.Hub` (synchronous) or `worker.hubapi.WorkerHub` (asynchronous). |
| `evo_agents.hub.server` | Service layer, Repository, Unit of Work, Template Method, Registry | `ProjectScope`, `UnitOfWork`, `Auditor`, `DomainError`, `StrictModel`, `RevisionedStore`, `VersionedStore`, `Tool`/`Tools`, `Forge` (`forge/models/forges.py`) | A feature is a package with `routes`, `service`, `repository` and `models` and a layers contract (section Hub server base); its routers go in the groups of `server/routers.py`, which `app.py` includes in order. |
| `evo_agents.hub.kg` | Repository, Template Method, Strategy, Gateway, Value Object | `GraphStore` (`store/rows.py`), `BranchStore` (`store/branches.py`), `ReadScope` (`serve/graph.py`), `SnapshotCoordinator` (`serve/snapshots.py`), `HubBuild` (`build/build.py`), `HubSource` in `HUB_SOURCES` (`sources/plugins.py`), `KgRun` (`runs/base.py`), `PlanQuestions` (`eval/questions.py`) | The hub's side of the knowledge graph, by where it runs: `client` (a member's machine and the worker: push, sync, links, grep hook, through the gateways of `hub/api/kg.py`), `eval`, `store` (the graph's tables, shared by the api and the jobs: SQL on them goes through a `GraphStore` or a `BranchStore`), `sources` (a hub source of a build is a `HubSource` in `HUB_SOURCES`), `runs` (a run queued after a build is a `KgRun`), `build` (the worker's jobs) and `serve` (the api's reads: a read takes one `ReadScope`, snapshots go through the `SnapshotCoordinator`). Its routes are the `evo_agents.hub.server.kg` feature package (`routes`, `service`, `repository`, `models`); code that needs no hub table or setting goes to `evo_agents.kg`. |
| `evo_agents.hub` (outside the server) | Template Method, Registry, Value Object | `Job` (`hub/worker/job.py`), `Section` (`hub/config/sections.py`), `FacetReader` (`hub/sessions/facets/readers.py`), the column builders of `hub/tables/columns.py` | A background job is a `Job` subclass listed in `JOBS` of `hub/worker/registry.py`; a setting goes into one `Section` of `HubConfig`; a table module takes `stamp`, `when`, `id_column` and `fkey` from `tables/columns.py`. |
| `evo_agents.worker` | Strategy, Template Method, Adapter, Composition | `RunKind` (`worker/runner/kind.py`) in `KINDS` of `worker/runner/kinds.py`; `Adapter` and `QueueAdapter` (`worker/adapter.py`, `worker/runtimes/common.py`); `Platform`, `MacOS`, `Linux` (`worker/platform.py`) | A kind of run is a `RunKind` that declares its traits and writes `steps`; a coding agent is an adapter that declares what it can do in class attributes (`compacts_window`, `serves_over_port`) rather than being named in a check; code that differs by system goes into a method of `Platform`, never a new `sys.platform` check. |
| `evo_agents.kg` | Template Method, Adapter, Command, Registry, Value Object | `Connector`, `SourceConnector`, `FunctionConnector` (`kg/connectors/base.py`); `Stage` (`kg/memo.py`); `CodeExtractor` in `CODE_EXTRACTORS` (`kg/pipeline/code.py`); `Tool` in a `ToolTable` (`kg/serve/tool.py`); `Visibility`, `Budget` | A source is a `Connector` listed in the registry of `evo_agents.plugins.connectors`; a build stage is a `Stage`; a language is a `CodeExtractor`; a kg_* tool is a `Tool` in the table, a session extends it with `ToolTable.with_`; what a reader may see goes through one `Visibility` (its rule, `sees`, `under`, `pick` and `reads`, written there once), the token budget through one `Budget`. |
| `evo_agents.plugins` and `evo_agents.core_plugins` | Registry, Value Object, Template Method | `PointValidator` in `VALIDATORS` (`plugins/manifest.py`); `ConnectorRegistry`; `PluginName`, `PluginDeclaration` (`plugins/names.py`); `ProposalKind` (`core_plugins/builder/kinds.py`), with `RecordKind`, `EvidenceKind` and `LayerKind` | A new extension point gets a `PointValidator` in `VALIDATORS`; a runtime, an environment or a pack names itself with `PluginName`; a kind of Builder proposal is a `ProposalKind` (`locate`, `check`, `apply`, `roll_back`). |

The same rules hold in every package:

- Inheritance goes at most two levels below a base: a kind or a package's base, then the concrete class (`Command`,
  then `HubCommand`, then `GoalShow`). A deeper need is a sign that the behaviour belongs in an object the class holds.
- Composition, not mixins: a class holds the objects it works with (a kg `Session` holds its `ToolTable` and its
  `Visibility`; a worker `Run` holds its parts) instead of inheriting a chain of mixins. Options many commands share
  are constants (`PROJECT`), not mixins either.
- A registry is a list written by hand (`JOBS`, `KINDS`, `VALIDATORS`, `CODE_EXTRACTORS`, the connectors' `BUILTINS`,
  the groups of `server/routers.py`, the children of a `Group`): no class registers itself when it is imported, so
  reading the list shows everything there is, in its order.
- A branch on a string of kind becomes a class with its own behaviour, chosen once through the registry.
- No logic of the domain in a command or a route: a command asks its resource and a domain module, a route hands
  the request's parts to its service. The domain lives in the service, a value object or the domain module.
- The patterns that used to repeat each live in one class: the project's access (`ProjectScope`), a write on
  `if_revision` (`RevisionedStore`, `VersionedStore`), the audit (`Auditor`), a call of the hub's API (`hub.api`),
  git (`Git`), a retry (`RetryPolicy`) and a JSON file (`JsonFile`). Use them; do not write a new copy.

## Command classes

New commands are classes of `evo_agents.clikit`, the command kit every package shares (standard library only, it
imports no other package of evo_agents). Every `hub` command is a class in `evo_agents/hub/cli/`, at the path of its
command word (`hub run` is the package `cli/run/`, `hub run-cause` the module `cli/run_cause.py`, `hub agent` the
package `cli/agent/`); `hub release` lives with the Curator's commands in `cli/curator/`. Each module exports one node
per command word, and `tree()` in `evo_agents/hub/cli/__init__.py` builds the whole `hub` tree as one `Group`. The
server commands (`hub serve`, `worker`, `deliver`, `migrate`, `plugin-host`, `storage`) are `ServerCommand`s in
`cli/__init__.py` itself, the one module of the CLI that imports the server's app (`evo_agents.hub.server.app`),
and they need the hub-server extra. The module imports none of the extra when loaded, so `evo-agents` starts on a
core install: each server command imports it when it runs, names the pip command when it is missing, and logs JSON
lines to stderr from its first line on (a configuration error names the variable, an unexpected exception is logged
with its traceback, secrets removed). `cli/extensions.py` builds one `Group` per plugin of the hub's list, each command a `PluginCommand` over the
plugin's route. The helpers commands share (`signed_in`, `when`, `call_object`) live in `cli/base.py`, the one copy
of each. What a command calls but is not a command stays out of it: `hub kg`'s gateways are in
`evo_agents/hub/api/kg.py` and `cli/kg/resources.py`, what takes several calls (waiting for a build, an upload in
parts, the admin routes) in `evo_agents/hub/kg/client/routes.py`, the remote graph session `evo-agents kg` shares with it in
`evo_agents/hub/kg/client/remote.py`, and `hub openapi` and `hub contract` call `evo_agents/hub/openapi.py` and
`evo_agents/hub/contract.py`. The other parts follow the same layout: `evo_agents/worker/cli/` (`worker step` in
`step.py`, `worker chat` in `chat.py`), `evo_agents/kg/cli/` and `evo_agents/plugins/cli/` (`plugin test` in
`conformance.py`), each with its `tree()` in `__init__.py` and its package base in `base.py`. `tree()` in
`evo_agents/cli.py` puts them under one root `Group`, whose `parser()` is the program's parser, with the `harness`
commands written there; `main` answers `kg hook ...` before it builds any parser. The worker's base
(`evo_agents/worker/cli/base.py`) has `WorkerCommand` for the commands of the machine and `AgentCommand` for those of
a run's agent, which run in an `AgentRunContext`: the run of `EVO_RUN_ID`, its record, the worker's state and token,
checked once against the kinds of run the command serves.

| Class | Pattern | What it does |
| --- | --- | --- |
| `Command` | Command, Template Method | `__call__` checks the options (`check`), builds the context, runs `run`, maps a failure the package knows to its exit status (`failed`) and shows the result. A command writes `run` and the hooks it needs. |
| `ListCommand` | Template Method | `fetch` the items and turn each into a `row` under `columns`. |
| `Group` | Composite | A command word holding commands and groups; it builds its argparse subtree, and `parser()` the program's own parser (the root `evo-agents`). |
| `Result`, `View` (`Text`, `Table`, `Views`, `Verbatim`, `Stderr`) | Strategy, Composite | `run` returns the data `--json` prints and the view a person reads; a command never prints. `Verbatim` writes a rendered document as it is, `Stderr` puts a view (a warning) on stderr in its place, and `Table(..., bare=True)` prints the header when there are no rows. A command that follows a stream (`hub run logs --follow`, `hub run watch`) writes what comes as it comes and returns the rest. |
| `Arg` | Value Object | An argument as a value; options many commands share are constants (`PROJECT`), never mixins. |
| `HubCommand`, `HubContext` (`evo_agents/hub/cli/base.py`) | Dependency injection | The signed-in hub client and the project, built on first use; a `HubError` becomes `error: ...` and the exit status `client.exit_status` gives it. Tests patch `base.signed_in` once. |
| `WorkerCommand`, `AgentCommand`, `AgentRunContext` (`evo_agents/worker/cli/base.py`) | Dependency injection | A worker command's state on this machine, or the run of `EVO_RUN_ID` an agent's command acts for, read on first use and checked against the command's `kinds`; `MissingExtra`, a `HubError` and a `WorkerStateError` become one `error:` line. |
| `ProjectResource` (same module) | Gateway | One collection of a project's API: the one place that quotes the project and the parts of a path. Commands ask their resource and never build `/v1/...` paths. |

Keep inheritance to two levels below `Command` (a kind of command or a package's base, then the command), keep the
logic of the domain out of the command (in the resource, a value object such as `GoalChange`, or the domain module),
and list the children of a `Group` by hand rather than registering classes by import. `configure` sets the defaults
`json_option` sets, so `evo-agents hub contract` reads a class command as it reads a function: a command moved
unchanged leaves `tests/hub/golden/cli-contract.json` as it was, options in the same order.

## Shared infrastructure

`evo_agents.infra` holds the plumbing every package uses alike, on the standard library alone: it imports no other
module of evo_agents (the contract `infra-standalone`), so any package may import it.

| Class | Pattern | What it does |
| --- | --- | --- |
| `Git` (`infra/git.py`) | Template Method | git in one directory (`-C`, or its `cwd` with `chdir=True`), with a timeout and an environment of its own: `run` and `arun` (asyncio) give a `GitResult` (`returncode, stdout, stderr`, unpacked as a tuple); `out`, `read`, `value` and `ok` read one answer. A failure is a typed `GitError`: `GitFailed`, `GitTimeout`, `GitUnavailable`. |
| `Git.fail` | Template Method hook | Turns a `GitError` into the exception the caller raises. A package that had its own git error keeps it and its messages with a subclass (`gitops.RunGit`, `kg_sync.Checkout`, `gitcli.Clone`, `mirror._Checkout`). |
| `write_atomic`, `write_private`, `JsonFile` (`infra/files.py`) | Value Object | A file replaced whole: a temporary file beside it, flushed and renamed over it with `os.replace` (tried again while Windows refuses it), in the mode given (`PRIVATE`, 0600, by default). `JsonFile` reads a document as a value, the default for a file missing, broken or of another shape, and writes it in the format its owner chose. |
| `RetryPolicy`, `Backoff` (`infra/retry.py`) | Strategy | How many tries, which errors try again and the delay before each (`Exponential` with jitter, `Steps`, `Fixed`, or the error's own delay through `asked`, such as a `Retry-After`); `call` and `acall` run a function under it and tell `retrying(error, seconds)` of each wait, `Backoff` counts the failures of a loop that retries on its own (`hubapi.Backoff`, the plugin host's restarts). The worker's calls to the hub take `hubapi.hub_retry(tries)`. |
| `FileLock`, `try_lock`, `wait_lock` (`infra/lock.py`) | Value Object | An exclusive lock on a file between the processes of one machine (`flock`, or `msvcrt` on Windows). `FileLock(path).held(wait, poll)` makes the lock file and its directory, holds the lock for a block and yields whether it got it within `wait` seconds; the caller raises its own error when it did not. |
| `ProcessGroup` (`infra/process.py`) | Template Method | A process group: `signal` sends to all of it (False when none is left), `alive` asks, `stop` and `astop` send SIGTERM, wait up to `grace` seconds through the caller's `ended(seconds)`, then SIGKILL what is left. |
| `instant` (`infra/times.py`) | | The moment an ISO 8601 text names (`Z` or `z` for UTC), with a zone given to a naive one; None when the text is no such moment, so the caller words its error. |
| `shorten`, `one_line` (`infra/text.py`) | | A text cut to a number of characters, ending in `...` when cut; `one_line` first puts it on one line. |

Write no git helper of your own (`def _git(...)` outside `evo_agents/infra` fails the step's check), no
`_read_json`/`_write_json` pair, no hand-written retry loop, lock loop around `try_lock`, `killpg` sequence, ISO time
parser or text cutter: use these, with a subclass or a policy when a module needs its own messages or delays.

## Hub API gateway

`evo_agents.hub.api` is the one place outside `evo_agents.hub.server` that writes a path of the hub's API
(`/v1/...`): the CLI, the worker and the graph's sync ask the hub through its resources. It imports neither the
server, the CLI nor the worker (the contract `hub-api-standalone`), and the step's check refuses a string that starts
with `/v1/` anywhere else but `evo_agents/core_plugins`.

| Class | Pattern | What it does |
| --- | --- | --- |
| `route` (`api/routes.py`) | | `/v1/<base>/<part>...?<query>`: `base` written as the hub's route is, each part quoted whole, a query value of None left out. |
| `Resource` (`api/resource.py`) | Gateway | One collection, `/v1/<base>/<scope>.../<collection>/<part>...`. `call` goes through any client with `call(method, path, body)` and hands back its answer: a value from the synchronous `hub.client.Hub`, an awaitable from the asynchronous `worker.hubapi.WorkerHub`, so both share the same paths. |
| `ProjectResource`, `FeatureResource`, `KgResource`, `HubRoutes` | Gateway | A collection of a project (`/v1/projects/<p>/...`), of a feature (`/v1/x/<feature>/<p>`), of a project's graph (`/v1/kg/<p>/...`), and routes outside a project under one `base`. A command module declares its collection on one of them. |
| `WorkerRoutes`, `WorkerRun`, `WorkerKg` (`api/worker.py`) | Gateway | The worker protocol's routes and those of one run, which `WorkerHub` and the member's `evo-agents worker` commands both ask. |
| `api/paths.py` | | The routes several modules ask (`PROJECTS`, `WHOAMI`, the blob uploads, `project(name)`). |

A new route of the hub gets its path here: a resource class for a collection a module asks, or a constant of
`paths.py` for a route several modules ask once.


## Hub server base

`evo_agents.hub.server.base` holds what each package of the hub's routes builds on. A package such as `goals`,
`problems` or `opportunities` keeps four layers: `routes` (the FastAPI handlers, which only call the service),
`service` (the rules and the messages), `repository` (the queries) and `models` (the bodies), each importing only the
layers below it.

| Class | Pattern | What it does |
| --- | --- | --- |
| `ProjectScope` (`base/scope.py`) | Dependency | A route's `Depends`: checks the caller has the role (`reader`, `writer` or `admin`) on the project, 403 otherwise, and yields a `Scope` (connection, caller, access, `auditor`) inside one `UnitOfWork`. `check` does the same for a caller that holds its own connection. |
| `UnitOfWork` (`base/unit_of_work.py`) | Unit of Work | One transaction of the engine: it commits when the block ends and rolls back on a refusal. |
| `Auditor` (`base/auditor.py`) | | Writes an audit row for the project and the caller: `record(action, target)`. |
| `DomainError`, `NotFound`, `Conflict`, `Forbidden`, `Unprocessable` (`base/errors.py`) | | A refusal of a domain with its status; the handler of `errors.py` answers it as an `ErrorBody` with the same message. They subclass `HTTPException`, so a caller that catches that still catches them. |
| `StrictModel` (`base/models.py`) | | A body that refuses a field it does not name (`extra="forbid"`). |
| `RevisionedStore` (`base/revisions.py`) | Template Method | A record kept as revisions: `revise` locks the project's records, answers 409 for a stale `if_revision`, takes the number of a new record, writes nothing when the values are those held, and otherwise writes the next revision. A subclass names its tables and codes and reads its records (`GoalStore`, `ProblemStore`, `OpportunityStore`). |
| `VersionedStore` (`base/versions.py`) | Template Method | The variant of `RevisionedStore` for a record that keeps its version on its own row and whose write names the version it was made on (`base_version` of docs and srs, `base_rev` of a canvas claim): `save` locks the record, refuses a stale base with what the domain answers (`stale`, `refusal`; `check_all` for several records of one write), writes nothing when the values are those held, and otherwise writes the next version. |
| `Tool`, `Tools` (`base/tools.py`) | Registry | The MCP tools of a feature (canvas, srs, tasks, docs) as objects of one table: each names its title, description, input schema and handler, and `contributions()` is the manifest's `mcp_tools`. |

A new package of routes takes the same four layers, with a layers contract in `pyproject.toml`.
